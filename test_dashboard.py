import base64
import os
import tempfile
import time
import unittest
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from docx import Document

import dashboard_server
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
            stream = BytesIO()
            document.save(stream)
            app.action("/api/resumes", {"files": [{"name": "candidate.docx",
                "data": base64.b64encode(stream.getvalue()).decode()}]})
            self.assertTrue((root / "resume/candidate.docx").is_file())
            self.assertEqual(app.state()["location"]["region"]["state"], "Maharashtra")
            preferences = app.state()["preferences"]
            self.assertEqual(preferences["region"]["state"], "Maharashtra")
            preferences.update(locations=["Bengaluru", "Dubai"], include_current_region=False,
                               work_types=["remote", "hybrid"], employment_types=["full_time"],
                               currency="INR", current_ctc="1200000", expected_ctc="1800000",
                               visa_option="sponsorship_required", visa_notes="Private permit details")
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
