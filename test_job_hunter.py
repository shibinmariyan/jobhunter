import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet, InvalidToken

from sources import connect, ingest, canonical
from packet import audit, TEMPLATE, EVIDENCE
from queue_demo import prepare, dashboard

TRACKER = b"""| Employer | Requisition | URL | Status |
| --- | --- | --- | --- |
| Hidden Company | 123 | https://jobs.example.org/1 | SUBMITTED |
"""


class Tests(unittest.TestCase):
    def setUp(self):
        self.db = connect(":memory:")
        self.addCleanup(self.db.close)
        self.key = Fernet.generate_key()

    def test_history(self):
        def load(data, token=None):
            return ingest(self.db, "tracker", data, self.key, token)
        preview = load(TRACKER)
        self.assertEqual(self.db.execute("SELECT count(*) FROM source").fetchone()[0], 0)
        self.assertTrue(load(TRACKER, preview["preview"])["committed"])
        self.assertTrue(load(TRACKER, preview["preview"])["duplicate"])
        changed = TRACKER.replace(b"SUBMITTED", b"REJECTED")
        conflict = load(changed)
        self.assertEqual(conflict["conflict_rows"], [3])
        with self.assertRaises(ValueError):
            load(changed, conflict["preview"])
        blob, = self.db.execute("SELECT payload FROM source").fetchone()
        self.assertNotIn(b"Hidden Company", blob)
        self.assertEqual(Fernet(self.key).decrypt(blob), TRACKER)
        with self.assertRaises(InvalidToken):
            ingest(self.db, "tracker", TRACKER, Fernet.generate_key())

    def test_stale_preview(self):
        token = ingest(self.db,"tracker",TRACKER,self.key)["preview"]
        other = ingest(self.db,"evidence",b"sample",self.key)
        ingest(self.db,"evidence",b"sample",self.key,other["preview"])
        with self.assertRaises(ValueError):
            ingest(self.db,"tracker",TRACKER,self.key,token)

    def test_claim_changes(self):
        original = [EVIDENCE[k][1] if k in EVIDENCE else k for _, k in TEMPLATE]
        audit(original)
        for index, change in [(3,"Lead"),(4,"50% faster"),(-1,"production deployment")]:
            modified = original.copy()
            modified[index] += change
            with self.assertRaises(ValueError):
                audit(modified)

    def test_tracking(self):
        self.assertEqual(canonical("https://EXAMPLE.org/a?utm_source=x&id=2"),
                         "https://example.org/a?id=2")

    @patch("socket.socket.connect",side_effect=AssertionError("network request"))
    def test_demo(self, denied):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = prepare(self.db,root)
            dashboard(first,root)
            self.assertIn("4 new of 10", (root/"index.html").read_text())
            self.assertEqual(first["gap"],6)
            self.assertEqual(len(first["jobs"][0]["aliases"]),3)
            self.assertEqual([j["group"] for j in first["jobs"][4:]],
                             ["Skip","History","Hold","Skip","Hold","Skip","Hold","Hold"])
            repeat = prepare(self.db,root)
            self.assertEqual(repeat["new"],0)
            self.assertEqual(sum(j["group"]=="Reserve" for j in repeat["jobs"]),4)
            self.assertEqual(first["packet"],repeat["packet"])
            denied.assert_not_called()
            (root/first["packet"]/"resume.pdf").write_bytes(b"damaged")
            with self.assertRaises(ValueError):
                prepare(self.db,root)
            self.assertEqual(self.db.execute("SELECT count(*) FROM run").fetchone()[0],2)
