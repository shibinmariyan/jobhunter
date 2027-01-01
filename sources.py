"""Local, encrypted source archive. Never render or execute imported content."""
import hashlib
import hmac
import json
import os
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from zipfile import ZipFile

from cryptography.fernet import Fernet


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def connect(path):
    db = sqlite3.connect(path, timeout=5)
    db.execute("PRAGMA foreign_keys=ON")
    if db.execute("PRAGMA user_version").fetchone()[0] == 0:
        db.executescript(Path(__file__).with_name("schema.sql").read_text())
    return db


def canonical(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or "@" in parts.netloc:
        raise ValueError("Expected HTTPS job link")
    query = "&".join(p for p in parts.query.split("&")
                     if not p.lower().startswith(("utm_", "gh_src=", "gclid=")))
    return urlunsplit(("https", parts.netloc.lower(), parts.path, query, parts.fragment))


def tracker(data):
    lines = [line.strip() for line in data.decode("utf-8-sig").splitlines() if line.strip()]
    if any(not (line.startswith("|") and line.endswith("|")) for line in lines):
        raise ValueError("Tracker must contain only one Markdown table")
    rows = [[v.strip() for v in line[1:-1].split("|")] for line in lines]
    if (len(rows) < 3 or rows[0] != ["Employer", "Requisition", "URL", "Status"]
            or len(rows[1]) != 4 or not all(re.fullmatch(":?-{3,}:?", x) for x in rows[1])):
        raise ValueError("Unrecognized tracker header")
    for row in rows[2:]:
        if len(row) != 4 or not all(row) or row[3] not in {
            "SUBMITTED", "INTERVIEWING", "REJECTED", "OFFER", "WITHDRAWN", "EXCLUDED"
        }:
            raise ValueError("Invalid tracker row or status")
        employer, req, link, status = row
        yield [" ".join(employer.casefold().split()), req.casefold(), canonical(link), status]


def validate(kind, data):
    if not data or len(data) > 12_000_000:
        raise ValueError("Empty or oversized source")
    if kind == "tracker":
        return list(tracker(data))
    if kind == "evidence":
        if not data.decode("utf-8-sig").strip():
            raise ValueError("Empty evidence")
    else:
        with ZipFile(BytesIO(data)) as doc:
            if ("word/document.xml" not in doc.namelist() or
                    sum(x.file_size for x in doc.infolist()) > 40_000_000 or
                    any(x.lower().endswith((".bin", ".exe")) or "embeddings/" in x
                        for x in doc.namelist()) or doc.testzip()):
                raise ValueError("Unsupported DOCX")
    return []


def ingest(db, kind, data, key, commit=None):
    cipher = Fernet(key)
    rows = validate(kind, data)
    sha = digest(data)
    with db:
        db.execute("BEGIN IMMEDIATE")
        versions = list(db.execute("SELECT id,kind,digest FROM source ORDER BY rowid"))
        if versions:
            cipher.decrypt(db.execute("SELECT payload FROM source LIMIT 1").fetchone()[0])
        token = hmac.digest(key, json.dumps([versions, kind, sha]).encode(), "sha256").hex()
        duplicate = any((k, d) == (kind, sha) for _, k, d in versions)
        existing = [json.loads(cipher.decrypt(blob)) for blob, in db.execute("SELECT payload FROM event")]
        identities = {tuple(row[:2]): row for row in existing}
        links = {x[2] for x in existing}
        fresh, conflicts = [], []
        for index, row in enumerate(rows, 3):
            identity = tuple(row[:2])
            if identities.get(identity) == row:
                continue
            if identity in identities or row[2] in links:
                conflicts.append(index)
                continue
            identities[identity] = row
            links.add(row[2])
            fresh.append(row)
        result = dict(sha256=sha, preview=token, rows=len(rows), additions=len(fresh),
                      conflict_rows=conflicts, duplicate=duplicate, committed=False)
        if commit is None or duplicate:
            return result
        if commit != token or conflicts:
            raise ValueError("Stale preview or tracker conflict. Review before importing.")
        sid = str(uuid.uuid4())
        db.execute("INSERT INTO source VALUES(?,?,?,?,?)", (sid, kind, sha, cipher.encrypt(data), now()))
        for row in fresh:
            tag = hmac.digest(key, json.dumps(row[:2]).encode(), "sha256").hex()
            db.execute("INSERT INTO event VALUES(?,?,?,?)",
                       (str(uuid.uuid4()), sid, tag, cipher.encrypt(json.dumps(row).encode())))
        result["committed"] = True
        return result
