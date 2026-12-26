"""Current work for the staff dashboards (#773). Only pass authorized consultations."""

from db import ContentFlag, FeaturedStatement, db
from services.results_report import utc_iso


def build_tasks(conversations, *, organizer_ids, stage, pending_counts):
    """One local read per source and one bulk Polis read, independent of list length.

    Flag reports survive closure. Only live consultations have a moderation
    queue. A missing upstream count means unknown and must never become zero.
    """
    by_id = {conv.id: conv for conv in conversations}
    if not by_id:
        return {}
    flags = dict(
        db.session.query(ContentFlag.conversation_id, db.func.count(ContentFlag.id))
        .filter(ContentFlag.conversation_id.in_(by_id), ContentFlag.status == 'open')
        .group_by(ContentFlag.conversation_id).all()
    )
    live = {cid: conv for cid, conv in by_id.items() if conv.active and not conv.closed_at}
    pending = pending_counts([conv.polis_id for conv in live.values()]) if live else None
    stages = {cid: stage(conv) for cid, conv in live.items() if not conv.paused}
    selecting = [cid for cid, key in stages.items() if key == 'featured_selection']
    confirmed = {cid for cid, in db.session.query(FeaturedStatement.conversation_id).filter(
        FeaturedStatement.conversation_id.in_(selecting),
        FeaturedStatement.confirmed_by_admin.is_(True),
    ).distinct()} if selecting else set()
    work = {}
    for cid, conv in by_id.items():
        row = work[cid] = {
            'openFlags': flags.get(cid, 0),
            'pendingStatements': pending.get(conv.polis_id) if pending and cid in live else None,
        }
        key = stages.get(cid)
        if not key:
            continue
        if key == 'featured_selection' and cid not in confirmed:
            # Both moderators and organizers can confirm featured statements.
            row['nextAction'] = 'featured'
        elif cid in organizer_ids:
            if key == 'public_results':
                row['nextAction'] = 'report'
            elif key in ('featured_selection', 'cleanup'):
                # The human checks on Overview still have to be made.
                row['nextAction'] = 'readiness'
            elif (conv.scheduled_transition_at and conv.scheduled_transition_target
                  and not conv.scheduled_transition_frozen):
                row['scheduledAt'] = utc_iso(conv.scheduled_transition_at)
    return work
