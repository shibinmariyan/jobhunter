"""Public job discovery interfaces."""
import json
import os
import random
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from xml.etree import ElementTree

ATS = ('greenhouse', 'lever', 'lever-eu', 'ashby', 'smartrecruiters', 'workable')
FEEDS = ('remoteok', 'wwr', 'himalayas', 'adzuna')
MAX_LOOKUPS = 80
# Far above real listings; they bound the matching work an odd or hostile source can cause.
MAX_TITLE, MAX_LOCATION = 500, 5000
LABELS = {'remoteok': 'Remote OK', 'wwr': 'We Work Remotely', 'himalayas': 'Himalayas', 'adzuna': 'Adzuna'}


def title_matches(title, role):
    """Match a role phrase however it is spaced: Full Stack, Full-Stack or Fullstack."""
    letters = re.sub(r'[\s\-‐‑–]+', '', role)
    # Start at a word, or "SRE" is found in "Sales Representative".
    start = r'(?<![^\W_])' if re.match(r'\w', letters) else ''
    # A longer role may continue, as in "ReactJS" or "Team Leader". A short one would also find
    # other words, such as Java in "JavaScript", so it takes only these endings.
    end = r'(?:s|js|lang|\d+)?(?![^\W_])' if len(letters) <= 4 else ''
    pattern = start + r'[\s\-‐‑–]*'.join(map(re.escape, letters)) + end
    return bool(letters and re.search(pattern, title[:MAX_TITLE], re.I))


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request_data(url, xml=False):
    request = Request(url, headers={'User-Agent': 'JobHunter/0.2', 'Accept': 'application/rss+xml' if xml else 'application/json'})
    with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=20) as response:
        payload = response.read(20_000_001)
    if len(payload) > 20_000_000:
        raise ValueError('Response too large')
    if xml:
        if b'<!DOCTYPE' in payload.upper():
            raise ValueError('Unexpected XML document type')
        return ElementTree.fromstring(payload)
    return json.loads(payload)



def endpoint(board):
    provider = board['provider']
    if provider in ATS:
        slug = board['slug']
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,99}', slug):
            raise ValueError('Invalid board slug')
        return {
            'greenhouse': f'https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true',
            'lever': f'https://api.lever.co/v0/postings/{slug}?mode=json',
            'lever-eu': f'https://api.eu.lever.co/v0/postings/{slug}?mode=json',
            'ashby': f'https://api.ashbyhq.com/posting-api/job-board/{slug}',
            'smartrecruiters': f'https://api.smartrecruiters.com/v1/companies/{slug}/postings',
            'workable': f'https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true',
        }[provider]
    return {'remoteok': 'https://remoteok.com/api', 'wwr': 'https://weworkremotely.com/remote-jobs.rss',
            'himalayas': 'https://himalayas.app/jobs/api', 'adzuna': 'https://api.adzuna.com/v1/api/jobs'}[provider]


class BudgetExhausted(Exception):
    pass


class LookupBudget:
    """Count attempted HTTP requests, including timeouts and failed responses."""

    def __init__(self, limit=MAX_LOOKUPS):
        if type(limit) is not int or not 1 <= limit <= MAX_LOOKUPS:
            raise ValueError("Lookup limit must be between 1 and 80")
        self.limit = limit
        self.used = 0

    @property
    def exhausted(self):
        return self.used >= self.limit

    def claim(self):
        if self.exhausted:
            raise BudgetExhausted()
        self.used += 1


def retry_delay(error):
    if isinstance(error, HTTPError):
        if error.code != 429 and not 500 <= error.code <= 599:
            return None
        retry_after = error.headers.get('Retry-After') if error.headers else None
        if retry_after:
            try:
                delay = float(retry_after)
            except ValueError:
                try:
                    date = parsedate_to_datetime(retry_after)
                    if date.tzinfo is None:
                        date = date.replace(tzinfo=timezone.utc)
                    delay = (date - datetime.now(timezone.utc)).total_seconds()
                except (ValueError, TypeError, OverflowError):
                    return None
            # Leave long retry windows for the next scheduled run.
            if not delay <= 5:
                return None
            return max(0, delay)
    elif not isinstance(error, TimeoutError) and not (isinstance(error, URLError)
                                                       and isinstance(error.reason, TimeoutError)):
        return None
    return random.uniform(0.25, 0.75)


def fetch(board):
    provider, url = board['provider'], endpoint(board)
    budget = board.get('_lookup_budget') or LookupBudget()

    def retrieve(target, **options):
        budget.claim()
        try:
            return request_data(target, **options)
        except (HTTPError, URLError, TimeoutError) as error:
            delay = retry_delay(error)
            if delay is None or budget.exhausted:
                raise
            time.sleep(delay)
        budget.claim()
        return request_data(target, **options)

    # Preserve already retrieved pages when a later lookup fails. A first-page
    # failure still reaches the caller so the source can be marked unavailable.
    def page_data(target, items):
        try:
            return retrieve(target), None
        except BudgetExhausted:
            return None, 'lookup budget'
        except (URLError, OSError, ValueError):
            if not items:
                raise
            return None, 'page unavailable'

    if provider == 'wwr':
        root = retrieve(url, xml=True)
        return [{child.tag: child.text or '' for child in item} for item in root.findall('./channel/item')]
    if provider == 'smartrecruiters':
        items, reasons = [], set()
        for page in range(5):
            data, reason = page_data(f'{url}?limit=100&offset={page * 100}', items)
            if reason:
                reasons.add(reason)
                break
            batch = data['content']
            items.extend(batch)
            if len(batch) < 100 or len(items) >= data.get('totalFound', float('inf')):
                break
        else:
            reasons.add('page limit')
        # The detail response identifies the current vacancy and its public URL.
        # Treat unavailable detail results as incomplete coverage.
        if 'roles' in board:
            candidates = [item for item in items if any(title_matches(item.get('name', ''), role)
                                                        for role in board['roles'])]
            if len(candidates) > 40:
                reasons.add('detail limit')
            details = []
            for item in candidates[:40]:
                identifier = str(item['id'])
                if not re.fullmatch(r'[A-Za-z0-9_-]+', identifier):
                    reasons.add('detail unavailable')
                    continue
                try:
                    detail = retrieve(f'{url}/{identifier}')
                    if detail.get('active') is False:
                        continue
                    if detail.get('postingUrl'):
                        details.append(detail)
                    else:
                        reasons.add('detail unavailable')
                except BudgetExhausted:
                    reasons.add('lookup budget')
                    break
                except (OSError, ValueError, KeyError):
                    reasons.add('detail unavailable')
            items = details
        return {'items': items, '_partial': bool(reasons), '_partial_reasons': sorted(reasons)}
    if provider == 'himalayas':
        items = []
        for page in range(3):
            data, reason = page_data(f'{url}?limit=20&offset={page * 20}', items)
            if reason:
                return {'items': items, '_partial': True, '_partial_reasons': [reason]}
            batch = data['jobs']
            items.extend(batch)
            if len(batch) < 20 or len(items) >= data.get('totalCount', float('inf')):
                return {'items': items}
        return {'items': items, '_partial': True, '_partial_reasons': ['page limit']}
    if provider == 'adzuna':
        app_id, app_key = os.getenv('ADZUNA_APP_ID'), os.getenv('ADZUNA_APP_KEY')
        if not app_id or not app_key:
            raise CredentialsRequired()
        region = board['region']
        code = region.get('country_code', '').lower()
        if not re.fullmatch('[a-z]{2}', code) or not region.get('state'):
            raise LocationRequired('Adzuna requires country code and state')
        items, reasons = [], set()
        for role in board['roles'][:10]:
            for page in range(1, 3):
                params = urlencode({'app_id': app_id, 'app_key': app_key, 'what': role,
                                    'where': region['state'], 'results_per_page': 50})
                data, reason = page_data(f'{url}/{code}/search/{page}?{params}', items)
                if reason:
                    reasons.add(reason)
                    return {'items': items, '_partial': True, '_partial_reasons': sorted(reasons)}
                batch = data['results']
                items.extend(batch)
                if len(batch) < 50 or page * 50 >= data.get('count', float('inf')):
                    break
            else:
                reasons.add('page limit')
        if len(board['roles']) > 10:
            reasons.add('role limit')
        return {'items': items, '_partial': bool(reasons), '_partial_reasons': sorted(reasons)}
    return retrieve(url)


class CredentialsRequired(ValueError):
    pass


class LocationRequired(ValueError):
    pass


def joined(values):
    return ', '.join(str(value) for value in values if value)


def address(data):
    data = data.get('postalAddress') or data
    return joined(data.get(key) for key in ('addressLocality', 'addressRegion', 'addressCountry'))


def iso_date(value):
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, timezone.utc).isoformat()
    return value or 'Unknown'


def safe_url(value):
    if isinstance(value, str):
        parsed = urlsplit(value)
        if parsed.scheme == 'https' and parsed.hostname and parsed.username is None and parsed.password is None:
            return value
    return ''


def listing_rows(board, data):
    """Yield provider-specific fields in a shared representation."""
    provider = board['provider']
    if provider == 'greenhouse':
        items = data['jobs']
    elif provider in ('ashby', 'workable'):
        items = data['jobs']
    elif provider in ('smartrecruiters', 'himalayas', 'adzuna'):
        items = data['items']
    else:
        items = data
    if not isinstance(items, list):
        raise ValueError('Unexpected API response')
    for item in items:
        if item.get('active') is False or item.get('isListed') is False:
            continue
        employer = board.get('employer', '')
        location, description, eligibility, posted, salary, remote = '', '', '', 'Unknown', 'Unknown', False
        source_url, apply_url, country_code = '', '', ''
        if provider == 'greenhouse':
            if item.get('internal_job_id', True) is None:
                continue
            title, url = item['title'], item['absolute_url']
            location = (item.get('location') or {}).get('name')
            description = item.get('content')
        elif provider.startswith('lever'):
            title, url = item['text'], item['hostedUrl']
            categories = item.get('categories') or {}
            location = joined([categories.get('location'), *(categories.get('allLocations') or [])])
            description = item.get('descriptionPlain', item.get('description'))
            remote = item.get('workplaceType') == 'remote'
        elif provider == 'ashby':
            if item.get('isListed') is False:
                continue
            title, url = item['title'], item['jobUrl']
            location = joined([item.get('location'), address(item.get('address') or {}),
                               *(joined([loc.get('location'), address(loc.get('address') or {})]) for loc in (item.get('secondaryLocations') or []))])
            description, posted = item.get('descriptionPlain', item.get('descriptionHtml')), item.get('publishedAt')
            remote, apply_url = item.get('isRemote') or item.get('workplaceType') == 'Remote', item.get('applyUrl')
        elif provider == 'smartrecruiters':
            title = item['name']
            url = item.get('postingUrl') or f"https://jobs.smartrecruiters.com/{board['slug']}/{item['id']}"
            loc = item.get('location') or {}
            location = joined(loc.get(key) for key in ('city', 'region', 'country'))
            remote, posted = loc.get('remote', False), item.get('releasedDate')
            country_code = str(loc.get('country') or '').lower()
            sections = (item.get('jobAd') or {}).get('sections') or {}
            description = ' '.join(section.get('text', '') for section in sections.values() if isinstance(section, dict))
            apply_url = item.get('applyUrl')
        elif provider == 'workable':
            title, url = item['title'], item.get('url') or item.get('application_url')
            loc = item.get('location') or {}
            if isinstance(loc, dict):
                location = joined([loc.get('city'), loc.get('region'), loc.get('country'), item.get('city'), item.get('region'), item.get('state'), item.get('country')])
            else:
                location = str(loc)
            description, posted = item.get('description'), item.get('published_on') or item.get('created_at')
            remote = item.get('telecommuting', False)
            apply_url = item.get('application_url')
        elif provider == 'remoteok':
            if 'position' not in item:
                continue
            title, employer, url = item['position'], item['company'], item['url']
            location = eligibility = item.get('location') or 'Unspecified'
            remote, description, posted = True, item.get('description'), item.get('date')
            source_url, apply_url = url, item.get('apply_url')
        elif provider == 'wwr':
            employer, sep, title = item['title'].partition(':')
            if not sep:
                continue
            title, url = title.strip(), item['link']
            location = eligibility = item.get('region') or 'Unspecified'
            remote, description, posted = True, item.get('description'), item.get('pubDate')
            source_url = url
        elif provider == 'himalayas':
            expiry = item.get('expiryDate')
            if isinstance(expiry, (int, float)) and expiry <= datetime.now(timezone.utc).timestamp():
                continue
            title, employer, url = item['title'], item['companyName'], item['guid']
            location = eligibility = joined(item.get('locationRestrictions') or []) or 'Worldwide'
            timezone_restrictions = joined(item.get('timezoneRestrictions') or [])
            if timezone_restrictions:
                eligibility += f' | Timezones: {timezone_restrictions}'
            remote, description, posted = True, item.get('description'), iso_date(item.get('pubDate'))
            source_url, apply_url = url, item.get('applicationLink')
            if item.get('minSalary') or item.get('maxSalary'):
                salary = joined([item.get('currency'), f"{item.get('minSalary') or '?'}–{item.get('maxSalary') or '?'}", item.get('salaryPeriod')])
        else:
            title, employer, url = item['title'], item['company']['display_name'], item['redirect_url']
            location = joined(item.get('location', {}).get('area', []))
            description, posted = item.get('description'), item.get('created')
            source_url, apply_url = 'https://www.adzuna.com/', url
        if not safe_url(url) or not isinstance(title, str):
            continue
        workplace = item.get('workplaceType') or item.get('workplace_type') or item.get('workplace') or ''
        workplace = str(workplace).lower().replace('-', '').replace('_', '').replace(' ', '')
        work_type = {'remote': 'remote', 'hybrid': 'hybrid', 'onsite': 'onsite'}.get(workplace)
        if not work_type:
            if re.search(r'\bhybrid\b', location or '', re.I):
                work_type = 'hybrid'
            elif remote or re.search(r'\bremote\b', location or '', re.I):
                work_type = 'remote'
            elif re.search(r'\bon[- ]?site\b', location or '', re.I):
                work_type = 'onsite'
        employment = item.get('employmentType') or item.get('employment_type') or (item.get('categories') or {}).get('commitment') or item.get('typeOfEmployment') or ''
        if isinstance(employment, dict):
            employment = employment.get('label', '')
        employment = str(employment).lower().replace('-', '').replace('_', '').replace(' ', '')
        employment_type = {'fulltime': 'full_time', 'parttime': 'part_time', 'contract': 'contract',
                           'contractor': 'contract', 'internship': 'internship', 'intern': 'internship'}.get(employment)
        yield {'id': f"{provider}:{board.get('slug', '')}:{item.get('id') or item.get('shortcode') or item.get('guid') or url}",
               'employer': employer, 'title': title[:MAX_TITLE], 'location': str(location or 'Unknown')[:MAX_LOCATION], 'url': url,
               'description': description, 'salary': salary, 'posted': posted or 'Unknown',
               'source_type': 'employer ATS' if provider in ATS else 'job feed',
               'verified_open': provider in ATS and (provider != 'smartrecruiters' or bool(item.get('postingUrl'))),
               'requisition': item.get('requisition_id') or item.get('refNumber') or '',
               'remote': bool(remote), 'eligibility': str(eligibility)[:MAX_LOCATION], 'source': LABELS.get(provider, provider),
               'source_url': safe_url(source_url), 'apply_url': safe_url(apply_url),
               **({'country_code': country_code} if country_code else {}),
               **({'work_type': work_type} if work_type else {}),
               **({'employment_type': employment_type} if employment_type else {})}
