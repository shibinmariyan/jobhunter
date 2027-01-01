"""Local archive inspection, history export and aggregate discovery metrics."""
import csv
import io
import json
import os
import shutil
import sys
from collections import Counter
from pathlib import Path

from career_import import latest
from live_search import all_records
from sources import digest


def doctor(db, cipher, root):
    integrity = (db.execute('PRAGMA quick_check').fetchall() == [('ok',)]
                 and db.execute('PRAGMA foreign_key_check').fetchone() is None)
    encrypted_records = 0
    for expected, blob in db.execute('SELECT digest,payload FROM source'):
        if digest(cipher.decrypt(blob)) != expected:
            integrity = False
        encrypted_records += 1
    for blob, in db.execute('SELECT payload FROM event'):
        cipher.decrypt(blob)
        encrypted_records += 1
    return {'python': '.'.join(map(str, sys.version_info[:3])), 'archive': str(root),
            'integrity': 'ok' if integrity else 'failed',
            'encrypted_records_verified': encrypted_records,
            'search_configured': latest(db, cipher, 'search-profile') is not None,
            'resume_imported': latest(db, cipher, 'resume-registry') is not None,
            'rendering_tools': {name: bool(shutil.which(name)) for name in ('soffice', 'pdftotext')}}


def history_rows(db, cipher):
    """Export a current view, keeping the immutable archive as the history source."""
    rows = {}
    for job in (latest(db, cipher, 'career-tracker') or {'jobs': []})['jobs']:
        rows[job['canonical_url']] = {'employer': job['employer'], 'title': job['role'],
                                      'url': job['canonical_url'], 'status': job['legacy_status']}
    for blob, in db.execute('SELECT payload FROM event ORDER BY rowid'):
        employer, requisition, url, status = json.loads(cipher.decrypt(blob))
        rows.setdefault(url, {'employer': employer, 'title': '', 'url': url, 'status': status.lower()})
    for report in all_records(db, cipher, 'live-search'):
        for job in report['jobs']:
            row = rows.setdefault(job['url'], {'employer': job['employer'], 'title': job['title'],
                                              'url': job['url'], 'status': 'review'})
            if not row['title']:
                row['title'] = job['title']
    for event in all_records(db, cipher, 'job-status'):
        url = event['url']
        row = rows.setdefault(url, {'employer': '', 'title': '', 'url': url, 'status': 'review'})
        row['status'] = event['status']
    return list(rows.values())


def export_history(db, cipher, destination, format):
    rows = history_rows(db, cipher)
    destination = Path(destination).expanduser()
    if format == 'csv':
        output = io.StringIO(newline='')
        writer = csv.DictWriter(output, fieldnames=['employer', 'title', 'url', 'status'])
        writer.writeheader()
        # Spreadsheet applications may execute cells beginning with these characters.
        for row in rows:
            writer.writerow({key: "'" + value if value.lstrip(' \t\r\n').startswith(('=', '+', '-', '@')) or value.startswith(('\t', '\r')) else value
                             for key, value in row.items()})
        content = output.getvalue()
    elif format == 'markdown':
        def escaped(value):
            return (value.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
                    .replace('|', '&#124;').replace('\n', ' ').replace('\r', ' ')
                    .replace('\\', '&#92;').replace('[', '&#91;').replace(']', '&#93;')
                    .replace('!', '&#33;').replace('`', '&#96;'))
        content = '| Employer | Role | URL | Status |\n| --- | --- | --- | --- |\n'
        content += ''.join('| ' + ' | '.join(escaped(row[key]) for key in ('employer', 'title', 'url', 'status')) + ' |\n' for row in rows)
    else:
        raise ValueError('Unsupported export format')
    # Exclusive creation protects existing user files from accidental overwrite.
    with os.fdopen(os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
                   'w', encoding='utf-8', newline='') as handle:
        handle.write(content)
    return {'path': str(destination), 'rows': len(rows), 'format': format}


def metrics(db, cipher):
    reports = all_records(db, cipher, 'live-search')
    outcomes = Counter()
    groups = Counter()
    for report in reports:
        outcomes.update(check['status'] for check in report['coverage'])
        groups.update(report.get('counts', {}))
    durations = [report['duration_seconds'] for report in reports if isinstance(report.get('duration_seconds'), (int, float))]
    measured_lookups = [report['budget']['used'] for report in reports if 'used' in report.get('budget', {})]
    return {'search_runs': len(reports), 'source_outcomes': dict(outcomes),
            'result_groups': dict(groups),
            'new_pursue': sum(report.get('new_pursue', 0) for report in reports),
            'last_run': reports[-1]['created'] if reports else None,
            'measured_latency_runs': len(durations),
            'mean_search_seconds': round(sum(durations) / len(durations), 3) if durations else None,
            'measured_lookup_runs': len(measured_lookups),
            'external_lookups': sum(measured_lookups) if measured_lookups else None}
