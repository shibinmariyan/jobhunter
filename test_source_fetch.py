import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import job_providers
from job_providers import BudgetExhausted, LookupBudget
from source_fetch import MAX_PARALLEL, MAX_PER_PROVIDER, fetch_sources, most_lookups


def request(provider, slug="x", roles=("Engineer",)):
    return {"provider": provider, "slug": slug, "roles": list(roles),
            "region": {"country_code": "in", "state": "Kerala"}}


def one_by_one(requests, limit, fetch):
    budget, results = LookupBudget(limit), []
    for item in requests:
        before = budget.used
        try:
            if budget.exhausted:
                raise BudgetExhausted()
            result = fetch({**item, "_lookup_budget": budget})
        except Exception as error:
            result = error
        results.append((result, budget.used - before))
    return results


class SourceFetchTests(unittest.TestCase):
    def test_same_results_as_one_by_one_for_every_limit(self):
        # Lookups wanted by each source; the first finishes last.
        wanted = {"a": 1, "b": 2, "c": 30, "d": 1, "e": 2, "f": 6}
        requests = [request("lever", "a"), request("ashby", "b"), request("smartrecruiters", "c"),
                    request("lever", "d"), request("workable", "e"), request("himalayas", "f")]

        def fetch(item):
            if item["slug"] == "a":
                time.sleep(.002)
            done = 0
            try:
                for _ in range(wanted[item["slug"]]):
                    item["_lookup_budget"].claim()
                    done += 1
            except BudgetExhausted:
                if not done:
                    raise
            if item["slug"] == "d":
                raise ValueError("unavailable")
            return item["slug"], done

        def comparable(results):
            return [(type(r).__name__ if isinstance(r, Exception) else r, used) for r, used in results]

        for limit in range(1, 81):
            self.assertEqual(comparable(fetch_sources(requests, limit, fetch)),
                             comparable(one_by_one(requests, limit, fetch)), limit)

    def test_runs_in_parallel_within_limits_and_keeps_order(self):
        lock, now, peak, per_provider = threading.Lock(), [], [], []

        def fetch(item):
            with lock:
                now.append(item["provider"])
                peak.append(len(now))
                per_provider.append(now.count(item["provider"]))
            time.sleep(.02)
            with lock:
                now.remove(item["provider"])
            return item["slug"]

        requests = [request(provider, f"{provider}{i}") for i in range(4)
                    for provider in ("lever", "ashby", "greenhouse", "workable")]
        self.assertEqual([result for result, _ in fetch_sources(requests, 80, fetch)], [r["slug"] for r in requests])
        self.assertEqual(max(peak), MAX_PARALLEL)
        self.assertLessEqual(max(per_provider), MAX_PER_PROVIDER)

    def test_most_lookups_matches_what_fetch_can_use(self):
        roles = [f"Engineer {i}" for i in range(12)]
        pages = {"smartrecruiters": {"content": [{"id": str(i), "name": roles[0]} for i in range(100)]},
                 "himalayas": {"jobs": [{}] * 20}, "adzuna": {"results": [{}] * 50}}
        for provider in ("lever", "himalayas", "adzuna", "smartrecruiters"):
            failed = set()

            def respond(url, **_):
                if url not in failed:
                    failed.add(url)
                    raise HTTPError(url, 503, "Unavailable", {}, None)
                failed.discard(url)
                return {"postingUrl": "https://example.org"} if "/postings/" in url and provider == "smartrecruiters" \
                    else pages.get(provider, [])

            budget = LookupBudget()
            with patch("job_providers.request_data", side_effect=respond), patch("job_providers.time.sleep"), \
                    patch.dict("os.environ", {"ADZUNA_APP_ID": "x", "ADZUNA_APP_KEY": "x"}):
                item = request(provider, roles=roles)
                job_providers.fetch({**item, "_lookup_budget": budget})
            self.assertEqual(budget.used, most_lookups(item), provider)


if __name__ == "__main__":
    unittest.main()
