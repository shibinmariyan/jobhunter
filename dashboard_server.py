"""Private, loopback-only dashboard and local recurring scheduler."""
import base64
import json
import os
import secrets
import shutil
import tempfile
import threading
import uuid
import webbrowser
from contextlib import contextmanager
from datetime import datetime, timezone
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
from resume_location import resume_location
from resume_registry import import_collection, require_resume
from resume_sections import sections

DEFAULT_SCHEDULE = {"enabled": False, "frequency": "daily", "hour": 9, "minute": 0,
                    "weekday": 1, "timezone": "UTC", "target": 10}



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
            preferences = latest(db, cipher, "candidate-preferences") or candidate_preferences.defaults(
                registry, profile["config"] if profile else None)
            report = latest(db, cipher, "live-search")
            return {"resumes": [{"filename": entry["filename"], "sha256": entry["sha256"]}
                                for entry in (registry or {}).get("sources", [])],
                    "folder_files": sorted(p.name for p in self.resume_dir.glob("*")
                                           if p.is_file() and p.suffix.lower() in {".pdf", ".docx"}),
                    "location": resume_location(registry), "profile": profile["config"] if profile else None,
                    "preferences": {key: value for key, value in preferences.items() if key != "id"},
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
                result = import_collection(db, key, staging, {"claims": [], "variants": {}, "review_questions": []}, submit=True)
            for name in names:
                os.replace(staging / name, self.resume_dir / name)
        return f'Imported {result["files"]} résumé file(s). Review your current location and preferences in Profile.'

    def save_profile(self, data):
        with self.archive() as (_, db, cipher, _key):
            registry = require_resume(db, cipher)
            preferences = candidate_preferences.validate(registry, data)
            saved = latest(db, cipher, "search-profile")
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
            registry = require_resume(db, cipher)
            saved = latest(db, cipher, "search-profile")
            preferences = latest(db, cipher, "candidate-preferences")
            if preferences is None and "region" in data:
                # Compatibility with the previous dashboard API.
                preferences = candidate_preferences.defaults(registry, saved["config"] if saved else None)
                preferences.update(region=data["region"], locations=data["locations"],
                                   all_locations=data["all_locations"],
                                   work_types=list(candidate_preferences.WORK_TYPES) if data["include_remote"] else ["hybrid", "onsite"])
                preferences = candidate_preferences.validate(registry, preferences)
            elif preferences is None:
                preferences = candidate_preferences.validate(
                    registry, candidate_preferences.defaults(registry, saved["config"] if saved else None))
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

    def launch(self, slot=None):
        if self.running:
            return False
        with self.archive() as (_, db, cipher, _key):
            require_resume(db, cipher)
            worker._config(db, cipher)
            schedule = schedule_config(latest(db, cipher, "dashboard-schedule") or DEFAULT_SCHEDULE)
            worker.initialize(db)
            if slot and db.execute("SELECT 1 FROM worker_run WHERE schedule_key IN (?,?)",
                                   ("discovery:" + slot, "prepare:" + slot)).fetchone():
                return False
        self.running = True
        self.message = "Searching configured job sources…"
        threading.Thread(target=self.execute, args=(schedule, slot), daemon=True).start()
        return True

    def execute(self, schedule, slot):
        try:
            with self.archive() as (root, db, cipher, _key):
                result = worker.run_search(db, cipher, root, timezone_name=schedule["timezone"],
                                            supplementary=slot is None, schedule_slot=slot, target=schedule["target"])
            self.message = "Search session " + result["state"] + "."
        except Exception:
            self.message = "Search failed. Check your résumé, source settings and archive."
        finally:
            self.running = False

    def scheduler(self):
        while not self.stop.wait(5):
            try:
                with self.archive() as (_, db, cipher, _key):
                    schedule = schedule_config(latest(db, cipher, "dashboard-schedule") or DEFAULT_SCHEDULE)
                slot = due_slot(schedule, datetime.now(timezone.utc))
                if slot:
                    with self.lock:
                        self.launch(slot)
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
