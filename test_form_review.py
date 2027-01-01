import unittest
from pathlib import Path
from unittest.mock import patch
from cryptography.fernet import Fernet
from sources import connect
from form_review import preview, approve, revoke, status


class FormReviewTests(unittest.TestCase):
    def setUp(self):
        self.db = connect(':memory:')
        self.addCleanup(self.db.close)
        self.cipher = Fernet(Fernet.generate_key())
        self.root = Path('/tmp')
        self.packet = {'id': 'packet', 'packet_hash': 'exact-bytes', 'snapshot_hash': 'job',
                       'registry_sha256': 'registry', 'evidence_sha256': None,
                       'job': {'url': 'https://example.org/job'}, 'files': {'resume.pdf': 'file-hash'},
                       'unresolved_fields': ['work authorization']}
        mock = patch('form_review.check_packet', return_value=self.packet)
        mock.start()
        self.addCleanup(mock.stop)

    @patch('socket.socket.connect', side_effect=AssertionError('network request'))
    def test_review_approval_stale_revoked(self, network):
        review = preview(self.db, self.cipher, self.root, 'packet', {'email': 'candidate@example.org'}, True)
        with self.assertRaises(ValueError):
            approve(self.db, self.cipher, self.root, review['id'], 'incorrect')
        approval = approve(self.db, self.cipher, self.root, review['id'], review['review_hash'])
        self.assertEqual(approval['scope'], 'offline-review')
        self.assertEqual(status(self.db, self.cipher, self.root, approval['id'])['status'], 'APPROVED')
        self.packet['packet_hash'] = 'changed'
        self.assertEqual(status(self.db, self.cipher, self.root, approval['id'])['status'], 'STALE')
        revoke(self.db, self.cipher, approval['id'])
        self.assertEqual(status(self.db, self.cipher, self.root, approval['id'])['status'], 'REVOKED')
        network.assert_not_called()

    def test_reject_sensitive_fields(self):
        with self.assertRaises(ValueError):
            preview(self.db, self.cipher, self.root, 'packet', {'passport': 'example'})
