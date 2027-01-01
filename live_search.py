"""Read-only discovery against explicitly configured public ATS boards."""
import json
import re
import socket
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import escape, unescape
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError

from career_import import latest, history_match
from job_providers import (ATS, FEEDS, LABELS, MAX_LOOKUPS, BudgetExhausted, CredentialsRequired,
                           LocationRequired, LookupBudget, endpoint, fetch, listing_rows, title_matches)
from resume_location import countries
from xml.etree.ElementTree import ParseError
from source_fetch import fetch_sources
from sources import canonical, digest, now

TARGET_NEW_PURSUE = 10
US_STATES = frozenset("""al ak az ar ca co ct de dc fl ga hi id il in ia ks ky la me md ma mi mn ms mo mt ne nv nh nj nm
    ny nc nd oh ok or pa ri sc sd tn tx ut vt va wa wv wi wy alabama alaska arizona arkansas california colorado
    connecticut delaware florida hawaii idaho illinois indiana iowa kansas kentucky louisiana maine maryland
    massachusetts michigan minnesota mississippi missouri montana nebraska nevada ohio oklahoma oregon pennsylvania
    tennessee texas utah vermont virginia washington wisconsin wyoming""".split()) | {
    "new hampshire", "new jersey", "new mexico", "new york", "north carolina", "north dakota", "rhode island",
    "south carolina", "south dakota", "west virginia"}
# US towns that share a country's name. Other countries may be listed before a state: "Remote, Canada, Texas".
US_TOWNS = frozenset(("angola", "cuba", "greece", "jamaica", "jordan", "lebanon", "malta", "mexico", "palestine", "peru"))
REVIEW_CHECKS = frozenset({"employer_identity", "technical_fit", "practical_fit",
                           "work_authorization", "risk_reviewed"})
EVIDENCE_KINDS = ("resume", "resume-registry", "career-bank", "evidence",
                  "engineering", "architecture", "applied-ai")
SPONSORSHIP = frozenset({"sponsorship_required", "sponsorship_preferred"})
BOARD_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}")


class TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


class SourcesUnreachable(Exception):
    """No job source could be contacted, which usually means this computer is offline."""


def plain_text(value):
    parser = TextExtractor()
    parser.feed(unescape(str(value or "")))
    return " ".join(" ".join(parser.parts).split())


def parse_board(value):
    pieces = value.split(":", 2)
    if len(pieces) != 3:
        raise ValueError("Board format is provider:slug:employer")
    provider, slug, employer = pieces
    if provider not in ATS or not BOARD_PATTERN.fullmatch(slug):
        raise ValueError("Invalid board provider or slug")
    if not employer.strip():
        raise ValueError("Employer name required")
    return {"provider": provider, "slug": slug, "employer": employer.strip()}


def profile(roles, locations, skills, boards, exclusions, *, region=None, feeds=(), include_remote=False):
    roles, locations, skills, exclusions = ([term.strip() for term in values if term.strip()]
                                             for values in (roles, locations, skills, exclusions))
    if not roles or not (boards or feeds) or len(boards) + len(feeds) > MAX_LOOKUPS:
        raise ValueError("Specify at least one role and one source")
    if any(len(role) > 120 for role in roles):
        raise ValueError("Job titles must be at most 120 characters")
    if any(feed not in FEEDS for feed in feeds) or len(set(feeds)) != len(feeds):
        raise ValueError("Invalid or duplicate feeds")
    region = region or {}
    if region.get("country_code") and not re.fullmatch(r"[a-zA-Z]{2}", region["country_code"]):
        raise ValueError("Country code must contain two letters")
    parsed = [parse_board(board) for board in boards]
    if len({(b["provider"], b["slug"].casefold()) for b in parsed}) != len(parsed):
        raise ValueError("Duplicate boards")
    return {"roles": roles, "locations": locations, "skills": skills,
            "boards": parsed, "excluded_employers": exclusions, "region": region,
            "feeds": list(feeds), "include_remote": include_remote}


def normalize(board, data):
    for job in listing_rows(board, data):
        job["url"] = canonical(job["url"])
        job["description"] = plain_text(job["description"])
        yield job


def location_matches(job, config):
    region = config.get("region") or {}
    explicit = config["locations"]
    location = job["location"]
    if not region and "work_types" not in config:
        return not explicit or location == "Unknown" or any(contains(location, term) for term in explicit)
    remote = job.get("work_type") == "remote" if job.get("work_type") else (job.get("remote") or bool(re.search(r"\bremote\b", location, re.I)))
    if remote:
        if not config.get("include_remote"):
            return False
        eligibility = job.get("eligibility", "")
        if not eligibility or not region:
            return True
        if any(contains(eligibility, word) for word in ("worldwide", "anywhere in the world", "unspecified", "global")):
            return True
        terms = [region.get(key) for key in ("country", "state", "city")]
        code = region.get("country_code", "").upper()
        if code and re.search(r"(?<!\w)" + re.escape(code) + r"(?!\w)", eligibility):
            return True
        return any(re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", eligibility, re.I)
                   for term in terms if term)
    if config.get("all_locations"):
        return True
    terms = list(explicit)
    if "work_types" not in config:
        terms += [region.get("state"), region.get("city")]
        if not any(terms):
            terms = [region.get("country"), region.get("country_code")]
    elif config.get("include_current_region", True):
        current = [region.get("state"), region.get("city")]
        terms += current if any(current) else [region.get("country"), region.get("country_code")]
    if "work_types" in config and location == "Unknown":
        return True
    return any(re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", location, re.I)
               for term in terms if term)


def contains(text, term):
    return term.casefold() in text.casefold()


def mentions(text, term):
    """Match a whole term, so RDS is not found in "standards" or C in "C++"."""
    start = r"(?<![\w+#])"
    if not re.match(r"\w", term):
        # ".NET" follows a letter in "ASP.NET", but also in "example.net".
        start = r"(?:(?<!\w)|(?<=\bASP)|(?<=\bADO)|(?<=\bVB))"
    word, end = term.split()[-1], ""
    if len(term) > 2 and word[-1].isalpha():
        # Listings also write "HTML5" and "APIs". A plural of a short word is often a verb: "excels", "reacts".
        plural = "s|" if word.isupper() or word != term or len(word) > 7 else ""
        end = rf"(?:{plural}\d+(?:\.\d+)*)?"
    return bool(re.search(start + re.escape(term) + end + r"(?![\w+#])", text, re.I))


def job_countries(job):
    """Return {code: name} for countries the listing names outright; never guess from a city or state."""
    names = {code: name for name, code in countries().values()}
    if job.get("country_code") in names:
        return {job["country_code"]: names[job["country_code"]]}
    found = {}
    for place in re.split(r"[;/|()•·]|\s[-–—]\s", job.get("location", "") + ";" + job.get("eligibility", "")):
        parts = [without(r"remote|hybrid|on-?site|only|anywhere", part) for part in place.split(",")]
        for part, following in zip(parts, parts[1:] + [""]):
            # "NH 03766" and "NH or remote" are still New Hampshire, and "IN" is Indiana.
            state = re.sub(r"\s+(?:\d{5}(?:-\d{4})?|or|(?:or|and)\s.*)$", "", following) in US_STATES
            part = without(r"within|based in|in", part)
            # "Trinidad and Tobago" is one country, "US or Canada" is two.
            whole = country_named(part)
            for name, code in filter(None, [whole] if whole else map(country_named, re.split(r"\s+(?:or|and)\s+|\s*&\s*", part))):
                # Lebanon, NH is a US town. "Malta, MT" repeats the country's own code.
                if part not in US_TOWNS or not state or following == code:
                    found[code] = name
    return found


def without(words, text):
    return " ".join(re.sub(rf"\b(?:{words})\b", " ", text, flags=re.I).split()).strip(" .-–—:").casefold()


def country_named(text):
    """Return (name, code) when the whole text is a country's name."""
    text = re.sub(r"^the\s+", "", text).replace(" and ", " & ")
    # Georgia may be the US state.
    return None if text == "georgia" else countries().get(text) or countries().get(text.replace(".", ""))


def visa_questions(job, config):
    """Ask about sponsorship only where the candidate needs it, by the listing's country."""
    visas = {entry["country_code"]: entry for entry in config.get("visas", [])}
    elsewhere = config.get("visa_option") in SPONSORSHIP
    found = job_countries(job) if visas else {}
    if not found:
        needed = [entry["country"] for entry in visas.values() if entry["status"] in SPONSORSHIP]
        if elsewhere:
            return ["Does the employer offer the visa sponsorship specified in your profile?"]
        if needed:
            return [f"The listing does not name its country. If it is {' or '.join(needed)}, "
                    "does the employer offer visa sponsorship?"]
        return []
    questions = []
    for code, name in found.items():
        entry = visas.get(code)
        if entry["status"] in SPONSORSHIP if entry else elsewhere:
            kind = f" ({entry['visa_type']})" if entry and entry["visa_type"] else ""
            questions.append(f"Does the employer offer visa sponsorship for {name}{kind}?")
    return questions


def save_record(db, cipher, kind, payload):
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
    db.execute("INSERT OR IGNORE INTO source VALUES(?,?,?,?,?)",
               (str(uuid.uuid4()), kind, digest(raw), cipher.encrypt(raw), now()))


def all_records(db, cipher, kind):
    return [json.loads(cipher.decrypt(blob)) for blob, in
            db.execute("SELECT payload FROM source WHERE kind=? ORDER BY rowid", (kind,))]


def freshness(posted):
    """Classify advertised posting dates without treating unknown as recent."""
    try:
        date = datetime.fromisoformat(posted.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        try:
            date = parsedate_to_datetime(posted)
        except (ValueError, TypeError, OverflowError):
            return "Unknown"
    if date.tzinfo is None:
        date = date.replace(tzinfo=timezone.utc)
    age = (datetime.now(timezone.utc).date() - date.date()).days
    if age < 0:
        return "Unknown"
    if age <= 7:
        return "Last 7 days"
    if age <= 30:
        return "Last 30 days"
    return "Older than 30 days"


def assess(job, config, checked_at, review=None):
    """Conservative assessment of facts from a listing and candidate preferences."""
    official = job.get("verified_open", False)
    verification = {
        "opening": "OPEN" if official else "UNKNOWN",
        "checked_at": checked_at,
        "basis": "Current public ATS response" if official else "Feed listing; verify with employer",
        "source": job["url"],
    }
    questions = []
    if job["group"] == "History":
        decision = "SKIP"
        reasons = ["Already represented in application history; review existing status"]
    else:
        decision = "HOLD"
        reasons = []
        if not official:
            reasons.append("Official opening has not been verified")
            questions.append("Is the vacancy still listed on the employer's official career site?")
        reasons.append("Employer identity and candidate eligibility require review")
        questions.extend(["Which legal entity employs this role, and is the candidate's work location eligible?",
                          "Can the candidate document the role's essential requirements and practical constraints?"])
    if decision == "HOLD":
        if config.get("work_types") and not job.get("work_type"):
            questions.append("Does the work arrangement match your profile?")
        if config.get("employment_types") and not job.get("employment_type"):
            questions.append("Does the employment type match your profile?")
        if config.get("expected_ctc") is not None:
            questions.append(f"Does compensation meet your annual CTC target of {config['expected_ctc']:,.2f} {config['currency']}?")
        questions.extend(visa_questions(job, config))
    employer = {
        "identity": "Uncorroborated",
        "classification": "Unknown",
        "stability": "Unknown",
        "signals": [],
    }
    description = job.get("description", "")
    for phrase in ("upfront fee", "pay a fee", "unpaid trial", "deferred pay"):
        if contains(description, phrase):
            employer["signals"].append({"phrase": phrase, "source": job["url"],
                                        "confidence": "Text match requiring context review"})
    if employer["signals"] and decision == "HOLD":
        reasons.append("Potential payment or work-condition signal in posting")
        questions.append("Does the employer require a fee, unpaid work or deferred payment?")
    technical = [{"keyword": skill,
                  "posting": "mentioned" if skill in job["matched_skills"] else "not shown",
                  "candidate_evidence": "unconfirmed"}
                 for skill in config["skills"]]
    if review and official and decision == "HOLD":
        decision = "PURSUE"
        reasons = ["Candidate confirmed essential criteria, eligibility and employer review for this snapshot"]
        questions = []
        employer["identity"] = "Candidate confirmed"
    return {
        "verification": verification,
        "decision": decision,
        "reasons": reasons,
        "resolving_questions": questions,
        "technical": technical,
        "practical": {"location_preference": "matched" if job["location"] != "Unknown" else "unknown",
                      "work_authorization": "candidate confirmed" if decision == "PURSUE" else "unknown",
                      "practical_fit": "candidate confirmed" if decision == "PURSUE" else "unknown",
                      "notice": "unknown",
                      "compensation": job["salary"]},
        "employer": employer,
        "candidate_review": {"review_id": review["id"], "evidence_ids": review["evidence_ids"],
                             "reviewed_at": review["created"]} if decision == "PURSUE" else None,
    }


def stable_hash(value):
    return digest(json.dumps(value, ensure_ascii=False, sort_keys=True).encode())


def evidence_version(db):
    placeholders = ", ".join("?" for _ in EVIDENCE_KINDS)
    rows = db.execute(f"SELECT kind,digest FROM source WHERE kind IN ({placeholders}) ORDER BY rowid",
                      EVIDENCE_KINDS).fetchall()
    return stable_hash(rows)


def review_key(record):
    return record["snapshot_hash"], record["profile_hash"], record["evidence_version"]


def confirm_review(db, cipher, run_id, job_id, *, snapshot_hash, confirmations,
                   evidence_ids=(), evidence_note=""):
    """Record explicit local candidate review, reusable on an unchanged, reverified vacancy.

    Evidence is either cited from the imported registry/bank or an explicit local
    candidate attestation. This does not contact an employer or change application status.
    """
    if set(confirmations) != REVIEW_CHECKS or any(value is not True for value in confirmations.values()):
        raise ValueError("Confirm every required candidate review check")
    if not isinstance(evidence_note, str) or len(evidence_note) > 10000:
        raise ValueError("Invalid review evidence note")
    if isinstance(evidence_ids, str):
        raise ValueError("Invalid evidence IDs")
    evidence_ids = tuple(evidence_ids)
    if any(not isinstance(item, str) or not item.strip() for item in evidence_ids):
        raise ValueError("Invalid evidence IDs")
    if not evidence_ids and not evidence_note.strip():
        raise ValueError("Review requires cited evidence or candidate attestation")
    with db:
        db.execute("BEGIN IMMEDIATE")
        report = next((run for run in all_records(db, cipher, "live-search") if run["id"] == run_id), None)
        if not report:
            raise ValueError("Unknown search report")
        job = next((job for job in report["jobs"] if job["id"] == job_id), None)
        if not job or job.get("snapshot_hash") != snapshot_hash:
            raise ValueError("Unknown or changed job snapshot")
        assessment = job.get("assessment") or {}
        if job["group"] == "History" or assessment.get("verification", {}).get("opening") != "OPEN":
            raise ValueError("Review requires an ATS-verified opening outside application history")
        if report.get("evidence_version") != evidence_version(db):
            raise ValueError("Evidence changed; search again before reviewing")
        registry = latest(db, cipher, "resume-registry") or {}
        bank = latest(db, cipher, "career-bank") or {}
        allowed_ids = {claim.get("id") for claim in registry.get("claims", []) if claim.get("status") != "needs_review"}
        allowed_ids.update(claim.get("ID") for claim in bank.get("claims", []))
        if any(item not in allowed_ids for item in evidence_ids):
            raise ValueError("Unknown evidence ID")
        manual = {event["url"] for event in all_records(db, cipher, "job-status")}
        events = [json.loads(cipher.decrypt(blob)) for blob, in db.execute("SELECT payload FROM event")]
        manual.update(event[2] for event in events)
        legacy = latest(db, cipher, "career-tracker") or {"jobs": []}
        if any(url in manual for url in job["aliases"]) or history_status(legacy, {}, job):
            raise ValueError("Job has a recorded application status")
        review = {"id": str(uuid.uuid4()), "created": now(), "run_id": run_id,
                  "job_id": job_id, "snapshot_hash": snapshot_hash,
                  "profile_hash": report["profile_hash"], "evidence_version": report["evidence_version"],
                  "confirmations": dict(confirmations), "evidence_ids": sorted(set(evidence_ids)),
                  "evidence_note": evidence_note.strip()}
        save_record(db, cipher, "job-review", review)
    return review


def history_status(legacy, manual_history, job):
    statuses = [manual_history[url] for url in job["aliases"] if url in manual_history]
    previous = [entry for url in job["aliases"]
                for entry in history_match(legacy, job["employer"], url, job["title"])]
    if statuses:
        return statuses[0]
    exact = next((entry for entry in previous if entry["canonical_url"] in job["aliases"]), None)
    if exact:
        return exact["legacy_status"]
    if previous:
        return "Possible history match; review"
    return None


def requisition_keys(job):
    if "requisition_keys" in job:
        return [tuple(key) for key in job["requisition_keys"]]
    requisition = str(job.get("requisition") or "").strip()
    if job.get("verified_open") and requisition:
        return [(job["employer"].strip().casefold(), requisition.casefold())]
    return []


def search(db, cipher, config, provider_fetch=fetch, *, run_id=None, max_lookups=MAX_LOOKUPS, commit_guard=None, target_new_pursue=TARGET_NEW_PURSUE, discovery_only=False):
    if not isinstance(target_new_pursue, int) or not 1 <= target_new_pursue <= 50:
        raise ValueError("Choose a target from 1 to 50 jobs")
    started = time.monotonic()
    coverage, matches, by_url, by_id, by_requisition = [], [], {}, {}, {}
    budget = LookupBudget(max_lookups)
    if run_id:
        existing = next((run for run in all_records(db, cipher, "live-search") if run["id"] == run_id), None)
        if existing:
            return existing
    exclusions = {name.casefold() for name in config["excluded_employers"]}
    boards = config["boards"] + [{"provider": feed, "slug": "", "employer": LABELS[feed],
                                  "region": config.get("region", {}), "roles": config["roles"]}
                                 for feed in config.get("feeds", [])]
    checked_at, unreachable = now(), 0
    # Injected fixture adapters stand in for one provider lookup and run one by one.
    fetched = None
    if provider_fetch is fetch:
        fetched = fetch_sources([{**board, "roles": config["roles"]} for board in boards
                                 if board["employer"].casefold() not in exclusions], max_lookups, fetch)
    for board in boards:
        source = {"board": board["employer"], "provider": board["provider"],
                  "status": "Checked", "count": 0, "lookups": 0, "matches": 0}
        coverage.append(source)
        if board["employer"].casefold() in exclusions:
            source["status"] = "Excluded"
            continue
        before = budget.used
        try:
            if fetched:
                data, used = next(fetched)
                budget.used += used
                if isinstance(data, Exception):
                    raise data
            else:
                budget.claim()
                data = provider_fetch({**board, "roles": config["roles"]})
            jobs = list(normalize(board, data))
        except CredentialsRequired:
            source["status"] = "Credentials required"
            continue
        except LocationRequired:
            source["status"] = "Location required"
            continue
        except BudgetExhausted:
            source["status"] = "Not checked (lookup budget)"
            continue
        except HTTPError as error:
            source["status"] = f"HTTP {error.code}"
            continue
        except (URLError, socket.timeout, ValueError, KeyError, TypeError, AttributeError, OSError, ParseError) as error:
            source["status"] = "Unavailable"
            unreachable += isinstance(error, OSError)
            continue
        finally:
            source["lookups"] = budget.used - before
        if isinstance(data, dict) and data.get("_partial"):
            source["status"] = "Partial (" + ", ".join(data.get("_partial_reasons") or ["page limit"]) + ")"
        source["count"] = len(jobs)
        for job in jobs:
            if not any(title_matches(job["title"], term) for term in config["roles"]):
                continue
            if job["employer"].casefold() in exclusions or not location_matches(job, config):
                continue
            if any(config.get(preference) and job.get(field) and job[field] not in config[preference]
                   for field, preference in (("work_type", "work_types"), ("employment_type", "employment_types"))):
                continue
            source["matches"] += 1
            keys = requisition_keys(job)
            same = by_url.get(job["url"]) or by_id.get(job["id"]) or next(
                (by_requisition[key] for key in keys if key in by_requisition), None)
            if same:
                if job["url"] not in same["aliases"]:
                    same["aliases"].append(job["url"])
                if job["id"] not in same["identities"]:
                    same["identities"].append(job["id"])
                by_url[job["url"]] = by_id[job["id"]] = same
                for key in keys:
                    if list(key) not in same["requisition_keys"]:
                        same["requisition_keys"].append(list(key))
                    by_requisition[key] = same
                continue
            # The location already holds the country code; leaving it out keeps earlier reviews valid.
            job["snapshot_hash"] = stable_hash({key: value for key, value in job.items() if key != "country_code"})
            job["aliases"] = [job["url"]]
            job["identities"] = [job["id"]]
            job["requisition_keys"] = [list(key) for key in keys]
            by_url[job["url"]] = by_id[job["id"]] = job
            for key in keys:
                by_requisition[key] = job
            matches.append(job)
    skipped = {"Excluded", "Credentials required", "Location required", "Not checked (lookup budget)"}
    if discovery_only and unreachable and unreachable == sum(source["status"] not in skipped for source in coverage):
        # An empty report would replace the last results.
        raise SourcesUnreachable("Could not reach any job source.")
    with db:
        db.execute("BEGIN IMMEDIATE")
        if commit_guard:
            commit_guard(db)
        if run_id:
            existing = next((run for run in all_records(db, cipher, "live-search") if run["id"] == run_id), None)
            if existing:
                return existing
        profile_hash, evidence_hash = stable_hash(config), evidence_version(db)
        reviews = {} if discovery_only else {review_key(record): record for record in all_records(db, cipher, "job-review")}
        legacy = {} if discovery_only else (latest(db, cipher, "career-tracker") or {"jobs": []})
        prior = all_records(db, cipher, "live-search")
        known = {identity for run in prior for job in run["jobs"]
                 for identity in job.get("identities", [job["id"]])}
        known_urls = {url for run in prior for job in run["jobs"]
                      for url in job.get("aliases", [job["url"]])}
        known_requisitions = {key for run in prior for job in run["jobs"] for key in requisition_keys(job)}
        prior_pursue_ids = {identity for run in prior for job in run["jobs"]
                            if job.get("assessment", {}).get("decision") == "PURSUE"
                            for identity in job.get("identities", [job["id"]])}
        prior_pursue_urls = {url for run in prior for job in run["jobs"]
                             if job.get("assessment", {}).get("decision") == "PURSUE"
                             for url in job.get("aliases", [job["url"]])}
        prior_pursue_requisitions = {key for run in prior for job in run["jobs"]
                                     if job.get("assessment", {}).get("decision") == "PURSUE"
                                     for key in requisition_keys(job)}
        manual_history = {}
        if not discovery_only:
            manual_history = {e["url"]: e["status"] for e in all_records(db, cipher, "job-status")}
            old_events = [json.loads(cipher.decrypt(blob)) for blob, in db.execute("SELECT payload FROM event")]
            manual_history.update({row[2]: row[3] for row in old_events if row[2] not in manual_history})
        for job in matches:
            status = None if discovery_only else history_status(legacy, manual_history, job)
            if status:
                job["group"], job["status"] = "History", status
            elif (any(identity in known for identity in job["identities"])
                  or any(url in known_urls for url in job["aliases"])
                  or any(key in known_requisitions for key in requisition_keys(job))):
                job["group"], job["status"] = "Previously seen", "Review"
            else:
                job["group"], job["status"] = "New match", "Review"
            job["matched_skills"] = [skill for skill in config["skills"] if mentions(job["description"], skill)]
            job["freshness"] = freshness(job["posted"])
            review = None if discovery_only else reviews.get((job["snapshot_hash"], profile_hash, evidence_hash))
            job["assessment"] = assess(job, config, checked_at, review)
            if discovery_only:
                job.pop("status")
                job["assessment"].pop("decision")
                job["assessment"].pop("candidate_review")
                job.pop("description")
                continue
            decision = job["assessment"]["decision"]
            if decision == "PURSUE":
                prior_qualified = (any(identity in prior_pursue_ids for identity in job["identities"])
                                   or any(url in prior_pursue_urls for url in job["aliases"])
                                   or any(key in prior_pursue_requisitions for key in requisition_keys(job)))
                job["queue_group"] = "Reserve" if prior_qualified else "New Pursue"
            else:
                job["queue_group"] = "History" if job["group"] == "History" else "Hold"
            job.pop("description")
        freshness_order = {"Last 7 days": 0, "Last 30 days": 1, "Unknown": 2, "Older than 30 days": 3}
        matches.sort(key=lambda job: freshness_order[job["freshness"]])
        new_pursue = sum(job.get("queue_group") == "New Pursue" for job in matches)
        reserve_pursue = sum(job.get("queue_group") == "Reserve" for job in matches)
        report = {"id": run_id or str(uuid.uuid4()), "created": now(), "coverage": coverage,
                  "duration_seconds": round(time.monotonic() - started, 3),
                  "profile_hash": profile_hash, "evidence_version": evidence_hash,
                  "jobs": matches, "region": config.get("region", {}),
                  "counts": dict(Counter(j["group"] for j in matches)),
                  "budget": {"limit": budget.limit, "used": budget.used, "exhausted": budget.exhausted},
                  }
        if discovery_only:
            report["discovery_only"] = True
            report["target"] = target_new_pursue
            report["new_matches"] = report["counts"].get("New match", 0)
            report["gap"] = max(0, target_new_pursue - report["new_matches"])
        else:
            report.update(assessment_counts=dict(Counter(j["assessment"]["decision"] for j in matches)),
                          target_new_pursue=target_new_pursue, new_pursue=new_pursue,
                          reserve_pursue=reserve_pursue, gap=max(0, target_new_pursue - new_pursue))
        save_record(db, cipher, "live-search", report)
    return report


def dashboard(report, path):
    safe = lambda value: escape(str(value), quote=True)
    sections = []
    discovery = report.get("discovery_only", False)
    for group in (("New match", "Previously seen") if discovery else ("New match", "Previously seen", "History")):
        rows = []
        for job in report["jobs"]:
            if job["group"] != group:
                continue
            skills = ", ".join(job["matched_skills"]) or "None identified"
            assessment = job.get("assessment") or {}
            verification = assessment.get("verification") or {}
            review = ""
            if assessment and discovery:
                questions = assessment.get("resolving_questions", [])
                review = f'<p>Opening: {safe(verification.get("opening", "UNKNOWN"))}</p>'
                if questions:
                    review += "<ul>" + "".join(f"<li>{safe(question)}</li>" for question in questions) + "</ul>"
            elif assessment:
                review = (f'<p><strong>{safe(job.get("queue_group") or assessment["decision"])}</strong> · Opening: {safe(verification["opening"])}'
                          f' · {safe(verification["basis"])}</p>'
                          f'<p>{safe("; ".join(assessment["reasons"]))}</p>')
                questions = assessment.get("resolving_questions", [])
                if questions:
                    review += "<ul>" + "".join(f"<li>{safe(question)}</li>" for question in questions) + "</ul>"
                if assessment["decision"] == "HOLD" and verification["opening"] == "OPEN" and job.get("snapshot_hash"):
                    review += (f'<details><summary>Local review identifiers</summary><p>Run ID: <code>{safe(report["id"])}</code></p>'
                               f'<p>Job ID: <code>{safe(job["id"])}</code></p>'
                               f'<p>Snapshot hash: <code>{safe(job["snapshot_hash"])}</code></p></details>')
            packet = {} if discovery else (report.get("worker_packets") or {}).get(job["id"]) or {}
            packet_links = ""
            packet_id = packet.get("packet_id", "")
            if packet.get("status") == "DRAFT" and isinstance(packet_id, str) and re.fullmatch(r"[a-f0-9]{64}", packet_id):
                packet_root = f"../packets/{packet_id}"
                packet_links = (f'<p>Draft packet: <a href="{packet_root}/resume.pdf">PDF</a> · '
                                f'<a href="{packet_root}/resume.docx">DOCX</a> · '
                                f'<a href="{packet_root}/review.json">Review</a></p>')
            elif packet.get("status") == "BLOCKED":
                packet_links = "<p>Draft packet blocked; review required.</p>"
            rows.append(f'<article><h3>{safe(job["title"])}</h3><p>{safe(job["employer"])} · {safe(job["location"])}</p>'
                        f'<p>Keywords in description: {safe(skills)}</p><p>Pay: {safe(job["salary"])} · Posted: {safe(job["posted"])} · {safe(job.get("freshness", "Unknown"))}</p>'
                        f'<p>Source: {safe(job.get("source", ""))} · Eligibility: {safe(job.get("eligibility") or "Review listing")}</p>'
                        + review + packet_links +
                        f'<a href="{safe(job.get("apply_url") or job["url"])}" rel="noopener noreferrer">Open listing ↗</a>'
                        + (f' · <a href="{safe(job["source_url"])}" rel="noopener noreferrer">Original source ↗</a>' if job.get("source_url") else "") + "</article>")
        sections.append(f"<h2>{group} ({len(rows)})</h2>" + "".join(rows))
    coverage = "".join(f'<li>{safe(c["board"])} — {safe(c["status"])} ({c["count"]} listings, {c.get("lookups", 0)} lookups)</li>'
                       for c in report["coverage"])
    budget = report.get("budget")
    summary = ""
    if budget and discovery:
        summary = (f'<p>{report["new_matches"]} new matches · Target {report["target"]} · Used {budget["used"]} of {budget["limit"]} external lookups</p>')
    elif budget:
        summary = (f'<p>{report["new_pursue"]} of {report["target_new_pursue"]} qualified new jobs · Gap {report["gap"]}</p>'
                   f'<p>{report.get("reserve_pursue", 0)} reverified reserves · Used {budget["used"]} of {budget["limit"]} external lookups</p>')
    html = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline'">
<title>Job Hunter | Search results</title><style>
*{{box-sizing:border-box}}body{{margin:0;background:#f4f6f8;color:#182d36;font:16px/1.5 system-ui}}
main{{max-width:1000px;margin:auto;padding:24px}}header{{background:#123a42;color:white;border-radius:16px;padding:28px}}
h1,h3,p{{margin:0 0 8px}}h2{{margin-top:32px}}article{{background:white;border:1px solid #dfe5e7;border-radius:12px;padding:20px;margin-bottom:12px}}
a{{color:#006257;font-weight:650}}small{{color:#536a77}}ul{{padding-left:24px}}
</style></head><body><main><header><h1>Job Hunter</h1><p>{report["counts"].get("New match",0)} new matches · {len(report["jobs"])} total</p>
{summary}<p>Location: {safe(", ".join(report.get("region", {}).get(key, "") for key in ("city", "state", "country") if report.get("region", {}).get(key)) or "Configured search terms")}</p><p>Checked {safe(report["created"])} UTC</p><p>Review eligibility, requirements and employer conditions before applying.</p></header>
<h2>Source coverage</h2><ul>{coverage}</ul>{''.join(sections)}</main></body></html>"""
    path.write_text(html, encoding="utf-8")
