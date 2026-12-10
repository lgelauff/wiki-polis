"""Reminder rules (#577): who may send, who receives, and when a reminder expires.

Nothing here sends. The daily batch (services/reminder_batch.py) and the staff
run (services/reminder_staff_run.py) use these rules to decide what to record;
this module only reads the database.
"""

from collections.abc import Iterable

import sqlalchemy as sa

from db import (
    ACCOUNT_KIND_WIKIMEDIA, AdminRole, ConversationBan, Participant, Participation,
    REMINDER_CHANNELS, ReminderOptIn, db,
)
from services.access import is_demo_conversation

PHASE_OPENED = 'phase_opened'
PHASE_CLOSING = 'phase_closing'
RESULTS = 'results'
# "Unanswered items" follows in its own PR: it needs each person's unvoted count from Polis.
REMINDER_TYPES = (PHASE_OPENED, PHASE_CLOSING, RESULTS)


def can_send_reminders(participant: Participant | None, conversation,
                       *, admin_usernames: Iterable[str] = ()) -> bool:
    """Super admins only, hardcoded. Organizers come later as a code change."""
    if participant is None:
        return False
    if participant.is_global_admin:
        return True
    return bool(participant.mw_username) and participant.mw_username in set(admin_usernames)


def staff_participant_ids(conversation, *, admin_usernames: Iterable[str] = ()) -> set[int]:
    """Who counts as staff for a staff-only reminder (#576): an organizer or moderator
    of this consultation, or a super admin.

    A filter on ``recipients``, never a reason to message someone: staff who did
    not join, or did not ask for the message on a channel, are not recipients either.
    """
    ids = {row.participant_id for row in
           AdminRole.query.filter_by(conversation_id=conversation.id)}
    configured = [name for name in admin_usernames if name]
    super_admins = Participant.query.filter(Participant.is_global_admin.is_(True))
    if configured:
        super_admins = Participant.query.filter(sa.or_(
            Participant.is_global_admin.is_(True), Participant.mw_username.in_(configured)))
    ids.update(person.id for person in super_admins)
    return ids


def eligible_participations(conversation):
    """Query of the participations in this consultation that may get a reminder at all:
    joined, with a Wikimedia account that has a username, not a demo account and not
    under an active ban here. Access-code accounts are never in it.

    One copy of the rule, for ``recipients`` and for the site admins' download of who
    agreed to updates (services/updates_download.py, #323). A practice consultation is
    the caller's check: it has nobody.
    """
    banned = db.session.query(ConversationBan.participant_id).filter(
        ConversationBan.conversation_id == conversation.id,
        ConversationBan.lifted_at.is_(None),
    )
    return (
        Participation.query
        .join(Participant, Participant.id == Participation.participant_id)
        .filter(
            Participation.conversation_id == conversation.id,
            Participant.account_kind == ACCOUNT_KIND_WIKIMEDIA,
            Participant.mw_username.isnot(None),
            Participant.is_demo.is_(False),
            Participation.participant_id.notin_(banned),
        )
    )


def recipients(conversation, channel: str, reminder_type: str) -> list[Participation]:
    """Joined participants with a Wikimedia account who asked for this message type
    on this channel (#576 part b: their own choice, per channel and message type).

    Access-code accounts, demo accounts and people with an active ban in this
    consultation are never recipients. People who were invited but never joined
    have no participation, so they are not here either.

    A practice consultation has no recipients at all. A site admin can switch a
    consultation to practice after people opted in; the settings page does not
    list practice consultations, so nobody could see or stop those choices.
    """
    if channel not in REMINDER_CHANNELS:
        raise ValueError(f'unknown channel: {channel}')
    if reminder_type not in REMINDER_TYPES:
        raise ValueError(f'unknown reminder type: {reminder_type}')
    if is_demo_conversation(conversation):
        return []
    asked = db.session.query(ReminderOptIn.participation_id).filter(
        ReminderOptIn.channel == channel,
        ReminderOptIn.reminder_type == reminder_type,
    )
    return (
        eligible_participations(conversation)
        .filter(Participation.id.in_(asked))
        .order_by(Participation.id)
        .all()
    )


def is_expired(reminder_type: str, phase_key: str | None, active_phases: set[str]) -> bool:
    """True when the reminder's moment has passed by its send day.

    ``active_phases`` is the consultation's state on the send day: the phase keys
    that are on, plus ``closed`` once it is permanently closed.

    - Phase opened, phase closing soon: expired once that phase is no longer on
      (it closed, or a later phase opened) or the consultation is closed.
    - Final message (results): only goes out once the consultation is closed;
      before that it is dropped as expired, never held for later.
    """
    if reminder_type in (PHASE_OPENED, PHASE_CLOSING):
        if not phase_key:
            raise ValueError(f'{reminder_type} needs a phase')
        return 'closed' in active_phases or phase_key not in active_phases
    if reminder_type == RESULTS:
        return 'closed' not in active_phases
    raise ValueError(f'unknown reminder type: {reminder_type}')
