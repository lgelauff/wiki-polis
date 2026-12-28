"""An account that cannot receive wiki-mail (#579): one talk-page note, a day's delay, then a pause.

What is guarded here: the first miss posts one note and holds the mail one day; a miss on
a later day pauses wiki-mail for the person with no second note; a person gets the note
once, ever, whatever reruns, other consultations, failures or dead runs do; a mail the
wiki refuses gets none of this; the note is the same public text for everyone and names
no consultation, whatever the organizer set; an access-code account never gets one; and
the migration goes up and down with the table's checks intact.

Synthetic people and fake senders only: nothing here reaches a wiki.
"""

import inspect
from datetime import datetime, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory

from db import (
    ACCOUNT_KIND_VOUCHER, Participant, Participation, ReminderDelivery, ReminderMailState,
    REMINDER_DELIVERY_STATUSES, REMINDER_FAILURE_REASONS, db,
)
from services import reminder_batch, reminder_mail_state
from services.reminder_batch import BatchResult, DryRunSender, Outcome, run_batch
from services.reminder_messages import MessageSettings, build_not_emailable_note, settings_link
from services.reminder_sender import LiveSender
from services.wiki_bot import BLOCKED, NOBOTS, WikiBotError
from tests.conftest import _xid
from tests.test_reminder_batch import (
    APPROVED, NOW, _conversation, _ids, _join, _person, _remind, _statuses,
)
from tests.test_reminder_send_path import FakeClient

DELAYED = 'delayed_not_emailable'
NEXT_DAY = NOW + timedelta(days=1)
SETTINGS = MessageSettings(base_url='https://proto.example/', unanswered_threshold=5)


class Wiki:
    """A fake sender. Nobody can be mailed unless listed in ``emailable`` (participant
    ids); every mail attempt and every note it is asked to post is recorded."""

    def __init__(self, *, emailable=(), mail=None, note=None):
        self.emailable = set(emailable)
        self.mails, self.talks, self.notes = [], [], []
        self._mail, self._note = mail, note

    def send(self, *, channel, wiki, participation, reminders):
        person = participation.participant_id
        if channel == 'talk':
            self.talks.append((wiki, person))
            return Outcome('sent', sent_via=wiki)
        self.mails.append(person)
        if self._mail:
            return self._mail()
        if person in self.emailable:
            return Outcome('sent', sent_via=wiki)
        return Outcome('failed', reason='not_emailable', sent_via='metawiki')

    def not_emailable_note(self, *, wiki, participation):
        self.notes.append((wiki, participation.participant_id))
        return self._note() if self._note else Outcome('sent', sent_via=wiki)


# These tests check the batch's mechanics with a fake sender that can report
# not_emailable on any run. Production holds mail back only in a staff "Send for real";
# that path and the next day's dry runs are in
# test_reminder_staff_send.py::test_a_mail_held_back_by_a_real_send_is_not_settled_as_a_dry_run_the_next_day.
def _run(sender, *, now=NOW, phases=None, approved=APPROVED, **kw):
    if kw.get('reminder_id') is not None:
        kw.setdefault('triggered_by_id', 1)
    return run_batch(now.date(), now=now, active_phases=phases or (lambda conv: {'submission'}),
                     sender=sender, email_cap=20, approved=approved, **kw)


def _rows(reminder):
    return sorted((row.channel, row.status, row.reason) for row in
                  ReminderDelivery.query.filter_by(reminder_id=reminder.id))


def _state(person):
    return ReminderMailState.query.filter_by(participant_id=person.id).one_or_none()


def _missed_once(**fields):
    """A person whose mail missed on NOW's day: the note is posted, the mail delayed."""
    conv, person = _conversation(**fields), _person()
    _join(conv, person)
    reminder = _remind(conv)
    sender = Wiki()
    _run(sender)
    assert sender.notes == [('metawiki', person.id)] and _rows(reminder) == [('email', DELAYED, None)]
    return conv, person, reminder


# ── First miss, the next day, second miss ────────────────────────────────────

def test_the_first_miss_posts_one_note_and_holds_the_mail_a_day(app):
    conv, person = _conversation(), _person()
    _join(conv, person)
    reminder = _remind(conv)
    sender = Wiki()
    result = _run(sender)
    assert sender.mails == [person.id] and sender.notes == [('metawiki', person.id)]
    assert _rows(reminder) == [('email', DELAYED, None)]
    state = _state(person)
    assert (state.note_status, state.note_reason, state.note_wiki) == ('sent', None, 'metawiki')
    assert state.note_claimed_at == NOW and state.paused_at is None
    assert result.notes == {'sent': 1} and result.mail_paused == 0
    assert result.this_run[('email', DELAYED)] == 1


def test_the_held_mail_goes_out_the_next_day_once_the_account_can_receive_it(app):
    _, person, reminder = _missed_once()
    sender = Wiki(emailable={person.id})
    _run(sender, now=NEXT_DAY)
    assert sender.mails == [person.id] and sender.notes == []
    assert _rows(reminder) == [('email', 'sent', None)]
    assert _state(person).paused_at is None


def test_the_held_mail_is_combined_with_what_is_new_the_next_day(app):
    _, person, reminder = _missed_once()
    other = _conversation()
    _join(other, person)
    new = _remind(other, day=NEXT_DAY.date())
    sender = Wiki(emailable={person.id})
    _run(sender, now=NEXT_DAY)
    assert sender.mails == [person.id]          # one mail for both
    assert sorted(_statuses(reminder) + _statuses(new)) == [('email', 'combined'), ('email', 'sent')]


def test_a_second_miss_pauses_wiki_mail_and_posts_no_second_note(app):
    _, person, reminder = _missed_once()
    sender = Wiki()
    result = _run(sender, now=NEXT_DAY)
    assert sender.mails == [person.id] and sender.notes == []
    assert _rows(reminder) == [('email', 'failed', 'not_emailable')]
    assert _state(person).paused_at == NEXT_DAY
    assert result.mail_paused == 1 and not result.notes
    assert ReminderMailState.query.count() == 1


def test_a_paused_persons_mail_is_recorded_as_such_and_the_wiki_is_not_asked(app):
    _, person, _ = _missed_once()
    _run(Wiki(), now=NEXT_DAY)
    later = NEXT_DAY + timedelta(days=5)
    one, two = _conversation(), _conversation('nlwiki')
    _join(one, person)
    _join(two, person)
    first, second = _remind(one, day=later.date()), _remind(two, day=later.date())
    sender = Wiki(emailable={person.id})        # even if the account could receive it now
    result = _run(sender, now=later)
    assert sender.mails == [] and sender.notes == []
    assert _rows(first) == _rows(second) == [('email', 'failed', 'not_emailable')]
    assert {row.sent_via for row in ReminderDelivery.query.filter(
        ReminderDelivery.reminder_id.in_([first.id, second.id]))} == {None}
    assert result.mail_paused == 0              # nobody newly paused


def test_a_pause_stops_wiki_mail_only(app):
    conv, person, _ = _missed_once()
    _run(Wiki(), now=NEXT_DAY)
    later = NEXT_DAY + timedelta(days=5)
    other = _conversation()
    _join(other, person, email=True, talk=True)
    reminder = _remind(other, day=later.date())
    sender = Wiki()
    _run(sender, now=later)
    assert sender.mails == [] and sender.talks == [('metawiki', person.id)]
    assert _rows(reminder) == [('email', 'failed', 'not_emailable'), ('talk', 'sent', None)]


def test_clearing_the_pause_lets_mail_go_again_and_a_later_miss_pauses_without_a_note(app):
    """What a later "check again" needs (#580): the pause is one column."""
    _, person, _ = _missed_once()
    _run(Wiki(), now=NEXT_DAY)
    state = _state(person)
    state.paused_at = None
    db.session.commit()
    assert not reminder_mail_state.is_paused(person.id)
    later = NEXT_DAY + timedelta(days=5)
    conv = _conversation()
    _join(conv, person)
    reminder = _remind(conv, day=later.date())
    sender = Wiki()
    _run(sender, now=later)
    assert sender.mails == [person.id] and sender.notes == []
    assert _rows(reminder) == [('email', 'failed', 'not_emailable')]
    assert _state(person).paused_at == later


# ── Only not_emailable ───────────────────────────────────────────────────────

def test_a_refused_mail_gets_no_note_no_delay_and_no_pause(app):
    conv, person = _conversation(), _person()
    _join(conv, person)
    reminder = _remind(conv)
    refused = Wiki(mail=lambda: Outcome('failed', reason='refused', error_code='nowikiemail',
                                        sent_via='metawiki'))
    result = _run(refused)
    assert refused.notes == [] and not result.notes
    assert _rows(reminder) == [('email', 'failed', 'refused')]
    again = _remind(conv, day=NEXT_DAY.date())
    result = _run(refused, now=NEXT_DAY)
    assert refused.mails == [person.id, person.id] and refused.notes == []
    assert _rows(again) == [('email', 'failed', 'refused')]
    assert ReminderMailState.query.count() == 0 and result.mail_paused == 0


@pytest.mark.parametrize('reason', ['throttled', 'blocked', 'lagged', 'api_error',
                                    'outcome_unknown'])
def test_no_other_failure_posts_a_note(app, reason):
    conv, person = _conversation(), _person()
    _join(conv, person)
    reminder = _remind(conv)
    sender = Wiki(mail=lambda: Outcome('failed', reason=reason))
    _run(sender)
    assert sender.notes == [] and ReminderMailState.query.count() == 0
    assert _rows(reminder) == [('email', 'failed', reason)]


# ── One note per person, ever ────────────────────────────────────────────────

def test_two_consultations_failing_in_one_run_give_one_note(app):
    person = _person()
    one, two = _conversation(), _conversation('nlwiki')
    _join(one, person)
    _join(two, person)
    first, second = _remind(one), _remind(two)
    sender = Wiki()
    _run(sender)
    assert sender.mails == [person.id] and len(sender.notes) == 1
    assert _rows(first) == _rows(second) == [('email', DELAYED, None)]
    assert ReminderMailState.query.count() == 1


def test_two_runs_on_one_day_give_one_note_and_no_pause(app):
    person = _person()
    one, two = _conversation(), _conversation('nlwiki')
    _join(one, person)
    _join(two, person)
    first, second = _remind(one), _remind(two)
    sender = Wiki()
    _run(sender, reminder_id=first.id)
    _run(sender, reminder_id=second.id, now=NOW + timedelta(hours=3))
    assert sender.mails == [person.id, person.id] and sender.notes == [('metawiki', person.id)]
    assert _rows(first) == _rows(second) == [('email', DELAYED, None)]
    assert _state(person).paused_at is None


def test_the_note_is_claimed_and_saved_before_it_is_posted(app):
    """Two overlapping runs cannot both post: whoever comes second finds the claim."""
    conv, person = _conversation(), _person()
    _join(conv, person)
    _remind(conv)
    seen = []

    def note():
        db.session.rollback()        # only what is committed counts for another run
        state = _state(person)
        seen.append((state is not None, state.note_status))
        # The other run, at this very moment:
        seen.append(reminder_mail_state.claim_note(person.id, 'metawiki', NOW))
        return Outcome('sent', sent_via='metawiki')
    sender = Wiki(note=note)
    _run(sender)
    assert seen == [(True, None), None]
    assert len(sender.notes) == 1 and ReminderMailState.query.count() == 1


def test_a_note_another_run_is_posting_is_not_posted_again(app):
    conv, person = _conversation(), _person()
    _join(conv, person)
    reminder = _remind(conv)
    db.session.add(ReminderMailState(participant_id=person.id, note_wiki='metawiki',
                                     note_claimed_at=NOW - timedelta(minutes=1)))
    db.session.commit()
    sender = Wiki()
    result = _run(sender)
    assert sender.notes == [] and _rows(reminder) == [('email', DELAYED, None)]
    assert _state(person).note_status is None and result.stale_claims == 0


def test_a_note_left_unsettled_by_a_dead_run_is_recorded_and_never_posted_again(app):
    conv, person = _conversation(), _person()
    _join(conv, person)
    reminder = _remind(conv)
    db.session.add(ReminderMailState(participant_id=person.id, note_wiki='metawiki',
                                     note_claimed_at=NOW - timedelta(hours=2)))
    db.session.commit()
    sender = Wiki()
    result = _run(sender)
    state = _state(person)
    assert (state.note_status, state.note_reason) == ('failed', 'outcome_unknown')
    assert result.stale_claims == 1
    assert sender.notes == [] and _rows(reminder) == [('email', DELAYED, None)]
    _run(sender, now=NEXT_DAY)
    assert sender.notes == [] and _state(person).paused_at == NEXT_DAY


def _raises():
    raise RuntimeError('the wiki went away')


@pytest.mark.parametrize('note, stored', [
    (_raises, ('failed', 'outcome_unknown')),
    (lambda: Outcome('failed', reason=NOBOTS, sent_via='metawiki'), ('failed', 'nobots')),
    (lambda: Outcome('failed', reason='api_error', error_code='x'), ('failed', 'api_error')),
    (lambda: Outcome('combined'), ('failed', 'outcome_unknown')),
])
def test_a_note_that_did_not_go_through_is_not_tried_again(app, note, stored):
    conv, person = _conversation(), _person()
    _join(conv, person)
    reminder = _remind(conv)
    sender = Wiki(note=note)
    result = _run(sender)
    state = _state(person)
    assert (state.note_status, state.note_reason) == stored
    assert _rows(reminder) == [('email', DELAYED, None)] and result.notes == {'failed': 1}
    working = Wiki()
    _run(working, now=NEXT_DAY)
    assert working.notes == [] and _state(person).paused_at == NEXT_DAY
    assert ReminderMailState.query.count() == 1


def test_a_person_who_recovered_gets_no_second_note_on_a_later_miss(app):
    _, person, _ = _missed_once()
    _run(Wiki(emailable={person.id}), now=NEXT_DAY)
    later = NEXT_DAY + timedelta(days=30)
    conv = _conversation()
    _join(conv, person)
    reminder = _remind(conv, day=later.date())
    sender = Wiki()
    _run(sender, now=later)
    assert sender.notes == [] and _rows(reminder) == [('email', 'failed', 'not_emailable')]
    assert _state(person).paused_at == later


# ── A second miss needs a later day and time to act ──────────────────────────

LATE = datetime(2026, 11, 2, 23, 58)


def _missed_late():
    conv, person = _conversation(), _person()
    _join(conv, person)
    reminder = _remind(conv)
    sender = Wiki()
    _run(sender, now=LATE)
    assert sender.notes == [('metawiki', person.id)]
    return person, reminder


def test_a_miss_minutes_after_midnight_does_not_pause(app):
    person, reminder = _missed_late()
    sender = Wiki()
    result = _run(sender, now=LATE + timedelta(minutes=7))        # 00:05 the next day
    assert sender.mails == [person.id] and sender.notes == []
    assert _rows(reminder) == [('email', DELAYED, None)]
    assert _state(person).paused_at is None and result.mail_paused == 0


@pytest.mark.parametrize('after, paused', [
    (timedelta(hours=19, minutes=59), False), (timedelta(hours=20), True)])
def test_a_miss_on_a_later_day_pauses_only_twenty_hours_after_the_note(app, after, paused):
    person, reminder = _missed_late()
    sender = Wiki()
    _run(sender, now=LATE + after)                                # both on the next day
    assert sender.notes == [] and (_state(person).paused_at is not None) is paused
    assert _rows(reminder) == [('email', 'failed', 'not_emailable') if paused
                               else ('email', DELAYED, None)]


def test_twenty_hours_later_on_the_same_day_does_not_pause(app):
    early = datetime(2026, 11, 2, 0, 30)
    person = _person()
    one, two = _conversation(), _conversation()
    _join(one, person)
    _join(two, person)
    first, second = _remind(one), _remind(two)
    sender = Wiki()
    _run(sender, now=early, reminder_id=first.id)
    _run(sender, now=early + timedelta(hours=21), reminder_id=second.id)
    assert len(sender.notes) == 1 and _state(person).paused_at is None
    assert _rows(second) == [('email', DELAYED, None)]


# ── An account the wiki does not know ────────────────────────────────────────

@pytest.mark.parametrize('nl, meta', [(None, None), (False, None)])
def test_a_missing_or_renamed_account_gets_no_note_and_no_miss(app, nl, meta):
    """No such account (renamed, vanished) or a broken answer is not "cannot receive
    wiki-mail": nothing is posted on that name's talk page and nothing is counted."""
    conv, person = _conversation('nlwiki'), _person()
    _join(conv, person)
    reminder = _remind(conv)
    talk = FakeClient('nlwiki')
    clients = {('nlwiki', 'email'): FakeClient('nlwiki', emailable=nl),
               ('metawiki', 'email'): FakeClient('metawiki', emailable=meta),
               ('nlwiki', 'talk'): talk}
    with _live(clients) as sender:
        result = _run_live(sender, reminder)
        _run_live(sender, reminder, now=NEXT_DAY)
    assert talk.posts == [] and ReminderMailState.query.count() == 0
    assert _rows(reminder) == [('email', 'failed', 'api_error')]
    assert ReminderDelivery.query.one().error_code == 'no_such_account'
    assert not result.notes and result.mail_paused == 0


# ── Retention ────────────────────────────────────────────────────────────────

def test_held_mail_of_an_ended_consultation_is_settled_when_it_is_unlinked(app):
    conv, person, reminder = _missed_once()
    conv.active = False
    db.session.commit()
    assert reminder_batch.unlink_ended(NOW + timedelta(hours=1)) == 1
    row = ReminderDelivery.query.filter_by(reminder_id=reminder.id).one()
    assert (row.status, row.reason, row.participation_id) == ('skipped_expired', None, None)
    assert _state(person) is not None            # the one note stays used


# ── The other rules still hold ───────────────────────────────────────────────

def test_the_note_is_that_days_talk_page_message_on_that_wiki(app):
    conv, person = _conversation(), _person()
    _join(conv, person, email=True, talk=True)
    reminder = _remind(conv)
    sender = Wiki()
    _run(sender)
    assert sender.notes == [('metawiki', person.id)] and sender.talks == []
    assert _rows(reminder) == [('email', DELAYED, None), ('talk', 'not_sent_limit', None)]


def test_no_note_on_a_day_the_person_already_got_a_talk_page_message(app):
    earlier, person = _conversation(), _person()
    joined = _join(earlier, person, email=False, talk=True)
    old = _remind(earlier)
    old.recorded_at = NOW
    db.session.add(ReminderDelivery(reminder_id=old.id, participation_id=joined.id,
                                    channel='talk', status='sent', sent_via='metawiki',
                                    claimed_at=NOW - timedelta(hours=1),
                                    attempted_at=NOW - timedelta(hours=1)))
    db.session.commit()
    conv = _conversation()
    _join(conv, person)
    reminder = _remind(conv)
    sender = Wiki()
    _run(sender, reminder_id=reminder.id)
    # No note today, and no miss counted: the mail waits, and tomorrow's miss is the first.
    assert sender.notes == [] and _state(person) is None
    assert _rows(reminder) == [('email', DELAYED, None)]
    _run(sender, now=NEXT_DAY)
    assert sender.notes == [('metawiki', person.id)]
    assert _rows(reminder) == [('email', DELAYED, None)] and _state(person).paused_at is None


def test_a_blocked_bot_posts_no_further_notes_on_that_wiki(app):
    conv = _conversation()
    people = [_person() for _ in range(3)]
    for person in people:
        _join(conv, person)
    reminder = _remind(conv)
    sender = Wiki(note=lambda: Outcome('failed', reason=BLOCKED, sent_via='metawiki'))
    result = _run(sender)
    assert len(sender.notes) == 1 and ('talk', 'metawiki') in result.blocked_wikis
    assert _rows(reminder) == [('email', DELAYED, None)] * 3
    assert ReminderMailState.query.count() == 1       # the other two keep their one note


def test_a_held_mail_whose_reminder_expired_is_dropped(app):
    _, person, reminder = _missed_once()
    sender = Wiki(emailable={person.id})
    _run(sender, now=NEXT_DAY, phases=lambda conv: {'voting'})
    assert sender.mails == [] and _rows(reminder) == [('email', 'skipped_expired', None)]
    assert _state(person).paused_at is None


def test_a_held_mail_nobody_tried_the_next_day_is_dropped(app):
    _, person, reminder = _missed_once()
    sender = Wiki(emailable={person.id})
    _run(sender, now=NOW + timedelta(days=2))
    assert sender.mails == [] and _rows(reminder) == [('email', 'skipped_expired', None)]


def test_a_held_mail_is_not_tried_again_on_the_same_day(app):
    _, person, reminder = _missed_once()
    sender = Wiki(emailable={person.id})
    _run(sender, now=NOW + timedelta(hours=5))
    assert sender.mails == [] and _rows(reminder) == [('email', DELAYED, None)]


def test_the_scheduled_run_leaves_held_mail_on_a_wiki_that_is_not_approved(app):
    _, person, reminder = _missed_once()
    sender = Wiki(emailable={person.id})
    _run(sender, now=NEXT_DAY, approved={})
    assert sender.mails == [] and _rows(reminder) == [('email', DELAYED, None)]


def test_a_trigger_retries_held_mail_of_its_own_reminder_only(app):
    _, person, reminder = _missed_once()
    other, someone = _conversation(), _person()
    _join(other, someone)
    unrelated = _remind(other, day=NEXT_DAY.date())
    sender = Wiki(emailable={person.id, someone.id})
    _run(sender, now=NEXT_DAY, approved={}, reminder_id=unrelated.id)
    assert sender.mails == [someone.id] and _rows(reminder) == [('email', DELAYED, None)]
    _run(sender, now=NEXT_DAY + timedelta(hours=1), approved={}, reminder_id=reminder.id)
    assert sender.mails == [someone.id, person.id]
    assert _rows(reminder) == [('email', 'sent', None)]


def test_a_sender_cannot_delay_a_mail_by_itself(app):
    conv = _conversation()
    _join(conv, _person())
    reminder = _remind(conv)
    _run(Wiki(mail=lambda: Outcome(DELAYED)))
    assert _rows(reminder) == [('email', 'failed', 'outcome_unknown')]


# ── Dry run ──────────────────────────────────────────────────────────────────

def test_in_a_dry_run_the_note_is_recorded_as_a_dry_run_and_not_posted(app):
    class CannotMail(DryRunSender):
        def send(self, *, channel, wiki, participation, reminders):
            return Outcome('failed', reason='not_emailable', sent_via=wiki)

    conv, person = _conversation(), _person()
    _join(conv, person)
    reminder = _remind(conv)
    result = _run(CannotMail())
    assert _rows(reminder) == [('email', DELAYED, None)]
    assert _state(person).note_status == 'dry_run' and result.notes == {'dry_run': 1}


def test_the_dry_run_sender_never_reports_a_miss(app):
    conv, person = _conversation(), _person()
    _join(conv, person)
    reminder = _remind(conv)
    _run(DryRunSender())
    assert _rows(reminder) == [('email', 'dry_run', None)]
    assert ReminderMailState.query.count() == 0


# ── Who never gets one ───────────────────────────────────────────────────────

def test_an_access_code_account_never_gets_a_note(app):
    conv = _conversation()
    n = next(_ids)
    account = Participant(account_kind=ACCOUNT_KIND_VOUCHER, conversation_id=conv.id,
                          xid=_xid(n))
    db.session.add(account)
    db.session.commit()
    joined = Participation(participant_id=account.id, conversation_id=conv.id,
                           pseudonym=f'p{next(_ids)}')
    db.session.add(joined)
    db.session.commit()
    sender = Wiki()
    failed = Outcome('failed', reason='not_emailable')
    outcome = reminder_batch._not_emailable(
        sender, 'metawiki', joined, failed, now=NOW,
        day_start=datetime.combine(NOW.date(), datetime.min.time()), result=BatchResult())
    assert outcome == failed and sender.notes == [] and ReminderMailState.query.count() == 0
    # And through a run: even with a delivery row forced in, nothing is mailed or posted.
    reminder = _remind(conv)
    reminder.recorded_at = NOW
    db.session.add(ReminderDelivery(reminder_id=reminder.id, participation_id=joined.id,
                                    channel='email'))
    db.session.commit()
    _run(sender)
    assert sender.mails == [] and sender.notes == []
    assert _rows(reminder) == [('email', 'skipped_optout', None)]


# ── The note itself: public, the same for everyone ───────────────────────────

def _live(clients, **kw):
    return LiveSender(client_for=lambda wiki, channel: clients[(wiki, channel)],
                      messages=SETTINGS, **kw)


def _everyone(conv):
    return {joined.participant_id
            for joined in Participation.query.filter_by(conversation_id=conv.id)}


def _run_live(sender, reminder, **kw):
    """The batch refuses the real sender on a run without an audience (#576 part c),
    so the real sender runs the way it can: a trigger of this reminder, narrowed to
    an audience. The audience is everyone who joined, so nobody is left out and the
    note path is the same one."""
    return _run(sender, reminder_id=reminder.id, audience=_everyone, **kw)


@pytest.mark.parametrize('names', [True, False])
def test_the_posted_note_names_no_consultation_whatever_the_organizer_set(app, names):
    conv = _conversation(reminder_talk_names_consultation=names)
    conv.title = 'Zebra crossing rules'
    db.session.commit()
    person = _person()
    joined = _join(conv, person)
    reminder = _remind(conv)
    mail, talk = FakeClient('metawiki', emailable=False), FakeClient('metawiki')
    with _live({('metawiki', 'email'): mail, ('metawiki', 'talk'): talk}) as sender:
        _run_live(sender, reminder)
    assert mail.sent == [] and len(talk.posts) == 1
    username, title, text = talk.posts[0]
    assert username == person.mw_username
    expected = build_not_emailable_note(SETTINGS)
    # The same text for everyone: built from the settings link and nothing else.
    assert (title, text) == (expected.subject, f'{expected.body} ~~~~')
    public = title + text + expected.summary
    for private in (conv.title, conv.slug, person.mw_username, joined.pseudonym, 'submission'):
        assert private not in public
    assert settings_link(SETTINGS) in text and '/c/' not in text
    assert '⧼' not in public and '$1' not in public
    assert _state(person).note_status == 'sent'


def test_the_note_takes_nothing_it_could_name(app):
    # No reminder, no consultation and no person goes in, so none can come out.
    assert list(inspect.signature(build_not_emailable_note).parameters) == ['settings']
    assert list(inspect.signature(LiveSender.not_emailable_note).parameters) == [
        'self', 'wiki', 'participation']


@pytest.mark.parametrize('client, reason', [
    (dict(allows=False), NOBOTS), (dict(opted_out=True), NOBOTS),
    (dict(fail=WikiBotError(BLOCKED, 'blocked')), BLOCKED),
])
def test_the_note_respects_the_talk_pages_opt_outs_and_keeps_a_failure(app, client, reason):
    conv, person = _conversation(), _person()
    _join(conv, person)
    reminder = _remind(conv)
    mail, talk = FakeClient('metawiki', emailable=False), FakeClient('metawiki', **client)
    with _live({('metawiki', 'email'): mail, ('metawiki', 'talk'): talk}) as sender:
        _run_live(sender, reminder)
    assert talk.posts == []
    state = _state(person)
    assert (state.note_status, state.note_reason) == ('failed', reason)
    assert _rows(reminder) == [('email', DELAYED, None)]


def test_notes_and_reminders_on_one_wiki_share_the_talk_page_spacing(app):
    now, slept = [100.0], []

    def sleep(seconds):
        slept.append(seconds)
        now[0] += seconds
    conv = _conversation()
    cannot, talker = _person(), _person()
    _join(conv, cannot)
    _join(conv, talker, email=False, talk=True)
    reminder = _remind(conv)
    mail, talk = FakeClient('metawiki', emailable=False), FakeClient('metawiki')
    with _live({('metawiki', 'email'): mail, ('metawiki', 'talk'): talk}, sleep=sleep,
               clock=lambda: now[0]) as sender:
        _run_live(sender, reminder)
    assert len(talk.posts) == 2 and slept == [pytest.approx(10.0)]


def test_nothing_new_tells_staff_about_a_persons_mail(app):
    """The pause and the note live in one table that no route or staff view reads.

    A new reader of it (the person's own settings page, #580) has to be added here, on
    purpose."""
    root = Path(__file__).parents[1]
    readers = sorted(
        str(path.relative_to(root))
        for pattern in ('*.py', 'api/*.py', 'services/*.py') for path in root.glob(pattern)
        if 'ReminderMailState' in path.read_text(encoding='utf-8')
        or 'reminder_mail_state' in path.read_text(encoding='utf-8'))
    # app.py and reminder_mail_check.py: the person's own settings page and its "check
    # again" button (#580). Both work on the signed-in caller only; that no staff route
    # shows the pause is in tests/test_reminder_mail_check.py.
    # The retention CLI counts matching rows in SQL. It never loads a note or pause.
    # test_identity_inventory checks this with an affected account.
    assert readers == ['app.py', 'db.py', 'services/identity_inventory.py', 'services/reminder_batch.py',
                       'services/reminder_mail_check.py', 'services/reminder_mail_state.py']


# ── Migration ─────────────────────────────────────────────────────────────────

VERSIONS = Path(__file__).parents[1] / 'migrations' / 'versions'
REVISION = 'a5b6c7d8e9f1'
OLD_STATUSES = tuple(s for s in REMINDER_DELIVERY_STATUSES if s != DELAYED)


def _migration():
    spec = spec_from_file_location('not_emailable_migration',
                                   VERSIONS / f'{REVISION}_add_not_emailable_note_and_pause.py')
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _old_schema(conn):
    """reminder_deliveries as the previous head has it (a7b8c9d0e1f2), with two rows."""
    statuses = ', '.join(repr(s) for s in OLD_STATUSES)
    reasons = ("'not_emailable', 'refused', 'nobots', 'throttled', 'blocked', 'lagged', "
               "'outcome_unknown', 'api_error'")
    metadata = sa.MetaData()
    sa.Table('participants', metadata, sa.Column('id', sa.Integer, primary_key=True))
    sa.Table(
        'reminder_deliveries', metadata,
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('reminder_id', sa.Integer, nullable=False),
        sa.Column('participation_id', sa.Integer, nullable=True),
        sa.Column('channel', sa.String(8), nullable=False),
        sa.Column('status', sa.String(16), nullable=False, server_default='pending'),
        sa.Column('reason', sa.String(16), nullable=True),
        sa.Column('error_code', sa.String(64), nullable=True),
        sa.Column('sent_via', sa.String(32), nullable=True),
        sa.Column('claimed_at', sa.DateTime, nullable=True),
        sa.Column('attempted_at', sa.DateTime, nullable=True),
        sa.UniqueConstraint('reminder_id', 'participation_id', 'channel',
                            name='uq_reminder_delivery_target'),
        sa.CheckConstraint("channel IN ('email', 'talk')", name='ck_reminder_delivery_channel'),
        sa.CheckConstraint(f'status IN ({statuses})', name='ck_reminder_delivery_status'),
        sa.CheckConstraint(
            f"(status = 'failed' AND reason IS NOT NULL AND reason IN ({reasons})) "
            "OR (status <> 'failed' AND reason IS NULL)", name='ck_reminder_delivery_reason'),
        sa.CheckConstraint("error_code IS NULL OR status = 'failed'",
                           name='ck_reminder_delivery_error_code'),
    )
    metadata.create_all(conn)
    conn.execute(sa.text('INSERT INTO participants (id) VALUES (1), (2)'))
    conn.execute(sa.text(
        'INSERT INTO reminder_deliveries (id, reminder_id, participation_id, channel, status, '
        "reason, error_code) VALUES (1, 1, 1, 'email', 'sent', NULL, NULL), "
        "(2, 1, 2, 'email', 'failed', 'refused', 'nowikiemail')"))


def _insert(conn, values):
    with conn.begin_nested():
        conn.execute(sa.text(
            'INSERT INTO reminder_deliveries (reminder_id, participation_id, channel, status, '
            f'reason, error_code) VALUES {values}'))


def _refused(conn, values):
    with pytest.raises(sa.exc.IntegrityError):
        _insert(conn, values)


def _deliveries(conn):
    return [tuple(row) for row in conn.execute(sa.text(
        'SELECT id, status, reason, error_code FROM reminder_deliveries ORDER BY id'))]


def _upgraded(conn):
    migration = _migration()
    _old_schema(conn)
    migration.op = Operations(MigrationContext.configure(conn))
    migration.upgrade()
    return migration


def test_the_migration_is_on_the_previous_head_and_in_the_single_line():
    migration = _migration()
    assert (migration.revision, migration.down_revision) == (REVISION, 'f3a4b5c6d7e8')
    script = ScriptDirectory(str(VERSIONS.parent))
    [head] = script.get_heads()
    assert REVISION in {rev.revision for rev in script.walk_revisions('base', head)}


def test_the_migration_knows_the_statuses_and_reasons_of_the_model():
    migration = _migration()
    assert migration._OLD_STATUSES + (migration._DELAYED,) == REMINDER_DELIVERY_STATUSES
    assert migration._REASONS == REMINDER_FAILURE_REASONS


def test_upgrade_allows_the_new_status_and_keeps_every_check():
    engine = sa.create_engine('sqlite://')
    with engine.begin() as conn:
        _upgraded(conn)
        assert _deliveries(conn) == [(1, 'sent', None, None),
                                     (2, 'failed', 'refused', 'nowikiemail')]
        _insert(conn, f"(2, 1, 'email', '{DELAYED}', NULL, NULL)")
        _refused(conn, "(3, 1, 'email', 'postponed', NULL, NULL)")           # status list
        _refused(conn, f"(3, 1, 'email', '{DELAYED}', 'not_emailable', NULL)")  # reason: failed only
        _refused(conn, "(3, 1, 'email', 'failed', NULL, NULL)")              # failed needs a reason
        _refused(conn, f"(3, 1, 'email', '{DELAYED}', NULL, 'noemail')")     # code: failed only
        _refused(conn, "(3, 1, 'sms', 'pending', NULL, NULL)")               # channel
        _refused(conn, "(1, 1, 'email', 'pending', NULL, NULL)")             # one row per target
        # The new table keeps a person to one row and a note to a known outcome.
        state = ('INSERT INTO reminder_mail_states (participant_id, note_claimed_at, note_wiki, '
                 'note_status, note_reason, paused_at) VALUES ')
        conn.execute(sa.text(state + "(1, '2026-11-02 06:00:00', 'metawiki', NULL, NULL, NULL)"))
        for bad in ("(1, '2026-11-03 06:00:00', 'metawiki', 'sent', NULL, NULL)",
                    "(2, '2026-11-03 06:00:00', 'metawiki', 'failed', NULL, NULL)",
                    "(2, '2026-11-03 06:00:00', 'metawiki', 'sent', 'nobots', NULL)",
                    "(2, '2026-11-03 06:00:00', 'metawiki', 'posted', NULL, NULL)",
                    "(2, '2026-11-03 06:00:00', 'metawiki', 'failed', 'shy', NULL)"):
            with pytest.raises(sa.exc.IntegrityError):
                with conn.begin_nested():
                    conn.execute(sa.text(state + bad))


def test_downgrade_gives_back_the_old_table_and_settles_delayed_rows():
    engine = sa.create_engine('sqlite://')
    with engine.begin() as conn:
        migration = _upgraded(conn)
        _insert(conn, f"(2, 1, 'email', '{DELAYED}', NULL, NULL)")
        conn.execute(sa.text(
            'INSERT INTO reminder_mail_states (participant_id, note_claimed_at, note_wiki) '
            "VALUES (1, '2026-11-02 06:00:00', 'metawiki')"))
        migration.downgrade()
        assert 'reminder_mail_states' not in sa.inspect(conn).get_table_names()
        # The delayed row is what the old code would have written; the others are untouched.
        assert _deliveries(conn) == [(1, 'sent', None, None),
                                     (2, 'failed', 'refused', 'nowikiemail'),
                                     (3, 'failed', 'not_emailable', None)]
        _refused(conn, f"(3, 1, 'email', '{DELAYED}', NULL, NULL)")          # unknown again
        _refused(conn, "(3, 1, 'email', 'failed', NULL, NULL)")
        _refused(conn, "(3, 1, 'email', 'sent', NULL, 'noemail')")
        _refused(conn, "(3, 1, 'sms', 'pending', NULL, NULL)")
        _refused(conn, "(1, 1, 'email', 'pending', NULL, NULL)")
        _insert(conn, "(3, 1, 'email', 'pending', NULL, NULL)")
        columns = {c['name']: str(c['type']) for c in
                   sa.inspect(conn).get_columns('reminder_deliveries')}
        assert columns['status'] == 'VARCHAR(16)'


def test_upgrade_after_a_downgrade_works_again():
    engine = sa.create_engine('sqlite://')
    with engine.begin() as conn:
        migration = _upgraded(conn)
        migration.downgrade()
        migration.upgrade()
        _insert(conn, f"(2, 1, 'email', '{DELAYED}', NULL, NULL)")
        assert 'reminder_mail_states' in sa.inspect(conn).get_table_names()


def test_the_model_and_the_migration_make_the_same_tables(app):
    engine = sa.create_engine('sqlite://')
    with engine.begin() as conn:
        _upgraded(conn)
        migrated = {table: {c['name']: (str(c['type']), c['nullable'])
                            for c in sa.inspect(conn).get_columns(table)}
                    for table in ('reminder_deliveries', 'reminder_mail_states')}
        checks = {c['name'] for table in migrated
                  for c in sa.inspect(conn).get_check_constraints(table)}
    model = {table: {c['name']: (str(c['type']), c['nullable'])
                     for c in sa.inspect(db.engine).get_columns(table)}
             for table in migrated}
    assert migrated == model
    assert checks == {c['name'] for table in migrated
                      for c in sa.inspect(db.engine).get_check_constraints(table)}
    assert sorted(migrated['reminder_mail_states']) == [
        'id', 'note_claimed_at', 'note_reason', 'note_status', 'note_wiki', 'participant_id',
        'paused_at']
