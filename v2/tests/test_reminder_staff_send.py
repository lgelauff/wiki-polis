"""A super admin's real send of one reminder to a consultation's staff only (#576 part a).

Nothing here reaches a wiki: the bot's client is a fake that records what it was asked
to send. Each test builds its own consultation with synthetic people.
"""

from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import pytest

import app as app_module
from db import (ACCOUNT_KIND_VOUCHER, AdminRole, AuditEvent, Conversation, Participation,
                Reminder, ReminderDelivery, db)
from services import reminder_batch, reminder_settings, reminder_staff_run
from services.reminder_batch import BatchBusy
from tests.conftest import login
from tests.test_reminder_send_path import FakeClient
from tests.test_reminder_staff_dry_run import _join, _person, _role

STATE = '/api/v1/admin/conversations/{}/reminder-dry-run'
DRY_RUN = '/api/v1/admin/conversations/{}/reminder-dry-runs'
SEND = '/api/v1/admin/conversations/{}/reminder-staff-sends'


@pytest.fixture
def conv(app):
    conv = Conversation(slug='staff-send', polis_id='staffsend1', title='Staff send',
                        active=True, access_policy='public', reminder_wiki='nlwiki',
                        phase_submission=True,
                        # Both channels: see test_reminder_channels.py.
                        reminder_channels='both')
    db.session.add(conv)
    db.session.commit()
    return conv


class FakeWiki:
    """Every bot client the app opened, and what each was asked to send."""

    def __init__(self):
        self.clients = []
        self.options = {}
        self.before_mail = None

    def factory(self, settings):
        def make(wiki, credentials):
            client = FakeClient(wiki, **self.options)
            client.login = credentials.username
            send_email = client.send_email

            def send(username, *, subject, text):
                if self.before_mail:
                    self.before_mail()
                client.body = text
                return send_email(username, subject=subject, text=text)
            client.send_email = send
            self.clients.append(client)
            return client
        return make

    @property
    def mailed(self):
        return sorted(name for client in self.clients for name, _ in client.sent)

    @property
    def posted(self):
        return sorted(post[0] for client in self.clients for post in client.posts)


@pytest.fixture
def wiki(app, monkeypatch):
    """A server set up to send: both bot logins and Proto's address, on a fake wiki."""
    app.config.update(
        REMINDERS_BOT_EMAIL_USERNAME='Protowikibot@mail', REMINDERS_BOT_EMAIL_PASSWORD='pw',
        REMINDERS_BOT_TALK_USERNAME='Protowikibot@talk', REMINDERS_BOT_TALK_PASSWORD='pw',
        OAUTH_REDIRECT_URI='https://proto.example/oauth-callback')
    from services import reminder_wikis
    from db import ReminderWikiApproval
    approvals = {'nlwiki': '#581', 'metawiki': '#582'}
    monkeypatch.setattr(reminder_wikis, 'AUTOMATED_SEND_WIKIS', approvals)
    db.session.add_all(ReminderWikiApproval(wiki=wiki, reference=ref)
                       for wiki, ref in approvals.items())
    db.session.commit()
    fake = FakeWiki()
    monkeypatch.setattr(app_module, 'default_client_factory', fake.factory)
    return fake


@pytest.fixture
def people(app, conv):
    """An organizer who ticked both channels, a moderator who ticked nothing, and two
    people without a staff role who ticked both: a participant and an access-code account."""
    organizer, moderator, participant = _person(), _person(), _person()
    code_account = _person(account_kind=ACCOUNT_KIND_VOUCHER, conversation_id=conv.id)
    _role(conv, organizer, 'organizer')
    _role(conv, moderator, 'moderator')
    _join(conv, organizer, email=True, talk=True)
    _join(conv, moderator, email=False, talk=False)
    _join(conv, participant, email=True, talk=True)
    _join(conv, code_account, email=True, talk=True)
    return {'organizer': organizer, 'moderator': moderator, 'participant': participant,
            'code_account': code_account}


def _send(client, conv, reminder_type='phase_opened', *, query=''):
    """What the page does: read the counts, then send with the counts it showed for
    the chosen message type (the state gives them per type, #576 part b)."""
    counts = client.get(STATE.format(conv.id)).get_json()['data']['counts'][reminder_type]
    return client.post(SEND.format(conv.id) + query,
                       json={'reminderType': reminder_type, 'confirmedCounts': counts})


def _nothing_happened(wiki):
    return (Reminder.query.count() == 0 and ReminderDelivery.query.count() == 0
            and wiki.clients == [])


def _recipient_ids():
    return {row.participation.participant_id for row in ReminderDelivery.query}


# ── Who may trigger ───────────────────────────────────────────────────────────

@pytest.mark.parametrize('who', ['organizer', 'moderator', 'participant'])
def test_only_a_super_admin_can_send(client, conv, people, wiki, who):
    login(client, people[who].mw_username)
    response = client.post(SEND.format(conv.id), json={
        'reminderType': 'phase_opened', 'confirmedCounts': {'email': 1, 'talk': 1}})
    assert response.status_code == 403
    assert _nothing_happened(wiki)


# ── Who receives ──────────────────────────────────────────────────────────────

def test_the_send_reaches_staff_who_opted_in_through_the_bot(admin_client, conv, people, wiki):
    response = _send(admin_client, conv)
    assert response.status_code == 200, response.get_json()
    organizer = people['organizer'].mw_username
    assert wiki.mailed == [organizer] and wiki.posted == [organizer]
    assert sorted((r.channel, r.status) for r in ReminderDelivery.query) == [
        ('email', 'sent'), ('talk', 'sent')]
    # Each channel logs in with its own bot password.
    assert {(c.login, bool(c.sent), bool(c.posts)) for c in wiki.clients} == {
        ('Protowikibot@mail', True, False), ('Protowikibot@talk', False, True)}
    # The link in the mail is Proto's configured address, not the request's host.
    mail = next(c for c in wiki.clients if c.sent)
    assert 'https://proto.example/c/staff-send' in mail.body
    assert all(c.closed for c in wiki.clients)


def test_a_participant_without_a_staff_role_never_gets_a_real_message(
        admin_client, conv, people, wiki):
    assert _send(admin_client, conv).status_code == 200
    outsiders = {people['participant'].id, people['code_account'].id}
    assert not outsiders & _recipient_ids()
    sent_to = set(wiki.mailed) | set(wiki.posted)
    assert people['participant'].mw_username not in sent_to
    assert people['code_account'].mw_username not in sent_to


def test_an_access_code_account_with_a_staff_role_gets_nothing(admin_client, conv, people, wiki):
    _role(conv, people['code_account'], 'moderator')
    assert _send(admin_client, conv).status_code == 200
    assert people['code_account'].id not in _recipient_ids()
    assert people['code_account'].mw_username not in set(wiki.mailed) | set(wiki.posted)


def test_a_staff_member_who_did_not_opt_in_is_never_a_recipient(
        admin_client, conv, people, wiki):
    assert _send(admin_client, conv).status_code == 200
    assert people['moderator'].id not in _recipient_ids()
    assert people['moderator'].mw_username not in set(wiki.mailed) | set(wiki.posted)


def test_a_staff_member_gets_only_the_channel_they_ticked(admin_client, conv, wiki):
    organizer = _person()
    _role(conv, organizer, 'organizer')
    _join(conv, organizer, email=False, talk=True)
    assert _send(admin_client, conv).status_code == 200
    assert wiki.mailed == [] and wiki.posted == [organizer.mw_username]


@pytest.mark.parametrize('extra', [
    {'audience': 'all'}, {'staffOnly': False}, {'participantIds': [1, 2, 3]},
    {'recipients': ['Someone']}, {'dryRun': False},
])
def test_a_request_with_anything_but_type_and_counts_is_refused(
        admin_client, conv, people, wiki, extra):
    body = {'reminderType': 'phase_opened', 'confirmedCounts': {'email': 1, 'talk': 1}, **extra}
    assert admin_client.post(SEND.format(conv.id), json=body).status_code == 400
    assert _nothing_happened(wiki)


@pytest.mark.parametrize('counts', [
    None, {}, {'email': 1}, {'email': 1, 'talk': 1, 'all': 1}, {'email': '1', 'talk': 1},
    {'email': True, 'talk': 1}, {'email': -1, 'talk': 1}, [1, 1],
])
def test_counts_that_are_not_two_whole_numbers_are_refused(
        admin_client, conv, people, wiki, counts):
    body = {'reminderType': 'phase_opened', 'confirmedCounts': counts}
    assert admin_client.post(SEND.format(conv.id), json=body).status_code == 400
    assert _nothing_happened(wiki)


def test_crafted_query_parameters_do_not_widen_the_audience(admin_client, conv, people, wiki):
    query = (f'?audience=all&staffOnly=false&participantId={people["participant"].id}'
             f'&recipient={people["participant"].mw_username}')
    assert _send(admin_client, conv, query=query).status_code == 200
    assert _recipient_ids() == {people['organizer'].id}
    assert set(wiki.mailed) | set(wiki.posted) == {people['organizer'].mw_username}


def test_someone_whose_role_ended_during_the_run_gets_nothing(admin_client, conv, wiki):
    first, second = _person(), _person()
    for person in (first, second):
        _role(conv, person, 'organizer')
        _join(conv, person, email=True, talk=False)

    def end_the_other_role():
        wiki.before_mail = None
        mailed_now = {r.participation.participant_id for r in ReminderDelivery.query
                      if r.claimed_at is not None}
        other = second.id if first.id in mailed_now else first.id
        AdminRole.query.filter_by(participant_id=other).delete()
        db.session.commit()
    wiki.before_mail = end_the_other_role
    assert _send(admin_client, conv).status_code == 200
    assert len(wiki.mailed) == 1
    assert sorted(r.status for r in ReminderDelivery.query) == ['sent', 'skipped_optout']


# ── The confirm step ──────────────────────────────────────────────────────────

def test_the_state_gives_the_counts_per_channel_and_says_sending_is_set_up(
        admin_client, conv, people, wiki):
    data = admin_client.get(STATE.format(conv.id)).get_json()['data']
    # Per message type that is due now, and per channel within it (#576 part b).
    assert data['reminderTypes'] == ['phase_opened', 'phase_closing']
    assert data['counts'] == {kind: {'email': 1, 'talk': 1} for kind in data['reminderTypes']}
    assert data['sendAvailable'] is True
    assert wiki.clients == []


@pytest.mark.parametrize('counts', [{'email': 0, 'talk': 0}, {'email': 2, 'talk': 1},
                                    {'email': 1, 'talk': 0}])
def test_the_send_is_refused_when_the_confirmed_counts_no_longer_hold(
        admin_client, conv, people, wiki, counts):
    response = admin_client.post(SEND.format(conv.id), json={
        'reminderType': 'phase_opened', 'confirmedCounts': counts})
    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'counts_changed'
    assert _nothing_happened(wiki)


def test_the_result_shows_what_the_dry_run_shows_and_no_more(admin_client, conv, people, wiki):
    sent = _send(admin_client, conv).get_json()['data']
    dry = admin_client.post(DRY_RUN.format(conv.id),
                            json={'reminderType': 'phase_closing'}).get_json()['data']
    assert set(sent) == set(dry) == {'reminderId', 'rows'}
    assert {key for row in sent['rows'] for key in row} == {key for row in dry['rows'] for key in row}
    assert {row['username'] for row in sent['rows']} == {people['organizer'].mw_username}


def test_the_audit_row_says_who_sent_and_counts_but_never_a_recipient(
        admin_client, admin_participant, conv, people, wiki):
    assert _send(admin_client, conv).status_code == 200
    event = AuditEvent.query.filter_by(operation='reminder.staff_send').one()
    assert event.actor_participant_id == admin_participant.id
    assert event.conversation_id == conv.id and event.outcome == 'ok'
    assert event.target_type == 'reminder' and event.target_id == str(Reminder.query.one().id)
    assert event.detail == {'reminder_type': 'phase_opened', 'email_sent': 1, 'talk_sent': 1}
    for person in people.values():
        assert person.mw_username not in repr(event.detail)
    assert AuditEvent.query.filter_by(operation='reminder.staff_dry_run').count() == 0


def test_a_run_that_breaks_off_is_audited(admin_client, conv, people, wiki, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError('lost the database')
    monkeypatch.setattr(reminder_staff_run, 'run_batch', broken)
    with pytest.raises(RuntimeError):
        _send(admin_client, conv)
    event = AuditEvent.query.filter_by(operation='reminder.staff_send').one()
    assert event.outcome == 'broke_off' and event.conversation_id == conv.id
    assert wiki.mailed == [] and wiki.posted == []
    assert ReminderDelivery.query.filter_by(status='pending').count() == 0


# ── When it is refused ────────────────────────────────────────────────────────

@pytest.mark.parametrize('missing', [
    {'REMINDERS_BOT_EMAIL_USERNAME': ''}, {'REMINDERS_BOT_EMAIL_PASSWORD': ''},
    {'REMINDERS_BOT_TALK_USERNAME': ''}, {'REMINDERS_BOT_TALK_PASSWORD': ''},
    {'OAUTH_REDIRECT_URI': ''}, {'OAUTH_REDIRECT_URI': 'proto.example/oauth-callback'},
    {'OAUTH_REDIRECT_URI': 'http://proto.example/oauth-callback'},
    {'OAUTH_REDIRECT_URI': 'https://proto.example@evil.example/oauth-callback'},
    {'OAUTH_REDIRECT_URI': 'https://name:word@proto.example/oauth-callback'},
    {'OAUTH_REDIRECT_URI': 'https:///oauth-callback'}, {'OAUTH_REDIRECT_URI': 'https://:443/x'},
])
def test_without_a_bot_login_or_address_the_send_is_unavailable(
        admin_client, app, conv, people, wiki, missing):
    app.config.update(missing)
    assert admin_client.get(STATE.format(conv.id)).get_json()['data']['sendAvailable'] is False
    response = admin_client.post(SEND.format(conv.id), json={
        'reminderType': 'phase_opened', 'confirmedCounts': {'email': 1, 'talk': 1}})
    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'send_unavailable'
    assert _nothing_happened(wiki)
    assert AuditEvent.query.filter_by(operation='reminder.staff_send').count() == 0


def test_the_send_is_refused_while_reminders_are_paused(admin_client, app, conv, people, wiki):
    app.config['REMINDERS_PAUSED'] = True
    response = admin_client.post(SEND.format(conv.id), json={
        'reminderType': 'phase_opened', 'confirmedCounts': {'email': 1, 'talk': 1}})
    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'reminders_paused'
    assert _nothing_happened(wiki)


def test_the_send_is_refused_under_maintenance_mode(admin_client, app, conv, people, wiki):
    Path(app.config['MAINTENANCE_FLAG_PATH']).touch()
    response = admin_client.post(SEND.format(conv.id), json={
        'reminderType': 'phase_opened', 'confirmedCounts': {'email': 1, 'talk': 1}})
    assert response.status_code == 503
    assert response.get_json()['error']['code'] == 'maintenance'
    assert _nothing_happened(wiki)


def test_the_send_needs_a_csrf_token(admin_client, app, conv, people, wiki):
    app.config['WTF_CSRF_ENABLED'] = True
    response = admin_client.post(SEND.format(conv.id), json={
        'reminderType': 'phase_opened', 'confirmedCounts': {'email': 1, 'talk': 1}})
    assert response.status_code == 400
    assert _nothing_happened(wiki)


def test_a_message_that_is_not_due_is_not_sent(admin_client, conv, people, wiki):
    response = admin_client.post(SEND.format(conv.id), json={
        'reminderType': 'results', 'confirmedCounts': {'email': 1, 'talk': 1}})
    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'not_due'
    assert _nothing_happened(wiki)


# ── Never twice ───────────────────────────────────────────────────────────────

def test_a_second_submit_sends_nothing_more(admin_client, conv, people, wiki):
    assert _send(admin_client, conv).status_code == 200
    again = _send(admin_client, conv)
    assert again.status_code == 409
    assert again.get_json()['error']['code'] == 'reminder_exists'
    assert len(wiki.mailed) == 1 and len(wiki.posted) == 1
    assert Reminder.query.count() == 1


def test_a_second_submit_while_the_first_is_sending_sends_nothing_more(
        app, admin_client, conv, people, wiki):
    """Two clicks, two tabs or two super admins: the second request arrives while the
    first is in the middle of its mail. The reminder and its claims are already committed,
    so the second is refused and nothing goes out twice."""
    second = {}

    def submit_again():
        wiki.before_mail = None
        other_tab = app.test_client()
        login(other_tab, 'adminuser')
        response = other_tab.post(SEND.format(conv.id), json={
            'reminderType': 'phase_opened', 'confirmedCounts': {'email': 1, 'talk': 1}})
        second['status'] = response.status_code
        second['code'] = response.get_json()['error']['code']
    wiki.before_mail = submit_again
    assert _send(admin_client, conv).status_code == 200
    assert second == {'status': 409, 'code': 'reminder_exists'}
    assert len(wiki.mailed) == 1 and len(wiki.posted) == 1
    assert Reminder.query.count() == 1
    assert sorted((r.channel, r.status) for r in ReminderDelivery.query) == [
        ('email', 'sent'), ('talk', 'sent')]


def test_while_another_run_holds_the_lock_nothing_is_sent_or_left_behind(
        admin_client, conv, people, wiki, monkeypatch):
    @contextmanager
    def held_elsewhere():
        raise BatchBusy()
        yield
    monkeypatch.setattr(reminder_batch, 'single_flight', held_elsewhere)
    response = _send(admin_client, conv)
    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'batch_busy'
    assert Reminder.query.count() == 0 and ReminderDelivery.query.count() == 0
    assert wiki.mailed == [] and wiki.posted == []


@pytest.mark.parametrize('other_run', ['claimed', 'handed_out'])
def test_a_busy_run_that_took_a_row_keeps_it_and_a_retry_sends_nothing(
        admin_client, conv, people, wiki, monkeypatch, other_run):
    """The run that holds the lock picked this reminder up: it claimed the organizer's
    mail (and, in one case, settled it). The refused request must not delete that row
    or the reminder, or a retry would mail the organizer a second time."""
    real = reminder_batch.single_flight

    @contextmanager
    def held_by_a_run_that_took_the_mail():
        row = ReminderDelivery.query.filter_by(channel='email').one()
        row.claimed_at = datetime(2026, 11, 20, 9)
        if other_run == 'handed_out':
            row.status, row.attempted_at = 'dry_run', datetime(2026, 11, 20, 9)
        db.session.commit()
        raise BatchBusy()
        yield
    monkeypatch.setattr(reminder_batch, 'single_flight', held_by_a_run_that_took_the_mail)
    response = _send(admin_client, conv)
    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'reminder_exists'
    assert Reminder.query.count() == 1
    kept = ReminderDelivery.query.one()            # the unclaimed talk row is gone
    assert kept.channel == 'email' and kept.claimed_at is not None
    assert kept.participation.participant_id == people['organizer'].id

    monkeypatch.setattr(reminder_batch, 'single_flight', real)   # the other run is done
    again = _send(admin_client, conv)
    assert again.status_code == 409
    assert again.get_json()['error']['code'] == 'reminder_exists'
    assert wiki.mailed == [] and wiki.posted == []
    assert ReminderDelivery.query.count() == 1


def test_someone_who_opts_in_after_the_count_is_not_added_to_a_confirmed_send(
        admin_client, conv, people, wiki, monkeypatch):
    """The recipients are read twice: for the count, and when the rows are recorded.
    The moderator ticks wiki-mail between the two. One mail was confirmed, so nothing
    is recorded and nothing is sent."""
    counted = reminder_staff_run._staff_counts

    def count_then_opt_in(conversation, reminder_type, staff):
        counts = counted(conversation, reminder_type, staff)
        joined = Participation.query.filter_by(participant_id=people['moderator'].id).one()
        reminder_settings.opt_in(joined, ['email'])
        db.session.commit()
        return counts
    response_counts = admin_client.get(
        STATE.format(conv.id)).get_json()['data']['counts']['phase_opened']
    monkeypatch.setattr(reminder_staff_run, '_staff_counts', count_then_opt_in)
    response = admin_client.post(SEND.format(conv.id), json={
        'reminderType': 'phase_opened', 'confirmedCounts': response_counts})
    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'counts_changed'
    assert _nothing_happened(wiki)
    assert AuditEvent.query.filter_by(operation='reminder.staff_send').count() == 0


# ── The batch's rules hold for a real send ────────────────────────────────────

def test_the_daily_wiki_mail_cap_holds(admin_client, app, conv, wiki):
    app.config['REMINDERS_EMAIL_DAILY_CAP'] = 1
    for _ in range(2):
        organizer = _person()
        _role(conv, organizer, 'organizer')
        _join(conv, organizer, email=True, talk=False)
    assert _send(admin_client, conv).status_code == 200
    assert len(wiki.mailed) == 1
    assert sorted(r.status for r in ReminderDelivery.query) == ['not_sent_limit', 'sent']


def test_one_message_per_person_per_day_holds_across_two_sends(
        admin_client, conv, people, wiki):
    assert _send(admin_client, conv, 'phase_opened').status_code == 200
    assert _send(admin_client, conv, 'phase_closing').status_code == 200
    assert len(wiki.mailed) == 1 and len(wiki.posted) == 1
    second = Reminder.query.filter_by(reminder_type='phase_closing').one()
    assert {r.status for r in ReminderDelivery.query.filter_by(reminder_id=second.id)} == {
        'not_sent_limit'}


def test_a_dry_run_earlier_the_same_day_uses_up_the_persons_day(
        admin_client, conv, people, wiki):
    """The rule as it stands (an open question for the owner, #576): dry-run rows count
    toward one message per person per day, so a real send after a dry run on the same
    day reaches nobody the dry run covered."""
    assert admin_client.post(DRY_RUN.format(conv.id),
                             json={'reminderType': 'phase_opened'}).status_code == 200
    assert _send(admin_client, conv, 'phase_closing').status_code == 200
    assert wiki.mailed == [] and wiki.posted == []
    assert _send(admin_client, conv, 'phase_opened').status_code == 409   # the moment is taken


def test_a_talk_page_that_keeps_bots_out_gets_no_post(admin_client, conv, wiki):
    organizer = _person()
    _role(conv, organizer, 'organizer')
    _join(conv, organizer, email=False, talk=True)
    wiki.options = {'allows': False}
    assert _send(admin_client, conv).status_code == 200
    assert wiki.posted == []
    row = ReminderDelivery.query.one()
    assert (row.status, row.reason) == ('failed', 'nobots')


def test_a_claim_is_committed_before_the_message_goes_out(admin_client, conv, people, wiki):
    seen = []

    def look():
        wiki.before_mail = None
        db.session.rollback()        # only what is committed
        seen.extend((r.channel, r.status, r.claimed_at is not None)
                    for r in ReminderDelivery.query.filter_by(channel='email'))
    wiki.before_mail = look
    assert _send(admin_client, conv).status_code == 200
    assert seen == [('email', 'pending', True)]


def test_a_stale_claim_from_a_dead_run_is_settled_and_never_resent(
        admin_client, conv, people, wiki):
    old = Reminder(conversation_id=conv.id, reminder_type='phase_closing',
                   phase_key='submission', send_day=datetime(2026, 1, 1).date(),
                   recorded_at=datetime(2026, 1, 1))
    db.session.add(old)
    db.session.flush()
    joined = Participation.query.filter_by(participant_id=people['organizer'].id).one()
    db.session.add(ReminderDelivery(reminder_id=old.id, participation_id=joined.id,
                                    channel='email', status='pending',
                                    claimed_at=datetime(2026, 1, 1, 9)))
    db.session.commit()
    assert _send(admin_client, conv).status_code == 200
    stale = ReminderDelivery.query.filter_by(reminder_id=old.id).one()
    assert (stale.status, stale.reason) == ('failed', 'outcome_unknown')
    assert len(wiki.mailed) == 1            # today's mail only; the old one is not resent


# ── A real mail held back, then the next day's dry runs (finding A, 2026-12-10) ─

def test_a_mail_held_back_by_a_real_send_is_not_settled_as_a_dry_run_the_next_day(
        admin_client, app, conv, people, wiki, admin_participant):
    """The path production takes: a staff "Send for real" to an account that cannot
    receive wiki-mail holds the mail back a day. The next day's scheduled run (always a
    dry run for participants, B6-7 a) and a run by hand of that reminder must not record
    it as ``dry_run``: that would use up the person's one message of the day for a mail
    that never went out. It waits for a real send, or expires."""
    from datetime import time, timedelta

    from services import reminder_participant_run
    from services.reminder_participant_run import QueuedReminderNotFound

    wiki.options = {'emailable': False}
    response = _send(admin_client, conv)
    assert response.status_code == 200, response.get_json()
    reminder_id = response.get_json()['data']['reminderId']
    mail = ReminderDelivery.query.filter_by(reminder_id=reminder_id, channel='email').one()
    assert mail.status == 'delayed_not_emailable'
    rows = response.get_json()['data']['rows']
    assert [r['status'] for r in rows if r['channel'] == 'email'] == [mail.status]
    schemas = admin_client.get('/api/v1/openapi.json').get_json()['components']['schemas']
    result = schemas['StaffReminderDryRunResponse']['properties']['data']
    fields = result['properties']['rows']['items']['properties']
    assert mail.status in fields['status']['enum']
    assert mail.participation.participant_id == people['organizer'].id

    day_two = datetime.combine(mail.attempted_at.date() + timedelta(days=1), time(6))
    reminder_participant_run.run(day_two.date(), now=day_two,
                                 active_phases=app_module._active_phases, email_cap=20)
    db.session.expire_all()
    assert db.session.get(ReminderDelivery, mail.id).status == 'delayed_not_emailable'

    with pytest.raises(QueuedReminderNotFound):
        reminder_participant_run.run_by_hand(
            conv, reminder_id, now=day_two, triggered_by=admin_participant,
            active_phases=app_module._active_phases, email_cap=20, paused=False)
    db.session.expire_all()
    assert db.session.get(ReminderDelivery, mail.id).status == 'delayed_not_emailable'
    assert ReminderDelivery.query.filter_by(status='dry_run').count() == 0

    # Nobody retried it for real on the day after: it expires, as any day that passed.
    day_three = day_two + timedelta(days=1)
    reminder_participant_run.run(day_three.date(), now=day_three,
                                 active_phases=app_module._active_phases, email_cap=20)
    db.session.expire_all()
    assert db.session.get(ReminderDelivery, mail.id).status == 'skipped_expired'


def test_wiki_approval_requires_review_and_a_site_admin_and_can_be_revoked(
        app, admin_client, admin_participant, conv, people, wiki, monkeypatch):
    from db import ReminderWikiApproval
    from services import reminder_wikis
    ReminderWikiApproval.query.delete()
    db.session.commit()

    def change(action, who=admin_participant):
        return app.test_cli_runner().invoke(args=[
            'reminder-wiki', 'nlwiki', action, '--by', who.mw_username,
        ])

    assert change('approve', people['organizer']).exit_code != 0
    assert _send(admin_client, conv).status_code == 409
    assert _nothing_happened(wiki)
    assert change('approve').exit_code == 0
    assert change('approve').exit_code == 0
    assert reminder_wikis.is_approved('nlwiki')
    assert AuditEvent.query.filter_by(operation='reminder.wiki_approve').count() == 1
    monkeypatch.setitem(reminder_wikis.AUTOMATED_SEND_WIKIS, 'nlwiki', 'new-decision')
    assert not reminder_wikis.is_approved('nlwiki')
    assert change('approve').exit_code == 0
    assert change('revoke').exit_code == 0
    assert not reminder_wikis.is_approved('nlwiki')
    monkeypatch.delitem(reminder_wikis.AUTOMATED_SEND_WIKIS, 'nlwiki')
    assert change('approve').exit_code != 0
    assert _nothing_happened(wiki)


def test_mail_reservation_outlives_the_utc_day_without_a_recipient_link(
        admin_client, conv, people, wiki, monkeypatch):
    from datetime import timedelta
    from db import ReminderMailSlot

    elapsed = 0
    monkeypatch.setattr(reminder_batch, 'monotonic', lambda: elapsed)
    initial = []

    def check_reservation():
        nonlocal elapsed
        initial.append(ReminderMailSlot.query.one().expires_at)
        elapsed += 90

    wiki.before_mail = check_reservation
    assert _send(admin_client, conv).status_code == 200
    assert wiki.mailed
    slot = ReminderMailSlot.query.one()
    assert slot.expires_at == initial[0] + timedelta(seconds=90)
    assert set(ReminderMailSlot.__table__.columns.keys()) == {'id', 'expires_at'}
    ReminderDelivery.query.delete()
    db.session.commit()
    assert reminder_batch.mail_room_today(slot.expires_at - timedelta(seconds=1), 1) == 0
    assert reminder_batch.mail_room_today(slot.expires_at, 1) == 1
