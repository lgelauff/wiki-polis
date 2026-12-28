"""The daily reminder batch (#577): who gets what today, recorded and handed out.

``run_batch`` handles one day. For each reminder due that day it records one
delivery per recipient and channel, then hands each person at most one message
per channel and day: everything due for them is combined into it, and the other
rows are marked ``combined``. Wiki-mail stops at the daily cap, least recently
mailed first; the rest are ``not_sent_limit`` and are not retried.

Safety, in order of the steps:

- One run at a time (a database lock on MariaDB, services/reminder_lock.py); a
  second run stops at once.
- A reminder's deliveries are recorded once (``recorded_at``).
- Each person's message is claimed, sent and saved on its own, so a crash leaves
  at most one message unsettled. A claim left unsettled is later recorded as
  ``failed``/``outcome_unknown`` and never resent: it may have gone out.
- Just before sending, the person must still be a recipient (their reminder
  settings, bans) and the reminder must not have expired.
- The cap and the one-a-day rule count every message that may have gone out,
  including one still being sent and one whose outcome is unknown.
- The run checks that it still holds its lock before each message.

An account that cannot receive wiki-mail (#579, only the sender's ``not_emailable``,
never ``refused``): on the first miss the person gets one note on their talk page,
once ever, and the mail waits a day (``delayed_not_emailable``); the next day's run
tries it again together with anything new. A miss on a later day, at least 20 hours
after the note, pauses wiki-mail
for the person, with no second note; a paused person's mail is recorded as
``failed``/``not_emailable`` without asking the wiki. The note is claimed and
committed before it is posted (services/reminder_mail_state.py), and it counts as
that day's talk-page message on that wiki.

The "unanswered items" type (#602) goes only to people who have more statements
left to answer than the site-wide number. The run is handed a lookup
(``over_threshold``) that answers "who of these is over the number" and nothing
else: no count reaches this module, a row, a log line or the result. A row for
this type exists only for someone who was over the number when it was recorded,
the question is asked again just before sending, and the next run on a later
day unlinks the rows of this type from their person (``unlink_unanswered``;
a paused run does that too), so what stays is how many went out, not to whom.
Without a lookup, or without an answer, nobody gets this type. A staff run
does not count a row of this type as the person's message of the day: its
result is shown by username, and "held back" would give the row away.

The sender is passed in (services/reminder_sender.py). Every caller passes the
dry run, which records what it would send and calls no wiki, except a super
admin's real send to a consultation's staff (services/reminder_staff_run.py).
The real sender is refused on a run that is not narrowed to an audience:
participant sends stay a dry run (#576 part c, owner B6-7 a). Nothing here logs
or returns a username or any message text.
"""

import logging
import random
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from time import monotonic
from typing import Callable

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from db import (
    Conversation, Participation, Reminder, ReminderDelivery, ReminderMailSlot, REMINDER_CHANNELS,
    REMINDER_DELAYED_NOT_EMAILABLE, REMINDER_DELIVERY_STATUSES, REMINDER_FAILURE_REASONS,
    REMINDER_NOTE_STATUSES, db,
)
from services import reminder_mail_state, reminder_wikis
from services.reminder_lock import (  # noqa: F401  (part of this module's names)
    BatchBusy, LockLost, lock_name, single_flight,
)
from services.reminder_sender import (  # noqa: F401  (as above)
    DryRunSender, LiveSender, Outcome, Sender,
)
from services.reminder_settings import can_get_reminders
from services.reminders import UNANSWERED, is_expired, recipients

log = logging.getLogger(__name__)

RETENTION_AFTER_LAST_MESSAGE = timedelta(days=14)
STALE_CLAIM = timedelta(minutes=30)
# A miss pauses wiki-mail (#579) only on a later UTC day than the note and at least
# this long after it.
PAUSE_NOT_BEFORE = timedelta(hours=20)
MAX_EMAIL_CAP = 20            # Wikimedia's limit for an unflagged bot
# A dry run counts as delivered for the cap and the one-a-day rule, so a dry run
# shows what a live run would do; it also uses up that day's room (#576).
_DELIVERED = ('sent', 'dry_run')
_DELAYED = REMINDER_DELAYED_NOT_EMAILABLE
# Only the batch can hold a message for later or combine it with another.
_SENDER_STATUSES = set(REMINDER_DELIVERY_STATUSES) - {'pending', 'combined', _DELAYED}
_NOT_EMAILABLE = 'not_emailable'

# "Who of these participations has more unanswered statements than the site-wide
# number, in this consultation?" Answers with participation ids, never with a count.
OverThreshold = Callable[[Conversation, list], set]


@dataclass
class BatchResult:
    paused: bool = False
    day: date | None = None
    due: list = field(default_factory=list)              # reminder ids handled in this run
    waiting_for_trigger: list = field(default_factory=list)   # ids on a wiki not approved
    unknown_wiki: list = field(default_factory=list)     # ids on a wiki the bot doesn't know
    missed: list = field(default_factory=list)           # ids whose day passed unrecorded
    this_run: Counter = field(default_factory=Counter)   # (channel, status) -> rows settled now
    totals: Counter = field(default_factory=Counter)     # (channel, status) -> all rows so far
    blocked_wikis: set = field(default_factory=set)
    stale_claims: int = 0
    unlinked: int = 0
    notes: Counter = field(default_factory=Counter)      # #579 notes: how each ended -> count
    mail_paused: int = 0                                 # people whose wiki-mail this run paused


class ReminderNotFound(LookupError):
    pass


class StaffRunReminder(RuntimeError):
    """A trigger without an audience named a staff run's reminder. Only the staff run
    that made it hands it out (owner, 2026-12-10)."""


class UnknownReminderWiki(ValueError):
    """The consultation's reminder wiki is not one the bot knows."""


class TriggerNeedsSuperAdmin(PermissionError):
    """A super admin's trigger must say which super admin triggers it."""


class LiveSendNeedsAudience(PermissionError):
    """The real sender was handed to a run with no audience, which is a run for
    participants. Participant sends are a dry run (#576 part c, owner B6-7 a)."""


def email_cap_from(value) -> int:
    """The configured daily wiki-mail cap, kept within 0..20; a bad value means 5."""
    try:
        cap = int(str(value).strip()) if str(value).strip() else 5
    except ValueError:
        log.error('REMINDERS_EMAIL_DAILY_CAP is not a whole number; using 5')
        return 5
    if cap < 0:
        log.error('REMINDERS_EMAIL_DAILY_CAP is negative; using 5')
        return 5
    return min(cap, MAX_EMAIL_CAP)


def run_batch(
    day: date, *, now: datetime, active_phases: Callable[[Conversation], set[str]],
    sender: Sender, email_cap: int, paused: bool | Callable[[], bool] = False,
    approved: dict[str, str] | None = None, reminder_id: int | None = None,
    triggered_by_id: int | None = None,
    audience: Callable[[Conversation], set[int]] | None = None,
    over_threshold: OverThreshold | None = None,
) -> BatchResult:
    """Handle one day's reminders.

    The scheduled run (``reminder_id`` empty) handles every reminder due on
    ``day`` whose consultation's wiki is approved for automatic sends; the
    others wait for a super admin. A reminder on an approved wiki whose day
    passed unrecorded (the job did not run, or reminders were paused) is
    recorded as ``skipped_expired``, as #577 says.

    A super admin's trigger (``reminder_id`` and ``triggered_by_id``) handles
    that one reminder now, on any wiki the bot knows, and records who
    triggered it first and when.

    Wiki-mail delayed the day before (#579) goes again: in the scheduled run on
    every approved wiki, in a trigger only for the triggered reminder itself.

    ``paused`` may be a callable; it is checked before the run and between
    messages. The command's pause comes from the environment, which a running
    process never re-reads, so in practice it is read at the start of a run.

    ``audience`` (a super admin's trigger only) narrows the recipients to the
    participant ids it returns for the consultation, for a staff-only run
    (#576). It only removes people: everyone left must still be a recipient.

    ``over_threshold`` answers who has more unanswered statements than the
    site-wide number (#602), when a reminder of that type is recorded and again
    just before each message. Left out, nobody gets that type.

    The real sender (``LiveSender``) is refused without an ``audience``
    (``LiveSendNeedsAudience``): a run that is not narrowed reaches participants.
    """
    if isinstance(sender, LiveSender) and audience is None:
        # Before anything else, the pause included: a run without an audience reaches
        # participants, and nothing real goes to participants (B6-7 a).
        raise LiveSendNeedsAudience()
    is_paused = paused if callable(paused) else (lambda: paused)
    result = BatchResult(day=day)
    if is_paused():
        result.paused = True
        # A pause must not keep "unanswered items" rows linked to their people (#602).
        # Outside the run lock, and safe there: see unlink_unanswered.
        result.unlinked = unlink_unanswered(now)
        return result
    if reminder_id is not None and triggered_by_id is None:
        raise TriggerNeedsSuperAdmin()
    if audience is not None and reminder_id is None:
        raise ValueError('audience needs reminder_id: the scheduled run has no audience')
    who = _narrowed(audience)

    with single_flight() as lock:
        ReminderMailSlot.query.filter(ReminderMailSlot.expires_at <= now).delete(
            synchronize_session=False)
        db.session.commit()
        result.stale_claims = _settle_stale_claims(now)
        due = _due_reminders(day, approved, reminder_id, result,
                             staff_run=audience is not None)
        if reminder_id is not None and due[0].triggered_at is None:
            due[0].triggered_at = now
            due[0].triggered_by_id = triggered_by_id
            db.session.commit()
        for reminder in due:
            if reminder.recorded_at is None:
                _record_deliveries(reminder, active_phases(reminder.conversation), now,
                                   who=who, over_threshold=over_threshold)
        if reminder_id is None:
            _record_missed(day, approved, now, result)
        _drop_old_delays(now)

        _hand_out(due, now=now, sender=sender, email_cap=email_cap, result=result,
                  active_phases=active_phases, is_paused=is_paused, lock=lock, who=who,
                  approved=approved, triggered=reminder_id is not None,
                  over_threshold=over_threshold, staff_run=audience is not None)
        result.due = [r.id for r in due]
        result.totals = _totals(result.due)
        result.unlinked = unlink_ended(now) + unlink_unanswered(now)
    return result


def _narrowed(audience):
    """``recipients``, kept to the audience when there is one."""
    if audience is None:
        return recipients

    def who(conversation, channel, reminder_type, *, among=None):
        keep = audience(conversation)
        return [person
                for person in recipients(conversation, channel, reminder_type, among=among)
                if person.participant_id in keep]
    return who


def _over(conversation, people, over_threshold) -> set[int]:
    """The participation ids among ``people`` that are over the unanswered number,
    asked in one go. No lookup, or nobody to ask about: nobody."""
    if over_threshold is None or not people:
        return set()
    return set(over_threshold(conversation, list(people)))


def _due_reminders(day, approved, reminder_id, result, *, staff_run=False) -> list[Reminder]:
    """The reminders this run handles. A staff run's reminder is handed out only by
    that staff run (``staff_run``: a run with an audience). The scheduled run skips it,
    and a trigger by hand or by ``--reminder`` is refused."""
    if reminder_id is not None:
        reminder = db.session.get(Reminder, reminder_id)
        if reminder is None:
            raise ReminderNotFound(reminder_id)
        if reminder.staff_run and not staff_run:
            raise StaffRunReminder(reminder_id)
        if not reminder_wikis.is_known_wiki(reminder.conversation.reminder_wiki):
            raise UnknownReminderWiki(reminder.conversation.reminder_wiki)
        return [reminder]
    return [reminder
            for reminder in (Reminder.query.filter_by(send_day=day, staff_run=False)
                             .order_by(Reminder.id))
            if _triage(reminder, approved, result)]


def _triage(reminder, approved, result) -> bool:
    """True when the scheduled run handles this reminder: its wiki is approved for
    automatic sends. Otherwise the result notes why not: an unknown wiki, or a
    wiki where it waits for a super admin."""
    wiki = reminder.conversation.reminder_wiki
    if not reminder_wikis.is_known_wiki(wiki):
        result.unknown_wiki.append(reminder.id)
        return False
    if not reminder_wikis.is_approved(wiki, approved):
        result.waiting_for_trigger.append(reminder.id)
        return False
    return True


def _totals(reminder_ids) -> Counter:
    """Count every row of these reminders so far, including unlinked deliveries."""
    if not reminder_ids:
        return Counter()
    counts = (
        db.session.query(ReminderDelivery.channel, ReminderDelivery.status, sa.func.count())
        .filter(ReminderDelivery.reminder_id.in_(reminder_ids))
        .group_by(ReminderDelivery.channel, ReminderDelivery.status)
    )
    return Counter({(channel, status): count for channel, status, count in counts})


def record_reminder(reminder: Reminder, phases: set[str], now: datetime, *,
                    audience: Callable[[Conversation], set[int]] | None = None,
                    before_commit: Callable[[], None] | None = None) -> None:
    """Record a new reminder and its deliveries in one commit.

    For a reminder added to the session but not yet committed: nobody, the
    scheduled run included, can see it before its rows exist and ``recorded_at``
    is set, so it is never recorded a second time for a wider audience (#576).

    ``before_commit`` runs once the rows exist and before they are committed; if
    it raises, the caller rolls back and nothing was recorded.
    """
    _record_deliveries(reminder, phases, now, who=_narrowed(audience),
                       before_commit=before_commit)


def _record_missed(day, approved, now, result) -> None:
    """Approved-wiki reminders whose day passed are dropped as expired.

    That covers reminders never recorded, and recorded rows never handed out.

    Reminders on a wiki that is not approved keep waiting for a super admin;
    on an unknown wiki they are reported on every run.
    """
    for reminder in (Reminder.query
                     .filter(Reminder.send_day < day, Reminder.recorded_at.is_(None))
                     .order_by(Reminder.id)):
        if _triage(reminder, approved, result):
            _record_deliveries(reminder, set(), now, expired=True)
            result.missed.append(reminder.id)
    # Rows recorded but never handed out (a pause, a crash, or a run past
    # midnight) on an approved wiki: their day has passed, so they expire too.
    # Claimed rows are left to _settle_stale_claims.
    leftovers = (
        db.session.query(ReminderDelivery.id, Reminder.id, Conversation.reminder_wiki)
        .join(Reminder, Reminder.id == ReminderDelivery.reminder_id)
        .join(Conversation, Conversation.id == Reminder.conversation_id)
        .filter(Reminder.send_day < day, ReminderDelivery.status == 'pending',
                ReminderDelivery.claimed_at.is_(None))
        .all()
    )
    expire = {(row_id, reminder_id) for row_id, reminder_id, wiki in leftovers
              if reminder_wikis.is_known_wiki(wiki) and reminder_wikis.is_approved(wiki, approved)}
    if expire:
        (ReminderDelivery.query.filter(ReminderDelivery.id.in_([r for r, _ in expire]))
         .update({'status': 'skipped_expired'}, synchronize_session=False))
        db.session.commit()
        result.missed.extend(sorted({rid for _, rid in expire} - set(result.missed)))


def _record_deliveries(reminder: Reminder, phases: set[str], now: datetime,
                       *, expired: bool | None = None, who=recipients,
                       over_threshold: OverThreshold | None = None,
                       before_commit: Callable[[], None] | None = None) -> None:
    """One row per recipient and channel; an expired reminder is recorded as such.

    Recipients are inserted in random order, so a row's id says nothing about
    who it was for once it is unlinked.

    "Unanswered items": a row only for the recipients who are over the number
    now, asked once for both channels. An expired one is recorded for everyone
    who asked for it, without asking: those rows say nothing about anyone.
    """
    if expired is None:
        expired = is_expired(reminder.reminder_type, reminder.phase_key, phases)
    existing = {
        (row.participation_id, row.channel)
        for row in ReminderDelivery.query.filter_by(reminder_id=reminder.id)
    }
    asked = {channel: who(reminder.conversation, channel, reminder.reminder_type)
             for channel in REMINDER_CHANNELS}
    if reminder.reminder_type == UNANSWERED and not expired:
        everyone = {person.id: person for people in asked.values() for person in people}
        over = _over(reminder.conversation, everyone.values(), over_threshold)
        asked = {channel: [person for person in people if person.id in over]
                 for channel, people in asked.items()}
    shuffle = random.SystemRandom().shuffle
    for channel in REMINDER_CHANNELS:
        people = asked[channel]
        shuffle(people)
        for participation in people:
            if (participation.id, channel) in existing:
                continue
            row = ReminderDelivery(
                reminder_id=reminder.id, participation_id=participation.id, channel=channel,
                status='skipped_expired' if expired else 'pending',
            )
            try:
                with db.session.begin_nested():
                    db.session.add(row)
            except IntegrityError:
                pass   # another run recorded it first
    reminder.recorded_at = now
    if before_commit is not None:
        db.session.flush()
        before_commit()
    db.session.commit()


def _settle_stale_claims(now: datetime) -> int:
    """A claim older than STALE_CLAIM with no outcome: the run died mid-send.
    It may have gone out, so it is recorded as outcome_unknown and never resent."""
    settled = (
        ReminderDelivery.query
        .filter(ReminderDelivery.status == 'pending',
                ReminderDelivery.claimed_at.isnot(None),
                ReminderDelivery.claimed_at < now - STALE_CLAIM,
                ReminderDelivery.attempted_at.is_(None))
        .update({'status': 'failed', 'reason': 'outcome_unknown', 'attempted_at': now},
                synchronize_session=False)
    )
    db.session.commit()
    if settled:
        log.error('reminders: %s claimed deliveries had no outcome; recorded as outcome_unknown',
                  settled)
    notes = reminder_mail_state.settle_stale_notes(now, STALE_CLAIM)
    if notes:
        log.error('reminders: %s claimed talk-page notes had no outcome; recorded as '
                  'outcome_unknown', notes)
    return settled + notes


def _day_start(now: datetime) -> datetime:
    return datetime.combine(now.date(), time.min)


def _delayed_before(day_start: datetime):
    """Mail delayed on an earlier UTC day than the one starting at ``day_start``."""
    return sa.and_(ReminderDelivery.status == _DELAYED,
                   ReminderDelivery.attempted_at < day_start)


def _drop_old_delays(now: datetime) -> None:
    """A delayed mail waits one day. If no run tried it again on the day after, its
    day has passed, like any reminder whose day passed: it is dropped as expired."""
    (ReminderDelivery.query
     .filter(_delayed_before(_day_start(now) - timedelta(days=1)))
     .update({'status': 'skipped_expired'}, synchronize_session=False))
    db.session.commit()


def _claim(rows, now: datetime) -> list[ReminderDelivery]:
    """Claim the rows that are still free; returns the ones this run now holds.

    Free: waiting and unclaimed, or delayed on an earlier day (#579). A delayed row
    becomes a claimed waiting row again, so every rule counts it like any other."""
    free = sa.or_(
        sa.and_(ReminderDelivery.status == 'pending', ReminderDelivery.claimed_at.is_(None)),
        _delayed_before(_day_start(now)),
    )
    held = []
    for row in rows:
        claimed = (
            ReminderDelivery.query
            .filter(ReminderDelivery.id == row.id, free)
            .update({'status': 'pending', 'claimed_at': now, 'attempted_at': None},
                    synchronize_session=False)
        )
        if claimed == 1:
            held.append(row)
    db.session.commit()
    for row in held:
        db.session.refresh(row)
    return held


def _attempt(send: Callable[[], Outcome], *, note=False) -> Outcome:
    """A message or a note may have gone out even if the sender raised or returned
    an invalid outcome. Never retry it or log possibly private sender details."""
    try:
        outcome = send()
        statuses = REMINDER_NOTE_STATUSES if note else _SENDER_STATUSES
        if outcome.status == 'failed':
            valid = outcome.reason in REMINDER_FAILURE_REASONS
        else:
            valid = outcome.reason is None and outcome.error_code is None
        if outcome.status in statuses and valid:
            return outcome
        log.error('reminders: invalid sender outcome; recorded as outcome_unknown')
    except Exception:
        log.error('reminders: the sender raised; recorded as outcome_unknown')
    return Outcome('failed', reason='outcome_unknown')


@dataclass
class _Group:
    """What one person gets as one message: everything due for them on a channel
    (a talk note: on one wiki)."""
    channel: str
    person: int
    rows: list[ReminderDelivery]


def _hand_out(due, *, now, sender, email_cap, result, active_phases, is_paused,
              lock, who, approved, triggered, over_threshold=None, staff_run=False) -> None:
    """Hand each person their message, one at a time. Runs inside the run lock.

    Per message, in this order: the pause, the lock, the claim (committed before
    anything is sent), then a fresh look at whether the person is still a
    recipient and the reminder still current, then the rules that hold a message
    back, and only then the sender.
    """
    day_start = _day_start(now)
    groups = _pending_groups([r.id for r in due], day_start=day_start, approved=approved,
                             triggered=triggered, dry_run=isinstance(sender, DryRunSender))
    if not groups:
        return
    started = monotonic()

    def slot_expiry():
        # Include time spent waiting for other recipients and slow wiki calls.
        # Keep the run’s injected UTC clock as the reference for deterministic runs.
        return now + timedelta(hours=24, seconds=monotonic() - started)

    # Read once per run: the lock keeps a second run from counting at the same time.
    room = mail_room_today(now, email_cap)
    for group in _delivery_order(groups):
        if is_paused():
            log.warning('reminders paused mid-run; the rest stays for later')
            break
        if not lock.held():
            log.error('reminders: the run lost its lock; stopping before the next message')
            raise LockLost()
        channel = group.channel
        # Commit a live email reservation together with the existing claim. If a
        # process dies before recording the outcome, the slot stays occupied.
        slot = None
        if channel == 'email' and room > 0 and isinstance(sender, LiveSender):
            slot = ReminderMailSlot(expires_at=slot_expiry())
            db.session.add(slot)
        rows = _claim(group.rows, now)
        if not rows:
            if slot is not None:
                db.session.delete(slot)
                db.session.commit()
            continue
        live, gone = _still_due(rows, channel, who, active_phases, over_threshold)
        for row, outcome in gone:
            _finish([row], outcome, now, result)
        if not live:
            if slot is not None:
                db.session.delete(slot)
            db.session.commit()
            continue
        wiki = live[0].reminder.conversation.reminder_wiki
        held_back = _held_back(group, wiki, live, room, day_start, result,
                               staff_run=staff_run)
        if held_back is not None:
            outcome = held_back
            _finish(live, held_back, now, result)
        else:
            outcome = _attempt(lambda: sender.send(
                channel=channel, wiki=wiki, participation=live[0].participation,
                reminders=[row.reminder for row in live]))
            if (channel == 'email' and outcome.status == 'failed'
                    and outcome.reason == _NOT_EMAILABLE):
                # Only this reason: a wiki that refuses the mail (``refused``) is the
                # person's own choice, and gets no note, no delay and no pause.
                outcome = _not_emailable(sender, wiki, live[0].participation, outcome,
                                         now=now, day_start=day_start, result=result)
            if outcome.status == 'failed' and outcome.reason == 'blocked':
                # The bot itself is blocked on the wiki that answered (a fallback mail
                # answers from Meta): stop that wiki's batch for this channel.
                result.blocked_wikis.add((channel, outcome.sent_via or wiki))
            if channel == 'email' and _may_have_gone_out(outcome):
                room -= 1
            _settle(live, outcome, now, result)
        if slot is not None:
            if _may_have_gone_out(outcome):
                slot.expires_at = slot_expiry()
            else:
                db.session.delete(slot)
        db.session.commit()


def _pending_groups(reminder_ids, *, day_start, approved, triggered,
                    dry_run=False) -> list[_Group]:
    """The rows to hand out, grouped per message: the unclaimed waiting rows of these
    reminders, and wiki-mail delayed on an earlier day (#579).

    The scheduled run takes delayed mail of any reminder on a wiki approved for
    automatic sends; a super admin's trigger only that of the triggered reminder.

    A dry run (``dry_run``) takes no delayed mail at all. Only a real send can hold a
    mail back, and a dry run would record it as ``dry_run``: the person's one message
    of the day, and a slot under the mail cap, for a mail that never went out
    (2026-12-10, finding A). Left alone, it waits for a real send or expires.
    """
    waiting = sa.and_(ReminderDelivery.reminder_id.in_(reminder_ids),
                      ReminderDelivery.status == 'pending',
                      ReminderDelivery.claimed_at.is_(None))
    delayed = _delayed_before(day_start)
    if triggered:
        delayed = sa.and_(delayed, ReminderDelivery.reminder_id.in_(reminder_ids))
    wanted = waiting if dry_run else sa.or_(waiting, delayed)
    pending = (
        ReminderDelivery.query
        .filter(wanted, ReminderDelivery.participation_id.isnot(None))
        .order_by(ReminderDelivery.reminder_id, ReminderDelivery.id)
        .all()
    )
    groups: dict[tuple, _Group] = {}
    for row in pending:
        wiki = row.reminder.conversation.reminder_wiki
        if row.status == _DELAYED and not triggered and not (
                reminder_wikis.is_known_wiki(wiki)
                and reminder_wikis.is_approved(wiki, approved)):
            continue      # it waits for a super admin, like the reminder it belongs to
        person = row.participation.participant_id
        # Wiki-mail reaches one global inbox, so one mail combines every wiki;
        # a talk page belongs to one wiki, so talk notes combine per wiki.
        key = (row.channel, person) if row.channel == 'email' else (row.channel, person, wiki)
        if key not in groups:
            groups[key] = _Group(row.channel, person, [])
        groups[key].rows.append(row)
    return list(groups.values())


def _still_due(rows, channel, who, active_phases, over_threshold=None):
    """Split claimed rows into those to send and those that fell away, with why.

    Still a recipient of this message type, and the reminder still current, read
    after the claim: a throttled run can take minutes, and people change their
    reminder settings, get banned or lose access meanwhile. Only the people of
    these rows are asked about.

    "Unanswered items" is no longer current for someone who has answered enough
    since it was recorded: that row is ``skipped_expired``.
    """
    current, phases = {}, {}
    live, gone = [], []
    for row in rows:
        conv = row.reminder.conversation
        kind = row.reminder.reminder_type
        asked = (conv.id, kind)
        if asked not in current:
            mine = {r.participation_id for r in rows
                    if (r.reminder.conversation.id, r.reminder.reminder_type) == asked}
            current[asked] = {p.id for p in who(conv, channel, kind, among=mine)}
        if conv.id not in phases:
            phases[conv.id] = active_phases(conv)
        if row.participation_id not in current[asked]:
            gone.append((row, Outcome('skipped_optout')))
        elif is_expired(kind, row.reminder.phase_key, phases[conv.id]):
            gone.append((row, Outcome('skipped_expired')))
        elif kind == UNANSWERED and row.participation_id not in _over(
                conv, [row.participation], over_threshold):
            gone.append((row, Outcome('skipped_expired')))
        else:
            live.append(row)
    return live, gone


def _held_back(group: _Group, wiki, live, room, day_start, result, *,
               staff_run=False) -> Outcome | None:
    """The outcome of a message that must not go out, or None when it may."""
    if (group.channel, wiki) in result.blocked_wikis:
        return Outcome('failed', reason='blocked')
    if group.channel == 'email' and reminder_mail_state.is_paused(group.person):
        # Wiki-mail is paused for this person (#579). Recorded as what it is, a mail
        # the account cannot receive; the wiki is not asked again.
        return Outcome('failed', reason=_NOT_EMAILABLE)
    if _already_messaged_today(group.person, group.channel, wiki, day_start, exclude=live,
                               count_unanswered=not staff_run):
        # One message per person per day and channel, across runs too.
        return Outcome('not_sent_limit')
    if group.channel == 'email' and room <= 0:
        return Outcome('not_sent_limit')
    return None


def _not_emailable(sender, wiki, participation, failed: Outcome, *, now, day_start,
                   result) -> Outcome:
    """What becomes of a wiki-mail the account cannot receive (#579).

    First miss: one note on the person's talk page, once ever, and the mail waits a
    day. Another miss on the same day: it waits too, with no second note. A miss on a
    later day, at least PAUSE_NOT_BEFORE after the note: wiki-mail is paused for the
    person, with no second note, and the mail is recorded as failed.
    """
    person = participation.participant
    if not can_get_reminders(person):
        return failed      # an access-code or practice account never gets a note
    delayed = Outcome(_DELAYED)
    state = reminder_mail_state.state_of(person.id)
    if state is None:
        if (('talk', wiki) in result.blocked_wikis
                or _already_messaged_today(person.id, 'talk', wiki, day_start, exclude=())):
            # No note today: the bot is blocked on that wiki's talk pages, or the
            # person already got today's talk-page message there. Not counted as a
            # miss: tomorrow's is the first.
            return delayed
        state = reminder_mail_state.claim_note(person.id, wiki, now)
        if state is None:
            return delayed     # another run took the person's note at this moment
        note = _attempt(lambda: sender.not_emailable_note(wiki=wiki, participation=participation),
                        note=True)
        reminder_mail_state.settle_note(state, note.status, note.reason)
        if note.reason == 'blocked':
            result.blocked_wikis.add(('talk', note.sent_via or wiki))
        result.notes[note.status] += 1
        return delayed
    if (state.note_claimed_at >= day_start
            or now - state.note_claimed_at < PAUSE_NOT_BEFORE):
        # Not a second miss yet: the same UTC day as the note, or a run shortly after
        # midnight. The person has had no time to act on the note.
        return delayed
    reminder_mail_state.pause(state, now)
    result.mail_paused += 1
    return failed


def _settle(live, outcome: Outcome, now, result) -> None:
    """The first row carries the message's outcome; the rows combined into it say so."""
    _finish(live[:1], outcome, now, result)
    if live[1:]:
        rest = Outcome('combined') if outcome.status in _DELIVERED else outcome
        _finish(live[1:], rest, now, result)


def _may_have_gone_out(outcome: Outcome) -> bool:
    return outcome.status in _DELIVERED or outcome.reason == 'outcome_unknown'


def _when():
    """When the run took the row: every handed-out row has a claim time."""
    return sa.func.coalesce(ReminderDelivery.claimed_at, ReminderDelivery.attempted_at)


def _counts_today(day_start: datetime):
    """The cap, one-a-day check and retention all count the same UTC day of claims.
    Count a message that might have gone out, including an unsettled claim."""
    delivered = sa.or_(
        ReminderDelivery.status.in_(_DELIVERED),
        sa.and_(ReminderDelivery.status == 'failed',
                ReminderDelivery.reason == 'outcome_unknown'),
        sa.and_(ReminderDelivery.status == 'pending',
                ReminderDelivery.claimed_at.isnot(None)),
    )
    return sa.and_(delivered, _when() >= day_start, _when() < day_start + timedelta(days=1))


def home_wiki_locked(conversation_id: int, now: datetime) -> bool:
    """Queued and delayed messages still resolve their wiki from the consultation.
    Preserve it for any unsettled talk claim still counting against today's cap too.
    """
    pending_or_uncertain = sa.or_(
        ReminderDelivery.status.in_(('pending', _DELAYED)),
        sa.and_(ReminderDelivery.channel == 'talk', ReminderDelivery.sent_via.is_(None),
                _counts_today(_day_start(now))),
    )
    return db.session.query(Reminder.query.filter(
        Reminder.conversation_id == conversation_id,
        sa.or_(Reminder.recorded_at.is_(None), Reminder.deliveries.any(pending_or_uncertain)),
    ).exists()).scalar()


def mail_room_today(now: datetime, email_cap: int) -> int:
    """Enforce the UTC-day rule and a second 24-hour limit on live mail.

    The same live mail appears in both populations, so take the stricter limit.
    Unlike delivery rows these reservations are unaffected by next-day unlinking.
    """
    used = (
        db.session.query(sa.func.count(sa.distinct(Participation.participant_id)))
        .select_from(ReminderDelivery)
        .join(Participation, ReminderDelivery.participation_id == Participation.id)
        .filter(ReminderDelivery.channel == 'email', _counts_today(_day_start(now)))
        .scalar()
    )
    reserved = ReminderMailSlot.query.filter(ReminderMailSlot.expires_at > now).count()
    return max(email_cap - max(used, reserved), 0)


def _delivery_order(groups: list[_Group]) -> list[_Group]:
    """Mail first, never mailed then least recently mailed. Read the history once.
    Dry runs use cap room but only actual sends affect priority."""
    people = [g.person for g in groups if g.channel == 'email']
    last_sent = {}
    if people:
        history = (
            db.session.query(Participation.participant_id, sa.func.max(ReminderDelivery.attempted_at))
            .join(ReminderDelivery, ReminderDelivery.participation_id == Participation.id)
            .filter(Participation.participant_id.in_(people),
                    ReminderDelivery.channel == 'email', ReminderDelivery.status == 'sent')
            .group_by(Participation.participant_id)
        )
        last_sent = dict(history.all())

    def priority(group):
        last = last_sent.get(group.person) if group.channel == 'email' else None
        return group.channel != 'email', last is not None, last or datetime.min, group.person

    return sorted(groups, key=priority)


def _already_messaged_today(person, channel, wiki, day_start, *, exclude,
                            count_unanswered=True) -> bool:
    """Whether this person already has a message today on this channel (a talk note:
    on this wiki).

    A staff run (``count_unanswered=False``) leaves "unanswered items" rows out. Its
    result is shown to a super admin by username, and "held back: daily limit" for
    someone with no other message that day would say they got that reminder, so that
    they have many statements left (#602). Every other run counts them, so a person
    still gets one message a day from the runs that reach participants.
    """
    query = (
        ReminderDelivery.query
        .join(Participation, ReminderDelivery.participation_id == Participation.id)
        .join(Reminder, Reminder.id == ReminderDelivery.reminder_id)
        .filter(Participation.participant_id == person,
                ReminderDelivery.channel == channel,
                _counts_today(day_start),
                ReminderDelivery.id.notin_([row.id for row in exclude]))
    )
    if not count_unanswered:
        query = query.filter(Reminder.reminder_type != UNANSWERED)
    if channel == 'talk':
        # The #579 note is a talk-page message too.
        if reminder_mail_state.note_counts_on(person, wiki, day_start):
            return True
        # A consultation can change its home wiki after the post (#725). Keep
        # counting the actual destination. Older rows and unsettled claims may
        # lack it. If even the fallback is unknown, avoid a second post anywhere.
        destination = sa.func.coalesce(ReminderDelivery.sent_via, Conversation.reminder_wiki)
        query = query.join(Conversation, Conversation.id == Reminder.conversation_id).filter(
            sa.or_(destination == wiki, destination.in_(reminder_wikis.known_wikis()).is_not(True)))
    return db.session.query(query.exists()).scalar()


def _finish(rows, outcome: Outcome, now: datetime, result: BatchResult) -> None:
    for row in rows:
        row.status = outcome.status
        row.reason = outcome.reason
        row.error_code = outcome.error_code
        row.sent_via = outcome.sent_via
        row.attempted_at = now
        result.this_run[(row.channel, outcome.status)] += 1


def _unlink(ids, *conditions) -> int:
    """Remove the person and identifying details, preserving status and reason for totals."""
    return (
        ReminderDelivery.query.filter(ReminderDelivery.id.in_(ids), *conditions)
        .update({'participation_id': None, 'claimed_at': None, 'attempted_at': None,
                 'error_code': None, 'sent_via': None}, synchronize_session=False)
    )


def unlink_unanswered(now: datetime) -> int:
    """Unlink "unanswered items" deliveries from their person from the next day on (#602).

    A row of this type means "this person had more statements left than the number".
    It stays linked for the UTC day it was handled on, because the daily wiki-mail cap
    and the one-message-a-day rule count that day's rows per person. After that day
    the person, the timestamps, the wiki's error code and the sending wiki are cleared,
    as ``unlink_ended`` does; the row stays, with channel, status and reason, for the
    totals. A row that was never handed out (recorded as expired) is unlinked at once.

    A row still waiting, unclaimed, for a reminder recorded on an earlier day (a run
    that was paused, lost its lock or broke off, on any wiki) is settled first as
    ``skipped_expired``: its day has passed, and it must not stay linked while it waits.
    A claimed row is left alone: ``_settle_stale_claims`` settles it, and from then on
    it is a settled row like any other here.

    This happens when a run gets here: at the end of a run, and at the start of a
    paused one. No run, no unlink.

    Safe without the run lock (the paused run calls it without). It only touches rows
    no run hands out any more, or unclaimed rows of an earlier day; each update repeats
    its condition, so a run that claims such a row at the same moment either wins (the
    row is then claimed and left alone) or finds it already settled.
    """
    day_start = _day_start(now)
    of_this_type = (
        db.session.query(ReminderDelivery.id)
        .join(Reminder, Reminder.id == ReminderDelivery.reminder_id)
        .filter(Reminder.reminder_type == UNANSWERED,
                ReminderDelivery.participation_id.isnot(None))
    )
    unclaimed = sa.and_(ReminderDelivery.status == 'pending',
                        ReminderDelivery.claimed_at.is_(None))
    waiting = [row_id for (row_id,) in of_this_type.filter(
        unclaimed, Reminder.recorded_at < day_start)]
    if waiting:
        (ReminderDelivery.query.filter(ReminderDelivery.id.in_(waiting), unclaimed)
         .update({'status': 'skipped_expired'}, synchronize_session=False))
        db.session.commit()
    settled = sa.and_(ReminderDelivery.status != 'pending',
                      sa.or_(_when().is_(None), _when() < day_start))
    ids = [row_id for (row_id,) in of_this_type.filter(settled)]
    if not ids:
        return 0
    unlinked = _unlink(ids, settled)
    db.session.commit()
    return unlinked


def unlink_ended(now: datetime) -> int:
    """Unlink deliveries from their person once retention allows.

    A consultation's rows are unlinked once it has ended (archived or closed)
    and two weeks have passed since its last message was sent, whichever is
    later. Claims that may have gone out today still count toward the daily limits
    until midnight UTC. Rows still waiting are settled first (``skipped_expired``, or
    ``outcome_unknown`` if claimed), and so is held mail (``skipped_expired``).
    Unlinking preserves channel, status and reason for totals.
    """
    unlinked = 0
    counts_today = _counts_today(_day_start(now))
    linked = sa.exists().where(
        Reminder.conversation_id == Conversation.id,
        ReminderDelivery.reminder_id == Reminder.id,
        ReminderDelivery.participation_id.isnot(None),
    )
    ended = Conversation.query.filter(
        sa.or_(Conversation.closed_at.isnot(None), Conversation.active.is_(False)), linked)
    for conversation in ended:
        rows = (
            ReminderDelivery.query
            .join(Reminder, Reminder.id == ReminderDelivery.reminder_id)
            .filter(Reminder.conversation_id == conversation.id,
                    ReminderDelivery.participation_id.isnot(None))
        )
        last = (rows.filter(ReminderDelivery.status.in_(_DELIVERED))
                .with_entities(sa.func.max(ReminderDelivery.attempted_at)).scalar())
        if last is not None and last > now - RETENTION_AFTER_LAST_MESSAGE:
            continue
        # A final results message can have an unknown outcome with no prior
        # successful send. Keep that claim through today for both daily limits.
        eligible = rows.filter(counts_today.is_not(True))
        ids = [row.id for row in eligible.with_entities(ReminderDelivery.id)]
        if not ids:
            continue
        waiting = ReminderDelivery.query.filter(ReminderDelivery.id.in_(ids),
                                                ReminderDelivery.status == 'pending')
        waiting.filter(ReminderDelivery.claimed_at.isnot(None)).update(
            {'status': 'failed', 'reason': 'outcome_unknown'}, synchronize_session=False)
        waiting.update({'status': 'skipped_expired'}, synchronize_session=False)
        # Held mail (#579) will not be tried again once the row is unlinked.
        (ReminderDelivery.query
         .filter(ReminderDelivery.id.in_(ids), ReminderDelivery.status == _DELAYED)
         .update({'status': 'skipped_expired'}, synchronize_session=False))
        unlinked += _unlink(ids)
    db.session.commit()
    return unlinked
