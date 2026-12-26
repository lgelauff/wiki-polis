"""A Wikimedia account may ask to organize a consultation (#291).

A pending request or block occupies the account's unique slot. Closing it clears
the slot. The database enforces this even if two submissions race.
"""

from flask import abort
from sqlalchemy.exc import IntegrityError

from db import AdminRole, ConsultationRequest, Participant, db
from services.identity import has_wikimedia_identity
from services.text_rules import clean_text


def _receipt(row):
    return {'status': row.status, 'title': row.title, 'reason': row.reason}


def latest(participant):
    row = ConsultationRequest.query.filter_by(participant_id=participant.id).order_by(
        ConsultationRequest.id.desc()).first()
    return _receipt(row) if row else None


def queue():
    rows = (db.session.query(ConsultationRequest, Participant.mw_username)
            .join(Participant, ConsultationRequest.participant_id == Participant.id)
            .filter(ConsultationRequest.active_for.isnot(None))
            .order_by(ConsultationRequest.id))
    return [{**_receipt(row), 'id': row.id, 'purpose': row.purpose, 'username': username}
            for row, username in rows]


def _text(body, key, limit):
    value = body.get(key)
    if not isinstance(value, str) or len(value) > limit:
        abort(400)
    cleaned = clean_text(value)
    if len(cleaned) > limit:  # NFC can expand a single code point into two.
        abort(400)
    return cleaned


def submit(participant, body, audit):
    if participant is None:
        abort(401)
    if not has_wikimedia_identity(participant):
        abort(403)
    if not isinstance(body, dict) or set(body) != {'title', 'purpose'}:
        abort(400)
    title = _text(body, 'title', 255)
    purpose = _text(body, 'purpose', 2000)
    if not title or not purpose:
        abort(400)
    row = ConsultationRequest(participant_id=participant.id, active_for=participant.id,
                              title=title, purpose=purpose, status='pending')
    db.session.add(row)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        if ConsultationRequest.query.filter_by(active_for=participant.id).first():
            abort(409, description='A request is already pending or requests are blocked.')
        raise
    audit('consultation_request.submit', target_type='request', target_id=row.id)
    return _receipt(row)


def _locked(request_id, expected):
    row = ConsultationRequest.query.filter_by(id=request_id).populate_existing().with_for_update().first()
    if row is None:
        abort(404)
    if row.status != expected:
        abort(409, description='This request has already been reviewed.')
    return row


def review(request_id, body, audit):
    if not isinstance(body, dict) or set(body) != {'action', 'reason'}:
        abort(400)
    action = body['action']
    if action not in ('block', 'decline', 'unblock'):
        abort(400)
    reason = _text(body, 'reason', 500)
    row = _locked(request_id, 'blocked' if action == 'unblock' else 'pending')
    row.status = 'blocked' if action == 'block' else 'declined'
    row.reason = reason or None
    if action != 'block':
        row.active_for = None
    db.session.commit()
    audit('consultation_request.' + action, target_type='request', target_id=request_id)
    return _receipt(row)


def pending(request_id):
    row = _locked(request_id, 'pending')
    if not has_wikimedia_identity(row.participant):
        abort(409, description='The requester no longer has a Wikimedia account.')
    return row


def approve(row, conversation, *, grant, actor_id):
    """Called within the creation transaction. A failed save grants nothing."""
    row.conversation = conversation
    row.active_for = None
    row.status = 'approved'
    if grant:
        conversation.roles.append(AdminRole(
            participant_id=row.participant_id, role='organizer', granted_by=actor_id,
        ))
