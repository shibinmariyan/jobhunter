"""Integration of candidate review, scheduled preparation and offline approval."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet
from docx import Document

import form_review
import live_search
import worker
from resume_registry import import_collection
from sources import connect


class WorkflowTests(unittest.TestCase):
    def test_review_to_draft_to_stale_approval(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            db = connect(root / 'archive.sqlite')
            self.addCleanup(db.close)
            key = Fernet.generate_key()
            cipher = Fernet(key)
            source = root / 'sources'
            source.mkdir()
            document = Document()
            document.add_paragraph('Alex Example')
            document.add_paragraph('Experience')
            document.add_paragraph('Built React dashboards.')
            document.save(source / 'engineering.docx')
            mapping = {'claims': [{'id': 'E01', 'source': 'engineering.docx',
                                   'quote': 'Built React dashboards.', 'scope': 'employment'}],
                       'variants': {'engineering': 'engineering.docx'}, 'review_questions': []}
            preview = import_collection(db, key, source, mapping)
            import_collection(db, key, source, mapping, preview['preview'])
            config = live_search.profile(['React Engineer'], [], ['React'],
                                         ['greenhouse:example:Example'], [],
                                         region={'country': 'Canada', 'country_code': 'CA', 'state': 'Ontario'})
            with db:
                live_search.save_record(db, cipher, 'search-profile', {'config': config})
            item = {'id': 1, 'title': 'React Engineer', 'location': {'name': 'Ontario, Canada'},
                    'absolute_url': 'https://example.org/role/1', 'content': 'React'}
            provider = lambda board: {'jobs': [item, {**item, 'id': 2,
                        'absolute_url': 'https://example.org/role/2', 'location': {'name': 'Quebec, Canada'}}]}
            first = live_search.search(db, cipher, config, provider)
            self.assertEqual(len(first['jobs']), 1)
            job = first['jobs'][0]
            self.assertEqual(job['assessment']['decision'], 'HOLD')
            live_search.confirm_review(db, cipher, first['id'], job['id'],
                                       snapshot_hash=job['snapshot_hash'],
                                       confirmations=dict.fromkeys(live_search.REVIEW_CHECKS, True),
                                       evidence_ids=['E01'])
            search = live_search.search
            with patch('worker.live_search.search', side_effect=lambda *args, **kwargs:
                       search(*args, provider_fetch=provider, **kwargs)):
                run = worker.run_prepare(db, cipher, root, scheduled_date='2027-01-01')
                self.assertEqual(run['state'], 'complete', run)
                self.assertEqual(run['counters']['packets']['drafts'], 1)
                reserve = worker.run_prepare(db, cipher, root, scheduled_date='2027-01-02')
                self.assertEqual(reserve['counters']['reserve_pursue'], 1)
                self.assertEqual(reserve['counters']['packets']['drafts'], 1)
            packets = live_search.all_records(db, cipher, 'application-packet')
            self.assertEqual(len(packets), 1)
            review = form_review.preview(db, cipher, root, packets[0]['id'], {'name': 'Alex Example'}, True)
            approval = form_review.approve(db, cipher, root, review['id'], review['review_hash'])
            self.assertEqual(form_review.status(db, cipher, root, approval['id'])['status'], 'APPROVED')
            with db:
                live_search.save_record(db, cipher, 'job-status', {'url': job['url'], 'status': 'submitted'})
            self.assertEqual(form_review.status(db, cipher, root, approval['id'])['status'], 'STALE')
            db.close()


if __name__ == '__main__':
    unittest.main()
