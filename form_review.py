"""Offline form-field review and expiring, packet-bound local approvals."""
import json
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from live_search import all_records, save_record
from sources import canonical, digest

FIELD_NAMES = frozenset({'name', 'email', 'phone', 'city', 'state', 'country',
                         'linkedin', 'github', 'portfolio', 'notice_period',
                         'salary_expectation', 'cover_letter'})
APPROVAL_LIFETIME = timedelta(minutes=30)


def timestamp():
    return datetime.now(timezone.utc)


def fingerprint(value):
    return digest(json.dumps(value, sort_keys=True, ensure_ascii=False).encode())


def find_record(db, cipher, kind, record_id):
    record = next((record for record in reversed(all_records(db, cipher, kind))
                   if record['id'] == record_id), None)
    if record is None:
        raise ValueError('Unknown review or approval ID')
    return record


def check_packet(db, cipher, root, packet_id):
    from resume_preparation import validate_packet
    return validate_packet(db, cipher, root, packet_id)


def binding(packet):
    job_url = canonical(packet['job']['url'])
    return {'packet_id': packet['id'], 'packet_hash': packet['packet_hash'],
            'snapshot_hash': packet['snapshot_hash'], 'registry_sha256': packet['registry_sha256'],
            'evidence_sha256': packet['evidence_sha256'], 'profile_sha256': packet.get('profile_sha256'),
            'job_url': job_url,
            'domain': urlsplit(job_url).hostname}


def preview(db, cipher, root, packet_id, fields, attach_resume=False):
    if not isinstance(fields, dict) or not set(fields) <= FIELD_NAMES:
        raise ValueError('Unsupported form field; review other questions manually')
    if any(not isinstance(value, str) or not value.strip() or len(value) > 10000
           for value in fields.values()):
        raise ValueError('Form values must be nonempty text')
    if not fields and not attach_resume:
        raise ValueError('Select at least one field or résumé for review')
    with db:
        db.execute('BEGIN IMMEDIATE')
        packet = check_packet(db, cipher, root, packet_id)
        created = timestamp()
        record = {'id': str(uuid.uuid4()), **binding(packet), 'fields': fields,
                  'attachments': {'resume.pdf': packet['files']['resume.pdf']} if attach_resume else {},
                  'unresolved_fields': packet['unresolved_fields'],
                  'created': created.isoformat(), 'expires': (created + APPROVAL_LIFETIME).isoformat()}
        record['review_hash'] = fingerprint(record)
        save_record(db, cipher, 'form-review', record)
    return record


def approve(db, cipher, root, review_id, review_hash):
    with db:
        db.execute('BEGIN IMMEDIATE')
        review = find_record(db, cipher, 'form-review', review_id)
        if review['review_hash'] != review_hash or timestamp() >= datetime.fromisoformat(review['expires']):
            raise ValueError('Review changed or expired')
        if any(record['review_id'] == review_id for record in all_records(db, cipher, 'form-approval')):
            raise ValueError('Review already approved; create a new review for further changes')
        packet = check_packet(db, cipher, root, review['packet_id'])
        if any(review[key] != value for key, value in binding(packet).items()):
            raise ValueError('Packet changed; create a new review')
        created = timestamp()
        approval = {'id': str(uuid.uuid4()), 'review_id': review_id, 'review_hash': review_hash,
                    **binding(packet), 'approved_fields': sorted(review['fields']),
                    'attachments': review['attachments'], 'created': created.isoformat(),
                    'expires': (created + APPROVAL_LIFETIME).isoformat(), 'scope': 'offline-review'}
        save_record(db, cipher, 'form-approval', approval)
    return approval


def revoke(db, cipher, approval_id):
    with db:
        db.execute('BEGIN IMMEDIATE')
        find_record(db, cipher, 'form-approval', approval_id)
        existing = any(record['approval_id'] == approval_id for record in all_records(db, cipher, 'form-revocation'))
        if not existing:
            save_record(db, cipher, 'form-revocation', {'id': str(uuid.uuid4()), 'approval_id': approval_id,
                                                       'created': timestamp().isoformat()})
    return {'id': approval_id, 'status': 'REVOKED'}


def status(db, cipher, root, approval_id):
    approval = find_record(db, cipher, 'form-approval', approval_id)
    if any(record['approval_id'] == approval_id for record in all_records(db, cipher, 'form-revocation')):
        state = 'REVOKED'
    elif timestamp() >= datetime.fromisoformat(approval['expires']):
        state = 'EXPIRED'
    else:
        try:
            packet = check_packet(db, cipher, root, approval['packet_id'])
            state = 'APPROVED' if all(approval[key] == value for key, value in binding(packet).items()) else 'STALE'
        except (OSError, ValueError):
            state = 'STALE'
    return {**approval, 'status': state}
