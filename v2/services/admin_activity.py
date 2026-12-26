"""Daily operational counts and staff events for the organizer Overview (#768).

Joins come from Proto, responses from the same Polis history as the Overview
tiles. The client never receives participant-level activity, opinion splits,
reminder recipients or raw audit details.
"""

from datetime import datetime, timezone

from sqlalchemy import func

from db import AuditEvent, Participant, Participation, Reminder, ReminderDelivery, db


_EVENTS = {
    'phase.advance': 'advance',
    'phase.set': 'phases',
    'phase.schedule.set': 'schedule',
    'phase.schedule.cancel': 'cancel',
    'phase.schedule.fire': 'automatic',
    'phase.schedule.abort': 'blocked',
    'conversation.archive': 'archive',
    'conversation.reopen': 'reopen',
    'conversation.close': 'close',
    'conversation.pause': 'pause',
}


def _event(at, kind, actor, actor_kind, phases=()):
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return {
        'at': at.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z'),
        'kind': kind,
        'actor': actor or None,
        'actorKind': 'account' if actor else actor_kind,
        'phases': list(phases),
    }


def _events(conversation_id, phase_keys):
    # Only operations performed by staff or the scheduler. In particular,
    # never join a participant's submission or vote to their account name.
    changes = (
        db.session.query(AuditEvent, Participant.mw_username)
        .outerjoin(Participant, AuditEvent.actor_participant_id == Participant.id)
        .filter(AuditEvent.conversation_id == conversation_id,
                AuditEvent.operation.in_(tuple(_EVENTS)))
        .order_by(AuditEvent.ts, AuditEvent.id)
    )
    for event, actor in changes:
        kind = _EVENTS[event.operation]
        if event.outcome != ('blocked' if kind == 'blocked' else 'ok'):
            continue
        detail = event.detail or {}
        phases = [event.target_id] if event.target_id in phase_keys else []
        if kind == 'phases':
            active = detail.get('active_keys')
            phases = [key for key in phase_keys if isinstance(active, list) and key in active]
        if kind == 'pause':
            if not isinstance(detail.get('paused'), bool):
                continue
            if not detail['paused']:
                kind = 'resume'
        if kind == 'schedule' and detail.get('frozen'):
            kind = 'freeze'
        origin = 'site_admin' if detail.get('actor_kind') == 'env_admin' else 'unknown'
        if kind in ('automatic', 'blocked'):
            actor, origin = None, 'system'
        yield _event(event.ts, kind, actor, origin, phases)

    # A queue entry or dry run is not a send. Show the first recorded success
    # per participant batch. Delivery times can be removed by retention.
    sent = (
        db.session.query(func.min(ReminderDelivery.attempted_at), Reminder.phase_key,
                         Reminder.triggered_at, Participant.mw_username)
        .select_from(Reminder).join(ReminderDelivery)
        .outerjoin(Participant, Participant.id == Reminder.triggered_by_id)
        .filter(Reminder.conversation_id == conversation_id, Reminder.staff_run.is_(False),
                ReminderDelivery.status == 'sent', ReminderDelivery.attempted_at.isnot(None))
        .group_by(Reminder.id, Reminder.phase_key, Reminder.triggered_at, Participant.mw_username)
        .order_by(Reminder.id)
    )
    for at, phase, triggered, actor in sent:
        origin = 'unknown' if triggered else 'system'
        yield _event(at, 'reminder', actor, origin, [phase] if phase in phase_keys else [])


def build_activity(conversation, *, phase_keys, explore, informed, informed_visible):
    """Cumulative snapshots at each UTC day with recorded activity, and the endpoints.

    A missing source stays null at every point. A verified empty round has zero
    respondents and votes. Days between snapshots have the preceding totals.
    """
    joined = {
        str(day): count for day, count in
        db.session.query(func.date(Participation.accepted_at), func.count(Participation.id))
        .filter(Participation.conversation_id == conversation.id)
        .group_by(func.date(Participation.accepted_at))
    }
    events = sorted(_events(conversation.id, phase_keys),
                    key=lambda event: datetime.fromisoformat(event['at']))
    end = conversation.closed_at or datetime.now(timezone.utc)
    days = {end.date().isoformat(), *(event['at'][:10] for event in events), *joined}
    if conversation.created_at:
        days.add(conversation.created_at.date().isoformat())
    rounds = {'explore': explore, 'informed': informed if informed_visible else None}
    totals = {}
    for key, increments in rounds.items():
        if increments is not None:
            days.update(increments)
            totals[key] = {'responded': 0, 'responses': 0}
    points = []
    participants = 0
    for day in sorted(days):
        participants += joined.get(day, 0)
        point = {'day': day, 'joined': participants}
        for key, increments in rounds.items():
            if increments is None:
                point[key] = None
                continue
            people, votes = increments.get(day, (0, 0))
            totals[key]['responded'] += people
            totals[key]['responses'] += votes
            point[key] = totals[key].copy()
        points.append(point)
    return {'points': points, 'informedVisible': informed_visible, 'events': events}
