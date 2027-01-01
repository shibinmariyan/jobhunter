import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from docx import Document

import job_hunter
from resume_location import configured_location, resume_location


def registry(*headers):
    return {'sources': [{'excerpts': [{'text': header}]} for header in headers]}


class ResumeLocationTests(unittest.TestCase):
    def test_consistent_header_and_work_location(self):
        data = registry('Alex Example\nToronto, Ontario, Canada | example@example.org\nExperience\nAustin, Texas, USA',
                        'Location: Toronto, Ontario, Canada / +1 555 0100\nEducation\nLondon, UK')
        result = resume_location(data)
        self.assertEqual(result['status'], 'resume_reported')
        self.assertEqual(result['region'], {'country': 'Canada', 'country_code': 'ca',
                                           'state': 'Ontario', 'city': 'Toronto'})

    def test_partial_and_conflicting_locations(self):
        self.assertEqual(resume_location(registry('Berlin, Germany'))['region'],
                         {'country': 'Germany', 'country_code': 'de', 'city': 'Berlin'})
        conflict = resume_location(registry('Berlin, Germany', 'Toronto, Ontario, Canada'))
        self.assertEqual(conflict['status'], 'conflicting')
        self.assertEqual(conflict['region'], {})
        self.assertEqual(resume_location(registry('Alex Example\nExperience\nToronto, Ontario, Canada'))['status'], 'missing')

    def test_manual_override(self):
        data = registry('Toronto, Ontario, Canada')
        region, source = configured_location(data, {'country': 'Germany', 'city': 'Berlin'})
        self.assertEqual(region, {'country': 'Germany', 'country_code': 'de', 'city': 'Berlin'})
        self.assertEqual(source, 'manual')
        self.assertEqual(configured_location(data, {}, True), ({}, 'all_locations'))

    def test_cli_import_then_configure_uses_resume_without_network(self):
        with tempfile.TemporaryDirectory() as tmp, patch('socket.socket.connect', side_effect=AssertionError('network access')):
            root = Path(tmp)
            source = root / 'source'
            source.mkdir()
            document = Document()
            document.add_paragraph('Alex Example')
            document.add_paragraph('Trivandrum, Kerala, India | example@example.org')
            document.add_paragraph('Experience')
            document.add_paragraph('Pune, Maharashtra, India')
            document.save(source / 'resume.docx')
            def run(*args):
                stdout = io.StringIO()
                with patch('sys.argv', ['job_hunter.py', '--data-dir', str(root / 'archive'), *args]), contextlib.redirect_stdout(stdout):
                    job_hunter.main()
                return json.loads(stdout.getvalue())
            run('init')
            from resume_registry import ResumeRequired
            for command in [('configure', '--role', 'Engineer', '--source', 'adzuna'),
                            ('search',), ('run', '--dry-run')]:
                with self.assertRaises(ResumeRequired):
                    run(*command)
            preview = run('import-resumes', str(source), '--dry-run')
            self.assertEqual(preview['resume_location']['region']['state'], 'Kerala')
            self.assertFalse(preview['committed'])
            with self.assertRaises(ResumeRequired):
                run('search')
            run('import-resumes', str(source), '--commit', preview['preview'])
            self.assertEqual(run('locate')['region']['city'], 'Trivandrum')
            config = run('configure', '--role', 'Engineer', '--source', 'adzuna')
            self.assertEqual(config['region']['state'], 'Kerala')
            self.assertEqual(config['location_source'], 'resume_reported')
            override = run('configure', '--role', 'Engineer', '--source', 'adzuna', '--country', 'India', '--state', 'Maharashtra')
            self.assertEqual(override['region'], {'country': 'India', 'country_code': 'in', 'state': 'Maharashtra'})


    def test_onboard_defaults_to_resume_folder(self):
        with tempfile.TemporaryDirectory() as tmp, patch('socket.socket.connect', side_effect=AssertionError('network access')):
            root = Path(tmp)
            folder = root / 'resume'
            folder.mkdir()
            document = Document()
            document.add_paragraph('Alex Example')
            document.add_paragraph('Toronto, Ontario, Canada')
            document.save(folder / 'resume.docx')
            (folder / 'notes.md').write_text('Private notes')
            stdout = io.StringIO()
            with patch('job_hunter.DEFAULT_RESUME_DIR', folder), patch('sys.argv', ['job_hunter.py', '--data-dir', str(root / 'archive'), 'onboard']), contextlib.redirect_stdout(stdout):
                job_hunter.main()
            result = json.loads(stdout.getvalue())
            self.assertTrue(result['committed'])
            self.assertEqual(result['files'], 1)
            self.assertEqual(result['resume_location']['region']['state'], 'Ontario')

    def test_onboard_single_file_initializes_archive(self):
        with tempfile.TemporaryDirectory() as tmp, patch('socket.socket.connect', side_effect=AssertionError('network access')):
            root = Path(tmp)
            resume = root / 'resume.docx'
            document = Document()
            document.add_paragraph('Alex Example')
            document.add_paragraph('Toronto, Ontario, Canada')
            document.save(resume)
            stdout = io.StringIO()
            with patch('sys.argv', ['job_hunter.py', '--data-dir', str(root / 'archive'), 'onboard', str(resume)]), contextlib.redirect_stdout(stdout):
                job_hunter.main()
            result = json.loads(stdout.getvalue())
            self.assertTrue(result['committed'])
            self.assertEqual(result['files'], 1)
            self.assertEqual(result['resume_location']['region']['state'], 'Ontario')
            self.assertTrue((root / 'archive' / 'key').is_file())
            self.assertTrue((root / 'archive' / 'archive.sqlite').is_file())


if __name__ == '__main__':
    unittest.main()
