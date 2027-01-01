"""Extract candidate-reported location from résumé contact headers, locally."""
import re
from functools import lru_cache

from babel import Locale

FIELDS = ('country', 'country_code', 'state', 'city')
SECTION = re.compile(r'^(?:professional\s+)?(?:summary|profile|experience|employment|work history|education|skills|technical skills|projects|career objective)\b', re.I)
LABEL = re.compile(r'^(?:current\s+)?(?:location|address|based in)\s*[:\-]?\s+', re.I)
PLACE = re.compile(r"[^\W\d_][^\W\d_\n]*(?:[ .’'\-][^\W\d_]+)*\.?\Z", re.UNICODE)


@lru_cache(maxsize=1)
def countries():
    names = {name.casefold(): (name, code.lower()) for code, name in Locale('en').territories.items()
             if len(code) == 2 and code not in {'EU', 'EZ', 'UN', 'ZZ', 'QO', 'XA', 'XB', 'XK'}}
    for alias, canonical in {'USA': 'United States', 'U.S.A.': 'United States', 'US': 'United States',
                             'UK': 'United Kingdom', 'U.K.': 'United Kingdom', 'UAE': 'United Arab Emirates'}.items():
        names[alias.casefold()] = names[canonical.casefold()]
    by_code = {code: (name, code) for name, code in names.values()}
    for alias, code in {'United States of America': 'us', 'Great Britain': 'gb', 'England': 'gb', 'Scotland': 'gb',
                        'Wales': 'gb', 'Northern Ireland': 'gb', 'Republic of Ireland': 'ie', 'Hong Kong': 'hk',
                        'Macau': 'mo', 'Macao': 'mo', 'Turkey': 'tr', 'Türkiye': 'tr', 'Czech Republic': 'cz',
                        'Korea': 'kr', 'Republic of Korea': 'kr', 'Russian Federation': 'ru', 'Viet Nam': 'vn',
                        'Ivory Coast': 'ci', 'Myanmar': 'mm', 'Burma': 'mm', 'Palestine': 'ps'}.items():
        names.setdefault(alias.casefold(), by_code[code])
    return names


def country_options():
    """Countries to choose from, by name, without reserved codes that issue no visas."""
    return [{"code": code, "name": name} for name, code in sorted(set(countries().values()))
            if code not in {"ac", "cp", "cq", "dg", "ea", "ic", "ta"}]


def parse_header_line(line):
    for segment in re.split(r'\s*[|•·/]\s*|\s{2,}|\t', line):
        segment = LABEL.sub('', segment.strip())
        parts = [part.strip() for part in segment.split(',')]
        if len(parts) not in (2, 3) or not all(PLACE.fullmatch(part) for part in parts[:-1]):
            continue
        country = countries().get(parts[-1].casefold())
        if country:
            region = {'country': country[0], 'country_code': country[1], 'city': parts[0]}
            if len(parts) == 3:
                region['state'] = parts[1]
            yield region


def resume_location(registry):
    """Return one compatible location or conflicting candidates for manual review."""
    candidates = []
    for source in (registry or {}).get('sources', []):
        lines = (line.strip() for chunk in source.get('excerpts', [])
                 for line in chunk['text'].splitlines() if line.strip())
        for index, line in enumerate(lines):
            if index >= 12 or SECTION.match(line):
                break
            for region in parse_header_line(line):
                if region not in candidates:
                    candidates.append(region)
    if not candidates:
        return {'status': 'missing', 'region': {}, 'candidates': []}
    merged = {}
    for field in FIELDS:
        values = {region[field].casefold(): region[field] for region in candidates if region.get(field)}
        if len(values) > 1:
            return {'status': 'conflicting', 'region': {}, 'candidates': candidates}
        if values:
            merged[field] = next(iter(values.values()))
    return {'status': 'resume_reported', 'region': merged, 'candidates': candidates}


def configured_location(registry, manual, all_locations=False):
    if all_locations:
        return {}, 'all_locations'
    if manual:
        region = {field: value.strip() for field, value in manual.items() if value.strip()}
        if region.get('country') and not region.get('country_code'):
            country = countries().get(region['country'].casefold())
            if country:
                region['country_code'] = country[1]
        return region, 'manual'
    result = resume_location(registry)
    return result['region'], result['status']
