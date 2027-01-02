"""Which version of the Arguments step a consultation uses (#400).

Stored in ``conversations.argument_vote_method``, which already says how argument votes
are read: ``kApproval`` is the current version (at most K marks per side, after the two
writing gates), ``openApproval`` the beta (any number of ticks, no gates). Organizers
choose it under Settings > Beta (services.beta_features). Both keep their ticks in
``argument_votes``, one row per tick, so the beta stores no new kind of data.
"""

from db import (Argument, ArgumentSideState, AuditEvent, FeaturedStatement, db)
from services.phase_timeline import PHASE_OPERATIONS, phases_ever_started

BETA = 'beta'
_CURRENT_METHOD, _BETA_METHOD = 'kApproval', 'openApproval'


class OrganizerReasonsPresent(RuntimeError):
    """The current version has no organizers' reasons, and would show them unmarked."""


def uses_beta(conversation) -> bool:
    return conversation.argument_vote_method == _BETA_METHOD


def phase_in_log(conversation, key: str) -> bool:
    """Whether the audit log shows that this phase ran, also if the round moved back since."""
    events = (
        db.session.query(AuditEvent.ts, AuditEvent.operation, AuditEvent.target_id,
                         AuditEvent.detail)
        .filter(AuditEvent.conversation_id == conversation.id,
                AuditEvent.operation.in_(PHASE_OPERATIONS), AuditEvent.outcome == 'ok')
        .order_by(AuditEvent.ts, AuditEvent.id)
        .all()
    )
    return key in phases_ever_started(events)


def arguments_started(conversation) -> bool:
    """Whether Arguments is running or ever ran in this round.

    A later stage or a close settles it from the row. A round moved back to an earlier
    stage shows it only in the audit log, and one older than that log only in the
    side-state rows that every first view of the current version creates.
    """
    if (conversation.closed_at is not None or conversation.phase_argument_mapping
            or conversation.phase_cleanup or conversation.phase_informed_voting
            or conversation.phase_public_results):
        return True
    if phase_in_log(conversation, 'argument_mapping'):
        return True
    return db.session.query(
        db.session.query(ArgumentSideState.id)
        .join(FeaturedStatement, ArgumentSideState.featured_statement_id == FeaturedStatement.id)
        .filter(FeaturedStatement.conversation_id == conversation.id).exists(),
    ).scalar()


def organizer_reasons_open(conversation) -> bool:
    """Organizers may add reasons in the beta: before Arguments starts and while it runs."""
    return bool(
        uses_beta(conversation) and conversation.active and conversation.closed_at is None
        and (conversation.phase_argument_mapping or not arguments_started(conversation))
    )


def set_arguments_beta(conversation, enabled: bool) -> None:
    """Switch the beta on or off; services.beta_features checks that Arguments has not
    started, and commits."""
    if not enabled and db.session.query(
        db.session.query(Argument.id).join(FeaturedStatement)
        .filter(FeaturedStatement.conversation_id == conversation.id,
                Argument.proposer_pseudonym.is_(None)).exists(),
    ).scalar():
        raise OrganizerReasonsPresent()
    conversation.argument_vote_method = _BETA_METHOD if enabled else _CURRENT_METHOD
