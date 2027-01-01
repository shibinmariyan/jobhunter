import tempfile
import unittest
from pathlib import Path
from cryptography.fernet import Fernet
from archive_tools import doctor, export_history, metrics
from live_search import save_record
from sources import connect


class ArchiveToolsTests(unittest.TestCase):
    def test_export_preserves_latest_manual_status(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            db = connect(root / 'archive.sqlite')
            self.addCleanup(db.close)
            cipher = Fernet(Fernet.generate_key())
            with db:
                save_record(db, cipher, 'live-search', {'created': 'today', 'coverage': [{'status': 'Checked'}],
                    'counts': {'New match': 1}, 'jobs': [{'employer': '=Synthetic', 'title': 'Engineer',
                    'url': 'https://example.org/1'}]})
                save_record(db, cipher, 'job-status', {'url': 'https://example.org/1', 'status': 'submitted'})
            destination = root / 'history.csv'
            self.assertEqual(export_history(db, cipher, destination, 'csv')['rows'], 1)
            self.assertIn("'=Synthetic,Engineer,https://example.org/1,submitted", destination.read_text())
            with self.assertRaises(FileExistsError):
                export_history(db, cipher, destination, 'csv')
            self.assertEqual(doctor(db, cipher, root)['encrypted_records_verified'], 2)
            self.assertEqual(metrics(db, cipher)['source_outcomes'], {'Checked': 1})
