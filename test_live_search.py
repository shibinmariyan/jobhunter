import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from cryptography.fernet import Fernet

from live_search import (REVIEW_CHECKS, SourcesUnreachable, all_records, confirm_review, dashboard, job_countries,
                         listing_rows, mentions, profile, save_record, search, title_matches, visa_questions)
from sources import connect


class SearchTests(unittest.TestCase):
    def test_search_history_and_coverage(self):
        db = connect(":memory:")
        self.addCleanup(db.close)
        cipher = Fernet(Fernet.generate_key())
        config = profile(["Engineer"], ["Remote"], ["Python"], [
            "greenhouse:example:Example", "lever:sample:Sample",
            "lever:offline:Offline", "lever:excluded:Excluded"], ["Excluded"])

        def provider(board):
            if board["slug"] == "example":
                return {"jobs": [{"id": 1, "title": "Engineer", "location": {"name": "Remote"},
                                  "absolute_url": "https://example.org/1?utm_source=feed",
                                  "content": "<p>Python</p>"},
                                 {"id": 2, "title": "Accountant", "location": {"name": "Remote"},
                                  "absolute_url": "https://example.org/2"}]}
            if board["slug"] == "sample":
                return [{"id": "x", "text": "Engineer", "categories": {"location": "Remote"},
                         "hostedUrl": "https://example.org/1"},
                        {"id": "y", "text": "Engineer", "categories": {"location": "Remote"},
                         "hostedUrl": "https://example.org/3"}]
            if board["slug"] == "offline":
                raise URLError("offline")
            self.fail("Excluded board was queried")

        first = search(db, cipher, config, provider)
        self.assertEqual(first["counts"], {"New match": 2})
        self.assertEqual(first["jobs"][0]["matched_skills"], ["Python"])
        self.assertEqual([c["status"] for c in first["coverage"]],
                         ["Checked", "Checked", "Unavailable", "Excluded"])
        with db:
            save_record(db, cipher, "job-status", {"url": "https://example.org/1", "status": "submitted"})
        second = search(db, cipher, config, provider)
        self.assertEqual(second["counts"], {"History": 1, "Previously seen": 1})
        self.assertEqual(second["jobs"][0]["status"], "submitted")
        self.assertEqual(len(all_records(db, cipher, "live-search")), 2)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "results.html"
            dashboard(second, path)
            self.assertIn("Previously seen (1)", path.read_text())
        self.assertNotIn(b"example.org", db.execute("SELECT payload FROM source").fetchone()[0])

    def test_candidate_preferences_filter_and_review(self):
        db, cipher = connect(":memory:"), Fernet(Fernet.generate_key())
        self.addCleanup(db.close)
        config = profile(["Engineer"], ["Dubai"], [], ["lever:sample:Sample"], [],
                         region={"country": "India", "state": "Maharashtra"}, include_remote=True)
        config.update(work_types=["hybrid", "remote"], employment_types=["full_time"],
                      include_current_region=False, expected_ctc=1800000, currency="INR",
                      visa_option="sponsorship_required")
        def provider(_board):
            return [{"id": str(i), "text": "Engineer", "categories": {"location": location,
                     "commitment": commitment}, "workplaceType": arrangement,
                     "hostedUrl": f"https://example.org/{i}"}
                    for i, (location, arrangement, commitment) in enumerate([
                        ("Dubai", "hybrid", "Full-time"),
                        ("Dubai", "on-site", "Full-time"),
                        ("Dubai", "hybrid", "Part-time"),
                        ("Maharashtra", "hybrid", "Full-time"),
                        ("Remote", "remote", "Full-time"),
                        ("Dubai", "", ""),
                    ])]
        result = search(db, cipher, config, provider)
        self.assertEqual({job["url"] for job in result["jobs"]},
                         {"https://example.org/0", "https://example.org/4", "https://example.org/5"})
        questions = result["jobs"][0]["assessment"]["resolving_questions"]
        self.assertTrue(any("1,800,000.00 INR" in question for question in questions))
        self.assertTrue(any("visa sponsorship" in question for question in questions))

    def test_visa_questions_follow_the_listing_country(self):
        def asked(location, option="unspecified", eligibility=""):
            return visa_questions({"location": location, "eligibility": eligibility}, {"visa_option": option, "visas": [
                {"country": "United States", "country_code": "us", "status": "sponsorship_required", "visa_type": "H-1B"},
                {"country": "United Kingdom", "country_code": "gb", "status": "sponsorship_preferred", "visa_type": ""},
                {"country": "India", "country_code": "in", "status": "authorized", "visa_type": ""}]})
        us = ["Does the employer offer visa sponsorship for United States (H-1B)?"]
        for location in ("Austin, Texas, United States", "Remote - US", "New York, NY, USA"):
            self.assertEqual(asked(location), us, location)
        self.assertEqual(asked("Remote", eligibility="USA Only"), us)
        self.assertEqual(asked("London, UK"), ["Does the employer offer visa sponsorship for United Kingdom?"])
        # Authorized there, whatever applies elsewhere.
        self.assertEqual(asked("Pune, India", "sponsorship_required"), [])
        self.assertEqual(asked("Berlin, Germany"), [])
        self.assertEqual(asked("Berlin, Germany", "sponsorship_required"),
                         ["Does the employer offer visa sponsorship for Germany?"])
        # Neither a state code nor a state name is taken for a country.
        for location in ("San Francisco, CA", "Atlanta, Georgia", "Newark, New Jersey", "Unknown"):
            self.assertIn("does not name its country. If it is United States or United Kingdom", asked(location)[0])

    def test_listing_countries(self):
        def codes(location, **fields):
            return sorted(job_countries({"location": location, **fields}))
        for location, expected in {
                "Amsterdam, The Netherlands": ["nl"], "United States of America": ["us"], "Remote - U.S.": ["us"],
                "US or Canada": ["ca", "us"], "Hong Kong": ["hk"], "Istanbul, Turkey": ["tr"], "London, England": ["gb"],
                "Trinidad and Tobago": ["tt"], "Mexico City, Mexico": ["mx"],
                # US towns named after countries, and countries followed by what looks like a state.
                "Lebanon, NH": [], "Jordan, MN": [], "Peru, Indiana": [], "Lebanon, IN": [], "Lebanon, OR": [],
                "Lebanon, NH 03766": [], "Lebanon, NH or Remote": [], "Jamaica, New York": [], "Beirut, Lebanon": ["lb"],
                "Remote, Canada, California, New York": ["ca"], "Perth, Australia, WA": ["au"], "Remote in Malta": ["mt"], "Lebanon, NH, United States": ["us"],
                "US, CA, Santa Clara": ["us"], "Toronto, Canada, CA": ["ca"], "Toronto, Canada, New York, NY": ["ca"]}.items():
            self.assertEqual(codes(location), expected, location)
        self.assertEqual(codes("Berlin, BE, de", country_code="de"), ["de"])
        row = next(listing_rows({"provider": "smartrecruiters", "slug": "example", "employer": "Example"}, {"items": [
            {"id": "1", "name": "Engineer", "location": {"city": "Berlin", "country": "de"}}]}))
        self.assertEqual(row["country_code"], "de")

    def test_long_listing_fields_are_bounded(self):
        rows = list(listing_rows({"provider": "lever", "slug": "example", "employer": "Example"}, [
            {"id": "1", "text": "s-" * 100_000, "hostedUrl": "https://example.org/1",
             "categories": {"location": "," * 100_000}}]))
        self.assertEqual((len(rows[0]["title"]), len(rows[0]["location"])), (500, 5000))
        self.assertFalse(title_matches("x" * 500 + " Engineer", "Engineer"))
        # Many real locations still fit.
        places = ", ".join(f"City {i}, Germany" for i in range(200))
        rows = list(listing_rows({"provider": "lever", "slug": "example", "employer": "Example"}, [
            {"id": "1", "text": "Engineer", "hostedUrl": "https://example.org/1", "categories": {"location": places}}]))
        self.assertEqual(rows[0]["location"], places)
        with self.assertRaises(ValueError):
            profile(["x" * 121], [], [], ["lever:sample:Sample"], [])

    def test_unreachable_sources_do_not_replace_results(self):
        config = profile(["Engineer"], [], [], ["lever:sample:Sample", "lever:other:Other"], [])

        def fetcher(*errors):
            results = iter(errors)

            def fetch(_board):
                error = next(results)
                if error:
                    raise error
                return []
            return fetch
        with tempfile.TemporaryDirectory() as directory:
            db, cipher = connect(Path(directory) / "archive.sqlite"), Fernet(Fernet.generate_key())
            with self.assertRaises(SourcesUnreachable):
                search(db, cipher, config, fetcher(URLError("offline"), TimeoutError()), discovery_only=True)
            self.assertEqual(all_records(db, cipher, "live-search"), [])
            # One answer is enough for a report, and a broken answer is not a connection problem.
            for errors in ((URLError("offline"), None), (ValueError(), ValueError())):
                search(db, cipher, config, fetcher(*errors), discovery_only=True)
            self.assertEqual(len(all_records(db, cipher, "live-search")), 2)
            # The same through the parallel fetch. Adzuna without a state is never contacted, so it does not count.
            config = {**config, "feeds": ["adzuna"]}
            with patch("job_providers.request_data", side_effect=URLError("offline")) as request, \
                    patch.dict("os.environ", {"ADZUNA_APP_ID": "example", "ADZUNA_APP_KEY": "example"}):
                with self.assertRaises(SourcesUnreachable):
                    search(db, cipher, config, discovery_only=True)
            self.assertEqual(request.call_count, 2)
            self.assertEqual(len(all_records(db, cipher, "live-search")), 2)
            db.close()

    def test_titles_and_skills_match_as_written_in_listings(self):
        for title in ("Senior Full-Stack Engineer", "Fullstack Engineer", "Full Stack Engineer II"):
            self.assertTrue(title_matches(title, "Full Stack Engineer"), title)
        self.assertFalse(title_matches("Backend Engineer", "Full Stack Engineer"))
        self.assertTrue(mentions("Runs on RDS, Node.js and C++.", "rds"))
        self.assertTrue(mentions("Runs on RDS, Node.js and C++.", "C++"))
        for role, title in (("SRE", "Sales Representative"), ("PM", "Shop Manager"), ("DBA", "Head of Brand Backoffice")):
            self.assertFalse(title_matches(title, role), role)
        for role, title in (("SRE", "Senior SRE (Remote)"), ("Fullstack Developer", "Full Stack Developers"),
                            ("C++ Developer", "C++ Developer"), (".NET Developer", "ASP.NET Developer")):
            self.assertTrue(title_matches(title, role), role)
        # Short roles take only known endings; longer ones may continue.
        for role, title in (("React", "ReactJS Developer"), ("Node", "NodeJS Developer"), ("Go", "Golang Developer"),
                            ("Python", "Python3 Developer"), ("SDE", "SDE2"), ("Software Engineer", "Software Engineer2"),
                            ("Software Engineer", "Software Engineer_Backend"), ("Team Lead", "Team Leader"),
                            ("Engineer", "Engineering Manager")):
            self.assertTrue(title_matches(title, role), title)
        for role, title in (("Java", "JavaScript Developer"), ("Go", "Google Ads Manager"), ("Engineer", "Bioengineer")):
            self.assertFalse(title_matches(title, role), title)
        for text, skill in (("Apply at jobs.example.net/apply", ".NET"), ("info@acme.net", ".NET"),
                            ("a candidate who excels", "Excel"), ("reacts quickly", "React")):
            self.assertFalse(mentions(text, skill), text)
        for text, skill in (("C# and .NET", ".NET"), ("ADO.NET", ".NET"), ("microservices", "Microservice"),
                            ("data pipelines", "Data pipeline"), ("Python3.11", "Python")):
            self.assertTrue(mentions(text, skill), text)
        for skill in ("REST API", "HTML", "CSS", ".NET"):
            self.assertTrue(mentions("Build REST APIs with HTML5, CSS3 and ASP.NET Core", skill), skill)
        for text, skill in (("its team", "IT"), ("Rs 500", "R"), ("High standards", "RDS"), ("JavaScript", "Java"), ("C++", "C"), ("Good", "Go")):
            self.assertFalse(mentions(text, skill), skill)

    def test_invalid_profile(self):
        with self.assertRaises(ValueError):
            profile(["  "], [], [], ["lever:sample:Sample"], [])
        with self.assertRaises(ValueError):
            profile(["Engineer"], [], [], ["lever:../bad:Sample"], [])


    def test_budget_counts_pagination_details_and_later_sources(self):
        db, cipher = connect(":memory:"), Fernet(Fernet.generate_key())
        self.addCleanup(db.close)
        config = profile(["Engineer"], [], [], ["smartrecruiters:sample:Sample", "lever:other:Other"], [])
        page = {"content": [{"id": "one", "name": "Engineer"}, {"id": "two", "name": "Engineer"}],
                "totalFound": 2}
        detail = {"id": "one", "name": "Engineer", "postingUrl": "https://jobs.smartrecruiters.com/sample/one",
                  "active": True, "location": {"city": "London"}}
        with patch("job_providers.request_data", side_effect=[page, detail]) as mock:
            report = search(db, cipher, config, max_lookups=2)
        self.assertEqual(mock.call_count, 2)
        self.assertEqual(report["budget"], {"limit": 2, "used": 2, "exhausted": True})
        self.assertEqual([source["status"] for source in report["coverage"]],
                         ["Partial (lookup budget)", "Not checked (lookup budget)"])
        self.assertEqual(report["counts"], {"New match": 1})
        self.assertEqual(report["assessment_counts"], {"HOLD": 1})
        self.assertEqual(report["gap"], 10)
        self.assertGreaterEqual(report["duration_seconds"], 0)

    def test_retry_counts_and_denied_access(self):
        db, cipher = connect(":memory:"), Fernet(Fernet.generate_key())
        self.addCleanup(db.close)
        config = profile(["Engineer"], [], [], ["lever:retry:Retry", "lever:denied:Denied"], [])
        transient = HTTPError("https://api.lever.co", 503, "Unavailable", {"Retry-After": "0"}, None)
        denied = HTTPError("https://api.lever.co", 403, "Forbidden", {}, None)
        # Sources are checked in parallel, so answer by address and not by call order.
        answers = {"retry": [transient, []], "denied": [denied]}

        def respond(url, **_):
            answer = answers[url.split("/postings/")[1].split("?")[0]].pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        with patch("job_providers.request_data", side_effect=respond) as mock, patch("job_providers.time.sleep"):
            report = search(db, cipher, config, max_lookups=4)
        self.assertEqual(mock.call_count, 3)
        self.assertEqual(report["budget"]["used"], 3)
        self.assertEqual([source["lookups"] for source in report["coverage"]], [2, 1])
        self.assertEqual([source["status"] for source in report["coverage"]], ["Checked", "HTTP 403"])

    def test_review_first_qualification_reserve_and_invalidation(self):
        db, cipher = connect(":memory:"), Fernet(Fernet.generate_key())
        self.addCleanup(db.close)
        config = profile(["Engineer"], [], ["Python"], ["greenhouse:sample:Sample"], [])
        item = {"id": 1, "title": "Engineer", "location": {"name": "London"},
                "absolute_url": "https://example.org/one", "content": "Python"}
        provider = lambda board: {"jobs": [item, {**item, "id": 2, "active": False}]}
        with db:
            save_record(db, cipher, "resume-registry", {"claims": [{"id": "E01", "status": "needs_review"}]})
        initial = search(db, cipher, config, provider)
        self.assertEqual(len(initial["jobs"]), 1)
        job = initial["jobs"][0]
        self.assertEqual(job["assessment"]["verification"]["opening"], "OPEN")
        self.assertEqual(job["assessment"]["decision"], "HOLD")
        with self.assertRaises(ValueError):
            confirm_review(db, cipher, initial["id"], job["id"], snapshot_hash=job["snapshot_hash"],
                           confirmations={}, evidence_note="Candidate attestation")
        with self.assertRaisesRegex(ValueError, "Unknown evidence"):
            confirm_review(db, cipher, initial["id"], job["id"], snapshot_hash=job["snapshot_hash"],
                           confirmations=dict.fromkeys(REVIEW_CHECKS, True), evidence_ids=["E01"])
        confirm_review(db, cipher, initial["id"], job["id"], snapshot_hash=job["snapshot_hash"],
                       confirmations=dict.fromkeys(REVIEW_CHECKS, True), evidence_note="Candidate attestation")
        qualified = search(db, cipher, config, provider)
        self.assertEqual(qualified["new_pursue"], 1)
        self.assertEqual(qualified["gap"], 9)
        self.assertEqual(qualified["jobs"][0]["queue_group"], "New Pursue")
        self.assertEqual(qualified["jobs"][0]["snapshot_hash"], job["snapshot_hash"])
        reserve = search(db, cipher, config, provider)
        self.assertEqual(reserve["reserve_pursue"], 1)
        self.assertEqual(reserve["new_pursue"], 0)
        item["content"] = "Python and Kubernetes"
        changed = search(db, cipher, config, provider)
        self.assertEqual(changed["jobs"][0]["assessment"]["decision"], "HOLD")
        item["content"] = "Python"
        with db:
            save_record(db, cipher, "resume-registry", {"claims": []})
        evidence_changed = search(db, cipher, config, provider)
        self.assertEqual(evidence_changed["jobs"][0]["assessment"]["decision"], "HOLD")

    def test_alias_history_and_run_id_guard(self):
        db, cipher = connect(":memory:"), Fernet(Fernet.generate_key())
        self.addCleanup(db.close)
        config = profile(["Engineer"], [], [], ["greenhouse:sample:Sample"], [])
        item = {"id": 1, "title": "Engineer", "location": {"name": "London"},
                "absolute_url": "https://example.org/first"}
        provider = lambda board: {"jobs": [item, {**item, "absolute_url": "https://example.org/alias"}]}
        with db:
            save_record(db, cipher, "job-status", {"url": "https://example.org/alias", "status": "submitted"})
        def reject(db):
            self.assertTrue(db.in_transaction)
            raise RuntimeError("Lease lost")
        with self.assertRaises(RuntimeError):
            search(db, cipher, config, provider, run_id="fixed", commit_guard=reject)
        self.assertEqual(all_records(db, cipher, "live-search"), [])
        report = search(db, cipher, config, provider, run_id="fixed")
        job = report["jobs"][0]
        self.assertEqual(job["group"], "History")
        self.assertEqual(job["assessment"]["decision"], "SKIP")
        self.assertEqual(job["aliases"], ["https://example.org/first", "https://example.org/alias"])
        repeat = search(db, cipher, config, lambda board: self.fail("Unexpected lookup"), run_id="fixed")
        self.assertEqual(repeat, report)


if __name__ == "__main__":
    unittest.main()
