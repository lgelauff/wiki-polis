"""A super admin's staff-only reminder run (#576): a dry run, or a real send.

One reminder for one consultation, recorded now and handed out at once by the
daily batch, to the consultation's staff only: organizers, moderators and super
admins who joined and asked for that message on a channel. Every rule of the batch applies (the
daily wiki-mail cap, one message per person per day and channel, expiry).

``run_staff_dry_run`` hands the batch the dry-run sender, so nothing reaches a
wiki. ``run_staff_send`` is the one place in Proto that builds the real sender
for a batch (tests/test_reminder_send_path.py pins that). Both go through
``_staff_run``, which works out the staff audience itself: no caller can pass
recipients, so the real sender never gets a participant without a staff role.

The per-person result is read back from the delivery rows the batch stores;
nothing else is stored, and no message text is kept.

A staff run is a reminder moment of its own (``Reminder.staff_run``; owner,
2026-12-10): it does not count as that day's participant reminder, so a staff run
and the participant reminder of the same type and phase can both exist for one
day, and a second staff run of that moment is refused. The scheduled run, a
trigger by hand and the queue's list leave staff-run reminders alone. Its
``dry_run`` rows still count toward the daily wiki-mail cap and the
one-message-per-day rule, as every dry run of the batch does. So a run can show
"held back" because of another run the same day.

The "unanswered items" type (#602) has no staff run (``STAFF_RUN_TYPES``): the
result is shown per username, and for that type "would send" means "has many
statements left to answer", which staff never learn about a named person.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Iterable

from sqlalchemy.exc import IntegrityError

from db import Participant, Participation, Reminder, ReminderDelivery, REMINDER_CHANNELS, db
from services import reminder_wikis
from services.reminder_batch import BatchBusy, DryRunSender, record_reminder, run_batch
from services.reminder_messages import MessageSettings
from services.reminder_sender import ClientFor, LiveSender, Sender
from services.reminders import (
    RESULTS, STAFF_RUN_TYPES, is_expired, recipients, staff_participant_ids,
)
from services.wiki_bot import WIKI_HOSTS


class ReminderExists(RuntimeError):
    """This consultation already has this reminder for today (one per moment; a staff
    run and a participant reminder are separate moments)."""


class RemindersPaused(RuntimeError):
    pass


class UnknownWiki(ValueError):
    """The consultation's reminder wiki is not one the bot knows."""


class NotDue(RuntimeError):
    """The message's moment has passed or not come (the batch would record it as expired)."""


class NoRecipients(RuntimeError):
    """No staff member joined and asked for this message, so the run would reach nobody."""


class SendUnavailable(RuntimeError):
    """A real send is not set up on this server: a bot login or Proto's address is missing."""


class CountsChanged(RuntimeError):
    """The recipients per channel are no longer the numbers the super admin confirmed."""


# Each of these means nothing was handed out, so nothing was sent.
REFUSALS = (ReminderExists, RemindersPaused, UnknownWiki, NotDue, NoRecipients,
            SendUnavailable, CountsChanged, BatchBusy)


@dataclass(frozen=True)
class StaffRun:
    reminder_id: int
    rows: list[dict]


def staff_state(conversation, *, admin_usernames: Iterable[str], phase_key: str,
                active_phases: Callable) -> dict:
    """What a staff run would reach: staff recipients per channel, the wiki, and the
    message types that are due now (a type that would only be recorded as expired is
    left out)."""
    phases = active_phases(conversation)
    staff = staff_participant_ids(conversation, admin_usernames=admin_usernames)
    wiki = conversation.reminder_wiki
    due = [kind for kind in STAFF_RUN_TYPES
           if not is_expired(kind, _phase_for(kind, phase_key), phases)]
    return {
        'wiki': wiki,
        'wikiHost': WIKI_HOSTS.get(wiki),
        'automatedSendApproved': reminder_wikis.is_approved(wiki),
        'reminderTypes': due,
        # Per message type, since people choose their reminders per type (#576 part b),
        # and only for the types a run can be made for now: with one staff member a
        # count is that person's choice, so no count is given beyond what a run shows.
        'counts': {kind: _staff_counts(conversation, kind, staff) for kind in due},
    }


def _phase_for(reminder_type: str, phase_key: str) -> str:
    """The phase a reminder is stored under: the final message has none."""
    return '' if reminder_type == RESULTS else phase_key


def _staff_recipients(conversation, channel: str, reminder_type: str,
                      staff: set[int]) -> list[Participation]:
    """The recipients of this message type on this channel who are staff: joined, asked
    for it, and in ``staff``."""
    return [person for person in recipients(conversation, channel, reminder_type)
            if person.participant_id in staff]


def _staff_counts(conversation, reminder_type: str, staff: set[int]) -> dict[str, int]:
    """Per channel, how many staff asked for this message type."""
    return {channel: len(_staff_recipients(conversation, channel, reminder_type, staff))
            for channel in REMINDER_CHANNELS}


def run_staff_dry_run(
    conversation, reminder_type: str, *, phase_key: str, now: datetime,
    triggered_by: Participant, admin_usernames: Iterable[str],
    active_phases: Callable, email_cap: int, paused: bool,
) -> StaffRun:
    """Record the reminder and run the batch for it, staff only, in dry run."""
    return _staff_run(
        conversation, reminder_type, sender=DryRunSender(), phase_key=phase_key, now=now,
        triggered_by=triggered_by, admin_usernames=admin_usernames,
        active_phases=active_phases, email_cap=email_cap, paused=paused)


def run_staff_send(
    conversation, reminder_type: str, *, phase_key: str, now: datetime,
    triggered_by: Participant, admin_usernames: Iterable[str],
    active_phases: Callable, email_cap: int, paused: bool,
    confirmed_counts: dict[str, int], client_for: ClientFor | None,
    messages: MessageSettings | None,
) -> StaffRun:
    """Record the reminder and send it for real, to this consultation's staff only.

    ``confirmed_counts`` are the recipients per channel the super admin saw in the
    confirm step; if they no longer hold, nothing is recorded or sent.
    ``client_for`` and ``messages`` are None when the server is not set up to send.
    """
    if (client_for is None or messages is None
            or not reminder_wikis.is_approved(conversation.reminder_wiki)):
        raise SendUnavailable()
    with LiveSender(client_for=client_for, messages=messages,
                    destination_allowed=reminder_wikis.is_approved) as sender:
        return _staff_run(
            conversation, reminder_type, sender=sender, phase_key=phase_key, now=now,
            triggered_by=triggered_by, admin_usernames=admin_usernames,
            active_phases=active_phases, email_cap=email_cap, paused=paused,
            confirmed_counts=confirmed_counts)


def _staff_run(
    conversation, reminder_type: str, *, sender: Sender, phase_key: str, now: datetime,
    triggered_by: Participant, admin_usernames: Iterable[str],
    active_phases: Callable, email_cap: int, paused: bool,
    confirmed_counts: dict[str, int] | None = None,
) -> StaffRun:
    """Record the reminder and run the batch for it with ``sender``, staff only.

    The reminder and its staff deliveries are recorded in one commit, so no other
    run ever sees the reminder unrecorded; the batch then only hands them out.
    The audience is worked out here and nowhere else, and read again for each
    message, so someone whose role ended during the run gets nothing.
    """
    if reminder_type not in STAFF_RUN_TYPES:
        raise ValueError(reminder_type)
    if paused:
        raise RemindersPaused()
    if not reminder_wikis.is_known_wiki(conversation.reminder_wiki):
        raise UnknownWiki(conversation.reminder_wiki)
    phase = _phase_for(reminder_type, phase_key)
    phases = active_phases(conversation)
    if is_expired(reminder_type, phase, phases):
        raise NotDue()
    admin_usernames = tuple(admin_usernames)

    def audience(conv):
        if conv.id != conversation.id:
            return set()
        return staff_participant_ids(conversation, admin_usernames=admin_usernames)

    counts = _staff_counts(conversation, reminder_type, audience(conversation))
    if not any(counts.values()):
        raise NoRecipients()
    # Only another staff run of this moment is in the way: a participant reminder for
    # today is a moment of its own (owner, 2026-12-10).
    moment = Reminder.query.filter_by(
        conversation_id=conversation.id, reminder_type=reminder_type, phase_key=phase,
        send_day=now.date(), staff_run=True).first()
    if moment is not None:
        raise ReminderExists()
    if confirmed_counts is not None and confirmed_counts != counts:
        raise CountsChanged()

    reminder = Reminder(conversation_id=conversation.id, reminder_type=reminder_type,
                        phase_key=phase, send_day=now.date(), created_by_id=triggered_by.id,
                        staff_run=True)

    def as_confirmed():
        # The recipients are read again when the rows are recorded, so someone who
        # ticked a channel since the count above would be added. What is recorded
        # must be what was confirmed, or nothing is recorded.
        if confirmed_counts is None:
            return
        recorded = {
            channel: ReminderDelivery.query.filter_by(
                reminder_id=reminder.id, channel=channel, status='pending').count()
            for channel in REMINDER_CHANNELS}
        if recorded != confirmed_counts:
            raise CountsChanged()

    try:
        db.session.add(reminder)
        db.session.flush()
        record_reminder(reminder, phases, now, audience=audience, before_commit=as_confirmed)
    except IntegrityError:
        db.session.rollback()
        raise ReminderExists() from None
    except CountsChanged:
        db.session.rollback()
        raise
    try:
        run_batch(now.date(), now=now, active_phases=active_phases, sender=sender,
                  email_cap=email_cap, reminder_id=reminder.id,
                  triggered_by_id=triggered_by.id, audience=audience)
    except BatchBusy:
        # This run's batch never started. The reminder was committed before the lock
        # was asked for, so the run that holds the lock may have picked it up and be
        # handing out its rows. Only rows nobody took are removed; the reminder goes
        # only if none are left, and then the admin can retry. Otherwise it stays,
        # with what the other run did, and this moment counts as used.
        db.session.rollback()
        (ReminderDelivery.query
         .filter_by(reminder_id=reminder.id, status='pending', claimed_at=None)
         .delete(synchronize_session=False))
        taken = ReminderDelivery.query.filter_by(reminder_id=reminder.id).count()
        if not taken:
            Reminder.query.filter_by(id=reminder.id).delete(synchronize_session=False)
        db.session.commit()
        if taken:
            raise ReminderExists() from None
        raise
    except BaseException:
        # Rows this run did not hand out are closed, so no later run hands them out
        # with another sender. A claimed row is left to the batch's own stale-claim rule.
        db.session.rollback()
        (ReminderDelivery.query
         .filter_by(reminder_id=reminder.id, status='pending', claimed_at=None)
         .update({'status': 'skipped_expired'}, synchronize_session=False))
        db.session.commit()
        raise
    return StaffRun(reminder_id=reminder.id, rows=staff_run_rows(reminder.id))


def staff_run_rows(reminder_id: int) -> list[dict]:
    """Per person and channel: the username and what happened."""
    rows = (
        db.session.query(Participant.mw_username, ReminderDelivery)
        .join(Participation, Participation.id == ReminderDelivery.participation_id)
        .join(Participant, Participant.id == Participation.participant_id)
        .filter(ReminderDelivery.reminder_id == reminder_id)
        .order_by(Participant.mw_username, ReminderDelivery.channel)
        .all()
    )
    return [{
        'username': username, 'channel': row.channel, 'status': row.status,
        'reason': row.reason, 'errorCode': row.error_code,
    } for username, row in rows]
