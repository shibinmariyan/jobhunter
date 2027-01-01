import unittest
from unittest.mock import patch
from cryptography.fernet import Fernet
from sources import connect
from job_providers import fetch
from live_search import profile, search, normalize


class ProviderTests(unittest.TestCase):
    def test_local_discovery(self):
        config = profile(['Engineer'], [], [], [], ['Excluded'], region={
            'country': 'India', 'country_code': 'in', 'state': 'Maharashtra', 'city': 'Pune'
        }, feeds=['adzuna'])
        data = {'items': [
            {'id': str(i), 'title': 'Engineer', 'company': {'display_name': employer},
             'redirect_url': f'https://example.org/{i}', 'location': {'area': area}}
            for i, employer, area in [(1, 'A', ['India', 'Maharashtra', 'Mumbai']),
                                       (2, 'B', ['India', 'Kerala', 'Kochi']),
                                       (3, 'Excluded', ['India', 'Maharashtra', 'Pune'])]
        ]}
        with connect(':memory:') as db:
            report = search(db, Fernet(Fernet.generate_key()), config, lambda board: data)
        self.assertEqual([job['employer'] for job in report['jobs']], ['A'])
        self.assertEqual(report['region']['state'], 'Maharashtra')

    def test_remote_eligibility(self):
        data = [{'id': str(i), 'position': 'Engineer', 'company': 'A',
                 'url': f'https://remoteok.com/{i}', 'location': loc}
                for i, loc in enumerate(['Worldwide', 'US Only', 'India Only', 'Anywhere in Germany'])]
        cipher = Fernet(Fernet.generate_key())
        with connect(':memory:') as db:
            for include, count in [(False, 0), (True, 2)]:
                config = profile(['Engineer'], [], [], [], [], feeds=['remoteok'],
                                 region={'country': 'India', 'country_code': 'in', 'state': 'Goa'},
                                 include_remote=include)
                report = search(db, cipher, config, lambda board: data)
                self.assertEqual(len(report['jobs']), count)

    def test_ashby_secondary_location(self):
        data = {'jobs': [
            {'id': '1', 'title': 'Engineer', 'jobUrl': 'https://jobs.ashbyhq.com/test/1',
             'location': 'Berlin', 'secondaryLocations': [{'location': 'Toronto',
                 'address': {'postalAddress': {'addressRegion': 'Ontario'}}}]},
            {'id': '2', 'isListed': False}
        ]}
        rows = list(normalize({'provider': 'ashby', 'slug': 'test', 'employer': 'Test'}, data))
        self.assertEqual(len(rows), 1)
        self.assertIn('Ontario', rows[0]['location'])

    def test_smartrecruiters_pagination(self):
        pages = [{'content': [{'id': i} for i in range(100)], 'totalFound': 101},
                 {'content': [{'id': 100}], 'totalFound': 101}]
        with patch('job_providers.request_data', side_effect=pages) as request:
            data = fetch({'provider': 'smartrecruiters', 'slug': 'test'})
        self.assertEqual(len(data['items']), 101)
        self.assertIn('offset=100', request.call_args.args[0])

    def test_workable_and_remote_feeds(self):
        for provider, data in [
            ('workable', {'jobs': [{'title': 'Engineer', 'shortcode': 'A', 'url': 'https://apply.workable.com/test/j/A/', 'location': {'city': 'Paris'}}]}),
            ('wwr', [{'title': 'Company: Engineer', 'link': 'https://weworkremotely.com/remote-jobs/test', 'region': 'Worldwide'}]),
            ('himalayas', {'items': [{'title': 'Engineer', 'companyName': 'Company', 'guid': 'https://himalayas.app/jobs/test', 'locationRestrictions': ['France'], 'applicationLink': 'https://example.org/apply?ref=source'}]})
        ]:
            with self.subTest(provider=provider):
                rows = list(normalize({'provider': provider, 'slug': 'test', 'employer': 'Test'}, data))
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]['title'], 'Engineer')
