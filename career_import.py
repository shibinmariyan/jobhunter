"""Atomic import of Job Hunter tracker and evidence bank exports."""
from collections import Counter
from datetime import date
import hmac
import json
import re
import uuid
from pathlib import Path

from cryptography.fernet import Fernet

from sources import canonical, digest, now

TRACKER_HEADER = ["Job key", "Employer", "Role", "Location / work mode",
                  "Direct posting URL", "First seen", "Last verified", "Status", "Evidence / notes"]
BANK_HEADER = ["ID", "Scope", "Resume-stated evidence", "Locator", "Boundaries / follow-up"]
APPLICATION = {"submitted", "interviewing", "rejected", "offer", "withdrawn"}
STATUSES = APPLICATION | {"shortlisted", "watch", "skipped", "draft", "closed"}


def read_table(data, header):
    lines = [line for line in data.decode("utf-8-sig").splitlines() if line.startswith("|")]
    rows = [[value.strip() for value in line[1:-1].split("|")] for line in lines if line.endswith("|")]
    if (len(lines) != len(rows) or len(rows) < 3 or rows[0] != header
            or len(rows[1]) != len(header)
            or not all(re.fullmatch(":?-{3,}:?", value) for value in rows[1])):
        raise ValueError("Unrecognized source table")
    if any(len(row) != len(header) or not all(row) for row in rows[2:]):
        raise ValueError("Malformed source row")
    return [dict(zip(header, row)) for row in rows[2:]]


def parse_tracker(data, excluded_employers=()):
    excluded = {name.casefold() for name in excluded_employers}
    result = []
    keys, urls = set(), set()
    for row in read_table(data, TRACKER_HEADER):
        key = row["Job key"]
        url = canonical(row["Direct posting URL"])
        status = row["Status"]
        date.fromisoformat(row["First seen"])
        if row["Last verified"] != "Not verified":
            date.fromisoformat(row["Last verified"].split(" ", 1)[0])
        if status not in STATUSES or key in keys or url in urls:
            raise ValueError("Duplicate job key/URL or unknown status")
        keys.add(key)
        urls.add(url)
        result.append({"original": row, "identity": key, "canonical_url": url,
                       "employer": row["Employer"], "role": row["Role"],
                       "application_status": status.upper() if status in APPLICATION else "NONE",
                       "legacy_status": status,
                       "excluded": row["Employer"].casefold() in excluded,
                       "opening": "CLOSED" if status == "closed" else "UNKNOWN",
                       "requires_reverification": status != "closed"})
    return result


def parse_bank(data):
    claims = read_table(data, BANK_HEADER)
    ids = [claim["ID"] for claim in claims]
    if len(set(ids)) != len(ids) or any(not re.fullmatch(r"E\d{2,}", key) for key in ids):
        raise ValueError("Duplicate or invalid evidence IDs")
    return claims


def latest(db, cipher, kind):
    row = db.execute("SELECT payload FROM source WHERE kind=? ORDER BY rowid DESC LIMIT 1",
                     (kind,)).fetchone()
    return json.loads(cipher.decrypt(row[0])) if row else None


def read_export(directory, suffix):
    candidates = [directory / f"{prefix} {suffix}" for prefix in ("Job Hunter", "Jarvis")]
    available = [path for path in candidates if path.is_file()]
    if len(available) != 1:
        raise ValueError("Expected one tracker or evidence export for " + suffix)
    return available[0].read_bytes()


def import_career(db, key, directory, commit=None):
    tracker_bytes = read_export(directory, "Job Search Tracker.md")
    bank_bytes = read_export(directory, "Career Evidence Bank.md")
    claims = parse_bank(bank_bytes)
    resume_files = sorted(p for p in directory.iterdir()
                          if p.is_file() and p.suffix.lower() in {".docx", ".pdf"})
    resume_hashes = {digest(p.read_bytes()) for p in resume_files}
    cipher = Fernet(key)
    with db:
        db.execute("BEGIN IMMEDIATE")
        versions = list(db.execute("SELECT kind,digest FROM source ORDER BY rowid"))
        archived_hashes = {sha for kind, sha in versions if kind == "resume"}
        previous = latest(db, cipher, "career-tracker")
        registry = latest(db, cipher, "resume-registry")
        if registry is None or resume_hashes != archived_hashes:
            raise ValueError("Résumé sources differ from the imported collection")
        if {entry["sha256"] for entry in registry["sources"]} != resume_hashes:
            raise ValueError("Résumé registry mismatch")
        jobs = parse_tracker(tracker_bytes, registry.get("profile_preferences", {}).get("excluded_employers", []))
        bank_sha, tracker_sha = digest(bank_bytes), digest(tracker_bytes)
        tracker = {"source_sha256": tracker_sha, "jobs": jobs}
        bank = {"source_sha256": bank_sha, "claims": claims, "status": "resume_stated",
                "source_register": "Original ENG/ARCH/AI versions referenced by the bank are not supplied",
                "resume_registry_sha256": next(sha for kind, sha in reversed(versions)
                                               if kind == "resume-registry")}
        records = [("tracker-original", tracker_bytes), ("evidence-original", bank_bytes),
                   ("career-tracker", json.dumps(tracker, ensure_ascii=False).encode()),
                   ("career-bank", json.dumps(bank, ensure_ascii=False).encode())]
        token = hmac.digest(key, json.dumps([versions, [(k, digest(d)) for k, d in records]]).encode(),
                            "sha256").hex()
        conflicts = []
        if previous and previous != tracker:
            conflicts.append("Existing tracker differs; reconcile before replacing history")
        if db.execute("SELECT COUNT(*) FROM event").fetchone()[0]:
            conflicts.append("Existing legacy events require reconciliation")
        previous_bank = latest(db, cipher, "career-bank")
        if previous_bank and previous_bank != bank:
            conflicts.append("Evidence bank differs; review corrections before replacement")
        report = {"preview": token, "jobs": len(jobs), "statuses": dict(Counter(j["legacy_status"] for j in jobs)),
                  "excluded_jobs": sum(j["excluded"] for j in jobs), "bank_claims": len(claims),
                  "matching_resumes": len(resume_files), "conflicts": conflicts,
                  "new_records": sum((k, digest(d)) not in versions for k, d in records)}
        if commit is not None:
            if commit != token or conflicts:
                raise ValueError("Stale preview or conflicts")
            for kind, data in records:
                db.execute("INSERT OR IGNORE INTO source VALUES(?,?,?,?,?)",
                           (str(uuid.uuid4()), kind, digest(data), cipher.encrypt(data), now()))
        return report


def history_match(tracker, employer, url, role=None):
    """Return matching historical jobs, including ambiguous title matches for review."""
    normalized = canonical(url)
    return [job for job in tracker["jobs"]
            if job["canonical_url"] == normalized
            or (role and job["employer"].casefold() == employer.casefold()
                and job["role"].casefold() == role.casefold())]
