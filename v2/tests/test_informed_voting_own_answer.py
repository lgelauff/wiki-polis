"""The informed-voting deck shows the participant's own earlier answer (#327 part a).

The answer is read from the Polis database for one request, by the requesting
participant's own subject in the consultation of the URL. These tests hold the privacy
rules of that read:

1. one participant never receives another's answers;
2. the answer reaches the response body only: not the session, not a cache, not a log;
3. agree, disagree and pass map exactly, and an unanswered card shows nothing;
4. every account kind is read the same way, and a failed or slow read shows no answer
   instead of an error.

The Polis database is a fake: a table of votes keyed by (zinvite, subject), answered
through the same psycopg2 calls the real read makes. No real database is contacted.
"""

import hashlib
import hmac
import json
import logging
import os
import re
import sqlite3
from unittest.mock import MagicMock, patch

import psycopg2
import pytest
from flask import g

import app as app_module
import polis_admin
from db import (ACCOUNT_KIND_VOUCHER, Conversation, FeaturedStatement, Participant,
                Participation, VoucherBatch, VoucherCode, db)
from polis_admin import PolisServerClient
from services.informed_voting import build_informed_voting_state
from tests.conftest import CONSENTED, login

SECRET = 'subject-secret'
ROUND = 'phase6round'
# Statement ids that occur nowhere else, so a stored or logged copy can be searched for.
AGREED, DISAGREED, PASSED, OPEN = 7151, 7152, 7153, 7154
URL = '/api/v1/conversations/{slug}/informed-voting'


def _subject(participant, conversation, secret=SECRET):
    return hmac.new(
        secret.encode(), f'{participant.xid}:{conversation.id}'.encode(), hashlib.sha256,
    ).hexdigest()


class FakePolisDb:
    """Polis Postgres, as far as the own-votes read goes."""

    def __init__(self):
        self.votes = {}      # (zinvite, subject) -> {tid: vote}
        self.queries = []    # the params of every own-votes query
        self.statements = []  # every SQL text executed
        self.fail_with = None

    def give(self, zinvite, subject, votes):
        self.votes[(zinvite, subject)] = dict(votes)

    def connect(self, *_args, **_kwargs):
        cursor = MagicMock()
        rows = []

        def execute(sql, params=None):
            self.statements.append(sql)
            if sql == polis_admin._HIDDEN_STATEMENTS_SQL:
                rows.clear()
                return
            if sql.startswith('SET LOCAL statement_timeout'):
                return
            assert sql == polis_admin._OWN_VOTES_BY_SUBJECT_SQL, sql
            if self.fail_with is not None:
                raise self.fail_with
            zinvite, subject, issuer, tids = params
            assert issuer == 'wiki-polis'
            self.queries.append(params)
            rows[:] = [
                (tid, vote) for tid, vote in self.votes.get((zinvite, subject), {}).items()
                if tid in tids
            ]

        cursor.execute.side_effect = execute
        cursor.fetchall.side_effect = lambda: list(rows)
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        return connection


@pytest.fixture
def polis_db(app):
    app.config['PARTICIAPI_SUB_SECRET'] = SECRET
    app.config['POLIS_DATABASE_URL'] = 'postgresql://fake.invalid/polis'
    fake = FakePolisDb()
    with patch('psycopg2.connect', side_effect=fake.connect):
        yield fake


def _conversation(slug='own-answer', **kwargs):
    conversation = Conversation(**{
        'slug': slug, 'polis_id': f'{slug[:6]}p2round'.replace('-', ''), 'title': 'Own answer',
        'active': True, 'access_policy': 'public', 'phase_informed_voting': True,
        'phase6_polis_conversation_id': ROUND, **kwargs,
    })
    db.session.add(conversation)
    db.session.flush()
    for position, tid in enumerate((AGREED, DISAGREED, PASSED, OPEN)):
        db.session.add(FeaturedStatement(
            conversation_id=conversation.id, polis_statement_id=11 + position,
            phase6_polis_statement_id=tid, statement_text=f'Statement {position}',
            confirmed_by_admin=True,
        ))
    db.session.commit()
    return conversation


def _join(participant, conversation):
    participation = Participation(
        **CONSENTED, participant_id=participant.id, conversation_id=conversation.id,
        pseudonym=f'otter-{participant.id}-{conversation.id}',
    )
    db.session.add(participation)
    db.session.commit()
    return participation


def _other_participant():
    other = Participant(mw_user_id=77777, mw_username='otheruser',
                        xid=hashlib.sha256(b'77777').hexdigest())
    db.session.add(other)
    db.session.commit()
    return other


def _particiapi(votes):
    """Particiapi as the gateway sees it: a session, then the participant's answered ids."""
    session_response = MagicMock(status_code=200, ok=True, content=b'{}',
                                 cookies={'session': 'phase6-cookie'})
    session_response.json.return_value = {'csrf_token': 'phase6-csrf'}
    participant_response = MagicMock(status_code=200, ok=True, content=b'{}', cookies={})
    participant_response.json.return_value = {'votes': list(votes), 'statements': []}
    return (
        patch('app.polis_http.post', return_value=session_response),
        patch('app.polis_http.get', return_value=participant_response),
    )


def _read(client, slug='own-answer', votes=(AGREED, DISAGREED, PASSED), query=''):
    post, get = _particiapi(votes)
    with post, get:
        return client.get(URL.format(slug=slug) + query)


def _cards_by_tid(cards):
    """Phase-6 statement id -> its card. The deck order is shuffled per participant."""
    by_featured = {
        item.id: item.phase6_polis_statement_id for item in FeaturedStatement.query.all()
    }
    return {by_featured[card['featuredStatementId']]: card for card in cards}


def _choices(response):
    """Phase-6 statement id -> the choice on its card."""
    cards = _cards_by_tid(response.get_json()['data']['cards'])
    return {tid: card['choice'] for tid, card in cards.items()}


ALL_VOTES = {AGREED: -1, DISAGREED: 1, PASSED: 0}
ALL_CHOICES = {AGREED: 'agree', DISAGREED: 'disagree', PASSED: 'pass', OPEN: None}
NO_CHOICES = {AGREED: None, DISAGREED: None, PASSED: None, OPEN: None}


# ── Rule 3: the mapping ───────────────────────────────────────────────────────

def test_each_answer_maps_to_its_choice_and_an_open_card_shows_nothing(
    auth_client, participant, polis_db,
):
    conversation = _conversation()
    _join(participant, conversation)
    polis_db.give(ROUND, _subject(participant, conversation), ALL_VOTES)

    response = _read(auth_client)

    assert response.status_code == 200
    assert _choices(response) == ALL_CHOICES
    voted = {card['voted'] for card in response.get_json()['data']['cards']}
    assert voted == {True, False}


@pytest.mark.parametrize('raw', [2, -2, 5, None])
def test_an_unknown_vote_value_shows_nothing(app, participant, raw):
    conversation = _conversation()
    participation = _join(participant, conversation)

    state = build_informed_voting_state(
        conversation_id=conversation.id, participation=participation,
        participant_payload={'votes': [AGREED]},
        read_own_votes=lambda tids: {AGREED: raw},
    )

    assert [card['choice'] for card in state['cards']] == [None, None, None, None]


def test_a_vote_on_a_card_not_reported_as_answered_shows_nothing(app, participant):
    """The card says "answered" from Particiapi; a choice never appears without it."""
    conversation = _conversation()
    participation = _join(participant, conversation)
    asked = []

    def read(tids):
        asked.append(tids)
        return {AGREED: -1, DISAGREED: 1}

    state = build_informed_voting_state(
        conversation_id=conversation.id, participation=participation,
        participant_payload={'votes': [AGREED]}, read_own_votes=read,
    )

    assert asked == [[AGREED]]
    assert sorted(card['choice'] or '' for card in state['cards']) == ['', '', '', 'agree']
    assert _cards_by_tid(state['cards'])[AGREED]['choice'] == 'agree'


def test_nothing_answered_means_no_read_of_own_answers(auth_client, participant, polis_db):
    conversation = _conversation()
    _join(participant, conversation)
    polis_db.give(ROUND, _subject(participant, conversation), ALL_VOTES)

    response = _read(auth_client, votes=())

    assert _choices(response) == NO_CHOICES
    # The moderation lookup names no participant and reads no votes.
    assert [sql for sql in polis_db.statements if not sql.startswith('SET LOCAL')] == [
        polis_admin._HIDDEN_STATEMENTS_SQL,
    ]


# ── Rule 1: only the requester's own answers ──────────────────────────────────

def test_a_participant_never_receives_another_participants_answers(
    app, auth_client, participant, polis_db,
):
    conversation = _conversation()
    _join(participant, conversation)
    other = _other_participant()
    _join(other, conversation)
    mine, theirs = _subject(participant, conversation), _subject(other, conversation)
    # Only the other participant has answers on record.
    polis_db.give(ROUND, theirs, ALL_VOTES)

    # Whatever the request names, the read is keyed by the session's participant.
    query = f'?subject={theirs}&xid={other.xid}&participant_id={other.id}&pid=1&uid=1'
    post, get = _particiapi((AGREED, DISAGREED, PASSED))
    with post, get:
        response = auth_client.get(
            URL.format(slug='own-answer') + query,
            headers={'X-Particiapi-Sub': theirs, 'X-Subject': theirs},
        )

    assert response.status_code == 200
    assert _choices(response) == NO_CHOICES
    assert [params[:2] for params in polis_db.queries] == [(ROUND, mine)]

    # The other participant, in their own session, does get them.
    g.pop('participant', None)   # the test's app context outlives one request
    other_client = app.test_client()
    login(other_client, 'otheruser')
    assert _choices(_read(other_client)) == ALL_CHOICES
    assert polis_db.queries[-1][:2] == (ROUND, theirs)


def test_the_subject_belongs_to_the_consultation_in_the_url(
    auth_client, participant, polis_db,
):
    """The same person has a different subject in each consultation; answers do not cross."""
    first = _conversation()
    second = Conversation(
        slug='second-round', polis_id='secondp2round', title='Second', active=True,
        access_policy='public', phase_informed_voting=True,
        phase6_polis_conversation_id='secondp6round',
    )
    db.session.add(second)
    db.session.flush()
    db.session.add(FeaturedStatement(
        conversation_id=second.id, polis_statement_id=11, phase6_polis_statement_id=AGREED,
        statement_text='Second statement', confirmed_by_admin=True,
    ))
    db.session.commit()
    _join(participant, first)
    _join(participant, second)
    polis_db.give(ROUND, _subject(participant, first), ALL_VOTES)
    # A row under the first consultation's subject in the second round must not be found.
    polis_db.give('secondp6round', _subject(participant, first), {AGREED: 1})

    response = _read(auth_client, slug='second-round', votes=(AGREED,))

    assert response.status_code == 200
    assert [card['choice'] for card in response.get_json()['data']['cards']] == [None]
    assert [params[:2] for params in polis_db.queries] == [
        ('secondp6round', _subject(participant, second)),
    ]


def test_without_a_participation_there_is_no_read(auth_client, participant, polis_db):
    conversation = _conversation()
    polis_db.give(ROUND, _subject(participant, conversation), ALL_VOTES)

    response = _read(auth_client)

    assert response.status_code == 409
    assert polis_db.statements == []


def test_signed_out_there_is_no_read(client, participant, polis_db):
    conversation = _conversation()
    _join(participant, conversation)
    polis_db.give(ROUND, _subject(participant, conversation), ALL_VOTES)

    response = _read(client)

    assert response.status_code == 401
    assert polis_db.statements == []


# ── Rule 2: the answer reaches the response body only ─────────────────────────

# A statement id counts as a trace unless its digits sit inside a larger number, such as
# a timestamp or a duration (1797152500.3, 0.7152, 7152.25). fs.7152 and 7152.0 count.
_ANSWER_TRACES = re.compile(
    rf'agree|\bpass\b|(?<!\d)(?<!\d\.)(?:{AGREED}|{DISAGREED}|{PASSED})(?!\d)(?!\.\d*[1-9])', re.IGNORECASE,
)

# Log record fields set by the logging module itself: clock times and process ids.
_RECORD_CLOCK_FIELDS = frozenset({'created', 'msecs', 'relativeCreated', 'thread', 'process'})


def _traces(value) -> list[str]:
    return _ANSWER_TRACES.findall(repr(value))


def test_the_answer_is_not_stored_in_the_session_a_cache_or_the_participation(
    app, auth_client, participant, polis_db,
):
    conversation = _conversation()
    participation = _join(participant, conversation)
    polis_db.give(ROUND, _subject(participant, conversation), ALL_VOTES)

    response = _read(auth_client)

    assert _choices(response) == ALL_CHOICES
    with auth_client.session_transaction() as stored:
        saved = dict(stored)
    assert app_module._PHASE6_SESSION_KEY in saved   # the session was written, so look in it
    assert _traces(saved) == []
    assert app_module._p6_session_cache   # likewise
    assert _traces(app_module._p6_session_cache) == []
    db.session.expire_all()
    row = db.session.get(Participation, participation.id)
    assert _traces({column.name: getattr(row, column.name)
                    for column in Participation.__table__.columns}) == []
    # The session files themselves: the cookie holds only a session id.
    session_dir = app.config['SESSION_CACHELIB']._path
    for name in os.listdir(session_dir):
        with open(os.path.join(session_dir, name), 'rb') as handle:
            assert _traces(handle.read()) == []
    assert _traces(response.headers.getlist('Set-Cookie')) == []


def test_the_response_is_not_cacheable(auth_client, participant, polis_db):
    conversation = _conversation()
    _join(participant, conversation)
    polis_db.give(ROUND, _subject(participant, conversation), ALL_VOTES)

    response = _read(auth_client)

    assert _choices(response) == ALL_CHOICES
    assert response.headers['Cache-Control'] == 'no-store'
    assert 'Cookie' in response.headers['Vary']
    assert 'ETag' not in response.headers
    assert 'Last-Modified' not in response.headers
    assert 'Expires' not in response.headers


def _record_traces(records) -> list[str]:
    found = []
    for record in records:
        found += _traces(record.getMessage())
        # Every field of the record: msg, args, extras, exception and stack text.
        found += _traces({key: value for key, value in vars(record).items()
                          if key != 'exc_info' and key not in _RECORD_CLOCK_FIELDS})
        if record.exc_info:
            found += _traces(logging.Formatter().formatException(record.exc_info))
    return found


def test_the_answer_is_in_no_log_record(auth_client, participant, polis_db, caplog):
    conversation = _conversation()
    _join(participant, conversation)
    polis_db.give(ROUND, _subject(participant, conversation), ALL_VOTES)

    with caplog.at_level(logging.DEBUG):
        response = _read(auth_client)

    assert _choices(response) == ALL_CHOICES
    assert _record_traces(caplog.records) == []


def test_a_failed_read_logs_no_answer_and_no_exception_text(
    auth_client, participant, polis_db, caplog,
):
    conversation = _conversation()
    _join(participant, conversation)

    # An error whose text carries answers, as a careless driver or wrapper might.
    leaky = RuntimeError(f'row ({AGREED}, agree) ({DISAGREED}, disagree)')
    with caplog.at_level(logging.DEBUG), \
            patch.object(PolisServerClient, 'get_own_votes', side_effect=leaky):
        response = _read(auth_client)

    assert response.status_code == 200
    assert _choices(response) == NO_CHOICES
    assert any('own informed answers unavailable' in record.getMessage()
               for record in caplog.records)
    assert _record_traces(caplog.records) == []


# ── Rule 4: account kinds, and a read that fails or is slow ───────────────────

def test_an_access_code_account_sees_its_own_answer(app, client, polis_db):
    conversation = _conversation(gated=True, gating_type='voucher')
    account = Participant(account_kind=ACCOUNT_KIND_VOUCHER,
                          conversation_id=conversation.id, xid='c' * 64)
    db.session.add(account)
    db.session.flush()
    batch = VoucherBatch(conversation_id=conversation.id)
    db.session.add(batch)
    db.session.flush()
    db.session.add(VoucherCode(batch_id=batch.id, code_hmac='f' * 64, status='redeemed',
                               participant_id=account.id))
    db.session.commit()
    _join(account, conversation)
    polis_db.give(ROUND, _subject(account, conversation), ALL_VOTES)
    with client.session_transaction() as stored:
        stored['xid'] = account.xid
        stored['emailable'] = False

    response = _read(client)

    assert response.status_code == 200
    assert _choices(response) == ALL_CHOICES


def test_a_practice_session_sees_its_own_answer_and_not_another_guests(
    app, client, polis_db,
):
    """A practice guest votes into Polis under its own subject, like any account."""
    conversation = _conversation(access_policy='demo')
    guest = Participant(mw_user_id=-1_000_000_327, mw_username='Demo-guest-327',
                        xid='d' * 64, is_demo=True)
    earlier_guest = Participant(mw_user_id=-1_000_000_328, mw_username='Demo-guest-328',
                                xid='e' * 64, is_demo=True)
    db.session.add_all([guest, earlier_guest])
    db.session.commit()
    _join(guest, conversation)
    _join(earlier_guest, conversation)
    polis_db.give(ROUND, _subject(earlier_guest, conversation), {AGREED: 1})
    with client.session_transaction() as stored:
        stored['xid'] = guest.xid
        stored['demo_conversation_id'] = conversation.id

    # A new guest has no answers on record, whatever an earlier guest answered.
    assert _choices(_read(client, votes=(AGREED,))) == NO_CHOICES

    polis_db.give(ROUND, _subject(guest, conversation), ALL_VOTES)
    assert _choices(_read(client)) == ALL_CHOICES


def test_without_a_bound_subject_no_answer_is_read_or_shown(
    app, auth_client, participant, polis_db,
):
    app.config['PARTICIAPI_SUB_SECRET'] = ''
    conversation = _conversation()
    _join(participant, conversation)
    # The fallback subject keyed on SECRET_KEY must never be used to look up answers.
    polis_db.give(ROUND, _subject(participant, conversation, app.config['SECRET_KEY']),
                  ALL_VOTES)

    response = _read(auth_client)

    assert response.status_code == 200
    assert _choices(response) == NO_CHOICES
    # The moderation lookup names no participant and reads no votes.
    assert [sql for sql in polis_db.statements if not sql.startswith('SET LOCAL')] == [
        polis_admin._HIDDEN_STATEMENTS_SQL,
    ]
    cards = response.get_json()['data']['cards']
    assert sorted(card['voted'] for card in cards) == [False, True, True, True]


def test_without_a_polis_database_the_deck_still_loads(
    app, auth_client, participant, polis_db,
):
    app.config['POLIS_DATABASE_URL'] = ''
    conversation = _conversation()
    _join(participant, conversation)

    response = _read(auth_client)

    assert response.status_code == 200
    assert _choices(response) == NO_CHOICES
    assert response.get_json()['data']['progress']['completed'] == 3


# A Postgres error text can quote the statement with its parameters filled in. The
# marker stands for the subject, and the rest for answers, in such a text.
_LEAK = "LINE 1: ...pu.subject = 'SUBJECT-MARKER-327' ... (7151, agree) (7152, disagree)"


@pytest.mark.parametrize('failure', [
    psycopg2.OperationalError(f'could not connect to server {_LEAK}'),
    psycopg2.extensions.QueryCanceledError(f'canceling statement due to statement timeout {_LEAK}'),
    psycopg2.ProgrammingError(f'relation "particiapi_users" does not exist {_LEAK}'),
    RuntimeError(f'unexpected {_LEAK}'),
])
def test_a_failed_or_slow_read_shows_no_answer_and_does_not_block_voting(
    auth_client, participant, polis_db, failure, caplog,
):
    conversation = _conversation()
    _join(participant, conversation)
    subject = _subject(participant, conversation)
    polis_db.give(ROUND, subject, ALL_VOTES)
    polis_db.fail_with = failure

    with caplog.at_level(logging.DEBUG):
        response = _read(auth_client)

    # The failure happened inside the query layer, and was logged there: by its label
    # and class, without the error text, the traceback, the subject or an answer.
    logged = [record for record in caplog.records if 'get_own_votes' in record.getMessage()]
    assert len(logged) == 1
    assert logged[0].exc_info is None
    everything = repr([(record.getMessage(), vars(record)) for record in caplog.records])
    assert 'SUBJECT-MARKER-327' not in everything
    assert subject not in everything
    assert 'LINE 1' not in everything
    assert _record_traces(caplog.records) == []
    # One attempt: a read inside a page load is not retried.
    assert polis_db.statements.count(polis_admin._OWN_VOTES_BY_SUBJECT_SQL) == 1

    assert response.status_code == 200
    assert _choices(response) == NO_CHOICES
    cards = response.get_json()['data']['cards']
    assert sorted(card['voted'] for card in cards) == [False, True, True, True]
    assert all(card['canVote'] for card in cards)

    # Voting goes on: the vote does not depend on the read.
    featured = FeaturedStatement.query.filter_by(phase6_polis_statement_id=OPEN).one()
    post, get = _particiapi(())
    with post, get, patch('app.polis_http.put', return_value=MagicMock(
            status_code=200, ok=True, content=b'', cookies={})):
        vote = auth_client.put(
            f'/api/v1/conversations/own-answer/featured-statements/{featured.id}/informed-vote',
            json={'choice': 'agree'},
        )
    assert vote.status_code == 200


# ── The Polis read itself ─────────────────────────────────────────────────────

def _client():
    return PolisServerClient('http://polis', 'a@b.com', 'pw',
                             db_url='postgresql://fake.invalid/polis')


def test_get_own_votes_asks_by_subject_with_a_time_limit():
    fake = FakePolisDb()
    fake.give('abc123', 'subject-a', {5: -1, 6: 1, 7: 0, 8: 1})
    fake.give('abc123', 'subject-b', {5: 1})

    with patch('psycopg2.connect', side_effect=fake.connect):
        votes = _client().get_own_votes('abc123', 'subject-a', [7, 5, 6, 5])

    assert votes == {5: -1, 6: 1, 7: 0}
    assert fake.queries == [('abc123', 'subject-a', 'wiki-polis', [5, 6, 7])]
    # The limit is set in the same transaction, before the query.
    assert fake.statements[0].startswith('SET LOCAL statement_timeout')
    assert len(fake.statements) == 2


def test_get_own_votes_guards():
    fake = FakePolisDb()
    with patch('psycopg2.connect', side_effect=fake.connect):
        assert _client().get_own_votes('abc123', None, [5]) is None
        assert _client().get_own_votes('abc123', '', [5]) is None
        assert _client().get_own_votes('bad zinvite!', 'subject-a', [5]) is None
        assert _client().get_own_votes('abc123', 'subject-a', []) == {}
        no_db = PolisServerClient('http://polis', 'a@b.com', 'pw', db_url='')
        assert no_db.get_own_votes('abc123', 'subject-a', [5]) is None
    assert fake.statements == []


def test_a_timed_out_read_is_not_retried():
    fake = FakePolisDb()
    fake.fail_with = psycopg2.extensions.QueryCanceledError('statement timeout')

    with patch('psycopg2.connect', side_effect=fake.connect):
        assert _client().get_own_votes('abc123', 'subject-a', [5]) is None

    own_votes_attempts = [sql for sql in fake.statements
                          if sql == polis_admin._OWN_VOTES_BY_SUBJECT_SQL]
    assert len(own_votes_attempts) == 1


def _normalised(sql):
    return ' '.join(sql.split())


# Every condition that scopes the own-votes query. The fake above matches the SQL text
# and never evaluates a join, so each condition is pinned here, and the query is run for
# real against a small schema in the test below.
_SCOPING_CONDITIONS = {
    'the conversation': 'WITH z AS (SELECT zid FROM zinvites WHERE zinvite = %s)',
    'the subject': 'JOIN particiapi_users pu ON pu.subject = %s',
    'the user to the issuer': 'pi.issid = pu.issid',
    'the issuer': 'pi.issuer = %s',
    'the participant to the user': 'p.uid = pu.uid',
    'the participant to the conversation': 'p.zid = z.zid',
    'the votes to the conversation': 'v.zid = z.zid',
    'the votes to the participant': 'v.pid = p.pid',
    'the statements asked for': 'WHERE v.tid = ANY(%s)',
}


@pytest.mark.parametrize('scope', sorted(_SCOPING_CONDITIONS))
def test_the_own_votes_query_keeps_each_scoping_condition(scope):
    sql = _normalised(polis_admin._OWN_VOTES_BY_SUBJECT_SQL)
    assert _SCOPING_CONDITIONS[scope] in sql


def test_the_own_votes_query_has_no_way_around_its_conditions():
    sql = _normalised(polis_admin._OWN_VOTES_BY_SUBJECT_SQL).upper()
    assert sql.count('%S') == 4
    # Inner joins joined by AND only: no OR, no outer join, no second query.
    for word in (' OR ', ' LEFT ', ' RIGHT ', ' FULL ', ' CROSS ', ' UNION ', ' NOT '):
        assert word not in sql
    assert sql.count(' JOIN ') == 4


def _run_own_votes_query(rows, zinvite, subject, issuer, tids):
    """Run the real query text on SQLite, over a schema with the columns it uses.

    The one translation is the parameter style: ``%s`` becomes ``?``, and the array
    parameter of ``ANY`` becomes a JSON list. Every join and condition is the query's own.
    """
    sql = polis_admin._OWN_VOTES_BY_SUBJECT_SQL
    assert 'v.tid = ANY(%s)' in sql
    sql = sql.replace('v.tid = ANY(%s)', 'v.tid IN (SELECT value FROM json_each(%s))')
    sql = sql.replace('%s', '?')
    database = sqlite3.connect(':memory:')
    database.executescript("""
        CREATE TABLE zinvites (zid INTEGER, zinvite TEXT);
        CREATE TABLE particiapi_issuers (issid INTEGER, issuer TEXT);
        CREATE TABLE particiapi_users (subject TEXT, issid INTEGER, uid INTEGER);
        CREATE TABLE participants (uid INTEGER, zid INTEGER, pid INTEGER);
        CREATE TABLE votes_latest_unique (zid INTEGER, pid INTEGER, tid INTEGER, vote INTEGER);
    """)
    for table, values in rows.items():
        marks = ', '.join('?' * len(values[0]))
        database.executemany(f'INSERT INTO {table} VALUES ({marks})', values)
    try:
        return sorted(database.execute(sql, (zinvite, subject, issuer, json.dumps(tids))))
    finally:
        database.close()


# Two conversations, in which pids and tids both start again from 0, two people, and a
# second issuer that happens to hold the same subject. Each wrong row below is what
# one missing condition would let through.
_POLIS_ROWS = {
    'zinvites': [(1, 'roundA'), (2, 'roundB')],
    'particiapi_issuers': [(1, 'wiki-polis'), (2, 'another-issuer')],
    'particiapi_users': [
        ('me', 1, 10),
        ('them', 1, 30),
        ('me', 2, 20),       # the same subject text, filed under another issuer
    ],
    'participants': [
        (10, 1, 0), (30, 1, 1), (20, 1, 2),   # conversation A: me, them, the other issuer's
        (30, 2, 0), (10, 2, 1),               # conversation B: the pids are the other way round
    ],
    'votes_latest_unique': [
        (1, 0, 5, -1),   # mine, in A, on statement 5: the one right answer
        (1, 0, 6, 1),    # mine, in A, on a statement not asked for
        (1, 1, 5, 1),    # theirs, in A
        (1, 2, 5, 0),    # the other issuer's user, in A
        (2, 0, 5, 1),    # theirs, in B, under my pid of A
        (2, 1, 5, 0),    # mine, in B
    ],
}


def test_the_own_votes_query_returns_only_the_requesters_votes_in_that_conversation():
    assert _run_own_votes_query(_POLIS_ROWS, 'roundA', 'me', 'wiki-polis', [5]) == [(5, -1)]
    assert _run_own_votes_query(_POLIS_ROWS, 'roundB', 'me', 'wiki-polis', [5]) == [(5, 0)]
    assert _run_own_votes_query(_POLIS_ROWS, 'roundA', 'them', 'wiki-polis', [5]) == [(5, 1)]
    assert _run_own_votes_query(_POLIS_ROWS, 'roundA', 'me', 'wiki-polis', [5, 6]) == [
        (5, -1), (6, 1),
    ]
    # No binding, no such conversation, no such issuer: nothing.
    assert _run_own_votes_query(_POLIS_ROWS, 'roundA', 'nobody', 'wiki-polis', [5]) == []
    assert _run_own_votes_query(_POLIS_ROWS, 'roundC', 'me', 'wiki-polis', [5]) == []
    assert _run_own_votes_query(_POLIS_ROWS, 'roundA', 'me', 'no-issuer', [5]) == []


# ── Connecting: a time limit, and no second try inside a page load ────────────

def test_every_polis_postgres_connection_has_a_connect_timeout(monkeypatch):
    fake = FakePolisDb()
    fake.give('abc123', 'subject-a', {5: -1})
    seen = []

    def connect(*args, **kwargs):
        seen.append(kwargs)
        return fake.connect()

    # Through the pool, then through the one-off fallback.
    with patch('psycopg2.connect', side_effect=connect):
        assert _client().get_own_votes('abc123', 'subject-a', [5]) == {5: -1}
        monkeypatch.setattr(polis_admin, '_get_pg_pool', lambda db_url: None)
        assert _client().get_own_votes('abc123', 'subject-a', [5]) == {5: -1}

    assert len(seen) == 2
    for kwargs in seen:
        assert 0 < kwargs['connect_timeout'] <= 10
        # A server that stops answering on an open connection is given up on too.
        assert kwargs['keepalives'] == 1
        assert kwargs['keepalives_idle'] == 30
        assert kwargs['keepalives_interval'] == 10
        assert kwargs['keepalives_count'] == 3
        assert kwargs['tcp_user_timeout'] == 10000


def test_a_connect_timeout_in_the_database_url_is_left_alone():
    tcp = {
        'keepalives': 1,
        'keepalives_idle': 30,
        'keepalives_interval': 10,
        'keepalives_count': 3,
        'tcp_user_timeout': 10000,
    }
    assert polis_admin._pg_connect_kwargs('postgresql://fake.invalid/polis') == {
        'connect_timeout': polis_admin._PG_CONNECT_TIMEOUT, **tcp,
    }
    assert polis_admin._pg_connect_kwargs(
        'postgresql://fake.invalid/polis?connect_timeout=2') == tcp


def test_a_tcp_setting_in_the_database_url_is_left_alone():
    kwargs = polis_admin._pg_connect_kwargs(
        'postgresql://fake.invalid/polis?keepalives_idle=5&tcp_user_timeout=3000')
    assert 'keepalives_idle' not in kwargs
    assert 'tcp_user_timeout' not in kwargs
    # keepalives_idle in the URL does not count as keepalives itself.
    assert kwargs['keepalives'] == 1
    assert kwargs['keepalives_count'] == 3


@pytest.mark.parametrize('pooled', [True, False])
def test_a_refused_or_broken_connection_is_not_retried_for_the_own_votes_read(
    monkeypatch, pooled,
):
    if not pooled:
        monkeypatch.setattr(polis_admin, '_get_pg_pool', lambda db_url: None)
    fake = FakePolisDb()
    fake.fail_with = psycopg2.OperationalError('server closed the connection unexpectedly')

    with patch('psycopg2.connect', side_effect=fake.connect):
        assert _client().get_own_votes('abc123', 'subject-a', [5]) is None

    assert fake.statements.count(polis_admin._OWN_VOTES_BY_SUBJECT_SQL) == 1


def test_an_unreachable_host_costs_the_own_votes_read_no_second_connect(monkeypatch):
    monkeypatch.setattr(polis_admin, '_get_pg_pool', lambda db_url: None)
    unreachable = psycopg2.OperationalError('timeout expired')

    with patch('psycopg2.connect', side_effect=unreachable) as connect:
        assert _client().get_own_votes('abc123', 'subject-a', [5]) is None

    assert connect.call_count == 1


def test_a_read_without_a_time_limit_still_retries_a_stale_connection(monkeypatch):
    """The retry other reads rely on (#275 M2) is unchanged."""
    monkeypatch.setattr(polis_admin, '_get_pg_pool', lambda db_url: None)
    stale = MagicMock()
    stale.cursor.return_value.__enter__.return_value.execute.side_effect = (
        psycopg2.OperationalError('server closed the connection unexpectedly'))
    fresh = MagicMock()
    fresh.cursor.return_value.__enter__.return_value.fetchall.return_value = [(7,)]

    with patch('psycopg2.connect', side_effect=[stale, fresh]) as connect:
        assert _client().get_valid_vote_count('abc123') == 7

    assert connect.call_count == 2


def test_other_reads_still_log_the_full_error(caplog):
    """Only the own-votes read drops the error text; the rest log as before."""
    broken = MagicMock()
    broken.cursor.return_value.__enter__.return_value.execute.side_effect = (
        psycopg2.ProgrammingError('relation "votes_latest_unique" does not exist'))

    with caplog.at_level(logging.DEBUG), patch('psycopg2.connect', return_value=broken):
        assert _client().get_valid_vote_count('abc123') is None

    failed = [record for record in caplog.records if 'get_valid_vote_count' in record.getMessage()]
    assert failed and failed[0].exc_info is not None
