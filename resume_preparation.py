"""Prepare local, evidence-exact résumé drafts from the encrypted archive."""

import base64
import json
import os
import re
import subprocess
import tempfile
import uuid
from pathlib import Path
from xml.etree import ElementTree

from docx import Document
from docx.shared import Inches, Pt, RGBColor
from docx.oxml.ns import qn

from career_import import history_match
from resume_registry import extract
from sources import canonical, digest, now

VERSION = 2
ARTIFACTS = ("resume.docx", "resume.pdf", "review.json")
TEMPLATES = {
    "engineering": {"font": "Liberation Sans", "body": 10.5, "heading": 13, "title": 19, "space": 4},
    "architecture": {"font": "Liberation Sans", "body": 11, "heading": 14, "title": 20, "space": 5},
    "applied-ai": {"font": "Liberation Sans", "body": 10.5, "heading": 13, "title": 18, "space": 6},
}
HEADINGS = {
    "summary", "professional summary", "profile", "about", "technical skills", "skills",
    "core competencies", "experience", "professional experience", "work experience",
    "employment", "education", "certifications", "projects", "personal projects",
    "selected projects", "architecture", "ai projects", "publications", "awards",
    "achievements", "languages", "volunteering",
}
UNRESOLVED = [
    "Candidate review of source claims and résumé layout",
    "Exact work authorization or sponsorship requirement",
    "Notice period and availability",
    "Target compensation, currency, and whether base or total",
    "Any job-specific legal, consent, EEO or background-check questions",
]


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def compact(text):
    return " ".join(text.split())


def latest_record(db, cipher, kind):
    row = db.execute(
        "SELECT digest,payload FROM source WHERE kind=? ORDER BY rowid DESC LIMIT 1", (kind,)
    ).fetchone()
    if row is None:
        return None, None
    checksum, encrypted = row
    raw = cipher.decrypt(encrypted)
    if digest(raw) != checksum:
        raise ValueError("Archived source checksum mismatch")
    return checksum, json.loads(raw)


def variant_name(value):
    normalized = re.sub(r"[\s_]+", "-", value.strip().casefold())
    names = {"eng": "engineering", "arch": "architecture", "ai": "applied-ai"}
    normalized = names.get(normalized, normalized)
    if normalized not in TEMPLATES:
        raise ValueError("Choose engineering, architecture or applied-ai")
    return normalized


def choose_variant(title):
    if re.search(r"\b(?:architect|architecture)\b", title, re.I):
        return "architecture"
    if re.search(r"\b(?:ai|llm|fde|machine learning|forward[- ]deployed|artificial intelligence)\b", title, re.I):
        return "applied-ai"
    return "engineering"


def select_source(registry, variant, source):
    sources = registry.get("sources", [])
    if source:
        matches = [entry for entry in sources if source in {entry["filename"], entry["sha256"]}]
    else:
        mappings = {}
        for name, checksum in registry.get("variants", {}).items():
            try:
                key = variant_name(name)
            except ValueError:
                continue
            if key in mappings and mappings[key] != checksum:
                raise ValueError("Conflicting résumé variant mappings")
            mappings[key] = checksum
        if variant in mappings:
            matches = [entry for entry in sources if entry["sha256"] == mappings[variant]]
        elif len(sources) == 1:
            matches = sources
        else:
            raise ValueError("Map this résumé variant or choose an explicit imported source")
    if len(matches) != 1:
        raise ValueError("Résumé source missing or ambiguous")
    return matches[0]


def source_lines(db, cipher, registry, entry):
    row = db.execute("SELECT payload FROM source WHERE kind='resume' AND digest=?", (entry["sha256"],)).fetchone()
    if not row:
        raise ValueError("Original résumé is absent from the archive")
    raw = cipher.decrypt(row[0])
    if digest(raw) != entry["sha256"]:
        raise ValueError("Original résumé checksum mismatch")
    excerpts = extract(Path(entry["filename"]), raw)
    if excerpts != entry["excerpts"]:
        raise ValueError("Imported résumé excerpts differ from the original")
    lines = []
    for excerpt in excerpts:
        for line in excerpt["text"].splitlines():
            text = compact(line)
            if text:
                lines.append({"text": text, "location": excerpt["location"], "source_sha256": entry["sha256"]})
    if not lines:
        raise ValueError("Résumé is empty")
    claims = []
    for claim in registry.get("claims", []):
        quote = compact(claim.get("quote", ""))
        if not quote:
            continue
        matching = [excerpt for excerpt in excerpts if quote in compact(excerpt["text"])]
        if matching and (
            claim.get("retracted") or claim.get("valid") is False
            or claim.get("status", "").casefold() in {"retracted", "invalid", "withdrawn"}
        ):
            raise ValueError("Selected résumé contains retracted evidence")
        if claim.get("source_sha256") != entry["sha256"] or claim.get("status") == "needs_review":
            continue
        if len(matching) != 1 or matching[0]["location"] != claim["location"]:
            raise ValueError("Evidence citation differs from the archived original")
        claims.append({"id": claim["id"], "quote": quote, "scope": claim.get("scope", "Unspecified"),
                       "location": claim["location"], "source_sha256": entry["sha256"]})
    return lines, claims


def job_snapshot(job):
    if not isinstance(job, dict) or any(not isinstance(job.get(k), str) or not job[k].strip()
                                        for k in ("title", "employer", "url")):
        raise ValueError("A job title, employer and HTTPS listing URL are required")
    snapshot = json.loads(encode(job))
    snapshot["url"] = canonical(snapshot["url"])
    assessment = snapshot.get("assessment") or {}
    verification = assessment.get("verification") or {}
    if any(str(opening).upper() == "CLOSED" for opening in (snapshot.get("opening"), verification.get("opening"))):
        raise ValueError("Closed jobs cannot be prepared")
    if any(str(decision).upper() == "SKIP" for decision in (snapshot.get("decision"), assessment.get("decision"))):
        raise ValueError("Skipped jobs cannot be prepared")
    if (str(snapshot.get("group")).casefold() == "history" or
            str(snapshot.get("status")).casefold() in {"submitted", "interviewing", "rejected", "offer",
                                                     "withdrawn", "closed", "skipped", "excluded"}):
        raise ValueError("Job is already in application history or excluded")
    return snapshot


def snapshot_checksum(snapshot):
    # The P1 hash covers the original posting body, which the search report does
    # not retain. Bind that hash and the stable listing fields, excluding recheck
    # timestamps, review decisions and presentation grouping.
    volatile = {"group", "queue_group", "status", "assessment", "freshness", "aliases", "identities", "checked_at"}
    return digest(encode({key: value for key, value in snapshot.items() if key not in volatile}))


def job_urls(job):
    return {canonical(url) for url in [job["url"], *job.get("aliases", [])]}


def assert_no_history(db, cipher, snapshot):
    urls = job_urls(snapshot)
    rows = db.execute("SELECT payload FROM source WHERE kind='job-status' ORDER BY rowid")
    statuses = [json.loads(cipher.decrypt(blob)) for blob, in rows]
    if any(canonical(status["url"]) in urls for status in statuses):
        raise ValueError("Job has a recorded application status")
    _, tracker = latest_record(db, cipher, "career-tracker")
    if tracker and any(history_match(tracker, snapshot["employer"], url, snapshot["title"]) for url in urls):
        raise ValueError("Job appears in the imported application tracker")
    for blob, in db.execute("SELECT payload FROM event"):
        event = json.loads(cipher.decrypt(blob))
        if canonical(event[2]) in urls:
            raise ValueError("Job appears in legacy application history")


def current_job(db, cipher, snapshot):
    _, report = latest_record(db, cipher, "live-search")
    if report is None:
        return None
    urls = job_urls(snapshot)
    candidates = [job for job in report["jobs"] if urls & job_urls(job)]
    if len(candidates) != 1:
        raise ValueError("Job is absent or ambiguous in the latest search")
    selected = job_snapshot(candidates[0])
    assert_no_history(db, cipher, selected)
    return selected


def version_context(db, cipher):
    registry_sha, registry = latest_record(db, cipher, "resume-registry")
    if registry is None:
        raise ValueError("Import a résumé collection first")
    evidence_sha, _ = latest_record(db, cipher, "career-bank")
    profile_sha, _ = latest_record(db, cipher, "search-profile")
    evidence_rows = db.execute(
        "SELECT kind,digest FROM source WHERE kind IN ('resume','resume-registry','career-bank','evidence') ORDER BY rowid"
    ).fetchall()
    return {"registry_sha256": registry_sha, "evidence_sha256": evidence_sha,
            "profile_sha256": profile_sha, "evidence_version": digest(encode(evidence_rows))}, registry


def answer_drafts(job, lines, claims, preferences):
    technical = []
    skills = job.get("matched_skills") or []
    if isinstance(skills, list):
        for skill in dict.fromkeys(term for term in skills if isinstance(term, str) and term.strip()):
            pattern = re.compile(r"(?<!\w)" + re.escape(skill) + r"(?!\w)", re.I)
            evidence = []
            for line in lines:
                if pattern.search(line["text"]):
                    evidence.append({**line, "evidence_ids": [
                        claim["id"] for claim in claims if claim["quote"] in line["text"]
                    ]})
                if len(evidence) == 3:
                    break
            technical.append({"question": f"What experience do you have with {skill}?",
                              "evidence": evidence, "requires_confirmation": True})
            if len(technical) == 10:
                break
    # These are locally supplied preferences, never inferred answers or employer salary data.
    return {"technical": technical, "candidate_preferences": preferences,
            "salary": "Confirm your own target before answering; employer compensation is unverified unless stated in the listing.",
            "notice": "Candidate confirmation required.", "work_authorization": "Candidate confirmation required.",
            "legal_and_consent": "Candidate must answer each exact question."}


def render_docx(path, lines, variant):
    template = TEMPLATES[variant]
    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Inches(8.5), Inches(11)
    section.top_margin = section.bottom_margin = Inches(.7)
    section.left_margin = section.right_margin = Inches(.75)
    for name, size in [("Normal", template["body"]), ("Heading 1", template["heading"]), ("Title", template["title"])]:
        style = doc.styles[name]
        style.font.name = template["font"]
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor(0, 0, 0)
        style.font.bold = name != "Normal"
        for attr in list(style.element.rPr.rFonts.attrib):
            if attr.lower().endswith("theme"):
                del style.element.rPr.rFonts.attrib[attr]
        for border in style.element.xpath("./w:pPr/w:pBdr/w:bottom"):
            border.set(qn("w:val"), "nil")
        fmt = style.paragraph_format
        fmt.space_before = Pt(8 if name == "Heading 1" else 0)
        fmt.space_after = Pt(template["space"])
        fmt.line_spacing = 1.05
        fmt.keep_with_next = name != "Normal"
    for index, line in enumerate(lines):
        text = line["text"]
        if text.casefold().rstrip(":") in HEADINGS:
            style = "Heading 1"
        elif index == 0 and len(text) <= 100:
            style = "Title"
        else:
            style = "Normal"
        doc.add_paragraph(text, style)
    doc.save(path)
    verify_docx(path, lines)


def verify_docx(path, lines):
    reopened = Document(path)
    if reopened.tables or [p.text for p in reopened.paragraphs] != [line["text"] for line in lines]:
        raise ValueError("DOCX content differs from the source evidence")


def verify_pdf(path, lines):
    output = subprocess.check_output(["pdftotext", "-bbox", path, "-"], timeout=30)
    pages = ElementTree.fromstring(output).findall(".//{*}page")
    if not pages or len(pages) > 20:
        raise ValueError("Unexpected résumé page count")
    extracted = []
    for page in pages:
        words = page.findall(".//{*}word")
        if not words:
            raise ValueError("Empty résumé page")
        for word in words:
            extracted.append(word.text)
            for axis, size in (("x", "width"), ("y", "height")):
                minimum, maximum = float(word.get(axis + "Min")), float(word.get(axis + "Max"))
                if not 36 <= minimum < maximum <= float(page.get(size)) - 36:
                    raise ValueError("PDF text overflow")
    if extracted != " ".join(line["text"] for line in lines).split():
        raise ValueError("PDF text differs from the source evidence")
    return len(pages)


def render_artifacts(work, record, lines, claims):
    path = work / "resume.docx"
    render_docx(path, lines, record["variant"])
    subprocess.run(["soffice", "-env:UserInstallation=" + (work / "office").as_uri(),
                    "--headless", "--convert-to", "pdf", "--outdir", str(work), str(path)],
                   env={"PATH": os.environ["PATH"], "LANG": "C.UTF-8"}, check=True, timeout=60,
                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    pages = verify_pdf(work / "resume.pdf", lines)
    review = {**record, "claim_audit": {"method": "Exact archived source text; whitespace normalized",
                                      "paragraphs": lines, "mapped_evidence": claims,
                                      "page_count": pages, "manual_review_required": True}}
    (work / "review.json").write_bytes(encode(review))
    return {name: (work / name).read_bytes() for name in ARTIFACTS}


def find_packet(db, cipher, packet_id):
    if not re.fullmatch(r"[0-9a-f]{64}", packet_id):
        raise ValueError("Invalid packet ID")
    for checksum, blob in db.execute("SELECT digest,payload FROM source WHERE kind='application-packet'"):
        raw = cipher.decrypt(blob)
        if digest(raw) != checksum:
            raise ValueError("Archived packet checksum mismatch")
        record = json.loads(raw)
        if record["id"] == packet_id:
            return record
    return None


def artifact_data(db, cipher, record):
    row = db.execute("SELECT payload FROM source WHERE kind='packet-artifacts' AND digest=?",
                     (record["artifact_digest"],)).fetchone()
    if not row:
        raise ValueError("Encrypted packet artifacts are missing")
    raw = cipher.decrypt(row[0])
    if digest(raw) != record["artifact_digest"]:
        raise ValueError("Encrypted packet artifacts are corrupt")
    files = {name: base64.b64decode(value, validate=True) for name, value in json.loads(raw).items()}
    if set(files) != set(ARTIFACTS) or {name: digest(data) for name, data in files.items()} != record["files"]:
        raise ValueError("Packet artifact checksum mismatch")
    expected_hash = digest(encode({"id": record["id"], "files": record["files"]}))
    if record["packet_hash"] != expected_hash:
        raise ValueError("Packet hash mismatch")
    return files


def private_directory(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or not path.is_dir() or (os.name != "nt" and path.stat().st_mode & 0o077):
        raise ValueError("Packet directory must be private")


def review_directory(root, packet_id):
    return Path(root).resolve() / "packets" / packet_id


def verify_review_files(directory, record):
    if directory.is_symlink() or not directory.is_dir() or (os.name != "nt" and directory.stat().st_mode & 0o077):
        raise ValueError("Packet review directory is unavailable or insecure")
    for name, checksum in record["files"].items():
        path = directory / name
        if not path.is_file() or path.is_symlink() or (os.name != "nt" and path.stat().st_mode & 0o077):
            raise ValueError("Packet review file is missing or insecure")
        if digest(path.read_bytes()) != checksum:
            raise ValueError("Packet review file was modified")


def materialize(root, record, files):
    directory = review_directory(root, record["id"])
    private_directory(directory.parent)
    if not directory.exists():
        with tempfile.TemporaryDirectory(dir=directory.parent) as temp:
            staged = Path(temp) / "packet"
            staged.mkdir(mode=0o700)
            for name, data in files.items():
                with (staged / name).open("xb") as stream:
                    stream.write(data)
                (staged / name).chmod(0o600)
            try:
                staged.rename(directory)
            except OSError:
                if not directory.exists():
                    raise
    verify_review_files(directory, record)
    return {**record, "directory": str(directory)}


def assert_versions(db, cipher, record, job=None):
    versions, _ = version_context(db, cipher)
    if any(record.get(key) != value for key, value in versions.items()):
        raise ValueError("Packet is stale because candidate source or profile versions changed")
    snapshot = job_snapshot(job) if job is not None else current_job(db, cipher, record["job"])
    if snapshot is None or snapshot_checksum(snapshot) != record["snapshot_hash"]:
        raise ValueError("Packet is stale because the job snapshot changed or is unavailable")
    assert_no_history(db, cipher, snapshot)


def validate_packet(db, cipher, root, packet_id, *, job=None):
    """Validate exact encrypted and materialized packet bytes against current source/JD versions."""
    record = find_packet(db, cipher, packet_id)
    if record is None:
        raise ValueError("Packet not found")
    assert_versions(db, cipher, record, job)
    artifact_data(db, cipher, record)
    directory = review_directory(root, packet_id)
    verify_review_files(directory, record)
    return {**record, "directory": str(directory)}


def prepare(db, cipher, root, job, *, variant=None, source=None, commit_guard=None):
    """Generate or reuse a local DRAFT packet, with immutable encrypted artifacts."""
    snapshot = job_snapshot(job)
    observed = current_job(db, cipher, snapshot)
    assert_no_history(db, cipher, snapshot)
    if observed is not None and snapshot_checksum(observed) != snapshot_checksum(snapshot):
        raise ValueError("Select the latest version of the job")
    if observed is not None:
        snapshot = observed
    variant = variant_name(variant) if variant else choose_variant(snapshot["title"])
    versions, registry = version_context(db, cipher)
    entry = select_source(registry, variant, source)
    context = {**versions, "snapshot_hash": snapshot_checksum(snapshot), "source_sha256": entry["sha256"],
               "variant": variant, "renderer_version": VERSION}
    packet_id = digest(encode(context))
    record = find_packet(db, cipher, packet_id)
    if record is not None:
        with db:
            db.execute("BEGIN IMMEDIATE")
            if commit_guard is not None:
                commit_guard(db)
            assert_versions(db, cipher, record, snapshot)
            observed = current_job(db, cipher, snapshot)
            if observed is not None and snapshot_checksum(observed) != record["snapshot_hash"]:
                raise ValueError("Job changed while preparing the packet")
        return materialize(root, record, artifact_data(db, cipher, record))

    lines, claims = source_lines(db, cipher, registry, entry)
    record = {**context, "id": packet_id, "status": "DRAFT", "job": snapshot,
              "source_filename": entry["filename"],
              "answers": answer_drafts(snapshot, lines, claims, registry.get("profile_preferences", {})),
              "unresolved_fields": UNRESOLVED + registry.get("review_questions", [])}
    directory = review_directory(root, packet_id)
    private_directory(directory.parent)
    with tempfile.TemporaryDirectory(dir=directory.parent) as temporary:
        files = render_artifacts(Path(temporary), record, lines, claims)
    record["files"] = {name: digest(data) for name, data in files.items()}
    record["packet_hash"] = digest(encode({"id": packet_id, "files": record["files"]}))
    encrypted_artifacts = encode({name: base64.b64encode(data).decode("ascii") for name, data in files.items()})
    record["artifact_digest"] = digest(encrypted_artifacts)
    record["created"] = now()
    with db:
        db.execute("BEGIN IMMEDIATE")
        if commit_guard is not None:
            commit_guard(db)
        assert_versions(db, cipher, record, snapshot)
        latest_job = current_job(db, cipher, snapshot)
        if latest_job is not None and snapshot_checksum(latest_job) != record["snapshot_hash"]:
            raise ValueError("Job changed while preparing the packet")
        winner = find_packet(db, cipher, packet_id)
        if winner is not None:
            record = winner
            files = artifact_data(db, cipher, winner)
        else:
            for kind, data in (("packet-artifacts", encrypted_artifacts), ("application-packet", encode(record))):
                db.execute("INSERT OR IGNORE INTO source VALUES(?,?,?,?,?)",
                           (str(uuid.uuid4()), kind, digest(data), cipher.encrypt(data), now()))
    return materialize(root, record, files)
