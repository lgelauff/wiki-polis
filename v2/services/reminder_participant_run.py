"""Participant reminders (#576 part c): a super admin queues one, a run hands it out.

Three things happen here, and nothing else reaches participants:

- ``queue``: a super admin picks a message type and a day (UTC) for one
  consultation. That stores one reminder moment and nothing more: who gets it is
  worked out when it is handed out, from the reminder settings of that moment.
- ``run`` without a reminder: the scheduled run (``flask process-reminders``). It
  hands out what was queued for that day, on the wikis where the bot is approved
  for automatic sends (``AUTOMATED_SEND_WIKIS``).
- ``run_by_hand`` (and ``run`` with a reminder, the command's ``--reminder``): a
  super admin hands out one queued reminder now, on any wiki the bot knows.

Participant sends are a dry run (owner, B6-7 a): until the bot's trial on nlwiki
(#581) has passed, nothing is sent to participants. So no function here takes a
sender. The sender is named once, in ``_SENDER``; ``_dry_run_sender`` refuses
anything else, and ``run_batch`` itself refuses the real sender on a run that is
not narrowed to an audience. Going live for participants is a change to this
module and to that check, by a reviewed PR, not a setting.

Everything returned from here is a count: no username, no pseudonym, no row id of
a delivery.
"""

from datetime import date, datetime, timedelta
from typing import Callable

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from db import Participant, Reminder, ReminderDelivery, REMINDER_CHANNELS, db
from services import reminder_wikis
from services.reminder_batch import (
    BatchResult, DryRunSender, OverThreshold, UnknownReminderWiki, mail_room_today, run_batch,
)
from services.reminder_staff_run import (
    NotDue, ReminderExists, RemindersPaused, UnknownWiki,
)
from services.reminders import PARTICIPANT_QUEUE_TYPES, RESULTS, is_expired, recipients
from services.wiki_bot import WIKI_HOSTS

# A reminder can be queued for today or up to this many days ahead (UTC).
MAX_DAYS_AHEAD = 31

# The one place that says which sender participants get (B6-7 a): the dry run.
_SENDER = DryRunSender


class ParticipantSendsAreDryRun(RuntimeError):
    """A participant run was about to use a sender other than the dry run."""


class DayNotAllowed(ValueError):
    """The day is before today (UTC) or too far ahead."""


class NotYet(RuntimeError):
    """The reminder's day has not come: it cannot be handed out yet."""


class QueuedReminderNotFound(LookupError):
    """No such reminder on this consultation."""


def _dry_run_sender() -> DryRunSender:
    """The sender of every participant run. Exactly the dry run, not a subclass:
    anything else stops the run before a row is touched."""
    sender = _SENDER()
    if type(sender) is not DryRunSender:
        raise ParticipantSendsAreDryRun()
    return sender


def run(day: date, *, now: datetime, active_phases: Callable, email_cap: int,
        paused: bool | Callable[[], bool] = False, reminder_id: int | None = None,
        triggered_by_id: int | None = None,
        over_threshold: OverThreshold | None = None) -> BatchResult:
    """One reminder run for participants, in dry run: the scheduled run, or a super
    admin's trigger of one reminder (``reminder_id`` and ``triggered_by_id``).
    ``over_threshold`` is the batch's lookup for the "unanswered items" type (#602)."""
    return run_batch(day, now=now, active_phases=active_phases, sender=_dry_run_sender(),
                     email_cap=email_cap, paused=paused, reminder_id=reminder_id,
                     triggered_by_id=triggered_by_id, over_threshold=over_threshold)


def _phase_for(reminder_type: str, phase_key: str) -> str:
    """The phase a reminder is stored under: the final message has none."""
    return '' if reminder_type == RESULTS else phase_key


def _counts(conversation, reminder_type: str) -> dict:
    return {channel: len(recipients(conversation, channel, reminder_type))
            for channel in REMINDER_CHANNELS}


def over_cap(emails: int, send_day: date, *, now: datetime, email_cap: int) -> int:
    """How many of ``emails`` wiki-mails would be over the daily cap on ``send_day``.

    For today the mails already handed out today count; for a later day only the
    cap itself is known. The cap is shared by every consultation, so this is an
    estimate either way.
    """
    room = mail_room_today(now, email_cap) if send_day == now.date() else email_cap
    return max(emails - room, 0)


def _outcomes(reminder_ids: list[int]) -> dict[int, list[dict]]:
    """Per reminder: how many rows per channel and status. Counts only."""
    outcomes: dict[int, list[dict]] = {reminder_id: [] for reminder_id in reminder_ids}
    if not reminder_ids:
        return outcomes
    counted = (
        db.session.query(ReminderDelivery.reminder_id, ReminderDelivery.channel,
                         ReminderDelivery.status, sa.func.count())
        .filter(ReminderDelivery.reminder_id.in_(reminder_ids))
        .group_by(ReminderDelivery.reminder_id, ReminderDelivery.channel,
                  ReminderDelivery.status)
        .order_by(ReminderDelivery.reminder_id, ReminderDelivery.channel,
                  ReminderDelivery.status)
    )
    for reminder_id, channel, status, count in counted:
        outcomes[reminder_id].append({'channel': channel, 'status': status, 'count': count})
    return outcomes


def state(conversation, *, phase_key: str, active_phases: Callable, now: datetime,
          email_cap: int) -> dict:
    """What a super admin sees before queueing: the wiki and whether the bot is
    approved there, the message types that are due now with how many participants
    asked for each per channel, today's room under the wiki-mail cap, and this
    consultation's reminders that are still waiting or are for today or later."""
    phases = active_phases(conversation)
    wiki = conversation.reminder_wiki
    today = now.date()
    # The types a super admin can queue by hand: the staff run's three and "unanswered
    # items" (#602). For that one the counts are who switched it on; a run then hands it
    # only to those over the threshold.
    due = [kind for kind in PARTICIPANT_QUEUE_TYPES
           if not is_expired(kind, _phase_for(kind, phase_key), phases)]
    listed = (
        Reminder.query
        # A staff run's reminder is not a participant reminder (owner, 2026-12-10).
        .filter(Reminder.conversation_id == conversation.id,
                Reminder.staff_run.is_(False),
                sa.or_(Reminder.send_day >= today, Reminder.recorded_at.is_(None)))
        .order_by(Reminder.send_day, Reminder.id)
        .all()
    )
    outcomes = _outcomes([reminder.id for reminder in listed])
    return {
        'wiki': wiki,
        'wikiHost': WIKI_HOSTS.get(wiki),
        'automatedSendApproved': reminder_wikis.is_approved(wiki),
        'today': today.isoformat(),
        'lastDay': (today + timedelta(days=MAX_DAYS_AHEAD)).isoformat(),
        'reminderTypes': due,
        'counts': {kind: _counts(conversation, kind) for kind in due},
        'emailCap': email_cap,
        'emailRoomToday': mail_room_today(now, email_cap),
        'reminders': [{
            'reminderId': reminder.id,
            'reminderType': reminder.reminder_type,
            'sendDay': reminder.send_day.isoformat(),
            'handled': reminder.recorded_at is not None,
            'outcomes': outcomes[reminder.id],
        } for reminder in listed],
    }


def queue(conversation, reminder_type: str, send_day: date, *, phase_key: str,
          now: datetime, queued_by: Participant, active_phases: Callable,
          paused: bool) -> Reminder:
    """Store one reminder for ``send_day``. Nothing is recorded per person and
    nothing is handed out: a run does that, on or after the day."""
    if reminder_type not in PARTICIPANT_QUEUE_TYPES:
        raise ValueError(reminder_type)
    if paused:
        raise RemindersPaused()
    if not reminder_wikis.is_known_wiki(conversation.reminder_wiki):
        raise UnknownWiki(conversation.reminder_wiki)
    today = now.date()
    if not today <= send_day <= today + timedelta(days=MAX_DAYS_AHEAD):
        raise DayNotAllowed(send_day)
    phase = _phase_for(reminder_type, phase_key)
    if is_expired(reminder_type, phase, active_phases(conversation)):
        raise NotDue()
    # A staff run on that day is a moment of its own and does not stand in the way
    # (owner, 2026-12-10).
    moment = Reminder.query.filter_by(
        conversation_id=conversation.id, reminder_type=reminder_type, phase_key=phase,
        send_day=send_day, staff_run=False).first()
    if moment is not None:
        raise ReminderExists()
    reminder = Reminder(conversation_id=conversation.id, reminder_type=reminder_type,
                        phase_key=phase, send_day=send_day, created_by_id=queued_by.id)
    try:
        db.session.add(reminder)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise ReminderExists() from None
    return reminder


def queued_counts(conversation, reminder: Reminder, *, now: datetime, email_cap: int) -> dict:
    """What the queue's audit row keeps: how many participants ask for this message
    per channel at this moment, and how many wiki-mails would be over the cap."""
    counts = _counts(conversation, reminder.reminder_type)
    return {**counts, 'email_over_cap': over_cap(counts['email'], reminder.send_day, now=now,
                                                 email_cap=email_cap)}


def run_by_hand(conversation, reminder_id: int, *, now: datetime, triggered_by: Participant,
                active_phases: Callable, email_cap: int, paused: bool,
                over_threshold: OverThreshold | None = None) -> dict:
    """A super admin hands out one of this consultation's reminders now, on any wiki
    the bot knows, in dry run. Returns the reminder's rows per channel and status.

    A staff run's reminder is not one of them: only that staff run hands it out, so it
    is not found here."""
    reminder = db.session.get(Reminder, reminder_id)
    if (reminder is None or reminder.conversation_id != conversation.id
            or reminder.staff_run):
        raise QueuedReminderNotFound(reminder_id)
    if paused:
        raise RemindersPaused()
    if reminder.send_day > now.date():
        raise NotYet()
    try:
        run(now.date(), now=now, active_phases=active_phases, email_cap=email_cap,
            reminder_id=reminder.id, triggered_by_id=triggered_by.id,
            over_threshold=over_threshold)
    except UnknownReminderWiki as exc:
        raise UnknownWiki(str(exc)) from None
    return {
        'reminderId': reminder.id,
        'reminderType': reminder.reminder_type,
        'sendDay': reminder.send_day.isoformat(),
        'outcomes': _outcomes([reminder.id])[reminder.id],
    }
