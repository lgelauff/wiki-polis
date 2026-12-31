"""One definition for the moderation log, its count on About and the audit view.

Never list creation decisions or reports of inappropriate content. Their actors
are the authors or reporters rather than the moderators.
"""

from db import Argument, AuditEvent, FeaturedStatement, db

BAN_OPERATIONS = ('participant.ban', 'participant.unban')
STATEMENT_DECISION = 'statement.moderate'
ARGUMENT_DECISION = 'argument.moderate'
ARGUMENT_DELETE = 'argument.delete'
POLICY_CHANGE = 'statement.moderation_policy.set'
POLICY_BASELINE = 'statement.moderation.baseline'
CORRECTION = 'featured.correct'
REPORT_REGENERATION = 'report.regenerate'
REPORT_WITHDRAWAL = 'report.version.withdraw'
QUERIED_OPERATIONS = (*BAN_OPERATIONS, STATEMENT_DECISION, POLICY_CHANGE, CORRECTION,
                      REPORT_REGENERATION, REPORT_WITHDRAWAL, ARGUMENT_DECISION, ARGUMENT_DELETE)

# A participant's submission can also set an older consultation's moderation setting up.
# Rows from before that was told apart may hold the participant as the actor, so these two
# operations name one only when the row is marked as a staff decision.
MARKED_OPERATIONS = (POLICY_CHANGE, POLICY_BASELINE)
STAFF_DECISION = {'decided_by': 'staff'}

STATEMENT_ACTIONS = {1: 'StatementApproved', -1: 'StatementRejected', 0: 'StatementWaiting'}


def action(event: AuditEvent) -> str | None:
    """The public action name, or None for a row that is not published."""
    detail = event.detail or {}
    if event.outcome != 'ok':
        return None
    if event.operation in BAN_OPERATIONS:
        return 'Unbanned' if event.operation == 'participant.unban' else 'Banned'
    if event.operation == POLICY_CHANGE and approved_by_setting(event):
        return 'StatementsApprovedBySetting'
    if event.operation == STATEMENT_DECISION:
        return STATEMENT_ACTIONS.get(detail.get('decision'))
    if event.operation == CORRECTION and corrected_statement(event) is not None:
        return 'StatementCorrected'
    if event.operation == REPORT_REGENERATION:
        return 'ReportRegenerated'
    if event.operation == REPORT_WITHDRAWAL:
        return 'ReportVersionWithdrawn'
    if event.operation == ARGUMENT_DECISION and isinstance(detail.get('hidden'), bool):
        return 'ArgumentHidden' if detail['hidden'] else 'ArgumentRestored'
    if event.operation == ARGUMENT_DELETE:
        return 'ArgumentDeleted'
    return None


def names_actor(event: AuditEvent) -> bool:
    return (event.operation not in MARKED_OPERATIONS
            or (event.detail or {}).get('decided_by') == STAFF_DECISION['decided_by'])


def listed_events(conversation_id: int) -> list[AuditEvent]:
    """The log's events for one consultation, newest first."""
    events = (AuditEvent.query
              .filter(AuditEvent.conversation_id == conversation_id,
                      AuditEvent.operation.in_(QUERIED_OPERATIONS))
              .order_by(AuditEvent.ts.desc(), AuditEvent.id.desc())
              .all())
    return [event for event in events if action(event)]


def listed_count(conversation_id: int) -> int:
    return len(listed_events(conversation_id))


def corrected_statement(event: AuditEvent) -> int | None:
    """The number of the statement a correction changed (#757)."""
    try:
        return int((event.detail or {}).get('statement_id'))
    except (TypeError, ValueError):
        return None


def approved_by_setting(event: AuditEvent) -> int:
    try:
        return max(0, int((event.detail or {}).get('reconciled_statements')))
    except (TypeError, ValueError):
        return 0


def argument_texts(conversation_id, approved, informed):
    """Only live, visible arguments of confirmed, approved statements.

    As with the report, a hidden parent in either round hides its arguments.
    Missing moderation data withholds text without losing the log.
    """
    if not approved or informed is None:
        return {}
    rows = (db.session.query(Argument.id, Argument.body)
            .join(FeaturedStatement)
            .filter(FeaturedStatement.conversation_id == conversation_id,
                    FeaturedStatement.confirmed_by_admin.is_(True),
                    FeaturedStatement.polis_statement_id.in_(approved),
                    Argument.hidden.is_(False)))
    if informed.excluded_tids:
        rows = rows.filter(db.or_(
            FeaturedStatement.phase6_polis_statement_id.is_(None),
            FeaturedStatement.phase6_polis_statement_id.notin_(informed.excluded_tids),
        ))
    return dict(rows.all())
