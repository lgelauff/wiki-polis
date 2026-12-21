"""Reminder rules (#577): who may send, who receives, and when a reminder expires.

Nothing here sends. The daily batch (services/reminder_batch.py) and the staff
run (services/reminder_staff_run.py) use these rules to decide what to record;
this module only reads the database.

The "unanswered items" type (#602) goes to people who still have more than a
site-wide number of statements to answer. How many a person has left is looked
up when the message is due and is never kept: ``over_unanswered_threshold``
hands back who is over the number, not anyone's count.
"""

import logging
from collections.abc import Callable, Iterable

import sqlalchemy as sa

from db import (
    ACCOUNT_KIND_WIKIMEDIA, AdminRole, ConversationBan, Participant, Participation,
    REMINDER_CHANNELS, ReminderOptIn, db,
)
from services.access import is_demo_conversation, is_gated_conversation, lost_access

log = logging.getLogger(__name__)

PHASE_OPENED = 'phase_opened'
PHASE_CLOSING = 'phase_closing'
RESULTS = 'results'
UNANSWERED = 'unanswered'
REMINDER_TYPES = (PHASE_OPENED, PHASE_CLOSING, RESULTS, UNANSWERED)
# What the two ticks on the join screen switch on. "Unanswered items" is not among
# them, on either channel: Proto looks at how much the person has answered to send
# it, and a talk-page note is public, so it needs its own tick on the reminder
# settings page (#602).
JOIN_TICK_TYPES = (PHASE_OPENED, PHASE_CLOSING, RESULTS)
# The staff dry run shows each staff member's outcome by username. For "unanswered
# items" that would tell a super admin who has many statements left, so the staff
# run leaves the type out.
STAFF_RUN_TYPES = (PHASE_OPENED, PHASE_CLOSING, RESULTS)
# What a super admin can queue for participants (#576 c): the staff run's three, and the
# "unanswered items" reminder (#602), which goes only to those over the threshold when
# a run hands it out.
PARTICIPANT_QUEUE_TYPES = (*STAFF_RUN_TYPES, UNANSWERED)

# "Unanswered items" (#602): sent to people with MORE than this many statements left
# to answer. One site-wide number (REMINDERS_UNANSWERED_THRESHOLD), 5 for now (Q69).
# The message says "more than <this number>", never how many the person has left, so
# the number is not allowed to go lower: a small number says nearly as much as a count.
DEFAULT_UNANSWERED_THRESHOLD = 5
MIN_UNANSWERED_THRESHOLD = 5
# The phases in which the count is known: Explore, where people answer the statements
# of the consultation's Polis conversation. No other phase has this reminder yet.
UNANSWERED_PHASES = ('submission',)


def mail_title(conversation) -> str:
    """The name reminders and the updates download use for a consultation (#688): its
    short title when the organizer gave one, else its full title."""
    return (getattr(conversation, 'short_title', None) or '').strip() or conversation.title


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


def unanswered_threshold_from(value) -> int:
    """The configured threshold; empty, not a whole number or below the minimum means 5."""
    text = str(value).strip()
    if not text:
        return DEFAULT_UNANSWERED_THRESHOLD
    try:
        threshold = int(text)
    except ValueError:
        log.error('REMINDERS_UNANSWERED_THRESHOLD is not a whole number; using %s',
                  DEFAULT_UNANSWERED_THRESHOLD)
        return DEFAULT_UNANSWERED_THRESHOLD
    if threshold < MIN_UNANSWERED_THRESHOLD:
        log.error('REMINDERS_UNANSWERED_THRESHOLD is below %s; using %s',
                  MIN_UNANSWERED_THRESHOLD, DEFAULT_UNANSWERED_THRESHOLD)
        return DEFAULT_UNANSWERED_THRESHOLD
    return threshold


def over_unanswered_threshold(
    conversation, participations: Iterable[Participation], *, threshold: int,
    subject: Callable[[Participant, object], str | None],
    progress: Callable[[str, list], dict | None],
) -> set[int]:
    """The ids of the participations with more than ``threshold`` statements left to
    answer in this consultation (#602).

    One lookup for all of them: ``progress(polis_id, subjects)`` is Polis's count per
    person (``PolisServerClient.get_statement_progress_for_participants``, one query),
    and ``subject(participant, conversation)`` is the name Polis knows the person by
    there. The counts stay inside this function: only who is over the number leaves
    it, and nothing is logged about a person.

    When the answer cannot be had (Polis's database is unreachable, or the person has
    no subject), nobody is over the number: no reminder is sent on a guess.
    """
    subjects = {joined.id: subject(joined.participant, conversation)
                for joined in participations}
    known = [name for name in subjects.values() if name]
    if not known:
        return set()
    counts = progress(conversation.polis_id, known)
    if counts is None:
        log.error('reminders: unanswered counts unavailable for consultation %s; '
                  'nobody gets that reminder now', conversation.id)
        return set()
    return {joined_id for joined_id, name in subjects.items()
            if name and name in counts and counts[name]['remaining'] > threshold}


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


# The organizer's choice per consultation (owner Q161, Q162, 2026-12-10), and the
# channels each choice allows.
REMINDER_CHANNEL_CHOICES = {'email': ('email',), 'talk': ('talk',), 'both': ('email', 'talk')}
DEFAULT_REMINDER_CHANNELS = 'email'


def allowed_channels(conversation) -> tuple[str, ...]:
    """The channels the organizer allows for this consultation's reminders. A value the
    code does not know allows the default, wiki-mail only."""
    choice = getattr(conversation, 'reminder_channels', None)
    return REMINDER_CHANNEL_CHOICES.get(choice, REMINDER_CHANNEL_CHOICES[DEFAULT_REMINDER_CHANNELS])


def recipients(conversation, channel: str, reminder_type: str, *,
               among: Iterable[int] | None = None) -> list[Participation]:
    """Joined participants with a Wikimedia account who asked for this message type
    on this channel (#576 part b: their own choice, per channel and message type).

    Access-code accounts, demo accounts and people with an active ban in this
    consultation are never recipients. People who were invited but never joined
    have no participation, so they are not here either.

    Someone who joined and has since lost access (the consultation's access rule now
    refuses them, so they can only read) gets the final message and nothing else
    (Q70): every other type asks them to take part, which they cannot. This is read
    from what Proto has stored; nobody is asked about anyone for a reminder.

    A practice consultation has no recipients at all. A site admin can switch a
    consultation to practice after people opted in; the settings page does not
    list practice consultations, so nobody could see or stop those choices.

    Only on a channel the organizer allows (``allowed_channels``, owner Q161-Q163): a
    person who ticked both gets wiki-mail only when that is the choice, and someone who
    ticked only a channel that is not allowed gets nothing. Their ticks stay as they are.

    ``among`` keeps the answer to these participation ids (the batch asks about the
    one person it is about to message).
    """
    if channel not in REMINDER_CHANNELS:
        raise ValueError(f'unknown channel: {channel}')
    if reminder_type not in REMINDER_TYPES:
        raise ValueError(f'unknown reminder type: {reminder_type}')
    if is_demo_conversation(conversation):
        return []
    if channel not in allowed_channels(conversation):
        return []
    asked = db.session.query(ReminderOptIn.participation_id).filter(
        ReminderOptIn.channel == channel,
        ReminderOptIn.reminder_type == reminder_type,
    )
    query = (
        eligible_participations(conversation)
        .filter(Participation.id.in_(asked))
    )
    if among is not None:
        query = query.filter(Participation.id.in_(list(among)))
    people = query.order_by(Participation.id).all()
    if reminder_type != RESULTS and is_gated_conversation(conversation):
        people = [joined for joined in people if not lost_access(conversation, joined)]
    return people


def is_expired(reminder_type: str, phase_key: str | None, active_phases: set[str]) -> bool:
    """True when the reminder's moment has passed by its send day.

    ``active_phases`` is the consultation's state on the send day: the phase keys
    that are on, plus ``closed`` once it is permanently closed.

    - Phase opened, phase closing soon: expired once that phase is no longer on
      (it closed, or a later phase opened) or the consultation is closed.
    - Final message (results): only goes out once the consultation is closed;
      before that it is dropped as expired, never held for later.
    - Unanswered items: as a phase reminder, and only for a phase in which the count
      is known (``UNANSWERED_PHASES``); for any other phase it is expired.
    """
    if reminder_type in (PHASE_OPENED, PHASE_CLOSING):
        if not phase_key:
            raise ValueError(f'{reminder_type} needs a phase')
        return 'closed' in active_phases or phase_key not in active_phases
    if reminder_type == RESULTS:
        return 'closed' not in active_phases
    if reminder_type == UNANSWERED:
        if not phase_key:
            raise ValueError(f'{reminder_type} needs a phase')
        return ('closed' in active_phases or phase_key not in active_phases
                or phase_key not in UNANSWERED_PHASES)
    raise ValueError(f'unknown reminder type: {reminder_type}')
