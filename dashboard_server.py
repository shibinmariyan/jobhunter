"""Private, loopback-only dashboard and local recurring scheduler."""
import base64
import json
import os
import secrets
import shutil
import tempfile
import threading
import time
import uuid
import webbrowser
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote
from zoneinfo import ZoneInfo

import candidate_preferences
import live_search
import worker
from career_import import latest
from job_hunter import DEFAULT_RESUME_DIR, open_archive
from resume_location import country_options, resume_location
from resume_registry import import_collection, require_resume
from resume_sections import sections
from resume_suggestions import suggest
from sources import digest

DEFAULT_SCHEDULE = {"enabled": False, "frequency": "daily", "hour": 9, "minute": 0,
                    "weekday": 1, "timezone": "UTC", "target": 10}
MAX_ATTEMPTS = 3



def schedule_config(data):
    schedule = {**DEFAULT_SCHEDULE, **data}
    frequency = schedule["frequency"]
    if frequency not in {"hourly", "daily", "weekly"}:
        raise ValueError("Choose hourly, daily or weekly scheduling.")
    for key, low, high in (("hour", 0, 23), ("minute", 0, 59), ("weekday", 0, 6), ("target", 1, 50)):
        if not isinstance(schedule[key], int) or isinstance(schedule[key], bool) or not low <= schedule[key] <= high:
            raise ValueError(f"Invalid {key}.")
    try:
        ZoneInfo(schedule["timezone"])
    except (ValueError, KeyError):
        raise ValueError("Enter a valid IANA timezone, such as Asia/Kolkata.")
    if not isinstance(schedule["enabled"], bool):
        raise ValueError("Invalid scheduler state.")
    hour = "*" if frequency == "hourly" else schedule["hour"]
    weekday = schedule["weekday"] if frequency == "weekly" else "*"
    return {**{key: schedule[key] for key in DEFAULT_SCHEDULE},
            "cron": f'{schedule["minute"]} {hour} * * {weekday}'}


def due_slot(schedule, moment):
    if not schedule["enabled"]:
        return None
    local = moment.astimezone(ZoneInfo(schedule["timezone"]))
    if local.minute != schedule["minute"]:
        return None
    if schedule["frequency"] != "hourly" and local.hour != schedule["hour"]:
        return None
    if schedule["frequency"] == "weekly" and (local.weekday() + 1) % 7 != schedule["weekday"]:
        return None
    return "cron:" + moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M")


def done_or_waiting(run, moment):
    """Whether a scheduled search needs no further attempt now, from its (state, attempt, updated, offline attempts)."""
    state, attempt, updated, offline = run
    if state in {"complete", "partial"} or attempt - offline >= MAX_ATTEMPTS:
        return True
    # Wait longer after each attempt: 1, 2, 4 minutes, up to an hour. Being offline never uses up the search.
    return moment < datetime.fromisoformat(updated) + timedelta(minutes=min(2 ** (attempt - 1), 60))


def latest_slot(schedule, since, moment):
    """Return the newest slot between two times, so a search missed while stopped or asleep can still run."""
    since, moment = (value.replace(second=0, microsecond=0) for value in (since, moment))
    while schedule["enabled"] and moment >= since:
        slot = due_slot(schedule, moment)
        if slot:
            return slot
        # Step to the scheduled minute, then by the hour. Timezone changes can move the minute again.
        aligned = moment.astimezone(ZoneInfo(schedule["timezone"])).minute == schedule["minute"]
        moment -= timedelta(hours=1) if aligned else timedelta(minutes=1)
    return None


def revisions(preferences, profile, schedule):
    """Identify the saved Profile and Configuration; empty when the candidate has saved nothing."""
    config = profile["config"] if profile else None
    if preferences is None and config:
        preferences = candidate_preferences.defaults(None, config)
    shown = {key: value for key, value in (preferences or {}).items() if key != "id"}
    # Profile saves also update the search profile, so cover only what Configuration edits.
    settings = config and [{key: config.get(key) for key in ("roles", "skills", "boards", "feeds", "excluded_employers")},
                           schedule_config(schedule or DEFAULT_SCHEDULE)]

    def revision(value):
        return digest(json.dumps(value, sort_keys=True).encode())
    return {"profile": "" if not shown or shown.get("defaults") else revision(shown),
            "config": revision(settings) if settings else ""}


def require_current(data, saved):
    """Refuse a save from a page that loaded older values than those now saved."""
    if "revision" in data and saved and data["revision"] != saved:
        raise ValueError("Your saved data changed after this page loaded it, so nothing was overwritten. "
                         "Copy any edits you want to keep, then reload the page.")


def kept_mapping(registry, directory):
    """Return the evidence claims, and the rest of the mapping, that still apply to the résumés in a directory."""
    hashes = {path.name: digest(path.read_bytes()) for path in sorted(directory.iterdir())}
    names = {sha: name for name, sha in hashes.items()}
    # A claim follows its résumé's content, which may now have another filename.
    claims = [claim if hashes.get(claim["source"]) == claim["source_sha256"] else
              {**claim, "source": names[claim["source_sha256"]]}
              for claim in registry.get("claims", []) if claim["source_sha256"] in names]
    variants = {role: names[sha] for role, sha in registry.get("variants", {}).items() if sha in names}
    return claims, {"claims": [], "variants": variants, "review_questions": registry.get("review_questions", []),
                    "profile_preferences": registry.get("profile_preferences", {})}


class ArchiveErrors:
    def error(self, message):
        raise ValueError(message)


class Dashboard:
    def __init__(self, data_dir=None, resume_dir=DEFAULT_RESUME_DIR):
        self.data_dir = data_dir
        self.resume_dir = Path(resume_dir)
        self.lock = threading.Lock()
        self.running = False
        self.message = ""
        self.stop = threading.Event()
        with self.archive():
            pass

    @contextmanager
    def archive(self):
        root, db, cipher, key = open_archive(SimpleNamespace(data_dir=self.data_dir, command="onboard"), ArchiveErrors())
        try:
            yield root, db, cipher, key
        finally:
            db.close()

    def state(self):
        with self.archive() as (_, db, cipher, _key):
            registry = latest(db, cipher, "resume-registry")
            profile = latest(db, cipher, "search-profile")
            schedule = latest(db, cipher, "dashboard-schedule") or DEFAULT_SCHEDULE
            saved = latest(db, cipher, "candidate-preferences")
            preferences = saved or candidate_preferences.defaults(
                registry, profile["config"] if profile else None)
            report = latest(db, cipher, "live-search")
            return {"resumes": [{"filename": entry["filename"], "sha256": entry["sha256"]}
                                for entry in (registry or {}).get("sources", [])],
                    "folder_files": sorted(p.name for p in self.resume_dir.glob("*")
                                           if p.is_file() and p.suffix.lower() in {".pdf", ".docx"}),
                    "location": resume_location(registry), "profile": profile["config"] if profile else None,
                    "suggestions": suggest(registry), "countries": country_options(),
                    "preferences": {key: value for key, value in preferences.items() if key not in {"id", "defaults"}},
                    "revisions": revisions(saved, profile, schedule),
                    "schedule": schedule_config(schedule), "report": report,
                    "runs": worker.status(db, cipher)[:30], "running": self.running,
                    "message": self.message}

    def resumes(self):
        """Everything extracted from each active résumé, grouped for display."""
        with self.archive() as (_, db, cipher, _key):
            registry = latest(db, cipher, "resume-registry") or {}
        return [{"filename": entry["filename"], "sha256": entry["sha256"],
                 "location": resume_location({"sources": [entry]}),
                 "sections": sections(entry["excerpts"])} for entry in registry.get("sources", [])]

    def resume_file(self, sha):
        """Return the archived original of an active résumé, or None."""
        with self.archive() as (_, db, cipher, _key):
            registry = latest(db, cipher, "resume-registry") or {}
            entry = next((entry for entry in registry.get("sources", []) if entry["sha256"] == sha), None)
            row = entry and db.execute("SELECT payload FROM source WHERE kind='resume' AND digest=?", (sha,)).fetchone()
            return (entry["filename"], cipher.decrypt(row[0])) if row else None

    def import_resumes(self, uploads):
        self.resume_dir.mkdir(parents=True, exist_ok=True)
        # Validate the complete proposed collection before replacing any local file.
        with tempfile.TemporaryDirectory(dir=self.resume_dir) as temporary:
            staging = Path(temporary)
            for path in self.resume_dir.iterdir():
                if path.is_file() and path.suffix.lower() in {".pdf", ".docx"}:
                    shutil.copyfile(path, staging / path.name)
            names = set()
            for item in uploads:
                name = item["name"]
                if (not name or name in names or name != Path(name).name or "/" in name or
                        "\\" in name or Path(name).suffix.lower() not in {".pdf", ".docx"}):
                    raise ValueError("Choose distinct PDF or DOCX files.")
                names.add(name)
                raw = base64.b64decode(item["data"], validate=True)
                if not 0 < len(raw) <= 12_000_000:
                    raise ValueError("Each résumé must be under 12 MB.")
                (staging / name).write_bytes(raw)
            with self.archive() as (_, db, cipher, key):
                claims, mapping = kept_mapping(latest(db, cipher, "resume-registry") or {}, staging)
                result = import_collection(db, key, staging, mapping, submit=True, kept=claims)
            for name in names:
                os.replace(staging / name, self.resume_dir / name)
        review = (f' {result["needs_review"]} imported evidence quote(s) no longer match the résumé text and will not be used.'
                  if result["needs_review"] else "")
        return f'Imported {result["files"]} résumé file(s). Review your current location and preferences in Profile.{review}'

    def save_profile(self, data):
        with self.archive() as (_, db, cipher, _key):
            # Lock before reading, so another process cannot save between the check and the write.
            db.execute("BEGIN IMMEDIATE")
            registry = require_resume(db, cipher)
            saved = latest(db, cipher, "search-profile")
            require_current(data, revisions(latest(db, cipher, "candidate-preferences"), saved, None)["profile"])
            preferences = candidate_preferences.validate(registry, data)
            config = candidate_preferences.apply(saved["config"], preferences) if saved else None
            if config and "adzuna" in config["feeds"] and not (
                    config["region"].get("country_code") and config["region"].get("state")):
                raise ValueError("Adzuna requires a country code and state. Update your current location or remove Adzuna in Configuration.")
            with db:
                live_search.save_record(db, cipher, "candidate-preferences", {"id": str(uuid.uuid4()), **preferences})
                if config:
                    live_search.save_record(db, cipher, "search-profile", {"id": str(uuid.uuid4()), "config": config})
        return "Profile saved. Your preferences apply to the next search."

    def configure(self, data):
        with self.archive() as (_, db, cipher, _key):
            db.execute("BEGIN IMMEDIATE")
            registry = require_resume(db, cipher)
            saved = latest(db, cipher, "search-profile")
            preferences = latest(db, cipher, "candidate-preferences")
            require_current(data, revisions(preferences, saved, latest(db, cipher, "dashboard-schedule"))["config"])
            if preferences is None and "region" in data:
                # Compatibility with the previous dashboard API.
                preferences = candidate_preferences.defaults(registry, saved["config"] if saved else None)
                preferences.update(region=data["region"], locations=data["locations"],
                                   all_locations=data["all_locations"],
                                   work_types=list(candidate_preferences.WORK_TYPES) if data["include_remote"] else ["hybrid", "onsite"])
                preferences = candidate_preferences.validate(registry, preferences)
            elif preferences is None:
                # "defaults" marks values the candidate has not saved in Profile yet.
                preferences = {"defaults": True, **candidate_preferences.validate(
                    registry, candidate_preferences.defaults(registry, saved["config"] if saved else None))}
            config = live_search.profile(data["roles"], preferences["locations"], data["skills"],
                                         data["boards"], data["exclusions"], region=preferences["region"],
                                         feeds=data["feeds"], include_remote="remote" in preferences["work_types"])
            config = candidate_preferences.apply(config, preferences)
            if "adzuna" in config["feeds"] and not (config["region"].get("country_code") and config["region"].get("state")):
                raise ValueError("Adzuna requires a country code and state in Profile.")
            schedule = schedule_config(data["schedule"])
            with db:
                if latest(db, cipher, "candidate-preferences") is None:
                    live_search.save_record(db, cipher, "candidate-preferences", {"id": str(uuid.uuid4()), **preferences})
                live_search.save_record(db, cipher, "search-profile", {"id": str(uuid.uuid4()), "config": config})
                live_search.save_record(db, cipher, "dashboard-schedule", {"id": str(uuid.uuid4()), **schedule})
        return "Search and schedule settings saved."

    def launch(self, slot=None, moment=None):
        if self.running:
            return False
        run = None
        with self.archive() as (_, db, cipher, _key):
            worker.initialize(db)
            if slot:
                if db.execute("SELECT 1 FROM worker_run WHERE schedule_key=?", ("prepare:" + slot,)).fetchone():
                    return False
                run = db.execute("SELECT state,attempt,updated,(SELECT count(*) FROM worker_event WHERE run_id=worker_run.id "
                                 "AND event='sources_unreachable') FROM worker_run WHERE schedule_key=?",
                                 ("discovery:" + slot,)).fetchone()
                if run and done_or_waiting(run, moment or datetime.now(timezone.utc)):
                    return False
            # Another process, or one that was just stopped, holds the worker: the scheduler tries again.
            if slot and db.execute("SELECT 1 FROM worker_lease WHERE expires_at>?", (time.time(),)).fetchone():
                return False
            require_resume(db, cipher)
            worker._config(db, cipher)
            schedule = schedule_config(latest(db, cipher, "dashboard-schedule") or DEFAULT_SCHEDULE)
        self.running = True
        self.message = "Searching configured job sources…"
        threading.Thread(target=self.execute, args=(schedule, slot, run[1] if run else 0), daemon=True).start()
        return True

    def execute(self, schedule, slot, seen_attempt):
        try:
            with self.archive() as (root, db, cipher, _key):
                result = worker.run_search(db, cipher, root, timezone_name=schedule["timezone"],
                                            supplementary=slot is None, schedule_slot=slot, target=schedule["target"],
                                            seen_attempt=seen_attempt if slot else None)
            self.message = ("Could not reach any job source. Check your internet connection. Your last results are kept."
                            if result.get("error") == "sources_unreachable" else
                            "Search session " + result["state"] + ".")
        except Exception:
            self.message = "Search failed. Check your résumé, source settings and archive."
        finally:
            self.running = False

    def start_due(self, moment):
        """Start or resume the latest due search unless it finished; older missed ones are skipped."""
        with self.archive() as (_, db, cipher, _key):
            saved = db.execute("SELECT created FROM source WHERE kind='dashboard-schedule' "
                               "ORDER BY rowid DESC LIMIT 1").fetchone()
            if not saved:
                return False
            schedule = schedule_config(latest(db, cipher, "dashboard-schedule"))
        # Times before the schedule was saved were never missed.
        slot = latest_slot(schedule, datetime.fromisoformat(saved[0]), moment)
        if not slot:
            return False
        with self.lock:
            return self.launch(slot, moment)

    def scheduler(self):
        while not self.stop.wait(5):
            try:
                self.start_due(datetime.now(timezone.utc))
            except Exception:
                self.message = "Scheduler could not start a session. Check Configuration."

    def action(self, path, data):
        with self.lock:
            if path == "/api/run":
                return "Search started." if self.launch() else "A search is already running."
            if self.running:
                raise ValueError("Wait for the active search to finish before editing settings.")
            if path == "/api/resumes":
                return self.import_resumes(data.get("files", []))
            if path == "/api/profile":
                return self.save_profile(data)
            if path == "/api/config":
                return self.configure(data)
            raise ValueError("Unknown action.")


def serve(data_dir=None, port=8765, *, open_browser=True):
    os.umask(0o077)
    app = Dashboard(data_dir)
    token = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, status, data, content_type="application/json"):
            body = json.dumps(data, ensure_ascii=False).encode() if content_type == "application/json" else data
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(body)

        def reply_resume(self, filename, data):
            pdf = filename.lower().endswith(".pdf")
            self.send_response(200)
            self.send_header("Content-Type", "application/pdf" if pdf else
                             "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
            self.send_header("Content-Disposition",
                             f"{'inline' if pdf else 'attachment'}; filename*=UTF-8''{quote(filename, safe='')}")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            # No object-src here: it can block the browser's own PDF viewer.
            self.send_header("Content-Security-Policy", "frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(data)

        def allowed(self):
            return self.headers.get("Host") == origin.removeprefix("http://")

        def do_GET(self):
            if not self.allowed():
                self.reply(403, {"error": "Invalid host."})
            elif self.path == "/":
                self.reply(200, Path(__file__).with_name("dashboard.html").read_bytes(), "text/html; charset=utf-8")
            elif self.path in {"/assets/fonts/Poppins-Regular.ttf", "/assets/fonts/Poppins-SemiBold.ttf"}:
                font = Path(__file__).with_name("assets") / "fonts" / self.path.rsplit("/", 1)[-1]
                self.reply(200, font.read_bytes(), "font/ttf")
            elif self.path == "/api/state":
                try:
                    self.reply(200, {**app.state(), "token": token})
                except Exception:
                    self.reply(500, {"error": "Could not read the local archive."})
            elif self.path == "/api/resumes":
                try:
                    self.reply(200, {"resumes": app.resumes()})
                except Exception:
                    self.reply(500, {"error": "Could not read the imported résumés."})
            elif self.path.startswith("/api/resumes/"):
                try:
                    found = app.resume_file(self.path.removeprefix("/api/resumes/"))
                except Exception:
                    self.reply(500, {"error": "Could not read the original résumé."})
                    return
                if found:
                    self.reply_resume(*found)
                else:
                    self.reply(404, {"error": "Résumé not found."})
            else:
                self.reply(404, {"error": "Not found."})

        def do_POST(self):
            if (not self.allowed() or self.headers.get("Origin") != origin or
                    not secrets.compare_digest(self.headers.get("X-Job-Hunter-Token", ""), token)):
                self.reply(403, {"error": "Invalid local request."})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 65_000_000 or self.headers.get_content_type() != "application/json":
                    raise ValueError("Invalid request or upload too large.")
                data = json.loads(self.rfile.read(length))
                # A page opened before an upgrade sends no revision: treat it as out of date.
                data.setdefault("revision", "")
                message = app.action(self.path, data)
                self.reply(200, {"message": message})
            except (ValueError, KeyError, TypeError) as error:
                self.reply(400, {"error": str(error)})
            except Exception:
                self.reply(500, {"error": "Could not complete the operation. Check file format, permissions and required tools."})

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    origin = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=app.scheduler, daemon=True).start()
    print(f"Job Hunter dashboard: {origin}", flush=True)
    if open_browser:
        webbrowser.open(origin)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.stop.set()
        server.server_close()
