"""Check several job sources at once, with the same results as checking them one by one."""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from job_providers import MAX_LOOKUPS, BudgetExhausted, LookupBudget

MAX_PARALLEL = 8
MAX_PER_PROVIDER = 3  # Stay polite: many boards share one provider's API.


def most_lookups(request):
    """The most HTTP requests fetch() can make for a source, each retried once."""
    pages = {"smartrecruiters": 5 + 40, "himalayas": 3,
             "adzuna": 2 * min(len(request["roles"]), 10)}.get(request["provider"], 1)
    return min(2 * pages, MAX_LOOKUPS)


def fetch_sources(requests, limit, fetch):
    """Yield (result or exception, lookups used) for each request, in the order given.

    Earlier sources keep first claim on the lookup limit. A source starts early only if the
    limit would cover it even after every unfinished source before it used its maximum.
    """
    outcomes, running = {}, {}

    def run(request, budget):
        try:
            return fetch({**request, "_lookup_budget": budget}), budget.used
        except Exception as error:  # Handed to the caller, which decides what each error means.
            return error, budget.used

    def start(pool):
        reserved = 0
        active = {index: request for index, request in running.values()}
        for index, request in enumerate(requests):
            if index in outcomes:
                reserved += outcomes[index][1]
                continue
            most = most_lookups(request)
            if index not in active:
                left = limit - reserved
                if not active and left < 1:
                    outcomes[index] = BudgetExhausted(), 0
                    continue
                if active and left < most:
                    return
                provider = request["provider"]
                if (len(active) < MAX_PARALLEL and
                        sum(other["provider"] == provider for other in active.values()) < MAX_PER_PROVIDER):
                    running[pool.submit(run, request, LookupBudget(min(left, most)))] = index, request
                    active[index] = request
            reserved += most

    with ThreadPoolExecutor(MAX_PARALLEL) as pool:
        for index in range(len(requests)):
            while index not in outcomes:
                start(pool)
                if index in outcomes:
                    break
                for future in wait(running, return_when=FIRST_COMPLETED).done:
                    outcomes[running.pop(future)[0]] = future.result()
            result, used = outcomes[index]
            outcomes[index] = None, used  # Release large responses once they are handled.
            yield result, used
