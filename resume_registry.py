"""Build a private, source-linked registry from a user-selected résumé collection."""
import hmac
import json
import subprocess
import uuid
from io import BytesIO
from pathlib import Path

from cryptography.fernet import Fernet
from docx import Document

from sources import digest, now, validate
from career_import import latest
from resume_location import resume_location


class ResumeRequired(ValueError):
    pass


def require_resume(db, cipher):
    registry = latest(db, cipher, "resume-registry")
    if not registry or not any(source.get("excerpts") for source in registry.get("sources", [])):
        raise ResumeRequired("Add your résumé to resume/ and run: job_hunter.py onboard")
    return registry


def extract(path, data):
    if path.suffix.lower() == ".docx":
        validate("engineering", data)
        paragraphs = [p.text.strip() for p in Document(BytesIO(data)).paragraphs]
        chunks = [{"location": f"paragraph {i}", "text": p}
                  for i, p in enumerate(paragraphs, 1) if p]
        if chunks:
            return chunks
    if path.suffix.lower() == ".pdf" and data.startswith(b"%PDF-"):
        try:
            output = subprocess.run(["pdftotext", "-layout", "-", "-"], input=data,
                                    capture_output=True, check=True, timeout=30).stdout.decode()
        except subprocess.SubprocessError as error:
            raise ValueError("Could not extract résumé PDF text") from error
        pages = []
        for i, page in enumerate(output.split("\f"), 1):
            if page.strip():
                pages.append({"location": f"page {i}", "text": page.strip()})
        if pages:
            return pages
    raise ValueError("Unsupported or textless résumé")


def build(directory):
    if not directory.exists():
        raise ResumeRequired("Résumé path does not exist. Add a PDF or DOCX to resume/ or provide an existing path.")
    paths = [directory] if directory.is_file() else directory.iterdir()
    files = sorted(p for p in paths if p.is_file() and p.suffix.lower() in {".pdf", ".docx"})
    if not files:
        raise ResumeRequired("No résumé files found. Add a readable PDF or DOCX to the selected folder and run onboard.")
    sources, registry = [], []
    for path in files:
        with path.open("rb") as stream:
            data = stream.read(12_000_001)
        if len(data) > 12_000_000:
            raise ValueError("Oversized résumé")
        sha = digest(data)
        chunks = extract(path, data)
        sources.append((sha, data))
        registry.append({"filename": path.name, "sha256": sha, "excerpts": chunks})
    return sources, registry


def import_collection(db, key, directory, mapping, commit=None, *, submit=False, kept=()):
    """Import a collection. Kept claims were verified in an earlier import of the same file content.

    Text extraction may have changed since, so a kept quote that is no longer found needs review.
    """
    files, registry = build(directory)
    by_name = {entry["filename"]: entry for entry in registry}

    def cited(item):
        return [chunk for chunk in by_name[item["source"]]["excerpts"]
                if " ".join(item["quote"].split()) in " ".join(chunk["text"].split())]
    claims = []
    for claim in kept:
        matches = cited(claim)
        if len(matches) != 1:
            claim = {**claim, "status": "needs_review"}
        elif claim.get("status") == "needs_review" or claim.get("location") != matches[0]["location"]:
            claim = {**claim, "location": matches[0]["location"], "status": "resume_reported"}
        claims.append(claim)
    for item in mapping["claims"]:
        entry = by_name[item["source"]]
        matches = cited(item)
        if len(matches) != 1:
            raise ValueError("Claim citation missing or ambiguous: " + item["id"])
        claims.append({**item, "source_sha256": entry["sha256"],
                       "location": matches[0]["location"], "status": "resume_reported"})
    if len({c["id"] for c in claims}) != len(claims):
        raise ValueError("Duplicate evidence ID")
    variants = {role: by_name[name]["sha256"] for role, name in mapping["variants"].items()}
    collection = {"sources": registry, "claims": claims, "variants": variants,
                  "review_questions": mapping["review_questions"],
                  "profile_preferences": mapping.get("profile_preferences", {}),
                  "status": "pending_candidate_review"}
    payload = json.dumps(collection, ensure_ascii=False).encode()
    records = [("resume", sha, data) for sha, data in files]
    cipher = Fernet(key)
    with db:
        db.execute("BEGIN IMMEDIATE")
        versions = list(db.execute("SELECT kind,digest FROM source ORDER BY rowid"))
        if versions:
            cipher.decrypt(db.execute("SELECT payload FROM source LIMIT 1").fetchone()[0])
        current = latest(db, cipher, "resume-registry")
        if current is not None:
            if {key: value for key, value in current.items() if key != "revision"} == collection:
                payload = json.dumps(current, ensure_ascii=False).encode()
            elif ("resume-registry", digest(payload)) in versions:
                # Records are unique by digest and the newest is active, so returning
                # to an earlier collection needs a distinct record to take effect.
                revision = sum(kind == "resume-registry" for kind, _ in versions) + 1
                payload = json.dumps({**collection, "revision": revision}, ensure_ascii=False).encode()
        records.append(("resume-registry", digest(payload), payload))
        token = hmac.digest(key, json.dumps([versions, [(k, h) for k, h, _ in records]]).encode(),
                            "sha256").hex()
        preview = {"preview": token, "files": len(files), "claims": len(claims),
                   "needs_review": sum(claim.get("status") == "needs_review" for claim in claims),
                   "variants": list(variants), "resume_location": resume_location({"sources": registry}),
                   "new_records": sum((k,h) not in versions for k,h,_ in records)}
        if submit or commit is not None:
            if not submit and commit != token:
                raise ValueError("Stale collection preview")
            for kind, sha, data in records:
                db.execute("INSERT OR IGNORE INTO source VALUES(?,?,?,?,?)",
                           (str(uuid.uuid4()), kind, sha, cipher.encrypt(data), now()))
        preview["committed"] = submit or commit is not None
        return preview
