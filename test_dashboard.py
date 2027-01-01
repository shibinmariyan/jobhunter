import base64
import contextlib
import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from io import BytesIO, StringIO
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

from docx import Document

import dashboard_server
import job_hunter
import live_search


class DashboardTests(unittest.TestCase):
    def test_candidate_workflow_and_recurring_slots(self):
        previous = os.umask(0o077)
        self.addCleanup(os.umask, previous)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            app = dashboard_server.Dashboard(root / "archive", root / "resume")
            self.assertEqual(app.state()["resumes"], [])
            with self.assertRaises(ValueError):
                app.launch()
            document = Document()
            document.add_paragraph("Example Candidate")
            document.add_paragraph("Pune, Maharashtra, India")
            for line in ("Skills", "Languages: Python, SQL", "Experience", "Senior Data Engineer, Example Ltd"):
                document.add_paragraph(line)
            stream = BytesIO()
            document.save(stream)
            app.action("/api/resumes", {"files": [{"name": "candidate.docx",
                "data": base64.b64encode(stream.getvalue()).decode()}]})
            self.assertTrue((root / "resume/candidate.docx").is_file())
            self.assertEqual(app.state()["location"]["region"]["state"], "Maharashtra")
            self.assertEqual(app.state()["suggestions"], {"roles": ["Data Engineer"], "skills": ["Python", "SQL"]})
            self.assertIsNone(app.state()["profile"])
            preferences = app.state()["preferences"]
            self.assertEqual(preferences["region"]["state"], "Maharashtra")
            preferences.update(locations=["Bengaluru", "Dubai"], include_current_region=False,
                               work_types=["remote", "hybrid"], employment_types=["full_time"],
                               currency="INR", current_ctc="1200000", expected_ctc="1800000",
                               visa_option="sponsorship_required", visa_notes="Private permit details",
                               visas=[{"country_code": "US", "status": "sponsorship_required", "visa_type": " H-1B "},
                                      {"country_code": "in", "status": "authorized"}])
            app.action("/api/profile", preferences)
            app.action("/api/config", {"roles": ["Engineer"], "skills": [],
                "boards": ["greenhouse:example:Example"], "exclusions": [], "feeds": [],
                "schedule": {"enabled": True, "frequency": "hourly", "minute": 15,
                             "timezone": "UTC", "target": 3}})
            state = app.state()
            self.assertEqual(state["preferences"]["current_ctc"], 1200000)
            self.assertEqual(state["preferences"]["visa_notes"], "Private permit details")
            self.assertEqual(state["profile"]["locations"], ["Bengaluru", "Dubai"])
            self.assertEqual(state["profile"]["expected_ctc"], 1800000)
            self.assertNotIn("current_ctc", state["profile"])
            self.assertNotIn("visa_notes", state["profile"])
            self.assertEqual(state["profile"]["visas"], [
                {"country": "United States", "country_code": "us", "status": "sponsorship_required", "visa_type": "H-1B"},
                {"country": "India", "country_code": "in", "status": "authorized", "visa_type": ""}])
            for visas in ([{"country_code": "us", "status": "authorized"}] * 2, [{"country_code": "zz", "status": "authorized"}],
                          [{"country_code": "us", "status": "unspecified"}]):
                with self.assertRaises(ValueError):
                    app.action("/api/profile", {**preferences, "visas": visas})
            preferences["locations"] = ["Dubai"]
            app.action("/api/profile", preferences)
            self.assertEqual(app.state()["profile"]["locations"], ["Dubai"])
            schedule = app.state()["schedule"]
            self.assertEqual(schedule["cron"], "15 * * * *")
            first = dashboard_server.due_slot(schedule, datetime(2027, 1, 1, 9, 15, tzinfo=timezone.utc))
            second = dashboard_server.due_slot(schedule, datetime(2027, 1, 1, 10, 15, tzinfo=timezone.utc))
            self.assertNotEqual(first, second)
            self.assertIsNone(dashboard_server.due_slot(schedule, datetime(2027, 1, 1, 9, 16, tzinfo=timezone.utc)))

            actual_search = live_search.search

            def offline_search(db, cipher, config, **kwargs):
                return actual_search(db, cipher, config, provider_fetch=lambda _board: {"jobs": [{
                    "id": 1, "title": "Engineer", "location": {"name": "Dubai"},
                    "absolute_url": "https://example.org/1"}]}, **kwargs)

            with patch("worker.live_search.search", side_effect=offline_search) as search, \
                    patch("worker._prepare_packets") as packets:
                for slot in (first, second):
                    self.assertTrue(app.launch(slot))
                    deadline = time.monotonic() + 5
                    while app.running and time.monotonic() < deadline:
                        time.sleep(.02)
                    self.assertFalse(app.running)
                    self.assertFalse(app.launch(slot))
                    report = app.state()["report"]
                    self.assertEqual(report["new_matches"], 1 if slot == first else 0)
                    self.assertEqual(report["gap"], 2 if slot == first else 3)
                    self.assertNotIn("worker_packets", report)
                    self.assertNotIn("queue_group", report["jobs"][0])
                self.assertEqual(search.call_count, 2)
                packets.assert_not_called()
            state = app.state()
            self.assertEqual(state["report"]["target"], 3)
            self.assertEqual(state["report"]["gap"], 3)
            self.assertEqual(len(state["runs"]), 2)
            self.assertTrue(all(run["state"] == "complete" and run["mode"] == "discovery" for run in state["runs"]))
            for path in ("/api/status", "/api/review"):
                with self.assertRaises(ValueError):
                    app.action(path, {})

    def test_resume_details_and_replacement(self):
        previous = os.umask(0o077)
        self.addCleanup(os.umask, previous)

        def resume(*paragraphs):
            document = Document()
            for paragraph in paragraphs:
                document.add_paragraph(paragraph)
            stream = BytesIO()
            document.save(stream)
            return stream.getvalue()

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            app = dashboard_server.Dashboard(root / "archive", root / "resume")
            self.assertEqual(app.resumes(), [])

            def upload(name, data):
                app.action("/api/resumes", {"files": [{"name": name, "data": base64.b64encode(data).decode()}]})

            def active():
                return {item["filename"]: item["sections"][0]["items"][0]["text"] for item in app.resumes()}

            first = resume("First version", "Pune, Maharashtra, India", "Skills", "Python")
            second = resume("Second version")
            upload("cv.docx", first)
            details = app.resumes()[0]
            self.assertEqual([section["title"] for section in details["sections"]], ["Name and contact", "Skills"])
            self.assertEqual(details["location"]["region"]["city"], "Pune")
            self.assertEqual(app.resume_file(details["sha256"]), ("cv.docx", first))
            # The same name replaces, including a return to an earlier version.
            upload("cv.docx", second)
            self.assertEqual(active(), {"cv.docx": "Second version"})
            self.assertIsNone(app.resume_file(details["sha256"]))
            upload("cv.docx", first)
            self.assertEqual(active(), {"cv.docx": "First version"})
            # A different name adds; removing the file and importing again drops it.
            upload("other.docx", second)
            self.assertEqual(active(), {"cv.docx": "First version", "other.docx": "Second version"})
            (root / "resume/other.docx").unlink()
            for _ in range(2):
                app.action("/api/resumes", {"files": []})
                self.assertEqual(active(), {"cv.docx": "First version"})

    def test_saved_data_is_not_reset(self):
        previous = os.umask(0o077)
        self.addCleanup(os.umask, previous)

        def resume(*paragraphs):
            document = Document()
            for paragraph in paragraphs:
                document.add_paragraph(paragraph)
            stream = BytesIO()
            document.save(stream)
            return base64.b64encode(stream.getvalue()).decode()

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)

            def start():
                return dashboard_server.Dashboard(root / "archive", root / "resume")

            def saved(app):
                return {key: app.state()[key] for key in ("preferences", "profile", "schedule", "revisions")}

            app = start()
            app.action("/api/resumes", {"files": [
                {"name": "cv.docx", "data": resume("Example Candidate", "Pune, Maharashtra, India")}]})
            self.assertEqual(app.state()["revisions"], {"profile": "", "config": ""})
            config = {"roles": ["Engineer"], "skills": ["Python"], "boards": ["greenhouse:example:Example"],
                      "exclusions": ["Acme"], "feeds": [], "revision": "",
                      "schedule": {"enabled": True, "frequency": "daily", "hour": 9, "minute": 0,
                                   "timezone": "UTC", "target": 3}}
            app.action("/api/config", config)
            # Saving Configuration first stores default preferences, which are not the candidate's own yet.
            self.assertEqual(app.state()["revisions"]["profile"], "")
            self.assertNotIn("defaults", app.state()["preferences"])
            profile = {**app.state()["preferences"], "locations": ["Dubai"], "currency": "INR",
                       "expected_ctc": "100", "visa_option": "authorized", "revision": ""}
            configured = app.state()["revisions"]["config"]
            app.action("/api/profile", profile)
            # A Profile save leaves an open Configuration form up to date.
            self.assertEqual(app.state()["revisions"]["config"], configured)
            before = saved(app)
            # Pages that loaded earlier values cannot overwrite the saved ones.
            for path, data in (("/api/profile", {**profile, "locations": ["Berlin"]}),
                               ("/api/config", {**config, "roles": ["Other"]})):
                with self.assertRaisesRegex(ValueError, "nothing was overwritten"):
                    app.action(path, data)
            # Neither a new résumé nor a restart changes them.
            app.action("/api/resumes", {"files": [
                {"name": "cv.docx", "data": resume("Example Candidate", "Berlin, Germany")}]})
            self.assertEqual(saved(app), before)
            app = start()
            self.assertEqual(saved(app), before)
            # An up-to-date page can still save.
            app.action("/api/profile", {**profile, "locations": ["Berlin"], "revision": before["revisions"]["profile"]})
            self.assertEqual(app.state()["preferences"]["locations"], ["Berlin"])
            # The configure command keeps the preferences it has no option for.
            with patch("sys.argv", ["job_hunter.py", "--data-dir", str(root / "archive"), "configure",
                                    "--role", "Analyst", "--board", "greenhouse:example:Example"]), \
                    contextlib.redirect_stdout(StringIO()):
                job_hunter.main()
            changed = app.state()
            self.assertEqual(changed["profile"]["roles"], ["Analyst"])
            self.assertEqual((changed["profile"]["expected_ctc"], changed["profile"]["visa_option"]), (100, "authorized"))
            self.assertNotEqual(changed["revisions"]["config"], configured)

    def test_dashboard_import_keeps_mapped_evidence(self):
        previous = os.umask(0o077)
        self.addCleanup(os.umask, previous)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            folder = root / "resume"
            folder.mkdir()
            for name in ("one", "two"):
                document = Document()
                document.add_paragraph("Evidence " + name)
                document.save(folder / (name + ".docx"))
            app = dashboard_server.Dashboard(root / "archive", folder)
            mapping = {"claims": [{"id": name, "source": name + ".docx", "quote": "Evidence " + name}
                                  for name in ("one", "two")],
                       "variants": {"first": "one.docx", "second": "two.docx"}, "review_questions": ["Check dates"],
                       "profile_preferences": {"excluded_employers": ["Acme"]}}

            def registry():
                with app.archive() as (_, db, cipher, _key):
                    return dashboard_server.latest(db, cipher, "resume-registry")

            with app.archive() as (_, db, _cipher, key):
                dashboard_server.import_collection(db, key, folder, mapping, submit=True)
            before = registry()
            app.action("/api/resumes", {"files": []})
            self.assertEqual(registry(), before)
            # An identical copy does not displace the cited file, and a later change in text extraction does not block imports.
            (folder / "one_copy.docx").write_bytes((folder / "one.docx").read_bytes())
            with patch("resume_registry.extract", return_value=[{"location": "paragraph 1", "text": "Read differently"}]):
                message = app.action("/api/resumes", {"files": []})
            self.assertIn("2 imported evidence quote(s) no longer match", message)
            self.assertEqual(registry()["claims"], [{**claim, "status": "needs_review"} for claim in before["claims"]])
            # They are used again once the text matches.
            self.assertNotIn("no longer match", app.action("/api/resumes", {"files": []}))
            self.assertEqual(registry()["claims"], before["claims"])
            # Evidence follows a renamed résumé.
            (folder / "one_copy.docx").unlink()
            (folder / "one.docx").rename(folder / "renamed.docx")
            app.action("/api/resumes", {"files": []})
            self.assertEqual([claim["source"] for claim in registry()["claims"]], ["renamed.docx", "two.docx"])
            # Evidence goes only with the résumé it cites.
            (folder / "two.docx").unlink()
            app.action("/api/resumes", {"files": []})
            after = registry()
            self.assertEqual([claim["id"] for claim in after["claims"]], ["one"])
            self.assertEqual(list(after["variants"]), ["first"])
            self.assertEqual(after["profile_preferences"], mapping["profile_preferences"])

    def test_retry_waits_and_limit(self):
        started = datetime(2027, 1, 5, 9, tzinfo=timezone.utc)

        def ready(minutes, attempt, offline=0, state="failed"):
            return not dashboard_server.done_or_waiting((state, attempt, started.isoformat(), offline),
                                                        started + timedelta(minutes=minutes))
        for attempt, offline, wait in ((1, 0, 1), (2, 0, 2), (3, 1, 4), (4, 4, 8), (40, 40, 60)):
            self.assertFalse(ready(wait - .1, attempt, offline), attempt)
            self.assertTrue(ready(wait, attempt, offline), attempt)
        # Offline attempts do not count, but other failures after them do.
        self.assertTrue(ready(600, 5, 3))
        self.assertFalse(ready(600, 6, 3))
        for state in ("complete", "partial"):
            self.assertFalse(ready(600, 1, state=state))
        self.assertTrue(ready(600, 1, state="running"))

    def test_page_survives_blocked_storage(self):
        page = Path(dashboard_server.__file__).with_name("dashboard.html").read_text(encoding="utf-8")
        uses = page.split("localStorage.")
        self.assertGreater(len(uses), 1)
        for before in uses[:-1]:
            self.assertRegex(before, r"try \{\s*[\w(]*$")

    def test_command_line_search_offline(self):
        previous = os.umask(0o077)
        self.addCleanup(os.umask, previous)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            document = Document()
            document.add_paragraph("Example Candidate")
            document.add_paragraph("Pune, Maharashtra, India")
            document.save(root / "cv.docx")

            def run(*arguments):
                with patch("sys.argv", ["job_hunter.py", "--data-dir", str(root / "archive"), *arguments]), \
                        contextlib.redirect_stdout(StringIO()), contextlib.redirect_stderr(StringIO()) as errors:
                    try:
                        job_hunter.main()
                    except SystemExit as stop:
                        return stop.code, errors.getvalue()
                return 0, errors.getvalue()
            self.assertEqual(run("onboard", str(root / "cv.docx"))[0], 0)
            self.assertEqual(run("configure", "--role", "Engineer", "--board", "greenhouse:example:Example")[0], 0)
            with patch("job_providers.request_data", side_effect=URLError("offline")):
                code, message = run("search")
            self.assertEqual(code, 2)
            self.assertIn("Your last results are kept", message)

    def test_latest_slot(self):
        def at(*parts):
            return datetime(2027, *parts, tzinfo=timezone.utc)

        def slot(since, moment, **changes):
            schedule = dashboard_server.schedule_config({"enabled": True, **changes})
            return dashboard_server.latest_slot(schedule, since, moment)

        # Only the newest of several missed days is returned.
        self.assertEqual(slot(at(1, 1), at(1, 5, 12, 20)), "cron:2027-01-05T09:00")
        self.assertEqual(slot(at(1, 1), at(1, 5, 8, 59)), "cron:2027-01-04T09:00")
        self.assertEqual(slot(at(1, 1), at(1, 5, 12, 20), frequency="hourly", minute=45), "cron:2027-01-05T11:45")
        self.assertEqual(slot(at(1, 1), at(1, 12, 12), frequency="weekly", weekday=5), "cron:2027-01-08T09:00")
        self.assertEqual(slot(at(1, 1), at(1, 5, 3, 29), timezone="Asia/Kolkata"), "cron:2027-01-04T03:30")
        # A time before the schedule was saved is not missed; the minute it was saved in still counts.
        self.assertIsNone(slot(at(1, 5, 10), at(1, 5, 12)))
        self.assertEqual(slot(at(1, 5, 9, 0, 40), at(1, 5, 9, 0, 50)), "cron:2027-01-05T09:00")
        self.assertIsNone(slot(at(1, 1), at(1, 5, 12), enabled=False))
        # 02:30 does not exist in New York on 14 March 2027, so the day before is the latest.
        self.assertEqual(slot(at(3, 1), at(3, 14, 12), hour=2, minute=30, timezone="America/New_York"),
                         "cron:2027-03-13T07:30")

    def test_missed_search_runs_once_after_restart(self):
        previous = os.umask(0o077)
        self.addCleanup(os.umask, previous)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)

            def start():
                return dashboard_server.Dashboard(root / "archive", root / "resume")

            app = start()
            later = (datetime.now(timezone.utc) + timedelta(days=4)).replace(hour=12)
            self.assertFalse(app.start_due(later))
            document = Document()
            document.add_paragraph("Example Candidate")
            document.add_paragraph("Pune, Maharashtra, India")
            stream = BytesIO()
            document.save(stream)
            app.action("/api/resumes", {"files": [{"name": "cv.docx", "data": base64.b64encode(stream.getvalue()).decode()}]})
            app.action("/api/config", {"roles": ["Engineer"], "skills": [], "boards": ["greenhouse:example:Example"],
                "exclusions": [], "feeds": [], "schedule": {"enabled": True, "frequency": "daily", "hour": 9,
                "minute": 0, "timezone": "UTC", "target": 3}})
            actual_search = live_search.search

            def offline_search(db, cipher, config, **kwargs):
                return actual_search(db, cipher, config, provider_fetch=lambda _board: {"jobs": []}, **kwargs)

            def wait(app):
                deadline = time.monotonic() + 5
                while app.running and time.monotonic() < deadline:
                    time.sleep(.02)
                self.assertFalse(app.running)

            def keys(app):
                with app.archive() as (_, db, _cipher, _key):
                    return [key for key, in db.execute("SELECT schedule_key FROM worker_run ORDER BY created")]

            with patch("worker.live_search.search", side_effect=offline_search):
                app = start()
                # A search another process is still running delays the catch-up without using it up.
                with app.archive() as (_, db, _cipher, _key), db:
                    dashboard_server.worker.initialize(db)
                    db.execute("PRAGMA foreign_keys=OFF")
                    db.execute("INSERT INTO worker_lease VALUES(1,'other','other',?)", (time.time() + 60,))
                self.assertFalse(app.start_due(later))
                with app.archive() as (_, db, _cipher, _key), db:
                    db.execute("DELETE FROM worker_lease")
                self.assertTrue(app.start_due(later))
                wait(app)
                expected = [later.strftime("discovery:cron:%Y-%m-%dT09:00")]
                self.assertEqual(keys(app), expected)
                # Neither the next check nor another restart repeats it, and the next day runs as usual.
                self.assertFalse(app.start_due(later))
                app = start()
                self.assertFalse(app.start_due(later))
                later += timedelta(days=1)
                self.assertTrue(app.start_due(later))
                wait(app)
                self.assertEqual(keys(app), expected + [later.strftime("discovery:cron:%Y-%m-%dT09:00")])

            def last(app):
                with app.archive() as (_, db, _cipher, _key):
                    return db.execute("SELECT state,error,attempt FROM worker_run ORDER BY created DESC").fetchone()

            def set_run(app, **values):
                with app.archive() as (_, db, _cipher, _key), db:
                    for key, value in values.items():
                        db.execute(f"UPDATE worker_run SET {key}=? WHERE created=(SELECT max(created) FROM worker_run)", (value,))

            # Offline: the last results stay, and the same search runs once a source answers.
            later += timedelta(days=1)
            report = app.state()["report"]
            with patch("worker.live_search.search", side_effect=live_search.SourcesUnreachable):
                self.assertTrue(app.start_due(later))
                wait(app)
                self.assertEqual(last(app), ("failed", "sources_unreachable", 1))
                self.assertEqual(app.state()["report"], report)
                self.assertIn("last results are kept", app.message)
                # It waits before trying again, and being offline for long does not use up the search.
                for hours in range(1, 5):
                    set_run(app, updated=later.isoformat())
                    self.assertFalse(app.start_due(later + timedelta(seconds=59)))
                    self.assertTrue(app.start_due(later + timedelta(hours=hours)))
                    wait(app)
                self.assertEqual(last(app), ("failed", "sources_unreachable", 5))
                # An interruption afterwards is only the first attempt that counts.
                set_run(app, state="running", error=None, attempt=6)
            # A retry uses the settings saved since the first attempt.
            app.action("/api/profile", {**app.state()["preferences"], "locations": ["Dubai"]})
            with patch("worker.live_search.search", side_effect=offline_search) as search:
                self.assertTrue(app.start_due(later + timedelta(hours=6)))
                wait(app)
                self.assertEqual(last(app)[0], "complete")
                self.assertEqual(search.call_args.args[2]["locations"], ["Dubai"])
                # A search whose process was killed resumes after a restart, up to the attempt limit.
                later += timedelta(days=1)
                self.assertTrue(app.start_due(later))
                wait(app)
                set_run(app, state="running", attempt=dashboard_server.MAX_ATTEMPTS)
                self.assertFalse(start().start_due(later))
                set_run(app, attempt=1)
                app = start()
                self.assertTrue(app.start_due(later))
                wait(app)
                self.assertEqual(last(app), ("complete", None, 2))
                self.assertFalse(app.start_due(later))
                # Another process tried the search after this one decided to, so it does not try again.
                set_run(app, state="failed")
                calls = search.call_count
                app.execute(app.state()["schedule"], later.strftime("cron:%Y-%m-%dT09:00"), 1)
                self.assertEqual((last(app)[2], search.call_count), (2, calls))

    def test_schedule_validation(self):
        with self.assertRaises(ValueError):
            dashboard_server.schedule_config({"target": 0})
        with self.assertRaises(ValueError):
            dashboard_server.schedule_config({"timezone": "Invalid/Zone"})
        schedule = dashboard_server.schedule_config({"enabled": True, "frequency": "weekly",
            "weekday": 5, "hour": 9, "minute": 0, "timezone": "Asia/Kolkata"})
        self.assertEqual(schedule["cron"], "0 9 * * 5")
        self.assertIsNotNone(dashboard_server.due_slot(schedule, datetime(2027, 1, 1, 3, 30, tzinfo=timezone.utc)))
        self.assertIsNone(dashboard_server.due_slot(schedule, datetime(2027, 1, 2, 3, 30, tzinfo=timezone.utc)))
