"""Participant reminders (#576 part c): a super admin queues one, a run hands it out.

Everything here is a dry run and uses fakes: no test sends, and no wiki is called.
"""

import ast
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from db import (AdminRole, AuditEvent, Conversation, Participant, Participation, Reminder,
                ReminderDelivery, db)
from services import reminder_participant_run, reminder_settings, reminder_wikis
from services.reminder_batch import (
    BatchBusy, DryRunSender, LiveSendNeedsAudience, Outcome, run_batch,
)
from services.reminder_messages import MessageSettings
from services.reminder_participant_run import ParticipantSendsAreDryRun
from services.reminder_sender import LiveSender
from services.reminders import PHASE_OPENED
from tests.conftest import _xid, login

V2 = Path(__file__).parents[1]
STATE = '/api/v1/admin/conversations/{}/participant-reminders'
QUEUE = STATE
RUN = '/api/v1/admin/conversations/{}/participant-reminders/{}/runs'

_ids = iter(range(40000, 50000))


def _today():
    return datetime.now(timezone.utc).date()


def _conversation(wiki='nlwiki', **fields):
    n = next(_ids)
    # Both channels allowed: these tests are about the batch on each channel. The
    # organizer's channel choice (owner Q161-Q163) is tested in test_reminder_channels.py.
    fields = {'reminder_channels': 'both', **fields}
    conv = Conversation(slug=f'part-run-{n}', polis_id=f'partrun{n}', title=f'Run {n}',
                        active=True, access_policy='public', reminder_wiki=wiki,
                        phase_submission=True, **fields)
    db.session.add(conv)
    db.session.commit()
    return conv


@pytest.fixture
def conv(app):
    return _conversation()


@pytest.fixture
def approved(app, monkeypatch):
    """The bot is approved for automatic sends on nlwiki."""
    from db import ReminderWikiApproval
    monkeypatch.setattr(reminder_wikis, 'AUTOMATED_SEND_WIKIS', {'nlwiki': '#581'})
    db.session.add(ReminderWikiApproval(wiki='nlwiki', reference='#581'))
    db.session.commit()


def _person(**fields):
    n = next(_ids)
    person = Participant(mw_user_id=n, mw_username=f'Person{n}', xid=_xid(n), **fields)
    db.session.add(person)
    db.session.commit()
    return person


def _join(conv, person, *, email=True, talk=False):
    joined = Participation(participant_id=person.id, conversation_id=conv.id,
                           pseudonym=f'pseudo{next(_ids)}')
    db.session.add(joined)
    db.session.flush()
    reminder_settings.opt_in(joined, [c for c, on in (('email', email), ('talk', talk)) if on])
    db.session.commit()
    return joined


@pytest.fixture
def people(conv):
    """Two participants: one asked for wiki-mail and talk page, one for wiki-mail."""
    both, mail = _person(), _person()
    return [_join(conv, both, email=True, talk=True), _join(conv, mail, email=True)]


def _queue(client, conv, kind='phase_opened', day=None):
    return client.post(QUEUE.format(conv.id), json={
        'reminderType': kind, 'sendDay': (day or _today()).isoformat()})


def _command(app, *args):
    result = app.test_cli_runner().invoke(args=['process-reminders', *args])
    db.session.expire_all()
    return result


def _rows(reminder_id=None):
    query = ReminderDelivery.query
    if reminder_id is not None:
        query = query.filter_by(reminder_id=reminder_id)
    return sorted((row.channel, row.status) for row in query)


def _names(joined):
    """Every text that would name one of these people."""
    return [text for person in joined
            for text in (person.participant.mw_username, person.pseudonym)]


# ── Who may ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('who', ['organizer', 'moderator', 'participant', 'signed out'])
def test_nobody_but_a_super_admin_reaches_a_participant_reminder_route(
        client, conv, people, admin_participant, who):
    reminder = Reminder(conversation_id=conv.id, reminder_type=PHASE_OPENED,
                        phase_key='submission', send_day=_today(),
                        created_by_id=admin_participant.id)
    db.session.add(reminder)
    db.session.commit()
    expected = 401
    if who != 'signed out':
        person = _person()
        if who != 'participant':
            db.session.add(AdminRole(participant_id=person.id, conversation_id=conv.id,
                                     role=who))
            db.session.commit()
        login(client, person.mw_username)
        expected = 403
    assert client.get(STATE.format(conv.id)).status_code == expected
    assert _queue(client, conv, 'phase_closing').status_code == expected
    assert client.post(RUN.format(conv.id, reminder.id)).status_code == expected
    assert Reminder.query.count() == 1 and ReminderDelivery.query.count() == 0
    assert db.session.get(Reminder, reminder.id).recorded_at is None
    assert AuditEvent.query.filter(AuditEvent.operation.like('reminder.participant%')).count() == 0


# ── The count warning ─────────────────────────────────────────────────────────

def test_state_gives_counts_per_channel_the_cap_and_whether_the_wiki_is_approved(
        admin_client, app, conv, people, monkeypatch):
    monkeypatch.setitem(app.config, 'REMINDERS_EMAIL_DAILY_CAP', 1)
    response = admin_client.get(STATE.format(conv.id))
    data = response.get_json()['data']
    today = _today()
    assert data == {
        'wiki': 'nlwiki', 'wikiHost': 'nl.wikipedia.org', 'automatedSendApproved': False,
        'today': today.isoformat(), 'lastDay': (today + timedelta(days=31)).isoformat(),
        # Results only go out once the consultation is closed, so it is not offered yet.
        # Unanswered items is due in the submission phase; nobody switched it on here.
        'reminderTypes': ['phase_opened', 'phase_closing', 'unanswered'],
        'counts': {'phase_opened': {'email': 2, 'talk': 1},
                   'phase_closing': {'email': 2, 'talk': 1},
                   'unanswered': {'email': 0, 'talk': 0}},
        'emailCap': 1, 'emailRoomToday': 1,
        'reminders': [],
    }
    assert not any(name in response.get_data(as_text=True) for name in _names(people))


def test_the_wiki_mails_over_the_cap_are_counted_for_today_and_for_a_later_day(app, conv, people):
    now = datetime(2026, 12, 10, 9)
    over = reminder_participant_run.over_cap
    assert over(2, now.date(), now=now, email_cap=1) == 1
    assert over(2, now.date(), now=now, email_cap=5) == 0
    # A mail already handed out today uses up today's room, not a later day's.
    reminder = Reminder(conversation_id=conv.id, reminder_type=PHASE_OPENED,
                        phase_key='submission', send_day=now.date())
    db.session.add(reminder)
    db.session.flush()
    db.session.add(ReminderDelivery(reminder_id=reminder.id, participation_id=people[0].id,
                                    channel='email', status='dry_run', claimed_at=now,
                                    attempted_at=now))
    db.session.commit()
    assert over(2, now.date(), now=now, email_cap=2) == 1
    assert over(2, now.date() + timedelta(days=1), now=now, email_cap=2) == 0


# ── Queueing ──────────────────────────────────────────────────────────────────

def test_queueing_stores_one_reminder_records_nobody_and_audits_counts_only(
        admin_client, conv, people, admin_participant):
    day = _today() + timedelta(days=3)
    response = _queue(admin_client, conv, day=day)
    assert response.status_code == 200, response.get_json()
    reminder = Reminder.query.one()
    assert response.get_json()['data'] == {
        'reminderId': reminder.id, 'reminderType': 'phase_opened', 'sendDay': day.isoformat()}
    assert (reminder.conversation_id, reminder.reminder_type, reminder.phase_key,
            reminder.send_day) == (conv.id, 'phase_opened', 'submission', day)
    assert reminder.created_by_id == admin_participant.id
    # Nothing per person yet, and nothing handed out: a run does that.
    assert reminder.recorded_at is None and reminder.triggered_at is None
    assert ReminderDelivery.query.count() == 0
    event = AuditEvent.query.filter_by(operation='reminder.participant_queue').one()
    assert event.actor_participant_id == admin_participant.id
    assert event.conversation_id == conv.id
    assert event.detail == {
        'reminder_type': 'phase_opened', 'send_day': day.isoformat(), 'wiki_approved': False,
        'email': 2, 'talk': 1, 'email_over_cap': 0}
    listed = admin_client.get(STATE.format(conv.id)).get_json()['data']['reminders']
    assert listed == [{'reminderId': reminder.id, 'reminderType': 'phase_opened',
                       'sendDay': day.isoformat(), 'handled': False, 'outcomes': []}]


def test_the_unanswered_items_reminder_is_queued_and_counts_who_switched_it_on(
        admin_client, conv, people):
    """#602: the fourth type is queued like the others; its counts are the people who
    switched it on themselves (the join ticks never do), not who is over the threshold."""
    settings = reminder_settings.settings_of(people[0])
    settings['talk']['unanswered'] = True
    reminder_settings.replace(people[0], settings)

    counts = admin_client.get(STATE.format(conv.id)).get_json()['data']['counts']
    response = _queue(admin_client, conv, 'unanswered')

    assert counts['unanswered'] == {'email': 0, 'talk': 1}
    assert response.status_code == 200, response.get_json()
    reminder = Reminder.query.one()
    assert (reminder.reminder_type, reminder.phase_key) == ('unanswered', 'submission')
    event = AuditEvent.query.filter_by(operation='reminder.participant_queue').one()
    assert (event.detail['email'], event.detail['talk']) == (0, 1)


def test_the_unanswered_items_reminder_is_not_queued_outside_submission(admin_client, app):
    conv = _conversation()
    conv.phase_submission = False      # no submission phase: the type is never due
    db.session.commit()
    response = _queue(admin_client, conv, 'unanswered')
    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'not_due'
    assert Reminder.query.count() == 0


def test_the_same_message_for_the_same_day_is_queued_once(admin_client, conv, people):
    assert _queue(admin_client, conv).status_code == 200
    again = _queue(admin_client, conv)
    assert again.status_code == 409
    assert again.get_json()['error']['code'] == 'reminder_exists'
    assert Reminder.query.count() == 1
    # Another day is another moment.
    assert _queue(admin_client, conv, day=_today() + timedelta(days=1)).status_code == 200


@pytest.mark.parametrize('days', [-1, 32])
def test_a_day_before_today_or_too_far_ahead_is_refused(admin_client, conv, people, days):
    response = _queue(admin_client, conv, day=_today() + timedelta(days=days))
    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'day_not_allowed'
    assert Reminder.query.count() == 0


@pytest.mark.parametrize('body', [
    {'reminderType': 'phase_opened'},
    {'reminderType': 'phase_opened', 'sendDay': 'tomorrow'},
    {'reminderType': 'phase_opened', 'sendDay': '2026-13-40'},
    {'reminderType': 'phase_opened', 'sendDay': 20261210},
    {'reminderType': 'staff_digest', 'sendDay': '2026-12-10'},
    {'reminderType': 'phase_opened', 'sendDay': '2026-12-10', 'recipients': ['Someone']},
    {'reminderType': 'phase_opened', 'sendDay': '2026-12-10', 'sender': 'live'},
])
def test_a_body_that_is_not_a_type_and_a_day_is_refused(admin_client, conv, people, body):
    response = admin_client.post(QUEUE.format(conv.id), json=body)
    assert response.status_code == 400
    assert Reminder.query.count() == 0


def test_a_message_that_is_not_due_is_not_queued(admin_client, conv, people):
    response = _queue(admin_client, conv, 'results')
    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'not_due'
    assert Reminder.query.count() == 0


def test_nothing_is_queued_while_reminders_are_paused(admin_client, app, conv, people):
    app.config['REMINDERS_PAUSED'] = True
    response = _queue(admin_client, conv)
    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'reminders_paused'
    assert Reminder.query.count() == 0


def test_nothing_is_queued_on_a_wiki_the_bot_does_not_know(admin_client, app):
    conv = _conversation(wiki='xxwiki')
    response = _queue(admin_client, conv)
    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'unknown_wiki'
    assert Reminder.query.count() == 0


# ── The scheduled run ─────────────────────────────────────────────────────────

def test_the_run_delivers_what_was_queued_once_and_a_second_run_sends_nothing(
        admin_client, app, conv, people, approved):
    reminder_id = _queue(admin_client, conv).get_json()['data']['reminderId']
    first = _command(app)
    assert first.exit_code == 0, first.output
    assert 'email dry_run: 2' in first.output and 'talk dry_run: 1' in first.output
    assert _rows(reminder_id) == [('email', 'dry_run'), ('email', 'dry_run'), ('talk', 'dry_run')]
    taken = {row.id: row.attempted_at for row in ReminderDelivery.query}

    second = _command(app)
    assert second.exit_code == 0, second.output
    assert 'This run' not in second.output                 # nothing was settled now
    assert {row.id: row.attempted_at for row in ReminderDelivery.query} == taken

    # Another message queued for the same day reaches nobody a second time that day.
    other_id = _queue(admin_client, conv, 'phase_closing').get_json()['data']['reminderId']
    third = _command(app)
    assert third.exit_code == 0, third.output
    assert _rows(other_id) == [('email', 'not_sent_limit'), ('email', 'not_sent_limit'),
                               ('talk', 'not_sent_limit')]
    assert not any(name in first.output + second.output + third.output
                   for name in _names(people))


def test_the_run_leaves_a_reminder_for_a_later_day_alone(admin_client, app, conv, people,
                                                         approved):
    _queue(admin_client, conv, day=_today() + timedelta(days=1))
    result = _command(app)
    assert result.exit_code == 0, result.output
    assert ReminderDelivery.query.count() == 0
    assert Reminder.query.one().recorded_at is None


def test_the_cap_holds_across_a_run_by_hand_and_the_scheduled_run(admin_client, app, conv,
                                                                  people, approved,
                                                                  monkeypatch):
    monkeypatch.setitem(app.config, 'REMINDERS_EMAIL_DAILY_CAP', 2)
    elsewhere = _conversation(wiki='metawiki')              # not approved: by hand only
    for _ in range(2):
        _join(elsewhere, _person(), email=True)
    by_hand = _queue(admin_client, elsewhere).get_json()['data']['reminderId']
    assert admin_client.post(RUN.format(elsewhere.id, by_hand)).status_code == 200
    assert _rows(by_hand) == [('email', 'dry_run'), ('email', 'dry_run')]
    assert admin_client.get(STATE.format(conv.id)).get_json()['data']['emailRoomToday'] == 0

    scheduled = _queue(admin_client, conv).get_json()['data']['reminderId']
    result = _command(app)
    assert result.exit_code == 0, result.output
    assert _rows(scheduled) == [('email', 'not_sent_limit'), ('email', 'not_sent_limit'),
                                ('talk', 'dry_run')]


def test_the_run_skips_a_wiki_off_the_list_and_a_super_admin_runs_it_by_hand(
        admin_client, app, conv, people, admin_participant):
    assert admin_client.get(STATE.format(conv.id)).get_json()['data'][
        'automatedSendApproved'] is False                  # what the confirm step warns on
    reminder_id = _queue(admin_client, conv).get_json()['data']['reminderId']
    skipped = _command(app)
    assert skipped.exit_code == 0, skipped.output
    assert f'waiting for a super admin: {reminder_id}' in skipped.output
    assert ReminderDelivery.query.count() == 0
    assert db.session.get(Reminder, reminder_id).recorded_at is None

    response = admin_client.post(RUN.format(conv.id, reminder_id))
    assert response.status_code == 200, response.get_json()
    assert response.get_json()['data'] == {
        'reminderId': reminder_id, 'reminderType': 'phase_opened',
        'sendDay': _today().isoformat(),
        'outcomes': [{'channel': 'email', 'status': 'dry_run', 'count': 2},
                     {'channel': 'talk', 'status': 'dry_run', 'count': 1}]}
    db.session.expire_all()
    reminder = db.session.get(Reminder, reminder_id)
    assert reminder.triggered_by_id == admin_participant.id and reminder.recorded_at is not None
    event = AuditEvent.query.filter_by(operation='reminder.participant_run').one()
    assert event.actor_participant_id == admin_participant.id
    assert event.detail == {'reminder_type': 'phase_opened', 'send_day': _today().isoformat(),
                            'email_dry_run': 2, 'talk_dry_run': 1}
    # A second run by hand finds nothing left to hand out.
    again = admin_client.post(RUN.format(conv.id, reminder_id))
    assert again.status_code == 200
    assert again.get_json()['data']['outcomes'] == response.get_json()['data']['outcomes']
    assert ReminderDelivery.query.count() == 3


def test_the_run_skips_under_maintenance_mode(admin_client, app, conv, people, approved):
    reminder_id = _queue(admin_client, conv).get_json()['data']['reminderId']
    Path(app.config['MAINTENANCE_FLAG_PATH']).touch()
    result = _command(app)
    assert result.exit_code == 0, result.output
    assert 'maintenance' in result.output
    assert ReminderDelivery.query.count() == 0
    assert db.session.get(Reminder, reminder_id).recorded_at is None
    # The switch off again: the next run that day handles it.
    Path(app.config['MAINTENANCE_FLAG_PATH']).unlink()
    assert _command(app).exit_code == 0
    assert _rows(reminder_id) == [('email', 'dry_run'), ('email', 'dry_run'), ('talk', 'dry_run')]


def test_the_run_hands_out_nothing_while_paused(admin_client, app, conv, people, approved):
    reminder_id = _queue(admin_client, conv).get_json()['data']['reminderId']
    app.config['REMINDERS_PAUSED'] = True
    result = _command(app)
    assert result.exit_code == 0 and 'paused' in result.output
    assert ReminderDelivery.query.count() == 0
    assert db.session.get(Reminder, reminder_id).recorded_at is None


# ── By hand ───────────────────────────────────────────────────────────────────

def test_the_routes_refuse_a_write_under_maintenance_mode(admin_client, app, conv, people):
    reminder_id = _queue(admin_client, conv).get_json()['data']['reminderId']
    Path(app.config['MAINTENANCE_FLAG_PATH']).touch()
    for response in (_queue(admin_client, conv, 'phase_closing'),
                     admin_client.post(RUN.format(conv.id, reminder_id))):
        assert response.status_code == 503
        assert response.get_json()['error']['code'] == 'maintenance'
    assert Reminder.query.count() == 1 and ReminderDelivery.query.count() == 0


def test_the_writes_need_a_csrf_token(admin_client, app, conv, people):
    reminder_id = _queue(admin_client, conv).get_json()['data']['reminderId']
    app.config['WTF_CSRF_ENABLED'] = True
    for response in (_queue(admin_client, conv, 'phase_closing'),
                     admin_client.post(RUN.format(conv.id, reminder_id))):
        assert response.status_code == 400
        assert response.get_json()['error']['code'] == 'csrf_failed'
    assert Reminder.query.count() == 1 and ReminderDelivery.query.count() == 0


def test_a_reminder_is_not_run_by_hand_before_its_day(admin_client, conv, people):
    reminder_id = _queue(admin_client, conv, day=_today() + timedelta(days=1)).get_json()[
        'data']['reminderId']
    response = admin_client.post(RUN.format(conv.id, reminder_id))
    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'not_yet'
    assert ReminderDelivery.query.count() == 0


def test_a_reminder_of_another_consultation_is_not_found(admin_client, conv, people):
    reminder_id = _queue(admin_client, conv).get_json()['data']['reminderId']
    other = _conversation()
    assert admin_client.post(RUN.format(other.id, reminder_id)).status_code == 404
    assert admin_client.post(RUN.format(conv.id, reminder_id + 100)).status_code == 404
    assert ReminderDelivery.query.count() == 0


def test_a_run_by_hand_is_refused_while_paused_or_while_another_run_holds_the_lock(
        admin_client, app, conv, people, monkeypatch):
    reminder_id = _queue(admin_client, conv).get_json()['data']['reminderId']

    def busy(*args, **kwargs):
        raise BatchBusy()
    monkeypatch.setattr(reminder_participant_run, 'run_batch', busy)
    response = admin_client.post(RUN.format(conv.id, reminder_id))
    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'batch_busy'
    monkeypatch.undo()
    app.config['REMINDERS_PAUSED'] = True
    response = admin_client.post(RUN.format(conv.id, reminder_id))
    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'reminders_paused'
    assert ReminderDelivery.query.count() == 0
    assert AuditEvent.query.filter_by(operation='reminder.participant_run').count() == 0


def test_a_staff_dry_run_reminder_run_through_the_participant_route_reaches_no_participant(
        admin_client, conv, people):
    """A staff run's id given to the participant route is not found (owner, 2026-12-10:
    a staff run is not a participant reminder): the run by hand adds no row and settles
    none, and a participant without a staff role gets nothing."""
    organizer = _person()
    db.session.add(AdminRole(participant_id=organizer.id, conversation_id=conv.id,
                             role='organizer'))
    db.session.commit()
    staff_row = _join(conv, organizer, email=True, talk=True)
    dry_run = admin_client.post(f'/api/v1/admin/conversations/{conv.id}/reminder-dry-runs',
                                json={'reminderType': 'phase_opened'})
    assert dry_run.status_code == 200, dry_run.get_json()
    reminder_id = dry_run.get_json()['data']['reminderId']
    before = sorted((row.participation_id, row.channel, row.status)
                    for row in ReminderDelivery.query)
    assert before == [(staff_row.id, 'email', 'dry_run'), (staff_row.id, 'talk', 'dry_run')]

    response = admin_client.post(RUN.format(conv.id, reminder_id))
    assert response.status_code == 404, response.get_json()
    db.session.expire_all()
    assert sorted((row.participation_id, row.channel, row.status)
                  for row in ReminderDelivery.query) == before
    participants = {person.id for person in people}
    assert not any(row.participation_id in participants for row in ReminderDelivery.query)
    assert AuditEvent.query.filter_by(operation='reminder.participant_run').count() == 0


# ── A staff run is a moment of its own (owner, 2026-12-10) ────────────────────

def _staff_dry_run(admin_client, conv, kind='phase_opened'):
    return admin_client.post(f'/api/v1/admin/conversations/{conv.id}/reminder-dry-runs',
                             json={'reminderType': kind})


@pytest.fixture
def organizer_joined(conv):
    organizer = _person()
    db.session.add(AdminRole(participant_id=organizer.id, conversation_id=conv.id,
                             role='organizer'))
    db.session.commit()
    return _join(conv, organizer, email=True, talk=True)


def test_a_staff_dry_run_today_leaves_todays_participant_reminder_free(
        admin_client, conv, people, organizer_joined):
    staff = _staff_dry_run(admin_client, conv)
    assert staff.status_code == 200, staff.get_json()
    staff_id = staff.get_json()['data']['reminderId']

    queued = _queue(admin_client, conv)
    assert queued.status_code == 200, queued.get_json()
    queued_id = queued.get_json()['data']['reminderId']
    assert queued_id != staff_id
    assert db.session.get(Reminder, staff_id).staff_run is True
    assert db.session.get(Reminder, queued_id).staff_run is False
    # Still one of each per moment.
    assert _queue(admin_client, conv).get_json()['error']['code'] == 'reminder_exists'
    assert _staff_dry_run(admin_client, conv).get_json()['error']['code'] == 'reminder_exists'


def test_a_participant_reminder_queued_for_today_leaves_the_staff_run_free(
        admin_client, conv, people, organizer_joined):
    queued = _queue(admin_client, conv)
    assert queued.status_code == 200, queued.get_json()

    staff = _staff_dry_run(admin_client, conv)
    assert staff.status_code == 200, staff.get_json()
    assert staff.get_json()['data']['reminderId'] != queued.get_json()['data']['reminderId']
    # The queued reminder is untouched: nothing recorded for it yet.
    db.session.expire_all()
    queued_reminder = db.session.get(Reminder, queued.get_json()['data']['reminderId'])
    assert queued_reminder.recorded_at is None
    assert ReminderDelivery.query.filter_by(reminder_id=queued_reminder.id).count() == 0


def test_the_queue_list_leaves_out_staff_runs(admin_client, conv, people, organizer_joined):
    staff_id = _staff_dry_run(admin_client, conv).get_json()['data']['reminderId']
    queued_id = _queue(admin_client, conv).get_json()['data']['reminderId']
    listed = admin_client.get(STATE.format(conv.id)).get_json()['data']['reminders']
    assert [row['reminderId'] for row in listed] == [queued_id]
    assert staff_id not in [row['reminderId'] for row in listed]


def test_the_scheduled_run_and_the_command_leave_a_staff_run_alone(
        admin_client, app, conv, people, organizer_joined, approved, admin_participant):
    staff_id = _staff_dry_run(admin_client, conv).get_json()['data']['reminderId']
    before = sorted((row.id, row.status, row.attempted_at)
                    for row in ReminderDelivery.query.filter_by(reminder_id=staff_id))

    scheduled = _command(app)
    assert scheduled.exit_code == 0, scheduled.output
    assert 'Reminders handled: -;' in scheduled.output

    by_hand = _command(app, '--reminder', str(staff_id), '--by', admin_participant.mw_username)
    assert by_hand.exit_code == 2
    assert 'own test run' in by_hand.output
    assert sorted((row.id, row.status, row.attempted_at)
                  for row in ReminderDelivery.query.filter_by(reminder_id=staff_id)) == before
    participants = {person.id for person in people}
    assert not any(row.participation_id in participants for row in ReminderDelivery.query)


# ── Counts only ───────────────────────────────────────────────────────────────

def test_payloads_and_audit_rows_carry_counts_and_never_a_person(admin_client, conv, people):
    queued = _queue(admin_client, conv)
    reminder_id = queued.get_json()['data']['reminderId']
    ran = admin_client.post(RUN.format(conv.id, reminder_id))
    state = admin_client.get(STATE.format(conv.id))
    listed = state.get_json()['data']['reminders']
    assert [set(row) for row in listed] == [
        {'reminderId', 'reminderType', 'sendDay', 'handled', 'outcomes'}]
    assert listed[0]['handled'] is True
    assert all(set(outcome) == {'channel', 'status', 'count'}
               for outcome in listed[0]['outcomes'] + ran.get_json()['data']['outcomes'])
    events = AuditEvent.query.filter(AuditEvent.operation.like('reminder.participant%')).all()
    assert len(events) == 2
    said = (queued.get_data(as_text=True) + ran.get_data(as_text=True)
            + state.get_data(as_text=True)
            + json.dumps([event.detail for event in events]))
    assert not any(name in said for name in _names(people))
    assert 'username' not in said and 'pseudonym' not in said and 'participation' not in said
    for event in events:
        assert all(isinstance(value, (int, bool)) or key in ('reminder_type', 'send_day')
                   for key, value in event.detail.items())


# ── Participant sends stay a dry run (owner, B6-7 a) ──────────────────────────

class FakeWiki:
    """Stands in for the bot's wiki client; records whatever a real sender asks of it."""

    def __init__(self):
        self.asked = []

    def client_for(self, wiki, channel):
        self.asked.append((wiki, channel))
        return self

    wiki = 'nlwiki'

    def is_emailable(self, username):
        self.asked.append(('is_emailable', username))
        return True

    def send_email(self, username, *, subject, text):
        self.asked.append(('send_email', username))

    def talk_page_allows_bot(self, username):
        self.asked.append(('talk_page_allows_bot', username))
        return True

    def talk_page_opted_out(self, username):
        return False

    def post_talk_section(self, username, *, title, text, summary):
        self.asked.append(('post_talk_section', username))
        return 1

    def close(self):
        pass


def _live(wiki):
    return LiveSender(client_for=wiki.client_for,
                      messages=MessageSettings(base_url='https://proto.example/',
                                               unanswered_threshold=5),
                      sleep=lambda seconds: None)


def _queued(conv, day=None):
    reminder = Reminder(conversation_id=conv.id, reminder_type=PHASE_OPENED,
                        phase_key='submission', send_day=day or _today())
    db.session.add(reminder)
    db.session.commit()
    return reminder


@pytest.mark.parametrize('how', ['scheduled', 'triggered', 'paused'])
def test_the_batch_refuses_the_real_sender_on_a_run_without_an_audience(app, conv, people, how):
    """The guard under every participant path: a run that is not narrowed to an
    audience reaches participants, so the real sender is refused before anything
    is read or written, also on a wiki where the bot is approved."""
    reminder = _queued(conv)
    wiki = FakeWiki()
    kwargs = {'triggered': {'reminder_id': reminder.id, 'triggered_by_id': 1},
              'paused': {'paused': True}}.get(how, {})
    with pytest.raises(LiveSendNeedsAudience):
        run_batch(_today(), now=datetime.now(timezone.utc).replace(tzinfo=None),
                  active_phases=lambda c: {'submission'}, sender=_live(wiki), email_cap=20,
                  approved={'nlwiki': '#581'}, **kwargs)
    assert wiki.asked == []
    assert ReminderDelivery.query.count() == 0
    assert db.session.get(Reminder, reminder.id).recorded_at is None


@pytest.mark.parametrize('kind', ['real', 'subclass', 'other'])
def test_the_participant_run_refuses_any_sender_but_the_dry_run(app, conv, people, approved,
                                                                monkeypatch, kind):
    reminder = _queued(conv)
    wiki = FakeWiki()

    class AlmostDryRun(DryRunSender):
        def send(self, **kw):
            wiki.asked.append('subclass')
            return Outcome('sent')

    class Other:
        def send(self, **kw):
            wiki.asked.append('other')
            return Outcome('sent')
    monkeypatch.setattr(reminder_participant_run, '_SENDER', {
        'real': lambda: _live(wiki), 'subclass': AlmostDryRun, 'other': Other}[kind])
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for trigger in ({}, {'reminder_id': reminder.id, 'triggered_by_id': 1}):
        with pytest.raises(ParticipantSendsAreDryRun):
            reminder_participant_run.run(now.date(), now=now, email_cap=20,
                                         active_phases=lambda c: {'submission'}, **trigger)
    assert wiki.asked == []
    assert ReminderDelivery.query.count() == 0


def test_no_participant_path_builds_a_real_sender_even_when_everything_would_allow_it(
        admin_client, app, conv, people, approved, admin_participant, monkeypatch):
    """Bot logins present, the wiki approved, not paused: still a dry run, by the queue,
    by hand, by the scheduled run and by the command's trigger."""
    import services.wiki_bot as wiki_bot
    for prefix in ('REMINDERS_BOT_EMAIL', 'REMINDERS_BOT_TALK'):
        monkeypatch.setitem(app.config, f'{prefix}_USERNAME', 'Protowikibot@fake')
        monkeypatch.setitem(app.config, f'{prefix}_PASSWORD', 'not-a-real-password')
    built = []

    def refuse(self, *args, **kwargs):
        built.append(type(self).__name__)
        raise AssertionError('a participant path built a real sender or a wiki client')
    monkeypatch.setattr(LiveSender, '__init__', refuse)
    monkeypatch.setattr(wiki_bot.WikiBotClient, '__init__', refuse)

    by_hand = _queue(admin_client, conv).get_json()['data']['reminderId']
    assert admin_client.post(RUN.format(conv.id, by_hand)).status_code == 200
    other = _conversation()
    _join(other, _person(), email=True, talk=True)
    scheduled = _queue(admin_client, other).get_json()['data']['reminderId']
    assert _command(app).exit_code == 0
    third = _conversation()
    _join(third, _person(), email=True, talk=True)
    triggered = _queue(admin_client, third).get_json()['data']['reminderId']
    result = _command(app, '--reminder', str(triggered), '--by', admin_participant.mw_username)
    assert result.exit_code == 0, result.output

    assert built == []
    for reminder_id in (by_hand, scheduled, triggered):
        assert _rows(reminder_id), reminder_id
    assert {status for _, status in _rows()} <= {'dry_run', 'not_sent_limit'}
    assert ReminderDelivery.query.filter_by(status='sent').count() == 0


# These read the source, so a later change (a merge with the staff "Send for real"
# branch, say) that gives a participant path a sender fails here, not in production.

_NOT_PRODUCTION = {'tests', 'frontend', 'node_modules', 'static', '__pycache__', '.venv',
                   'migrations'}


def _production_sources():
    for folder, folders, files in os.walk(V2):
        folders[:] = sorted(d for d in folders if d not in _NOT_PRODUCTION)
        for name in sorted(files):
            if name.endswith('.py'):
                path = Path(folder) / name
                yield path.relative_to(V2).as_posix(), path.read_text(encoding='utf-8')


def _functions(tree):
    return [node for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))]


def _called(node):
    if isinstance(node, ast.Call):
        return getattr(node.func, 'id', None) or getattr(node.func, 'attr', None)
    return None


def _participant_module():
    source = (V2 / 'services' / 'reminder_participant_run.py').read_text(encoding='utf-8')
    return source, ast.parse(source)


def test_the_participant_module_states_the_dry_run_sender_once_and_takes_no_sender():
    source, tree = _participant_module()
    # The real sender is not so much as named: no import, no alias, no getattr.
    assert 'LiveSender' not in source and 'reminder_sender' not in source
    assert source.count('_SENDER = DryRunSender\n') == 1
    assigned = [node for node in ast.walk(tree) if isinstance(node, (ast.Assign, ast.AnnAssign))
                and '_SENDER' in ast.unparse(node).split('=')[0]]
    assert len(assigned) == 1
    for function in _functions(tree):
        arguments = function.args
        names = [a.arg for a in arguments.posonlyargs + arguments.args + arguments.kwonlyargs]
        assert 'sender' not in names, getattr(function, 'name', 'lambda')
        assert arguments.vararg is None and arguments.kwarg is None, getattr(
            function, 'name', 'lambda')
    # The one hand-over to the batch names the checked dry run, and no audience.
    batch_calls = [node for node in ast.walk(tree) if _called(node) == 'run_batch']
    assert len(batch_calls) == 1
    keywords = {keyword.arg: ast.unparse(keyword.value) for keyword in batch_calls[0].keywords}
    assert keywords['sender'] == '_dry_run_sender()' and 'audience' not in keywords
    assert None not in keywords                              # no **kwargs passed on


def test_the_app_reaches_participants_through_the_participant_module_only():
    tree = ast.parse((V2 / 'app.py').read_text(encoding='utf-8'))
    functions = {node.name: node for node in ast.walk(tree)
                 if isinstance(node, ast.FunctionDef)}
    for name in ('_participant_reminders_api_payload', '_queue_participant_reminder_api_payload',
                 '_run_participant_reminder_api_payload', 'process_reminders_cmd'):
        source = ast.unparse(functions[name])
        assert 'sender' not in source.lower(), name
        assert 'run_batch(' not in source and 'staff' not in source.replace(
            '_staff_reminder_actor', ''), name
    command = ast.unparse(functions['process_reminders_cmd'])
    assert command.count('run_reminder_batch(') == 1
    imports = [ast.unparse(node) for node in tree.body if isinstance(node, ast.ImportFrom)]
    assert 'from services.reminder_participant_run import run as run_reminder_batch' in imports
    assert not any('run_batch' in line for line in imports)


def test_a_reminder_is_only_ever_created_by_a_super_admins_action():
    """The scheduled run hands out every reminder due on an approved wiki, so "only what
    a super admin queued" (Q55 a) rests on who can create one: the queue and the staff
    run (dry run or real send), all behind the hardcoded super-admin check."""
    made = sorted(
        (path, function.name)
        for path, source in _production_sources()
        for function in ast.walk(ast.parse(source))
        if isinstance(function, ast.FunctionDef)
        for node in ast.walk(function) if _called(node) == 'Reminder')
    assert made == [('services/reminder_participant_run.py', 'queue'),
                    ('services/reminder_staff_run.py', '_staff_run')]
    app_tree = ast.parse((V2 / 'app.py').read_text(encoding='utf-8'))
    functions = {node.name: node for node in ast.walk(app_tree)
                 if isinstance(node, ast.FunctionDef)}
    for payload in ('_queue_participant_reminder_api_payload', '_run_staff_reminder_api_payload',
                    '_send_staff_reminder_api_payload',
                    '_run_participant_reminder_api_payload',
                    '_participant_reminders_api_payload'):
        first = functions[payload].body[1] if isinstance(
            functions[payload].body[0], ast.Expr) else functions[payload].body[0]
        assert '_staff_reminder_actor()' in ast.unparse(first), payload


def test_an_audience_is_handed_to_the_batch_from_the_staff_run_only():
    """The batch lets the real sender through only on a run narrowed to an audience, and
    the batch cannot know that an audience means "staff": that rests on who passes one.
    So every place in production code that hands ``audience=`` to ``run_batch`` or
    ``record_reminder`` is listed here, and a new caller fails this test.

    With the staff "Send for real" (#576 part a) the two call sites are in ``_staff_run``,
    which works out the staff audience itself; nothing outside
    services/reminder_staff_run.py may appear. A participant path that passes an
    audience, whatever it contains, is the thing this guards."""
    handed, spread = [], []
    for path, source in _production_sources():
        for function in ast.walk(ast.parse(source)):
            if not isinstance(function, ast.FunctionDef):
                continue
            for node in ast.walk(function):
                if _called(node) not in ('run_batch', 'record_reminder', 'run_reminder_batch'):
                    continue
                arguments = [keyword.arg for keyword in node.keywords]
                if 'audience' in arguments:
                    handed.append((path, function.name, _called(node)))
                if None in arguments or any(isinstance(a, ast.Starred) for a in node.args):
                    spread.append((path, function.name))
    assert sorted(handed) == [
        ('services/reminder_staff_run.py', '_staff_run', 'record_reminder'),
        ('services/reminder_staff_run.py', '_staff_run', 'run_batch'),
    ]
    assert spread == []                  # no *args or **kwargs that could carry one
    # An audience can only be given by keyword, so the list above cannot be sidestepped.
    batch = ast.parse((V2 / 'services' / 'reminder_batch.py').read_text(encoding='utf-8'))
    for name in ('run_batch', 'record_reminder'):
        function = next(n for n in batch.body if getattr(n, 'name', None) == name)
        assert 'audience' in [a.arg for a in function.args.kwonlyargs], name
