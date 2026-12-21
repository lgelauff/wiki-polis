"""Which audit events the public moderation log lists (#549 part a).

One rule for the log page and for the count on About, so the two never disagree.

Listed: bans and unbans; a moderator's decision on one statement; as one line, an
organizer's change of the moderation setting that approved waiting statements at once; and
an organizer's correction of a featured statement's text (#600; who, which, when); a site
admin's regeneration of the published report (#759; who and when).
Never listed: the decision taken when a statement is created. Its audit row names the
statement's author as the acting account, so listing it would say who wrote what.
"""

from db import AuditEvent

BAN_OPERATIONS = ('participant.ban', 'participant.unban')
STATEMENT_DECISION = 'statement.moderate'
POLICY_CHANGE = 'statement.moderation_policy.set'
CORRECTION = 'featured.correct'
REPORT_REGENERATION = 'report.regenerate'
QUERIED_OPERATIONS = (*BAN_OPERATIONS, STATEMENT_DECISION, POLICY_CHANGE, CORRECTION,
                      REPORT_REGENERATION)

# The API's action names; `decision` is the moderation value written with the event.
STATEMENT_ACTIONS = {1: 'StatementApproved', -1: 'StatementRejected', 0: 'StatementWaiting'}
POLICY_ACTION = 'StatementsApprovedBySetting'
CORRECTION_ACTION = 'StatementCorrected'
REPORT_REGENERATION_ACTION = 'ReportRegenerated'


def listed(event: AuditEvent) -> bool:
    """Whether one queried event is a row of the log."""
    detail = event.detail or {}
    if event.operation in BAN_OPERATIONS:
        return True
    if event.outcome != 'ok':
        return False
    if event.operation == POLICY_CHANGE:
        return _count(detail.get('reconciled_statements')) > 0
    if event.operation == STATEMENT_DECISION:
        return detail.get('decision') in STATEMENT_ACTIONS
    if event.operation == CORRECTION:
        return corrected_statement(event) is not None
    if event.operation == REPORT_REGENERATION:
        return True
    return False


def listed_events(conversation_id: int) -> list[AuditEvent]:
    """The log's events for one consultation, newest first."""
    events = (AuditEvent.query
              .filter(AuditEvent.conversation_id == conversation_id,
                      AuditEvent.operation.in_(QUERIED_OPERATIONS))
              .order_by(AuditEvent.ts.desc(), AuditEvent.id.desc())
              .all())
    return [event for event in events if listed(event)]


def listed_count(conversation_id: int) -> int:
    return len(listed_events(conversation_id))


def _count(value) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def corrected_statement(event: AuditEvent) -> int | None:
    """The number of the featured statement a correction changed (#600)."""
    try:
        return int((event.detail or {}).get('statement_id'))
    except (TypeError, ValueError):
        return None


def approved_by_setting(event: AuditEvent) -> int:
    return _count((event.detail or {}).get('reconciled_statements'))
