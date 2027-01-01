"""Consultation staff actions for the organizer log (#549).

This is a positive list. Participant activity (particularly creation decisions
and flags) also has audit rows. Joining those actors would identify authors.
"""

from datetime import timezone

from db import AuditEvent, Participant, db
from services import moderation_log

PAGE_SIZE = 50

_SITE_CATEGORIES = {
    'roles': ('role.grant', 'role.revoke'),
    'settings': (
        'conversation.create', 'conversation.duplicate', 'conversation.import',
        'conversation.settings.update',
        'conversation.reminder_channels.set', 'conversation.new_statements_closed.set',
        'conversation.beta_feature.set',
        'recommendations.set', moderation_log.POLICY_CHANGE,
    ),
    'access': (
        'invite.add', 'invite.remove', 'access_code.generate', 'access_code.import',
        # Individual withdrawals are audited only on a change. Even the presence
        # of a row would allow someone to match a typed code to a pseudonym (#544).
        'access_code.withdraw_batch',
    ),
    'phases': (
        'phase.advance', 'phase.set', 'phase.schedule.set', 'phase.schedule.cancel',
        'phase.schedule.fire', 'phase.schedule.abort', 'phase.route.shorten', 'phase6.init',
        'conversation.archive', 'conversation.reopen', 'conversation.pause', 'conversation.close',
    ),
}
_ORGANIZER_CATEGORIES = {
    'moderation': (
        *moderation_log.BAN_OPERATIONS, moderation_log.STATEMENT_DECISION,
        moderation_log.ARGUMENT_DECISION, moderation_log.ARGUMENT_DELETE,
        moderation_log.CORRECTION, moderation_log.REPORT_REGENERATION,
        moderation_log.REPORT_WITHDRAWAL,
        moderation_log.POLICY_BASELINE, 'content_flag.resolve', 'statement.meta',
        'statement.seed_import', 'statement.seed', 'featured.select', 'featured.remove',
        'argument.add',
        'report.preview',
    ),
    'communications': (
        'reminder.staff_dry_run', 'reminder.staff_send', 'reminder.participant_queue',
        'reminder.participant_run', 'updates.download',
    ),
}
_AUTOMATIC = ('phase.schedule.fire', 'phase.schedule.abort')
_NUMERIC_TARGETS = ('participant', 'statement', 'argument', 'featured', 'voucher_batch',
                    'content_flag', 'conversation', 'invite', 'reminder')


class InvalidAuditFilter(ValueError):
    pass


def _positive_number(raw, default):
    if not raw:
        return default
    if len(raw) > 10 or not raw.isascii() or not raw.isdecimal() or not 1 <= int(raw) <= 2**31 - 1:
        raise InvalidAuditFilter()
    return int(raw)


def staff_events(conversation_id, operations):
    """Only join the accounts of staff actions, never a request that ran a scheduler or a
    submission that set the moderation setting up (moderation_log.names_actor)."""
    marked = AuditEvent.detail['decided_by'].as_string() == moderation_log.STAFF_DECISION['decided_by']
    return (
        db.session.query(AuditEvent, Participant.mw_username)
        .outerjoin(Participant, db.and_(AuditEvent.actor_participant_id == Participant.id,
                                        AuditEvent.operation.notin_(_AUTOMATIC),
                                        db.or_(AuditEvent.operation.notin_(moderation_log.MARKED_OPERATIONS),
                                               marked)))
        .filter(AuditEvent.conversation_id == conversation_id,
                AuditEvent.operation.in_(tuple(operations)))
    )


def actor_kind(event, username):
    if username:
        return 'account'
    kind = (event.detail or {}).get('actor_kind')
    if event.operation in _AUTOMATIC or kind == 'system':
        return 'system'
    if kind == 'env_admin':
        return 'site_admin'
    return 'unknown'


def _target(event, *, public, phase_keys, route_keys):
    kind, value = event.target_type, event.target_id
    if public and kind not in ('statement', 'argument'):
        return None, None
    if (kind in _NUMERIC_TARGETS and value and value.isascii() and value.isdecimal()
            or kind == 'phase' and value in phase_keys
            or kind == 'route' and value in route_keys
            or kind == 'updates_download' and value in ('csv', 'talk_list')):
        return kind, value
    return None, None


def _action(event, *, public):
    """Distinguish both directions of a change without sending raw detail."""
    op = event.operation
    detail = event.detail or {}
    if op in moderation_log.QUERIED_OPERATIONS and (public or op != moderation_log.POLICY_CHANGE):
        return moderation_log.action(event) or op
    if op in ('role.grant', 'role.revoke') and detail.get('role') in ('organizer', 'moderator'):
        return f"{op}.{detail['role']}"
    if op == 'conversation.pause' and detail.get('paused') is False:
        return 'conversation.resume'
    if op == 'phase.schedule.set' and detail.get('frozen'):
        return 'phase.schedule.freeze'
    return op


def build_audit(conversation, *, organizer, category, actor, page, phase_keys, route_keys):
    actor = _positive_number(actor, None)
    page = _positive_number(page, 1)
    categories = _SITE_CATEGORIES.copy()
    if organizer:
        categories.update(_ORGANIZER_CATEGORIES)
    elif conversation.closed_at:
        categories['moderation'] = moderation_log.QUERIED_OPERATIONS
    if category and category not in categories:
        raise InvalidAuditFilter()

    # A site admin can choose the published rows after close. Keep them out of
    # the dated private timeline, where their neighbours could reveal the time.
    public = not organizer and category == 'moderation'
    scopes = categories if organizer else _SITE_CATEGORIES
    if category:
        scopes = {category: categories[category]}
    by_operation = {op: key for key, operations in scopes.items() for op in operations}
    query = staff_events(conversation.id, by_operation)
    if public:
        ids = [row.id for row in moderation_log.listed_events(conversation.id)]
        query = query.filter(AuditEvent.id.in_(ids))

    # Apply the same visibility predicate to the dropdown as to the rows.
    people = (query.with_entities(Participant.id, Participant.mw_username)
              .filter(Participant.mw_username.isnot(None))
              .distinct().order_by(Participant.mw_username, Participant.id))
    if actor:
        query = query.filter(Participant.id == actor)
    rows = (query.order_by(AuditEvent.ts.desc(), AuditEvent.id.desc())
            .offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE + 1).all())

    events = []
    for event, name in rows[:PAGE_SIZE]:
        kind, target = _target(event, public=public, phase_keys=phase_keys, route_keys=route_keys)
        events.append({
            'at': None if public else event.ts.replace(tzinfo=timezone.utc).isoformat().replace('+00:00', 'Z'),
            'actor': name or None,
            'actorKind': actor_kind(event, name),
            'category': by_operation[event.operation],
            'action': _action(event, public=public),
            'targetType': kind, 'targetId': target, 'outcome': event.outcome,
        })
    return {
        'categories': list(categories), 'publicModeration': public, 'limited': not organizer,
        'actors': [{'id': key, 'name': name} for key, name in people if name],
        'events': events, 'page': page, 'hasNext': len(rows) > PAGE_SIZE,
    }
