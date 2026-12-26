"""Paused wiki-mail on a person's own settings page, and "check again" (#580).

What is guarded here: only the person sees that their wiki-mail is paused; "check again"
ends the pause only when a wiki answers that the account can receive wiki-mail, and
leaves it for every other answer, an error, or a server without a bot login; the check
only ever asks about the signed-in caller and only while they are paused; it creates no
state row, touches no note field, records nothing and posts nothing; signed-out,
access-code and practice callers are refused, and the write needs the CSRF token.

Synthetic people and a fake wiki only: nothing here reaches the network.
"""

from datetime import datetime

import pytest

import app as app_module
from db import (
    ACCOUNT_KIND_VOUCHER, AdminRole, AuditEvent, Conversation, Participant, Participation,
    ReminderMailState, db,
)
from services import reminder_mail_check, reminder_mail_state
from services.wiki_bot import API_ERROR, WikiBotError
from tests.conftest import _xid, login

LIST = '/api/v1/reminder-settings'
CHECK = '/api/v1/reminder-mail-check'
NOTE_AT = datetime(2026, 12, 1, 6, 0)
PAUSED_AT = datetime(2026, 12, 3, 6, 0)
_ids = iter(range(60000, 70000))


def _person(username, **fields):
    n = next(_ids)
    person = Participant(mw_user_id=n, mw_username=username, xid=_xid(n), **fields)
    db.session.add(person)
    db.session.commit()
    return person


def _conversation(slug, **fields):
    conv = Conversation(slug=slug, polis_id=f'p{next(_ids)}', title=f'Title of {slug}',
                        active=True, **{'access_policy': 'public', **fields})
    db.session.add(conv)
    db.session.commit()
    return conv


def _join(conv, person):
    joined = Participation(participant_id=person.id, conversation_id=conv.id,
                           pseudonym=f'pseudo{next(_ids)}')
    db.session.add(joined)
    db.session.commit()
    return joined


def _state_row(person, *, paused=True):
    """The person's row as #579 leaves it: the note posted, and paused or not."""
    db.session.add(ReminderMailState(
        participant_id=person.id, note_claimed_at=NOTE_AT, note_wiki='metawiki',
        note_status='sent', paused_at=PAUSED_AT if paused else None))
    db.session.commit()


def _state(person):
    db.session.expire_all()
    return ReminderMailState.query.filter_by(participant_id=person.id).one_or_none()


def _fields(person):
    state = _state(person)
    return (state.note_claimed_at, state.note_wiki, state.note_status, state.note_reason,
            state.paused_at)


class FakeApi:
    """A fake wiki client that can only answer "can this account receive wiki-mail?".

    It has no way to mail or post: a check that tried would fail on the missing method.
    ``answers`` gives each wiki's answer (True, False, None, or an error to raise)."""

    def __init__(self, answers):
        self.answers = answers
        self.asked = []          # (wiki, username), in order
        self.logins = []         # the bot login each client was made with
        self.closed = []

    def factory(self, settings):
        def make(wiki, credentials):
            self.logins.append(credentials.username)
            return _FakeClient(self, wiki)
        return make


class _FakeClient:
    def __init__(self, api, wiki):
        self._api, self.wiki = api, wiki

    def mail_status(self, username):
        self._api.asked.append((self.wiki, username))
        answer = self._api.answers[self.wiki]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def close(self):
        self._api.closed.append(self.wiki)


@pytest.fixture
def wiki(app, monkeypatch):
    """The fake wiki in place of the live client, with a bot login configured."""
    app.config['REMINDERS_BOT_EMAIL_USERNAME'] = 'ProtoWikiBot@mail'
    app.config['REMINDERS_BOT_EMAIL_PASSWORD'] = 'not-a-real-password'
    api = FakeApi({'metawiki': False, 'nlwiki': False})
    monkeypatch.setattr(app_module, 'default_client_factory', api.factory)
    return api


@pytest.fixture
def no_wiki(app, monkeypatch):
    """Any attempt to build a wiki client fails the test."""
    def never(*args, **kwargs):
        raise AssertionError('no wiki may be asked here')
    monkeypatch.setattr(app_module, 'default_client_factory', lambda settings: never)


@pytest.fixture
def anna(app):
    person = _person('Anna')
    _join(_conversation('annas', reminder_wiki='metawiki'), person)
    return person


@pytest.fixture
def bram(app):
    return _person('Bram')


def _outcome(response):
    assert response.status_code == 200, response.get_json()
    assert response.headers['Cache-Control'] == 'no-store'
    data = response.get_json()['data']
    assert set(data) == {'outcome'}      # one word: nothing else is told
    return data['outcome']


# ── The paused state is shown to the person, and to nobody else ───────────────

@pytest.mark.parametrize(('caller', 'paused'), [('Anna', True), ('Bram', False)])
def test_the_settings_read_says_paused_to_the_person_only(client, anna, bram, caller, paused):
    """Anna is paused. Bram joined the same consultation: his read is about him."""
    _state_row(anna)
    _join(Conversation.query.filter_by(slug='annas').one(), bram)
    login(client, caller)
    assert client.get(LIST).get_json()['data']['mailPaused'] is paused


def test_a_person_whose_note_was_posted_but_who_is_not_paused_reads_not_paused(client, anna):
    _state_row(anna, paused=False)
    login(client, 'Anna')
    assert client.get(LIST).get_json()['data']['mailPaused'] is False


@pytest.mark.parametrize('role', ['organizer', 'moderator', 'site admin'])
def test_staff_are_not_shown_a_persons_pause(client, anna, role, no_wiki):
    _state_row(anna)
    conv = Conversation.query.filter_by(slug='annas').one()
    staff = _person('Staff', is_global_admin=(role == 'site admin'))
    if role != 'site admin':
        db.session.add(AdminRole(participant_id=staff.id, conversation_id=conv.id, role=role))
        db.session.commit()
    login(client, 'Staff')
    # Their own page and their own check are about themselves.
    # The number is the site-wide one, the same for everyone (#602).
    assert client.get(LIST).get_json()['data'] == {
        'consultations': [], 'mailPaused': False,
        'unansweredThreshold': client.application.config['REMINDERS_UNANSWERED_THRESHOLD']}
    assert _outcome(client.post(CHECK)) == 'not_paused'
    assert _state(anna).paused_at == PAUSED_AT
    # The participant list staff do see says nothing about anyone's wiki-mail.
    listing = client.get(f'/api/v1/admin/conversations/{conv.id}/participants')
    if role != 'moderator':
        assert listing.status_code == 200
    text = listing.get_data(as_text=True).lower()
    assert 'mailpaused' not in text and 'paused_at' not in text and 'emailable' not in text


def test_the_check_route_takes_no_person_and_no_token_in_the_url(app):
    rules = [rule for rule in app.url_map.iter_rules() if 'mail-check' in rule.rule]
    assert [(rule.rule, sorted(rule.methods - {'HEAD', 'OPTIONS'}), sorted(rule.arguments))
            for rule in rules] == [(CHECK, ['POST'], [])]


# ── "Check again" ends the pause only when the account can receive wiki-mail ──

def test_check_again_ends_the_pause_when_the_account_can_receive_wiki_mail(client, anna, wiki):
    _state_row(anna)
    wiki.answers['metawiki'] = True
    login(client, 'Anna', emailable=False)
    before = AuditEvent.query.count()
    assert _outcome(client.post(CHECK)) == 'resumed'
    # Only paused_at changed: the row stays, with its note fields as they were.
    assert _fields(anna) == (NOTE_AT, 'metawiki', 'sent', None, None)
    assert reminder_mail_state.is_paused(anna.id) is False
    assert client.get(LIST).get_json()['data']['mailPaused'] is False
    assert wiki.asked == [('metawiki', 'Anna')] and wiki.closed == ['metawiki']
    assert wiki.logins == ['ProtoWikiBot@mail']
    assert AuditEvent.query.count() == before          # nothing is recorded about it
    # The caller's own session now says the account can receive wiki-mail.
    assert client.get('/api/v1/session').get_json()['data']['user']['emailable'] is True


@pytest.mark.parametrize(('answer', 'outcome'), [
    (False, 'still_paused'),                           # the wiki says no
    (None, 'check_failed'),                            # the wiki knows no such account
    (WikiBotError(API_ERROR, 'timeout'), 'check_failed'),
    ('yes', 'check_failed'),                           # not a plain yes: no answer
    (1, 'check_failed'),
])
def test_check_again_leaves_the_pause_for_every_other_answer(client, anna, wiki, answer, outcome):
    _state_row(anna)
    wiki.answers['metawiki'] = answer
    login(client, 'Anna', emailable=False)
    assert _outcome(client.post(CHECK)) == outcome
    assert _fields(anna) == (NOTE_AT, 'metawiki', 'sent', None, PAUSED_AT)
    assert client.get(LIST).get_json()['data']['mailPaused'] is True
    assert wiki.asked == [('metawiki', 'Anna')] and wiki.closed == ['metawiki']
    assert client.get('/api/v1/session').get_json()['data']['user']['emailable'] is False


@pytest.mark.parametrize(('nlwiki', 'metawiki', 'outcome', 'asked'), [
    # The consultation's wiki is asked first, then Meta, as the sender does.
    (True, False, 'resumed', ['nlwiki']),
    (False, True, 'resumed', ['nlwiki', 'metawiki']),
    (None, True, 'resumed', ['nlwiki', 'metawiki']),
    (False, False, 'still_paused', ['nlwiki', 'metawiki']),
    (None, False, 'still_paused', ['nlwiki', 'metawiki']),
    (False, None, 'check_failed', ['nlwiki', 'metawiki']),
    (WikiBotError(API_ERROR, 'http_503'), WikiBotError(API_ERROR, 'http_503'), 'check_failed',
     ['nlwiki', 'metawiki']),
])
def test_the_consultations_wiki_is_asked_before_meta(client, anna, wiki, nlwiki, metawiki,
                                                     outcome, asked):
    _state_row(anna)
    _join(_conversation('dutch', reminder_wiki='nlwiki'), anna)
    _join(_conversation('dutch-two', reminder_wiki='nlwiki'), anna)      # asked once per wiki
    _join(_conversation('practice', reminder_wiki='nlwiki', access_policy='demo'), anna)
    wiki.answers.update(nlwiki=nlwiki, metawiki=metawiki)
    login(client, 'Anna')
    assert _outcome(client.post(CHECK)) == outcome
    assert wiki.asked == [(name, 'Anna') for name in asked] and wiki.closed == asked
    assert (_state(anna).paused_at is None) == (outcome == 'resumed')


def test_a_wiki_the_person_joined_nothing_on_is_not_asked(client, anna, bram, wiki):
    _state_row(anna)
    _join(_conversation('dutch', reminder_wiki='nlwiki'), bram)       # Bram's, not Anna's
    _join(_conversation('unknown', reminder_wiki='xxwiki'), anna)     # not a wiki the bot knows
    login(client, 'Anna')
    assert _outcome(client.post(CHECK)) == 'still_paused'
    assert wiki.asked == [('metawiki', 'Anna')]


def test_without_a_bot_login_the_check_fails_closed(app, client, anna, no_wiki):
    _state_row(anna)
    assert not app.config.get('REMINDERS_BOT_EMAIL_USERNAME')
    login(client, 'Anna')
    assert _outcome(client.post(CHECK)) == 'check_failed'
    assert _fields(anna) == (NOTE_AT, 'metawiki', 'sent', None, PAUSED_AT)


# ── Only the caller, and only while paused ────────────────────────────────────

def test_the_check_only_ever_asks_about_the_caller(client, anna, bram, wiki):
    """Whatever the request names, the account asked about is the signed-in one, and
    another person's pause is never touched."""
    _state_row(anna)
    _state_row(bram)
    wiki.answers['metawiki'] = True
    login(client, 'Anna')
    for attempt in (
        {'json': {'username': 'Bram', 'participantId': bram.id}},
        {'query_string': {'username': 'Bram', 'participant_id': bram.id}},
    ):
        _outcome(client.post(CHECK, **attempt))
    assert {username for _, username in wiki.asked} == {'Anna'}
    assert _state(anna).paused_at is None
    assert _fields(bram) == (NOTE_AT, 'metawiki', 'sent', None, PAUSED_AT)
    for path in (f'{CHECK}/{bram.id}', f'{CHECK}/Bram'):
        assert client.post(path).status_code in (404, 405)
    assert _state(bram).paused_at == PAUSED_AT


@pytest.mark.parametrize('row', ['no row', 'note posted, not paused'])
def test_a_person_who_is_not_paused_costs_the_wiki_nothing_and_gets_no_row(
        client, anna, row, no_wiki):
    """So the button cannot be used to ask a wiki about an account at will, and a
    check never makes the row that keeps the talk-page note to one."""
    if row != 'no row':
        _state_row(anna, paused=False)
    login(client, 'Anna', emailable=False)
    assert _outcome(client.post(CHECK)) == 'not_paused'
    if row == 'no row':
        assert ReminderMailState.query.count() == 0
    else:
        assert _fields(anna) == (NOTE_AT, 'metawiki', 'sent', None, None)
    # Not paused is not "can receive wiki-mail": the session keeps what login found.
    assert client.get('/api/v1/session').get_json()['data']['user']['emailable'] is False


def test_resume_changes_one_persons_paused_at_and_makes_no_row(app, anna, bram):
    _state_row(bram)
    assert reminder_mail_state.resume(anna.id) is False
    assert ReminderMailState.query.count() == 1
    assert _fields(bram) == (NOTE_AT, 'metawiki', 'sent', None, PAUSED_AT)
    assert reminder_mail_state.resume(bram.id) is True
    assert _fields(bram) == (NOTE_AT, 'metawiki', 'sent', None, None)
    assert reminder_mail_state.resume(bram.id) is False


def test_the_check_is_the_only_caller_of_resume():
    """A paused person is un-paused by no other path."""
    from pathlib import Path
    root = Path(__file__).parents[1]
    callers = sorted(
        str(path.relative_to(root))
        for pattern in ('*.py', 'api/*.py', 'services/*.py') for path in root.glob(pattern)
        if 'resume(' in path.read_text(encoding='utf-8')
        and 'reminder_mail_state' in path.read_text(encoding='utf-8'))
    assert callers == ['services/reminder_mail_check.py', 'services/reminder_mail_state.py']
    writers = sorted(
        str(path.relative_to(root))
        for pattern in ('*.py', 'api/*.py', 'services/*.py') for path in root.glob(pattern)
        if 'paused_at' in path.read_text(encoding='utf-8'))
    assert writers == ['db.py', 'services/reminder_mail_state.py']


def test_the_outcomes_are_the_four_the_api_documents():
    import json
    from pathlib import Path
    spec = json.loads((Path(__file__).parents[1] / 'openapi.json').read_text(encoding='utf-8'))
    schema = spec['components']['schemas']['ReminderMailCheckResponse']
    assert (schema['properties']['data']['properties']['outcome']['enum']
            == list(reminder_mail_check.OUTCOMES))


# ── Who may check at all ──────────────────────────────────────────────────────

def test_a_signed_out_caller_is_refused(client, anna, no_wiki):
    _state_row(anna)
    response = client.post(CHECK)
    assert response.status_code == 401
    assert response.get_json()['error']['code'] == 'unauthorized'
    assert _state(anna).paused_at == PAUSED_AT


def test_an_access_code_account_is_refused(app, client, no_wiki):
    conv = _conversation('coded')
    code = Participant(account_kind=ACCOUNT_KIND_VOUCHER, conversation_id=conv.id, xid='c' * 64)
    db.session.add(code)
    db.session.commit()
    _join(conv, code)
    _state_row(code)          # cannot happen (#579 gives such an account no note); refused anyway
    with client.session_transaction() as sess:
        sess['xid'] = code.xid
    response = client.post(CHECK)
    assert response.status_code == 403
    assert response.get_json()['error']['code'] == 'logout_required'
    assert _state(code).paused_at == PAUSED_AT


def test_a_practice_account_is_refused(app, client, no_wiki):
    conv = _conversation('practice', access_policy='demo')
    guest = _person('Demo-guest-580', is_demo=True)
    _join(conv, guest)
    _state_row(guest)
    with client.session_transaction() as sess:
        sess['xid'] = guest.xid
        sess['demo_conversation_id'] = conv.id
    assert client.post(CHECK).status_code == 403
    assert _state(guest).paused_at == PAUSED_AT


def test_the_check_without_the_csrf_token_is_refused(app, client, anna, wiki):
    _state_row(anna)
    wiki.answers['metawiki'] = True
    login(client, 'Anna')
    app.config['WTF_CSRF_ENABLED'] = True
    refused = client.post(CHECK)
    assert refused.status_code == 400
    assert refused.get_json()['error']['code'] == 'csrf_failed'
    assert wiki.asked == [] and _state(anna).paused_at == PAUSED_AT
    token = client.get('/api/v1/session').get_json()['data']['csrfToken']
    assert _outcome(client.post(CHECK, headers={'X-CSRFToken': token})) == 'resumed'
    assert _state(anna).paused_at is None


def test_a_read_cannot_run_the_check(client, anna, wiki):
    _state_row(anna)
    wiki.answers['metawiki'] = True
    login(client, 'Anna')
    assert client.get(CHECK).status_code == 405
    assert wiki.asked == [] and _state(anna).paused_at == PAUSED_AT
