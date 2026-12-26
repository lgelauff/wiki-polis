"""Aggregate-only, local preflight for identity continuity and retention (#96, #570)."""

from datetime import datetime, timedelta, timezone

import sqlalchemy as sa

from db import (ACCOUNT_KIND_WIKIMEDIA, Conversation, EligibilityVerdict, Participant,
                Participation, ReminderDelivery, ReminderOptIn, db)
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
