"""Site admin catalog metadata and private list choices (#664)."""
from collections import defaultdict

from flask import current_app
from sqlalchemy.exc import SQLAlchemyError

from db import (AdminRole, AuditEvent, Conversation, DashboardPreference, Participant,
                Participation, VoucherBatch, VoucherCode, db)
from services.access import conversation_gating_type, is_gated_conversation

LISTINGS = ('normal', 'following', 'hidden')


def set_listing(participant_id, conversation_id, listing):
    """The site admin's own choice. Do not copy it to the shared audit trail."""
    Conversation.query.filter_by(id=conversation_id).with_for_update().first_or_404()
    row = DashboardPreference.query.filter_by(
        participant_id=participant_id, conversation_id=conversation_id,
    ).with_for_update().one_or_none()
    if listing == 'normal':
        if row:
            db.session.delete(row)
    elif row:
        row.listing = listing
    else:
        db.session.add(DashboardPreference(
            participant_id=participant_id, conversation_id=conversation_id, listing=listing))
    db.session.commit()


def record_code_entry(conversation_id, *, accepted):
    """One atomic increment. A counter failure must not change the entry decision."""
    column = Conversation.code_entries_accepted if accepted else Conversation.code_entries_invalid
    try:
        Conversation.query.filter_by(id=conversation_id).update(
            {column: column + 1}, synchronize_session=False)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception('Could not update access code totals for consultation %s',
                                     conversation_id)


def dashboard_details(conversations, *, actor_id, phases, snapshots):
    """Site-admin-only fields. Bulk queries, no per-consultation reads or Polis requests."""
    preferences = dict(db.session.query(
        DashboardPreference.conversation_id, DashboardPreference.listing,
    ).filter_by(participant_id=actor_id).all()) if actor_id else {}
    organizers = defaultdict(list)
    for cid, username in (db.session.query(AdminRole.conversation_id, Participant.mw_username)
                          .join(Participant, Participant.id == AdminRole.participant_id)
                          .filter(AdminRole.role == 'organizer', Participant.mw_username.isnot(None))
                          .order_by(Participant.mw_username)):
        organizers[cid].append(username)
    activity = {cid: (joined, accepted_at, engagement) for cid, joined, accepted_at, engagement in
                db.session.query(Participation.conversation_id, db.func.count(Participation.id),
                                 db.func.max(Participation.accepted_at), db.func.max(Participation.last_engagement))
                .group_by(Participation.conversation_id)}
    audited = dict(db.session.query(AuditEvent.conversation_id, db.func.max(AuditEvent.ts))
                   # An individual withdrawal must not signal a code's state (#544).
                   .filter(AuditEvent.outcome == 'ok', AuditEvent.operation.notin_((
                       'access_code.withdraw_code', 'access_code.withdraw_participant',
                   ))).group_by(AuditEvent.conversation_id).all())
    usage = {cid: (issued, used) for cid, issued, used in
             db.session.query(VoucherBatch.conversation_id, db.func.count(VoucherCode.id),
                              db.func.count(VoucherCode.redeemed_at))
             .join(VoucherCode, VoucherBatch.id == VoucherCode.batch_id)
             .group_by(VoucherBatch.conversation_id)}

    result = {}
    for conv in conversations:
        joined, accepted, engaged = activity.get(conv.id, (0, None, None))
        latest = max((dt for dt in (accepted, engaged, audited.get(conv.id)) if dt), default=None)
        counts = snapshots.get(conv.id)
        issued, used = usage.get(conv.id, (0, 0))
        show_codes = issued or (is_gated_conversation(conv) and conversation_gating_type(conv) == 'voucher')
        result[conv.id] = {
            'listing': preferences.get(conv.id, 'normal') if actor_id else None,
            'phases': sorted(phases(conv) - {'cleanup_window', 'closed'}),
            'organizers': organizers[conv.id],
            'joined': joined,
            'respondents': counts.participants if counts else None,
            'responses': counts.responses if counts else None,
            # A precise engagement time could be correlated with an individual's actions.
            'lastActionDate': latest.date().isoformat() if latest else None,
            'codeUse': {
                'issued': issued, 'used': used,
                'accepted': conv.code_entries_accepted, 'invalid': conv.code_entries_invalid,
            } if show_codes else None,
        }
    return result
