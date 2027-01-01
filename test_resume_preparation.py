import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet
from docx import Document

from career_import import latest
from live_search import save_record
from resume_preparation import choose_variant, prepare, select_source, source_lines, validate_packet
from resume_registry import extract, import_collection
from sources import connect


class ResumePreparationTests(unittest.TestCase):
    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory()
        self.addCleanup(self.workspace.cleanup)
        self.root = Path(self.workspace.name)
        self.sources = self.root / "sources"
        self.sources.mkdir()
        self.db = connect(":memory:")
        self.addCleanup(self.db.close)
        self.key = Fernet.generate_key()
        self.cipher = Fernet(self.key)
        self.lines = {
            "engineering": ["Alex Example", "Experience", "Software Engineer, Example Studio, 2022–2026",
                            "Built React dashboards with TypeScript.", "Education", "Example University"],
            "architecture": ["Alex Example", "Experience", "Software Engineer, Example Studio, 2022–2026",
                             "Designed a prototype service boundary for a Node.js tool.", "Education", "Example University"],
            "applied-ai": ["Alex Example", "Personal projects", "Prototyped a personal Python language model tool.",
                           "Education", "Example University"],
        }
        for variant, lines in self.lines.items():
            document = Document()
            for line in lines:
                document.add_paragraph(line)
            document.save(self.sources / (variant + ".docx"))
        self.mapping = {
            "claims": [{"id": "E01", "source": "engineering.docx",
                        "quote": "Built React dashboards with TypeScript.", "scope": "employment"},
                       {"id": "E02", "source": "applied-ai.docx",
                        "quote": "Prototyped a personal Python language model tool.", "scope": "personal prototype"}],
            "variants": {variant: variant + ".docx" for variant in self.lines},
            "review_questions": ["Confirm prototype scope."],
        }
        self.import_sources(self.mapping)

    def import_sources(self, mapping):
        preview = import_collection(self.db, self.key, self.sources, mapping)
        import_collection(self.db, self.key, self.sources, mapping, preview["preview"])

    def job(self, title="React Engineer"):
        return {"id": "example-job", "title": title, "employer": "Example Company",
                "url": "https://example.org/roles/1", "location": "Ontario", "matched_skills": ["React", "Python"],
                "status": "Review", "group": "New match"}

    def save_job(self, job):
        with self.db:
            save_record(self.db, self.cipher, "live-search", {"jobs": [job]})

    def test_variant_selection(self):
        self.assertEqual(choose_variant("Senior React Engineer"), "engineering")
        self.assertEqual(choose_variant("Solution Architect"), "architecture")
        self.assertEqual(choose_variant("Applied AI Engineer"), "applied-ai")
        with self.assertRaises(ValueError):
            select_source({"sources": [{"filename": "one", "sha256": "a"}, {"filename": "two", "sha256": "b"}]},
                          "engineering", None)

    @patch("socket.socket.connect", side_effect=AssertionError("network request"))
    def test_render_review_and_invalidation(self, denied):
        job = self.job()
        self.save_job(job)
        packet = prepare(self.db, self.cipher, self.root, job)
        self.assertEqual(packet["status"], "DRAFT")
        self.assertEqual(packet["variant"], "engineering")
        directory = Path(packet["directory"])
        self.assertEqual([p.text for p in Document(directory / "resume.docx").paragraphs], self.lines["engineering"])
        review = json.loads((directory / "review.json").read_text())
        self.assertEqual(review["claim_audit"]["mapped_evidence"][0]["id"], "E01")
        self.assertEqual(review["answers"]["technical"][0]["evidence"][0]["evidence_ids"], ["E01"])
        self.assertEqual(review["answers"]["technical"][1]["evidence"], [])
        self.assertEqual(prepare(self.db, self.cipher, self.root, job)["packet_hash"], packet["packet_hash"])
        validated = validate_packet(self.db, self.cipher, self.root, packet["id"])
        self.assertEqual(validated["packet_hash"], packet["packet_hash"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM source WHERE kind='application-packet'").fetchone()[0], 1)
        encrypted = self.db.execute("SELECT payload FROM source WHERE kind='packet-artifacts'").fetchone()[0]
        self.assertNotIn(b"Alex Example", encrypted)
        self.assertNotIn(b"%PDF", encrypted)
        pdf_path = directory / "resume.pdf"
        original = pdf_path.read_bytes()
        pdf_path.write_bytes(b"tampered")
        with self.assertRaises(ValueError):
            validate_packet(self.db, self.cipher, self.root, packet["id"])
        pdf_path.write_bytes(original)
        self.save_job({**job, "title": "Senior React Engineer"})
        with self.assertRaises(ValueError):
            validate_packet(self.db, self.cipher, self.root, packet["id"])
        denied.assert_not_called()

    def test_source_version_invalidates_packet(self):
        job = self.job("AI Engineer")
        self.save_job(job)
        with patch("resume_preparation.render_artifacts", return_value={
            "resume.docx": b"test doc", "resume.pdf": b"test pdf", "review.json": b"{}"
        }):
            packet = prepare(self.db, self.cipher, self.root, job)
        self.import_sources({**self.mapping, "review_questions": ["Updated evidence review"]})
        with self.assertRaises(ValueError):
            validate_packet(self.db, self.cipher, self.root, packet["id"])

    def test_architecture_and_ai_preserve_exact_source(self):
        for variant, title in [("architecture", "Solution Architect"), ("applied-ai", "Applied AI Engineer")]:
            with self.subTest(variant=variant):
                job = self.job(title)
                self.save_job(job)
                packet = prepare(self.db, self.cipher, self.root, job)
                self.assertEqual(packet["variant"], variant)
                actual = [p.text for p in Document(Path(packet["directory"]) / "resume.docx").paragraphs]
                self.assertEqual(actual, self.lines[variant])
                self.assertEqual(validate_packet(self.db, self.cipher, self.root, packet["id"])["status"], "DRAFT")

    def test_evidence_needing_review_is_not_used(self):
        def reread(path, data):
            return [{**chunk, "text": chunk["text"].replace("React dashboards", "Re act dashboards")}
                    for chunk in extract(path, data)]
        registry = latest(self.db, self.cipher, "resume-registry")
        mapping = {"claims": [], "variants": self.mapping["variants"], "review_questions": []}
        with patch("resume_registry.extract", side_effect=reread), patch("resume_preparation.extract", side_effect=reread):
            result = import_collection(self.db, self.key, self.sources, mapping, submit=True, kept=registry["claims"])
            self.assertEqual(result["needs_review"], 1)
            registry = latest(self.db, self.cipher, "resume-registry")
            self.assertEqual({claim["id"]: claim["status"] for claim in registry["claims"]},
                             {"E01": "needs_review", "E02": "resume_reported"})
            # The document can still be prepared, without the quote.
            entry = next(source for source in registry["sources"] if source["filename"] == "engineering.docx")
            lines, claims = source_lines(self.db, self.cipher, registry, entry)
            self.assertTrue(lines)
            self.assertEqual(claims, [])

    def test_closed_job_and_retracted_claim(self):
        with self.assertRaises(ValueError):
            prepare(self.db, self.cipher, self.root, {**self.job(), "status": "closed"})
        mapping = {**self.mapping, "claims": [
            {**self.mapping["claims"][0], "retracted": True}, self.mapping["claims"][1]
        ]}
        self.import_sources(mapping)
        with self.assertRaisesRegex(ValueError, "retracted"):
            prepare(self.db, self.cipher, self.root, self.job())

    def test_recheck_reuses_packet_and_manual_history_invalidates(self):
        job = self.job()
        job["assessment"] = {"decision": "HOLD", "verification": {"opening": "OPEN", "checked_at": "first"}}
        job["snapshot_hash"] = "a" * 64
        self.save_job(job)
        artifacts = {"resume.docx": b"test doc", "resume.pdf": b"test pdf", "review.json": b"{}"}
        with patch("resume_preparation.render_artifacts", return_value=artifacts) as renderer:
            packet = prepare(self.db, self.cipher, self.root, job)
            rechecked = {**job, "group": "Previously seen",
                         "assessment": {"decision": "PURSUE", "verification": {"opening": "OPEN", "checked_at": "second"}}}
            self.save_job(rechecked)
            self.assertEqual(prepare(self.db, self.cipher, self.root, rechecked)["id"], packet["id"])
            self.assertEqual(renderer.call_count, 1)
        validate_packet(self.db, self.cipher, self.root, packet["id"])
        with self.db:
            save_record(self.db, self.cipher, "job-status", {"url": job["url"], "status": "submitted"})
        with self.assertRaisesRegex(ValueError, "application status"):
            validate_packet(self.db, self.cipher, self.root, packet["id"])

    def test_commit_guard_prevents_stale_worker(self):
        job = self.job()
        self.save_job(job)
        artifacts = {"resume.docx": b"test doc", "resume.pdf": b"test pdf", "review.json": b"{}"}
        calls = []

        def guard(db):
            self.assertTrue(db.in_transaction)
            calls.append(db)
            raise RuntimeError("Lease lost")

        with patch("resume_preparation.render_artifacts", return_value=artifacts):
            with self.assertRaisesRegex(RuntimeError, "Lease lost"):
                prepare(self.db, self.cipher, self.root, job, commit_guard=guard)
            self.assertEqual(self.db.execute("SELECT count(*) FROM source WHERE kind='application-packet'").fetchone()[0], 0)
            packet = prepare(self.db, self.cipher, self.root, job)
            with self.assertRaisesRegex(RuntimeError, "Lease lost"):
                prepare(self.db, self.cipher, self.root, job, commit_guard=guard)
        self.assertEqual(len(calls), 2)
        self.assertEqual(validate_packet(self.db, self.cipher, self.root, packet["id"])["status"], "DRAFT")

    def test_nested_closed_and_skip_are_rejected(self):
        for assessment in ({"decision": "SKIP"}, {"verification": {"opening": "CLOSED"}}):
            with self.assertRaises(ValueError):
                prepare(self.db, self.cipher, self.root, {**self.job(), "assessment": assessment})
        with self.assertRaises(ValueError):
            prepare(self.db, self.cipher, self.root, {**self.job(), "group": "History"})
