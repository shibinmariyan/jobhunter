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
            app.action("/api/config", {"roles": ["Engineer"], "locations": [], "skills": [],
                "boards": ["greenhouse:example:Example"], "exclusions": [], "region": {},
                "all_locations": False, "feeds": [], "include_remote": False,
                "schedule": {"enabled": True, "frequency": "hourly", "minute": 15,
                             "timezone": "UTC", "target": 3}})
            schedule = app.state()["schedule"]
            self.assertEqual(schedule["cron"], "15 * * * *")
            first = dashboard_server.due_slot(schedule, datetime(2027, 1, 1, 9, 15, tzinfo=timezone.utc))
            second = dashboard_server.due_slot(schedule, datetime(2027, 1, 1, 10, 15, tzinfo=timezone.utc))
            self.assertNotEqual(first, second)
            self.assertIsNone(dashboard_server.due_slot(schedule, datetime(2027, 1, 1, 9, 16, tzinfo=timezone.utc)))

            actual_search = live_search.search

            def offline_search(db, cipher, config, **kwargs):
                return actual_search(db, cipher, config, provider_fetch=lambda _board: {"jobs": []}, **kwargs)

            with patch("worker.live_search.search", side_effect=offline_search) as search:
                for slot in (first, second):
                    self.assertTrue(app.launch(slot))
                    deadline = time.monotonic() + 5
                    while app.running and time.monotonic() < deadline:
                        time.sleep(.02)
                    self.assertFalse(app.running)
                    self.assertFalse(app.launch(slot))
                self.assertEqual(search.call_count, 2)
            state = app.state()
            self.assertEqual(state["report"]["target_new_pursue"], 3)
            self.assertEqual(state["report"]["gap"], 3)
            self.assertEqual(len(state["runs"]), 2)
            self.assertTrue(all(run["state"] == "complete" for run in state["runs"]))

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
