"""The scheduled check of the bot's talk-page posts (#589 part b). The wiki is always a fake."""

import logging
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

import pytest
import requests

from db import (AuditEvent, Conversation, Participant, Participation, Reminder,
                ReminderDelivery, db)
from services.reminder_talk_check import EDIT_AFTER, WINDOW_HOURS, run_talk_check
from services.wiki_bot import WikiBotClient
from tests.conftest import _xid

USER_AGENT_MARK = 'wiki-polis'
NAME = 'Zebra Finch'          # every synthetic participant's name starts with this
_ids = iter(range(7000, 9000))


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def _stamp(when):
    return when.strftime('%Y-%m-%dT%H:%M:%SZ')


class FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status
        self.ok = status < 400
        self.headers = {}

    def json(self):
        return self._payload


class FakeWikis:
    """Every wiki's API. ``edits[wiki]`` is a list of (title, time), a full payload, a
    FakeResponse, or an exception to raise; each request is recorded."""

    def __init__(self, edits=None):
        self.edits = edits or {}
        self.requests = []

    def client(self, wiki, **kw):
        return WikiBotClient(wiki, session_factory=lambda: _Session(self, wiki), **kw)


class _Session:
    def __init__(self, wikis, wiki):
        self.headers = {}
        self._wikis = wikis
        self._wiki = wiki

    def close(self):
        pass

    def get(self, url, params, timeout):
        self._wikis.requests.append((self._wiki, 'GET', url, dict(params), dict(self.headers)))
        answer = self._wikis.edits.get(self._wiki, [])
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, FakeResponse):
            return answer
        if isinstance(answer, list):
            answer = {'batchcomplete': True, 'query': {'usercontribs': [
                {'title': title, 'ns': 3, 'timestamp': _stamp(when)} for title, when in answer]}}
        return FakeResponse(answer)

    def post(self, url, data, timeout):
        self._wikis.requests.append((self._wiki, 'POST', url, dict(data), dict(self.headers)))
        raise AssertionError('the check never writes or logs in')


@pytest.fixture
def wikis(app):
    app.config.update(REMINDERS_BOT_TALK_USERNAME='Protowikibot@talk',
                      REMINDERS_BOT_TALK_PASSWORD='pw')
    fake = FakeWikis()
    with patch('services.reminder_talk_check.WikiBotClient', side_effect=fake.client):
        yield fake


def _post(*, wiki='nlwiki', ago=timedelta(hours=2), channel='talk', status='sent',
          person=None, linked=True):
    """One delivery row as the batch leaves it; returns (username, time)."""
    n = next(_ids)
    conv = Conversation(slug=f'c{n}', polis_id=f'p{n}', title=f'C{n}', reminder_wiki=wiki,
                        active=True)
    if person is None:
        person = Participant(mw_user_id=n, mw_username=f'{NAME} {n}', xid=_xid(n))
        db.session.add(person)
    db.session.add(conv)
    db.session.flush()
    joined = Participation(participant_id=person.id, conversation_id=conv.id,
                           pseudonym=f'p{n}', notify_talk_page=True)
    reminder = Reminder(conversation_id=conv.id, reminder_type='phase_opened',
                        phase_key='submission', send_day=date(2026, 11, 2))
    db.session.add_all([joined, reminder])
    db.session.flush()
    when = _now() - ago
    db.session.add(ReminderDelivery(
        reminder_id=reminder.id, participation_id=joined.id if linked else None,
        channel=channel, status=status, sent_via=wiki, claimed_at=when, attempted_at=when,
        reason='api_error' if status == 'failed' else None))
    db.session.commit()
    return person.mw_username, when


def _check(app, *args):
    """Run the command; returns (result, everything it logged)."""
    records = []
    handler = logging.Handler(level=logging.DEBUG)
    handler.emit = records.append
    app.logger.addHandler(handler)
    try:
        result = app.test_cli_runner().invoke(args=['check-talk-posts', *args])
    finally:
        app.logger.removeHandler(handler)
    logged = '\n'.join(f'{record.getMessage()} {record.__dict__}' for record in records)
    return result, logged


def _state(admin_client):
    return admin_client.get('/api/v1/admin/reminder-test').get_json()['data']['talkCheck']


def _audit():
    return AuditEvent.query.filter_by(operation='reminder.talk_check').one()


def _nowhere(result, logged, admin_client):
    """No participant name, and so no talk-page title, left the comparison."""
    event = _audit()
    shown = [result.stdout, result.stderr, logged, repr(event.detail), repr(event.target_id),
             admin_client.get('/api/v1/admin/reminder-test').get_data(as_text=True)]
    return not any(NAME in text or NAME.replace(' ', '_') in text for text in shown)


def test_a_logged_post_that_the_wiki_does_not_show_alerts(app, wikis, admin_client):
    found, when = _post()
    _post()                                           # logged as posted, no edit on the wiki
    wikis.edits['nlwiki'] = [(f'Overleg gebruiker:{found}', when + timedelta(minutes=3))]
    result, logged = _check(app)
    assert result.exit_code == 1, result.output
    assert '2 checked, 1 not found' in result.stdout
    event = _audit()
    assert event.outcome == 'missing' and event.detail['missing'] == 1
    assert event.detail['actor_kind'] == 'cli' and event.actor_participant_id is None
    state = _state(admin_client)
    assert (state['checked'], state['missing'], state['incomplete']) == (2, 1, False)
    assert state['ranAt'].endswith('Z')
    assert _nowhere(result, logged, admin_client)


def test_every_post_found_is_quiet(app, wikis, admin_client):
    first, when = _post(wiki='nlwiki')
    second, _ = _post(wiki='metawiki')
    wikis.edits['nlwiki'] = [(f'Overleg gebruiker:{first.replace(" ", "_")}', when)]
    wikis.edits['metawiki'] = [(f'User talk:{second}', when + timedelta(hours=1))]
    result, logged = _check(app)
    assert result.exit_code == 0, result.output
    assert result.stderr == '' and 'ERROR' not in logged
    assert _audit().outcome == 'ok'
    state = _state(admin_client)
    assert (state['checked'], state['missing'], state['incomplete']) == (2, 0, False)
    assert _nowhere(result, logged, admin_client)


def test_one_request_per_wiki_with_the_api_etiquette(app, wikis):
    for _ in range(3):
        _post(wiki='nlwiki')
    _, oldest = _post(wiki='metawiki', ago=timedelta(hours=30))
    _post(wiki='metawiki')
    _check(app)
    assert sorted(wiki for wiki, *_ in wikis.requests) == ['metawiki', 'nlwiki']
    for wiki, method, url, params, headers in wikis.requests:
        assert method == 'GET'
        assert params['maxlag'] == 5
        assert USER_AGENT_MARK in headers['User-Agent'].lower()
        assert (params['list'], params['ucnamespace']) == ('usercontribs', '3')
        assert params['ucuser'] == 'Protowikibot'          # the account, not the bot password
        assert 'continue' not in params and 'uccontinue' not in params
    meta = next(params for wiki, _, _, params, _ in wikis.requests if wiki == 'metawiki')
    assert meta['ucend'] == _stamp(oldest - timedelta(minutes=5))
    assert 'meta.wikimedia.org' in next(url for wiki, _, url, _, _ in wikis.requests
                                        if wiki == 'metawiki')


@pytest.mark.parametrize('answer, code', [
    (FakeResponse({'error': {'code': 'maxlag', 'info': 'lagged'}}, status=503), 'maxlag'),
    (FakeResponse({}, status=500), 'http_500'),
    (requests.ConnectionError('no route'), 'ConnectionError'),
    ({'batchcomplete': True}, 'bad_answer'),
])
def test_a_wiki_that_cannot_be_read_alerts_and_does_not_crash(app, wikis, admin_client,
                                                              answer, code):
    _post(wiki='nlwiki')
    name, when = _post(wiki='metawiki')
    wikis.edits['nlwiki'] = answer
    wikis.edits['metawiki'] = [(f'User talk:{name}', when)]
    result, logged = _check(app)
    assert result.exit_code == 1, result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert f'nlwiki: {code}' in result.stderr
    assert len(wikis.requests) == 2                       # no second try
    event = _audit()
    assert event.outcome == 'incomplete' and event.detail['failed_wikis'] == {'nlwiki': code}
    state = _state(admin_client)
    assert (state['checked'], state['missing'], state['incomplete']) == (1, 0, True)
    assert _nowhere(result, logged, admin_client)


def test_only_posts_that_were_really_made_are_checked(app, wikis, admin_client):
    _post(status='dry_run')
    _post(status='failed')
    _post(status='combined')
    _post(channel='email')
    _post(ago=timedelta(hours=WINDOW_HOURS + 1))
    _post(linked=False)                                # unlinked from its person: no page
    result, logged = _check(app)
    assert result.exit_code == 0, result.output
    assert wikis.requests == []
    assert _audit().outcome == 'nothing'
    state = _state(admin_client)
    assert (state['checked'], state['missing'], state['incomplete']) == (0, 0, False)
    assert state['ranAt'] is not None


def test_without_a_bot_account_nothing_is_asked(app, wikis):
    app.config.update(REMINDERS_BOT_TALK_USERNAME='', REMINDERS_BOT_TALK_PASSWORD='')
    _post()
    result, _ = _check(app)
    assert result.exit_code == 0, result.output
    assert wikis.requests == [] and _audit().outcome == 'nothing'


def test_more_edits_than_one_request_is_said_and_never_followed(app, wikis, admin_client):
    recent, recent_at = _post(ago=timedelta(hours=1))
    _post(ago=timedelta(hours=2))                      # after the oldest edit returned: missing
    _post(ago=timedelta(hours=20))                     # before it: not reached
    wikis.edits['nlwiki'] = {
        'continue': {'uccontinue': '20261101000000|1', 'continue': '-||'},
        'query': {'usercontribs': [
            {'title': f'Overleg gebruiker:{recent}', 'ns': 3, 'timestamp': _stamp(recent_at)},
            {'title': 'Overleg gebruiker:Someone else', 'ns': 3,
             'timestamp': _stamp(_now() - timedelta(hours=10))},
        ]},
    }
    result, logged = _check(app)
    assert result.exit_code == 1, result.output
    assert len(wikis.requests) == 1
    assert '2 checked, 1 not found on the wiki, 1 not checked' in result.stdout
    assert 'nlwiki' in result.stderr
    assert _audit().detail['cut_off_wikis'] == ['nlwiki']
    assert _state(admin_client)['incomplete'] is True
    assert _nowhere(result, logged, admin_client)


def test_one_edit_answers_one_post(app, wikis):
    name, when = _post(ago=timedelta(hours=30))
    person = Participant.query.filter_by(mw_username=name).one()
    _post(person=person, ago=timedelta(hours=29))
    wikis.edits['nlwiki'] = [(f'Overleg gebruiker:{name}', when + timedelta(minutes=1))]
    result, _ = _check(app)
    assert result.exit_code == 1 and '2 checked, 1 not found' in result.stdout


def test_an_edit_long_before_or_after_the_run_is_not_the_post(app, wikis):
    name, when = _post(ago=timedelta(hours=40))
    wikis.edits['nlwiki'] = [
        (f'Overleg gebruiker:{name}', when - timedelta(hours=1)),
        (f'Overleg gebruiker:{name}', when + EDIT_AFTER + timedelta(minutes=1)),
        (f'Overleg gebruiker:{name}/Archive', when),
    ]
    result, _ = _check(app)
    assert result.exit_code == 1 and '1 checked, 1 not found' in result.stdout


def test_hours_sets_the_window(app, wikis):
    _post(ago=timedelta(hours=3))
    result, _ = _check(app, '--hours', '2')
    assert result.exit_code == 0 and wikis.requests == []
    assert _audit().detail['hours'] == 2


def test_maintenance_mode_skips_the_check(app, wikis, monkeypatch):
    monkeypatch.setattr('maintenance.is_on', lambda: True)
    _post()
    result, _ = _check(app)
    assert result.exit_code == 0 and wikis.requests == []
    assert AuditEvent.query.filter_by(operation='reminder.talk_check').count() == 0


def test_the_console_says_when_the_check_never_ran(admin_client):
    assert _state(admin_client) == {
        'ranAt': None, 'checked': 0, 'missing': 0, 'incomplete': False}


def test_the_console_shows_the_latest_run(app, wikis, admin_client):
    _post()
    assert _check(app)[0].exit_code == 1
    ReminderDelivery.query.delete()
    db.session.commit()
    assert _check(app)[0].exit_code == 0
    assert _state(admin_client)['missing'] == 0


def test_the_result_is_for_site_admins_only(app, wikis, auth_client):
    _post()
    _check(app)
    response = auth_client.get('/api/v1/admin/reminder-test')
    assert response.status_code == 403 and 'talkCheck' not in response.get_data(as_text=True)


def test_the_client_is_closed_and_a_failure_on_one_wiki_does_not_stop_the_next(app):
    class Client:
        closed = 0

        def __init__(self, wiki):
            self.wiki = wiki

        def talk_edits_by(self, account, *, since):
            from services.wiki_bot import API_ERROR, WikiBotError
            if self.wiki == 'metawiki':
                raise WikiBotError(API_ERROR, 'http_502')
            return [], True

        def close(self):
            Client.closed += 1

    _post(wiki='metawiki')
    _post(wiki='nlwiki')
    result = run_talk_check(now=_now(), bot_account='Protowikibot', client_for=Client)
    assert Client.closed == 2
    assert (result.checked, result.missing, result.not_checked) == (1, 1, 1)
    assert result.failed_wikis == {'metawiki': 'http_502'} and result.outcome == 'missing'
