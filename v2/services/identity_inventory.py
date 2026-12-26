"""Aggregate-only, local preflight for identity continuity and retention (#96, #570)."""

from datetime import datetime, timedelta, timezone

import sqlalchemy as sa

from db import (
    ACCOUNT_KIND_WIKIMEDIA, Argument, ArgumentSideState, ArgumentVote,
    CommandReceipt, ContentFlag, Conversation, EligibilityVerdict,
    FeaturedStatement, Participant, Participation, RecognitionLink,
    ReminderDelivery, ReminderMailState, ReminderOptIn, StatementPassSignal, db,
)
from services.identity_reveal import REVEAL_COOLDOWN_DAYS, REVEAL_WINDOW_DAYS
from services.identity import PRACTICE


def identity_inventory(*, days: int, now: datetime) -> dict[str, int]:
    """Take a consistent local inventory without loading accounts or session contents.

    The cutoff is explicit because retention policy is still under review. Closed times
    are UTC in ToolsDB and regeneration does not change the original closing time.
    """
    if days <= 0 or now.utcoffset() is None:
        raise ValueError('Provide a positive number of days and a timezone-aware time.')
    cutoff = now.astimezone(timezone.utc).replace(tzinfo=None) - timedelta(days=days)
    accounts = sa.select(Participant.id).where(
        Participant.account_kind == ACCOUNT_KIND_WIKIMEDIA, Participant.is_demo.is_(False),
    )
    legacy = accounts.where(Participant.xid_key_version == 1)
    memberships = (
        sa.select(Participation.id, Participation.participant_id, Participation.conversation_id)
        .join(Conversation, Conversation.id == Participation.conversation_id)
        .where(Participation.participant_id.in_(accounts), Conversation.access_policy != PRACTICE)
    )
    due = memberships.where(Conversation.closed_at <= cutoff).subquery()
    due_accounts = sa.select(due.c.participant_id).distinct()
    other_accounts = (memberships.where(sa.or_(Conversation.closed_at.is_(None),
                                                Conversation.closed_at > cutoff))
                      .with_only_columns(Participation.participant_id))
    def linked(model, consultation=None):
        # Match both keys. A person may have an open membership elsewhere.
        cid = model.conversation_id if consultation is None else consultation
        return sa.and_(model.participant_id == due.c.participant_id, cid == due.c.conversation_id)

    reveal_cutoff = now.astimezone(timezone.utc).replace(tzinfo=None) - timedelta(
        days=REVEAL_COOLDOWN_DAYS + REVEAL_WINDOW_DAYS)
    # Count shared records once per account or policy. They are never a deletion list.
    inventories = {
        'legacy_accounts': legacy,
        'legacy_accounts_missing_wiki_id': legacy.where(Participant.mw_user_id.is_(None)),
        'unknown_version_accounts': accounts.where(Participant.xid_key_version.not_in((1, 2))),
        'legacy_memberships': memberships.where(Participation.participant_id.in_(legacy)),
        'closed_consultations_with_links': sa.select(due.c.conversation_id).distinct(),
        'links_at_cutoff': sa.select(due.c.id),
        'accounts_at_cutoff': due_accounts,
        'accounts_with_other_memberships': due_accounts.where(due.c.participant_id.in_(other_accounts)),
        'eligibility_records_on_affected_accounts': sa.select(EligibilityVerdict.id).where(
            EligibilityVerdict.participant_id.in_(due_accounts)),
        'mail_states_on_affected_accounts': sa.select(ReminderMailState.id).where(
            ReminderMailState.participant_id.in_(due_accounts)),
        'links_before_reveal_expiry': memberships.where(
            Conversation.closed_at <= cutoff, Conversation.closed_at > reveal_cutoff),
        'links_with_public_username': memberships.where(
            Conversation.closed_at <= cutoff, Participation.public_username.is_not(None)),
        'linked_recognition_grants': sa.select(RecognitionLink.selection_id).where(
            RecognitionLink.participation_id.in_(sa.select(due.c.id))),
        'linked_command_receipts': sa.select(CommandReceipt.id).join(due, linked(CommandReceipt)),
        'linked_content_flags': sa.select(ContentFlag.id).join(due, linked(ContentFlag)),
        'linked_pass_signals': sa.select(StatementPassSignal.id).join(due, linked(StatementPassSignal)),
        'linked_argument_choices': (sa.select(ArgumentVote.id)
            .join(Argument, Argument.id == ArgumentVote.argument_id)
            .join(FeaturedStatement, FeaturedStatement.id == Argument.featured_statement_id)
            .join(due, linked(ArgumentVote, FeaturedStatement.conversation_id))),
        'linked_argument_side_states': (sa.select(ArgumentSideState.id)
            .join(FeaturedStatement, FeaturedStatement.id == ArgumentSideState.featured_statement_id)
            .join(due, linked(ArgumentSideState, FeaturedStatement.conversation_id))),
        'linked_opt_ins': sa.select(ReminderOptIn.id).where(
            ReminderOptIn.participation_id.in_(sa.select(due.c.id))),
        'linked_deliveries': sa.select(ReminderDelivery.id).where(
            ReminderDelivery.participation_id.in_(sa.select(due.c.id))),
    }
    # One statement, including on READ COMMITTED. No session autoflush or ORM hydration.
    counts = sa.select(*[
        sa.select(sa.func.count()).select_from(rows.subquery()).scalar_subquery().label(name)
        for name, rows in inventories.items()
    ])
    with db.engine.connect() as connection:
        return dict(connection.execute(counts).mappings().one())
