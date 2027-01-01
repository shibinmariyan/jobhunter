"""Local prepare worker with a durable SQLite lease and encrypted checkpoints."""
import json
import os
import re
import sqlite3
import tempfile
import threading
import time
import uuid
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import live_search
import resume_preparation
from career_import import latest
from resume_registry import require_resume
from sources import digest, now

LEASE_SECONDS = 120
HEARTBEAT_SECONDS = 30
EXIT_CODES = {"complete": 0, "dry-run": 0, "busy": 10, "partial": 20,
              "interrupted": 20, "failed": 30, "running": 10}

RUN_FIELDS = ("run_id", "scheduled_date", "timezone", "mode", "state", "phase",
              "attempt", "created", "updated", "counters", "error")


class LeaseLost(RuntimeError):
    pass


def initialize(db):
    with db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS worker_run (
                id TEXT PRIMARY KEY,
                schedule_key TEXT NOT NULL UNIQUE,
                scheduled_date TEXT NOT NULL,
                timezone TEXT NOT NULL,
                mode TEXT NOT NULL,
                state TEXT NOT NULL,
                phase TEXT NOT NULL,
                attempt INTEGER NOT NULL DEFAULT 0,
                created TEXT NOT NULL,
                updated TEXT NOT NULL,
                config BLOB NOT NULL,
                counters TEXT NOT NULL DEFAULT '{}',
                error TEXT
            )""")
        db.execute("""
            CREATE TABLE IF NOT EXISTS worker_lease (
                slot INTEGER PRIMARY KEY CHECK(slot=1),
                run_id TEXT NOT NULL REFERENCES worker_run(id),
                owner TEXT NOT NULL,
                expires_at REAL NOT NULL
            )""")
        db.execute("""
            CREATE TABLE IF NOT EXISTS worker_event (
                sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL REFERENCES worker_run(id),
                created TEXT NOT NULL,
                event TEXT NOT NULL
            )""")


def _event(db, run_id, event):
    # Fixed categories only. No listing, résumé, URL, credential or error details.
    db.execute("INSERT INTO worker_event(run_id,created,event) VALUES(?,?,?)",
               (run_id, now(), event))


def _record(db, run_id):
    row = db.execute("""
        SELECT id,scheduled_date,timezone,mode,state,phase,attempt,
               created,updated,counters,error FROM worker_run WHERE id=?
    """, (run_id,)).fetchone()
    if row is None:
        raise ValueError("Unknown worker run")
    record = dict(zip(RUN_FIELDS, row))
    record["counters"] = json.loads(record["counters"])
    record["exit_code"] = EXIT_CODES[record["state"]]
    if record["state"] == "running":
        lease = db.execute("SELECT expires_at FROM worker_lease WHERE run_id=?",
                           (run_id,)).fetchone()
        if lease is None or lease[0] <= time.time():
            record.update(state="interrupted", exit_code=20, error="lease_expired")
    return record


def status(db, cipher, run_id=None):
    """Return sanitized status and event history, without decrypting preferences."""
    initialize(db)
    if run_id is None:
        ids = [row[0] for row in db.execute("SELECT id FROM worker_run ORDER BY created DESC")]
        return [_record(db, item) for item in ids]
    record = _record(db, run_id)
    record["events"] = [{"created": created, "event": event} for created, event in db.execute(
        "SELECT created,event FROM worker_event WHERE run_id=? ORDER BY sequence", (run_id,))]
    return record


def _config(db, cipher):
    registry = require_resume(db, cipher)
    saved = latest(db, cipher, "search-profile")
    if saved is None:
        raise ValueError("Configure a search profile before searching")
    config = saved["config"]
    extra = registry.get("profile_preferences", {}).get("excluded_employers", [])
    config["excluded_employers"] = list(dict.fromkeys(config.get("excluded_employers", []) + extra))
    if not config.get("roles") or not (config.get("boards") or config.get("feeds")):
        raise ValueError("Incomplete search profile")
    return config


def _schedule(timezone_name, scheduled_date):
    try:
        zone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError("Specify an installed IANA timezone, such as UTC") from None
    day = date.fromisoformat(scheduled_date) if scheduled_date else datetime.now(zone).date()
    return day.isoformat()


def _guard(db, run_id, owner):
    lease = db.execute("SELECT owner,expires_at FROM worker_lease WHERE slot=1 AND run_id=?",
                       (run_id,)).fetchone()
    if lease is None or lease[0] != owner or lease[1] <= time.time():
        raise LeaseLost("Worker lease expired")


def _start(db, cipher, timezone_name, scheduled_date, run_id, supplementary, dry_run,
           schedule_slot=None, target=10, discovery_only=False, seen_attempt=None):
    if run_id and (supplementary or dry_run or scheduled_date or schedule_slot):
        raise ValueError("Resume accepts only a run ID")
    mode = "dry-run" if dry_run else ("discovery" if discovery_only else "prepare")
    new_id = str(uuid.uuid4())
    if run_id:
        run_id = str(uuid.UUID(run_id))
        schedule_key = None
    else:
        scheduled_date = _schedule(timezone_name, scheduled_date)
        schedule_key = f"{mode}:{schedule_slot or (new_id if supplementary else scheduled_date)}"
    owner = str(uuid.uuid4())

    with db:
        db.execute("BEGIN IMMEDIATE")
        if run_id:
            existing = db.execute("SELECT id,state,mode FROM worker_run WHERE id=?", (run_id,)).fetchone()
            if existing is None:
                raise ValueError("Unknown worker run")
            if discovery_only and existing[2] != "discovery":
                raise ValueError("Choose a discovery run to resume.")
        else:
            existing = db.execute("SELECT id,state,attempt FROM worker_run WHERE schedule_key=?",
                                  (schedule_key,)).fetchone()
        if existing and existing[1] in {"complete", "partial", "dry-run"}:
            return _record(db, existing[0]), None

        lease = db.execute("SELECT run_id,expires_at FROM worker_lease WHERE slot=1").fetchone()
        if lease and lease[1] > time.time():
            _event(db, lease[0], "busy")
            return {"run_id": existing[0] if existing else None, "active_run_id": lease[0],
                    "state": "busy", "exit_code": 10}, None
        if lease:
            db.execute("""UPDATE worker_run SET state='interrupted',updated=?,error='lease_expired'
                          WHERE id=? AND state='running'""", (now(), lease[0]))
            _event(db, lease[0], "lease_expired")
            db.execute("DELETE FROM worker_lease WHERE slot=1")

        if seen_attempt is not None and existing and existing[2] != seen_attempt:
            # Another process tried this search after the caller decided to.
            return _record(db, existing[0]), None
        # A scheduled retry follows the current settings; resuming by run ID keeps the original ones.
        if not existing or schedule_slot:
            config = _config(db, cipher)
            if target != 10:
                config["_session_target"] = target
            snapshot = cipher.encrypt(json.dumps(config).encode())
        if existing:
            require_resume(db, cipher)
            run_id = existing[0]
            if schedule_slot:
                db.execute("UPDATE worker_run SET config=? WHERE id=?", (snapshot, run_id))
        else:
            run_id = new_id
            stamp = now()
            db.execute("""INSERT INTO worker_run(id,schedule_key,scheduled_date,timezone,mode,state,
                           phase,created,updated,config) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                       (run_id, schedule_key, scheduled_date, timezone_name, mode, "running",
                        "discovery", stamp, stamp, snapshot))
        db.execute("""UPDATE worker_run SET state='running',attempt=attempt+1,updated=?,error=NULL
                      WHERE id=?""", (now(), run_id))
        db.execute("INSERT INTO worker_lease VALUES(1,?,?,?)",
                   (run_id, owner, time.time() + LEASE_SECONDS))
        _event(db, run_id, "resumed" if existing else "started")
        return _record(db, run_id), owner


class _Heartbeat:
    def __init__(self, db, run_id, owner):
        self.run_id, self.owner = run_id, owner
        self.database = db.execute("PRAGMA database_list").fetchone()[2]
        self.stop = threading.Event()
        self.thread = None

    def __enter__(self):
        # In-memory archives (used in tests) have no independent connection.
        if self.database:
            self.thread = threading.Thread(target=self._renew, daemon=True)
            self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        if self.thread:
            self.thread.join()

    def _renew(self):
        while not self.stop.wait(HEARTBEAT_SECONDS):
            try:
                connection = sqlite3.connect(self.database, timeout=5)
                try:
                    moment = time.time()
                    with connection:
                        renewed = connection.execute(
                            """UPDATE worker_lease SET expires_at=?
                               WHERE slot=1 AND run_id=? AND owner=? AND expires_at>?""",
                            (moment + LEASE_SECONDS, self.run_id, self.owner, moment)).rowcount
                finally:
                    connection.close()
                if not renewed:
                    return
            except sqlite3.OperationalError:
                # Temporary write contention. A missed expiry is fenced by _guard.
                continue


def _checkpoint(db, run_id, owner, phase, counters):
    with db:
        db.execute("BEGIN IMMEDIATE")
        _guard(db, run_id, owner)
        db.execute("UPDATE worker_run SET phase=?,updated=?,counters=? WHERE id=?",
                   (phase, now(), json.dumps(counters), run_id))
        _event(db, run_id, f"checkpoint_{phase}")


def _finish(db, run_id, owner, state, error=None):
    with db:
        db.execute("BEGIN IMMEDIATE")
        _guard(db, run_id, owner)
        db.execute("UPDATE worker_run SET state=?,updated=?,error=? WHERE id=?",
                   (state, now(), error, run_id))
        _event(db, run_id, state)
        if error == "sources_unreachable":
            _event(db, run_id, error)
        db.execute("DELETE FROM worker_lease WHERE slot=1 AND owner=?", (owner,))
    return _record(db, run_id)


def _summary(report):
    coverage = Counter(item["status"] for item in report.get("coverage", []))
    if report.get("discovery_only"):
        return {"counts": report["counts"], "coverage": dict(coverage), "budget": report["budget"],
                "new_matches": report["new_matches"], "target": report["target"], "gap": report["gap"]}
    return {"counts": report.get("counts", {}),
            "assessment_counts": report.get("assessment_counts", {}),
            "coverage": dict(coverage), "budget": report.get("budget", {}),
            "new_pursue": report.get("new_pursue", 0),
            "reserve_pursue": report.get("reserve_pursue", 0), "gap": report.get("gap", 10)}


def _packet_jobs(report):
    def eligible(job):
        assessment = job.get("assessment") or {}
        return (assessment.get("decision") == "PURSUE"
                and assessment.get("verification", {}).get("opening") == "OPEN")

    def queue_group(job):
        return job.get("queue_group") or {"New match": "New Pursue", "Previously seen": "Reserve"}.get(
            job.get("group"))

    target = report.get("target_new_pursue", 10)
    qualified = [job for job in report["jobs"] if job.get("group") != "History" and eligible(job)]
    new = [job for job in qualified if queue_group(job) == "New Pursue"]
    reserves = [job for job in qualified if queue_group(job) == "Reserve"]
    return new[:target] + reserves[:max(0, target - len(new))]


def _prepare_packets(db, cipher, root, report, owner, counters):
    jobs = _packet_jobs(report)
    packets = {}
    counts = {"selected": len(jobs), "drafts": 0, "blocked": 0}
    counters["packets"] = counts
    run_id = report["id"]

    def guard_checked(connection):
        _guard(connection, run_id, owner)
        # A candidate-reviewed PURSUE decision belongs to its original
        # preferences and evidence. A changed profile requires reverification.
        if (report.get("profile_hash") != live_search.stable_hash(_config(connection, cipher))
                or report.get("evidence_version") != live_search.evidence_version(connection)):
            raise ValueError("Assessment context changed")

    registry = latest(db, cipher, "resume-registry") if jobs else None
    for job in jobs:
        _guard(db, run_id, owner)
        try:
            if registry is None:
                raise ValueError("No imported résumé registry")
            guard_checked(db)
            packet = resume_preparation.prepare(db, cipher, root, job, commit_guard=guard_checked)
            if packet.get("status") != "DRAFT" or not re.fullmatch(r"[0-9a-f]{64}", packet.get("id", "")):
                raise ValueError("Invalid packet result")
            guard_checked(db)
        except LeaseLost:
            raise
        except Exception:
            _guard(db, run_id, owner)
            packets[job["id"]] = {"status": "BLOCKED"}
            counts["blocked"] += 1
        else:
            packets[job["id"]] = {"packet_id": packet["id"], "status": "DRAFT"}
            counts["drafts"] += 1
        _checkpoint(db, run_id, owner, "packets", counters)

    return packets


def _report_path(root, run_id):
    return Path(root) / "reports" / f"{run_id}.html"


def _publish_dashboard(db, root, report, owner):
    target = _report_path(root, report["id"])
    target.parent.mkdir(mode=0o700, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=target.parent, suffix=".html")
    os.close(fd)
    staging = Path(name)
    try:
        live_search.dashboard(report, staging)
        with db:
            db.execute("BEGIN IMMEDIATE")
            _guard(db, report["id"], owner)
            os.replace(staging, target)
    finally:
        staging.unlink(missing_ok=True)


def _existing_report(db, cipher, run_id):
    for report in reversed(live_search.all_records(db, cipher, "live-search")):
        if report.get("id") == run_id:
            return report
    return None


def run_prepare(db, cipher, root, *, timezone_name="UTC", scheduled_date=None,
                run_id=None, supplementary=False, dry_run=False, schedule_slot=None, target=10,
                discovery_only=False, seen_attempt=None):
    """Execute or resume a prepare slot. No network requests are made in dry-run."""
    if not isinstance(target, int) or not 1 <= target <= 50:
        raise ValueError("Choose a target from 1 to 50 jobs")
    initialize(db)
    record, owner = _start(db, cipher, timezone_name, scheduled_date, run_id,
                           supplementary, dry_run, schedule_slot, target, discovery_only, seen_attempt)
    run_id = record["run_id"]
    if owner:
        try:
            with _Heartbeat(db, run_id, owner):
                config = json.loads(cipher.decrypt(db.execute(
                    "SELECT config FROM worker_run WHERE id=?", (run_id,)).fetchone()[0]))
                target = config.pop("_session_target", 10)
                if record["mode"] == "dry-run":
                    _checkpoint(db, run_id, owner, "done",
                                {"configured_sources": len(config.get("boards", [])) + len(config.get("feeds", [])),
                                 "external_lookups": 0})
                    record = _finish(db, run_id, owner, "dry-run")
                else:
                    discovery = record["mode"] == "discovery"
                    report = _existing_report(db, cipher, run_id)
                    if report is None:
                        report = live_search.search(
                            db, cipher, config, run_id=run_id,
                            commit_guard=lambda connection: _guard(connection, run_id, owner),
                            **({"target_new_pursue": target} if target != 10 else {}),
                            **({"discovery_only": True} if discovery else {}))
                    counters = _summary(report)
                    if not discovery:
                        _checkpoint(db, run_id, owner, "packets", counters)
                        packets = _prepare_packets(db, cipher, root, report, owner, counters)
                        report = {**report, "worker_packets": packets}
                    _checkpoint(db, run_id, owner, "dashboard", counters)
                    _publish_dashboard(db, root, report, owner)
                    _checkpoint(db, run_id, owner, "done", counters)
                    partial = (counters.get("packets", {}).get("blocked", 0) > 0 or
                               any(category not in {"Checked", "Excluded"} for category in counters["coverage"]))
                    record = _finish(db, run_id, owner, "partial" if partial else "complete")
        except LeaseLost:
            record = {"run_id": run_id, "state": "interrupted",
                      "exit_code": 20, "error": "lease_lost"}
        except Exception as error:
            # A later resume can reuse a committed discovery report. Operational
            # detail remains private rather than logging untrusted exception text.
            try:
                reason = ("sources_unreachable" if isinstance(error, live_search.SourcesUnreachable) else
                          "discovery_failed" if record["mode"] == "discovery" else "prepare_failed")
                record = _finish(db, run_id, owner, "failed", reason)
            except LeaseLost:
                record = {"run_id": run_id, "state": "interrupted",
                          "exit_code": 20, "error": "lease_lost"}
    if run_id and record["state"] in {"complete", "partial"}:
        report_path = _report_path(root, run_id)
        record["report"] = str(report_path) if report_path.is_file() else None
    return record


def run_search(db, cipher, root, **kwargs):
    """Run or resume discovery without preparing application documents."""
    return run_prepare(db, cipher, root, discovery_only=True, **kwargs)


def _verify_db(path, cipher):
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("PRAGMA trusted_schema=OFF")
        if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("Archive integrity check failed")
        if connection.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Archive has invalid references")
        counts = {"sources": 0, "events": 0, "worker_runs": 0}
        for expected, encrypted in connection.execute("SELECT digest,payload FROM source"):
            if digest(cipher.decrypt(encrypted)) != expected:
                raise ValueError("Source checksum mismatch")
            counts["sources"] += 1
        for encrypted, in connection.execute("SELECT payload FROM event"):
            cipher.decrypt(encrypted)
            counts["events"] += 1
        if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='worker_run'").fetchone():
            for encrypted, in connection.execute("SELECT config FROM worker_run"):
                cipher.decrypt(encrypted)
                counts["worker_runs"] += 1
        return counts
    finally:
        connection.close()


def _publish_new_file(destination, content):
    destination = Path(destination)
    fd, name = tempfile.mkstemp(dir=destination.parent)
    staging = Path(name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        # Link atomically and refuse to replace an existing destination.
        os.link(staging, destination)
    finally:
        staging.unlink(missing_ok=True)


def backup(db, cipher, root, destination):
    """Create a consistent, encrypted SQLite snapshot; preserve the key separately."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "archive.sqlite"
        connection = sqlite3.connect(path)
        try:
            db.backup(connection)
        finally:
            connection.close()
        counts = _verify_db(path, cipher)
        encrypted = cipher.encrypt(path.read_bytes())
    _publish_new_file(destination, encrypted)
    return {"backup": str(destination), "sha256": digest(encrypted), "verified": True, **counts}


def verify_backup(path, cipher):
    """Authenticate a backup and verify SQLite integrity and source checksums."""
    raw = cipher.decrypt(Path(path).read_bytes())
    with tempfile.TemporaryDirectory() as directory:
        archive = Path(directory) / "archive.sqlite"
        archive.write_bytes(raw)
        counts = _verify_db(archive, cipher)
    return {"verified": True, **counts}


def restore_backup(path, cipher, destination):
    """Restore to a new database file, without replacing an existing archive."""
    raw = cipher.decrypt(Path(path).read_bytes())
    with tempfile.TemporaryDirectory() as directory:
        archive = Path(directory) / "archive.sqlite"
        archive.write_bytes(raw)
        counts = _verify_db(archive, cipher)
        connection = sqlite3.connect(archive)
        try:
            if connection.execute("SELECT 1 FROM sqlite_master WHERE name='worker_run'").fetchone():
                with connection:
                    connection.execute("""UPDATE worker_run SET state='interrupted',updated=?,
                                          error='restored_checkpoint' WHERE state='running'""", (now(),))
                    connection.execute("DELETE FROM worker_lease")
        finally:
            connection.close()
        raw = archive.read_bytes()
    _publish_new_file(destination, raw)
    return {"restored": str(destination), "verified": True, **counts}
