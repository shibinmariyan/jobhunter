import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet, InvalidToken
from docx import Document
from resume_registry import import_collection, ResumeRequired

import live_search
import worker
from sources import connect


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.db = connect(self.root / "archive.sqlite")
        self.addCleanup(self.db.close)
        key = Fernet.generate_key()
        self.cipher = Fernet(key)
        resume = self.root / "resume.docx"
        document = Document()
        document.add_paragraph("Alex Example")
        document.add_paragraph("Toronto, Ontario, Canada")
        document.save(resume)
        import_collection(self.db, key, resume, {"claims": [], "variants": {}, "review_questions": []}, submit=True)
        config = live_search.profile(["Engineer"], [], [], ["greenhouse:test:Example"], [])
        with self.db:
            live_search.save_record(self.db, self.cipher, "search-profile", {"config": config})

    def fake_search(self, db, cipher, config, *, run_id, commit_guard):
        result = {"id": run_id, "created": "2027-01-01T00:00:00+00:00",
                  "coverage": [{"board": "Example", "status": "Checked", "count": 0}],
                  "counts": {}, "jobs": [], "new_pursue": 0, "gap": 10}
        with db:
            db.execute("BEGIN IMMEDIATE")
            commit_guard(db)
            live_search.save_record(db, cipher, "live-search", result)
        return result

    def test_daily_run_and_resume_are_idempotent(self):
        with patch("worker.live_search.search", side_effect=self.fake_search) as search:
            first = worker.run_prepare(self.db, self.cipher, self.root, scheduled_date="2027-01-01",
                                       timezone_name="Europe/Paris")
            repeated = worker.run_prepare(self.db, self.cipher, self.root, scheduled_date="2027-01-01")
            resumed = worker.run_prepare(self.db, self.cipher, self.root, run_id=first["run_id"])
        self.assertEqual(search.call_count, 1)
        self.assertEqual(first["state"], "complete")
        self.assertEqual(first["exit_code"], 0)
        self.assertEqual(first["run_id"], repeated["run_id"])
        self.assertEqual(first["run_id"], resumed["run_id"])
        self.assertEqual(resumed["timezone"], "Europe/Paris")
        self.assertTrue(Path(first["report"]).is_file())
        self.assertEqual(len(worker.status(self.db, self.cipher)), 1)
        summary = worker.status(self.db, self.cipher, first["run_id"])
        self.assertEqual(summary["attempt"], 1)
        self.assertEqual(summary["counters"]["gap"], 10)
        self.assertNotIn("Example", json.dumps(summary))

    def test_concurrent_invocation_is_busy(self):
        busy = []

        def concurrent_search(db, cipher, config, *, run_id, commit_guard):
            other = connect(self.root / "archive.sqlite")
            try:
                busy.append(worker.run_prepare(other, cipher, self.root, supplementary=True))
            finally:
                other.close()
            return self.fake_search(db, cipher, config, run_id=run_id, commit_guard=commit_guard)

        with patch("worker.live_search.search", side_effect=concurrent_search):
            first = worker.run_prepare(self.db, self.cipher, self.root, scheduled_date="2027-01-01")
        self.assertEqual(first["state"], "complete")
        self.assertEqual(busy[0]["state"], "busy")
        self.assertEqual(busy[0]["exit_code"], 10)
        self.assertEqual(busy[0]["active_run_id"], first["run_id"])

    def test_restart_at_dashboard_checkpoint(self):
        with patch("worker.live_search.search", side_effect=self.fake_search) as search:
            with patch("worker.live_search.dashboard", side_effect=OSError("private path")):
                failed = worker.run_prepare(self.db, self.cipher, self.root, scheduled_date="2027-01-01")
            complete = worker.run_prepare(self.db, self.cipher, self.root, run_id=failed["run_id"])
        self.assertEqual(failed["state"], "failed")
        self.assertEqual(failed["phase"], "dashboard")
        self.assertEqual(complete["state"], "complete")
        self.assertEqual(complete["attempt"], 2)
        self.assertEqual(search.call_count, 1)
        self.assertNotIn("private path", json.dumps(worker.status(self.db, self.cipher, failed["run_id"])))
        self.assertEqual(len(live_search.all_records(self.db, self.cipher, "live-search")), 1)

    def test_expired_lease_fences_stale_worker(self):
        worker.initialize(self.db)
        started, old_owner = worker._start(self.db, self.cipher, "UTC", "2027-01-01",
                                           None, False, False)
        with self.db:
            self.db.execute("UPDATE worker_lease SET expires_at=0")
        self.assertEqual(worker.status(self.db, self.cipher, started["run_id"])["state"], "interrupted")

        def check_old_owner(db, cipher, config, *, run_id, commit_guard):
            with self.assertRaises(worker.LeaseLost):
                worker._guard(db, run_id, old_owner)
            return self.fake_search(db, cipher, config, run_id=run_id, commit_guard=commit_guard)

        with patch("worker.live_search.search", side_effect=check_old_owner):
            recovered = worker.run_prepare(self.db, self.cipher, self.root, run_id=started["run_id"])
        self.assertEqual(recovered["state"], "complete")
        self.assertEqual(recovered["attempt"], 2)

    def test_dry_run_never_discovers_or_consumes_daily_slot(self):
        with patch("worker.live_search.search") as search:
            result = worker.run_prepare(self.db, self.cipher, self.root, scheduled_date="2027-01-01",
                                        dry_run=True)
        search.assert_not_called()
        self.assertEqual(result["state"], "dry-run")
        self.assertEqual(result["counters"]["external_lookups"], 0)
        with patch("worker.live_search.search", side_effect=self.fake_search):
            actual = worker.run_prepare(self.db, self.cipher, self.root, scheduled_date="2027-01-01")
        self.assertNotEqual(actual["run_id"], result["run_id"])
        self.assertEqual(actual["state"], "complete")

    def test_partial_coverage(self):
        def blocked(db, cipher, config, *, run_id, commit_guard):
            report = self.fake_search(db, cipher, config, run_id=run_id, commit_guard=commit_guard)
            report["coverage"][0]["status"] = "Unavailable"
            return report

        with patch("worker.live_search.search", side_effect=blocked):
            result = worker.run_prepare(self.db, self.cipher, self.root)
        self.assertEqual(result["state"], "partial")
        self.assertEqual(result["exit_code"], 20)

    def packet_search(self, db, cipher, config, *, run_id, commit_guard):
        def job(identifier, queue_group, *, group="Previously seen", decision="PURSUE"):
            return {"id": identifier, "group": group, "queue_group": queue_group,
                    "assessment": {"decision": decision, "verification": {"opening": "OPEN"}}}

        jobs = [job(f"reserve-{number}", "Reserve") for number in range(4)]
        jobs.extend(job(f"new-{number}", "New Pursue") for number in range(8))
        jobs.extend([job("history", "History", group="History"), job("hold", "Hold", decision="HOLD")])
        report = {"id": run_id, "jobs": jobs, "target_new_pursue": 10,
                  "profile_hash": live_search.stable_hash(config),
                  "evidence_version": live_search.evidence_version(db)}
        with db:
            db.execute("BEGIN IMMEDIATE")
            commit_guard(db)
            live_search.save_record(db, cipher, "live-search", report)
        return report

    def test_packet_selection_and_partial_preparation(self):
        selected = []
        rendered = []

        def prepare(db, cipher, root, job, *, commit_guard):
            with db:
                db.execute("BEGIN IMMEDIATE")
                commit_guard(db)
            selected.append(job["id"])
            if job["id"] == "new-0":
                raise ValueError("private packet failure")
            return {"id": f"{len(selected):064x}", "status": "DRAFT"}

        def dashboard(report, path):
            rendered.append(report["worker_packets"])
            path.write_text("local dashboard")

        with patch("worker.live_search.search", side_effect=self.packet_search), \
                patch("worker.resume_preparation.prepare", side_effect=prepare), \
                patch("worker.live_search.dashboard", side_effect=dashboard):
            result = worker.run_prepare(self.db, self.cipher, self.root)
        self.assertEqual(selected, [f"new-{number}" for number in range(8)] + ["reserve-0", "reserve-1"])
        self.assertEqual(result["state"], "partial")
        self.assertEqual(result["counters"]["packets"], {"selected": 10, "drafts": 9, "blocked": 1})
        self.assertEqual(rendered[0]["new-0"], {"status": "BLOCKED"})
        self.assertEqual(rendered[0]["new-1"]["status"], "DRAFT")
        self.assertNotIn("worker_packets", live_search.all_records(self.db, self.cipher, "live-search")[0])
        summary = worker.status(self.db, self.cipher, result["run_id"])
        self.assertNotIn("private packet failure", json.dumps(summary))

    def test_missing_registry_blocks_discovery_before_network(self):
        # Simulate a legacy archive with a configured profile but no résumé.
        with self.db:
            self.db.execute("DELETE FROM source WHERE kind='resume-registry'")
        with patch("worker.live_search.search") as search:
            with self.assertRaises(ResumeRequired):
                worker.run_prepare(self.db, self.cipher, self.root)
        search.assert_not_called()
        self.assertEqual(worker.status(self.db, self.cipher), [])
        self.assertEqual(live_search.all_records(self.db, self.cipher, "live-search"), [])

    def test_backup_and_restore_verify_encrypted_sources(self):
        with patch("worker.live_search.search", side_effect=self.fake_search):
            run = worker.run_prepare(self.db, self.cipher, self.root)

        backup = self.root / "archive.backup"
        result = worker.backup(self.db, self.cipher, self.root, backup)
        self.assertTrue(result["verified"])
        self.assertFalse(backup.read_bytes().startswith(b"SQLite"))
        self.assertTrue(worker.verify_backup(backup, self.cipher)["verified"])
        with self.assertRaises(FileExistsError):
            worker.backup(self.db, self.cipher, self.root, backup)

        restored = self.root / "restored.sqlite"
        worker.restore_backup(backup, self.cipher, restored)
        db = connect(restored)
        try:
            self.assertEqual(worker.status(db, self.cipher, run["run_id"])["state"], "complete")
            self.assertEqual(live_search.all_records(db, self.cipher, "search-profile"),
                             live_search.all_records(self.db, self.cipher, "search-profile"))
        finally:
            db.close()
        with self.assertRaises(FileExistsError):
            worker.restore_backup(backup, self.cipher, restored)
        corrupt = backup.read_bytes()
        backup.write_bytes(corrupt[:len(corrupt) // 2])
        with self.assertRaises(InvalidToken):
            worker.verify_backup(backup, self.cipher)


if __name__ == "__main__":
    unittest.main()
