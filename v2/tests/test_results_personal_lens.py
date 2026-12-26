"""The results show a participant their own answers (#229, scope of 2026-12-10).

The participant's own answers are read from the Polis database for one request, by their
own subject in the consultation of the URL (the read of #327). These tests hold the rules:

1. own answers reach that participant's response only: no shared cache, session, log,
   audit row or stored snapshot, and never another participant;
2. own answers only for someone who joined: not an organizer who did not join, the
   site-admin preview, a moderator as such, or a signed-out reader;
3. the raw Polis vote maps exactly: -1 agree, 1 disagree, 0 pass;
4. a missing, failing or slow Polis database, or no bound subject, costs the marks and
   nothing else.

The Polis database is a fake: synthetic people with their votes per round, answering the
same psycopg2 calls the real reads make. No real database is contacted.
"""

import hashlib
import hmac
import logging
import os
import re
from collections import Counter
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import psycopg2
import pytest
from flask import g

import app as app_module
import polis_admin
from db import AdminRole, AuditEvent, FeaturedStatement, Participant, Participation, db
from tests.conftest import CONSENTED, login

SECRET = 'subject-secret'
EXPLORE = 'abc1234567'      # the conversation fixture's Explore round
INFORMED = 'phase6round'
# Informed-round statement ids that occur nowhere else, so a stored copy can be searched for.
T1, T2, T3, T4 = 7151, 7152, 7153, 7154
# The same statements in the Explore round.
E1, E2, E3, E4 = 311, 312, 313, 314
URL = '/api/v1/conversations/test-conv/results'
AGREE, DISAGREE, PASS = -1, 1, 0


def _subject(participant, conversation, secret=SECRET):
    return hmac.new(
        secret.encode(), f'{participant.xid}:{conversation.id}'.encode(), hashlib.sha256,
    ).hexdigest()


class FakePolis:
    """Polis Postgres, as far as the results reads go.

    ``people`` maps a subject to that person's votes per round: {zinvite: {tid: vote}}.
    A person's pid in a round is their position in ``people``; the uid is the subject.
    """

    def __init__(self):
        self.people = {}
        self.calls = []        # (query name, params) of every read
        self.fail = {}         # query name -> exception to raise

    def give(self, subject, zinvite, votes):
        self.people.setdefault(subject, {}).setdefault(zinvite, {}).update(votes)

    def crowd(self, zinvite, votes, count, prefix='crowd'):
        """``count`` more synthetic people who all answered ``votes`` in this round."""
        start = len(self.people)
        for index in range(count):
            self.give(f'{prefix}-{start + index}', zinvite, votes)

    def _pid(self, subject):
        return list(self.people).index(subject)

    def _round(self, zinvite, excluded=()):
        return {
            subject: rounds[zinvite] for subject, rounds in self.people.items()
            if rounds.get(zinvite) and self._pid(subject) not in set(excluded)
        }

    def names(self):
        return [name for name, _params in self.calls]

    # One handler per query the results route may run; the name is the SQL constant's.
    def _OWN_VOTES_BY_SUBJECT_SQL(self, zinvite, subject, issuer, tids):
        assert issuer == 'wiki-polis'
        return [(tid, vote) for tid, vote in self.people.get(subject, {}).get(zinvite, {}).items()
                if tid in tids]

    def _OWN_RESPONSE_COUNT_SQL(self, zinvites, subject, issuer):
        assert issuer == 'wiki-polis'
        return [(sum(len(self.people.get(subject, {}).get(zinvite, {})) for zinvite in zinvites),)]

    def _PHASE6_VOTE_COUNTS_SQL(self, zinvite, tids, pids):
        rows = []
        for tid in tids:
            votes = [mine[tid] for mine in self._round(zinvite, pids).values() if tid in mine]
            if votes:
                rows.append((tid, votes.count(-1), votes.count(1), votes.count(0), len(votes)))
        return rows

    def _PHASE6_PARTICIPANT_COUNT_SQL(self, zinvite, pids):
        return [(len(self._round(zinvite, pids)),)]

    def _MATCHED_ROUND_PARTICIPANT_COUNT_SQL(self, p2, p6, p2_pids, p6_pids):
        return [(len(set(self._round(p2, p2_pids)) & set(self._round(p6, p6_pids))),)]

    def _ANSWER_PAIR_COUNTS_SQL(self, zinvite, tids, pids):
        cells = Counter()
        for mine in self._round(zinvite, pids).values():
            for a in tids:
                for b in tids:
                    if a < b and a in mine and b in mine:
                        cells[(a, b, mine[a], mine[b])] += 1
        return [(*key, count) for key, count in cells.items()]

    def _ANSWER_CHANGE_COUNTS_SQL(self, p2, p6, p2_tids, p6_tids, p2_pids, p6_pids):
        before, after = self._round(p2, p2_pids), self._round(p6, p6_pids)
        cells = Counter()
        for subject in set(before) & set(after):
            for p2_tid, p6_tid in zip(p2_tids, p6_tids):
                if p2_tid in before[subject] and p6_tid in after[subject]:
                    cells[(p6_tid, before[subject][p2_tid], after[subject][p6_tid])] += 1
        return [(*key, count) for key, count in cells.items()]

    def connect(self, *_args, **_kwargs):
        cursor = MagicMock()
        rows = []
        names = {
            getattr(polis_admin, name): name for name in dir(type(self))
            if name.endswith('_SQL') and hasattr(polis_admin, name)
        }

        def execute(sql, params=None):
            if sql.startswith('SET LOCAL statement_timeout'):
                return
            name = names.get(sql)
            assert name, f'a query the results route should not run: {sql}'
            self.calls.append((name, params))
            if name in self.fail:
                raise self.fail[name]
            rows[:] = getattr(self, name)(*params)

        cursor.execute.side_effect = execute
        cursor.fetchall.side_effect = lambda: list(rows)
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        return connection


@pytest.fixture
def polis(app):
    app.config['PARTICIAPI_SUB_SECRET'] = SECRET
    app.config['POLIS_DATABASE_URL'] = 'postgresql://fake.invalid/polis'
    fake = FakePolis()
    app_module._answer_read_failures.clear()
    with patch('psycopg2.connect', side_effect=fake.connect), \
            patch('app._hidden_statements_filter',
                  return_value=app_module.Phase6ResultsFilter.empty()), \
            patch('app._report_opinion_groups', return_value=[]), \
            patch('app.PolisParticipantClient') as particiapi:
        particiapi.return_value.get_results.return_value = None
        yield fake


def _featured(conversation):
    for position, (explore_tid, informed_tid) in enumerate(
            zip((E1, E2, E3, E4), (T1, T2, T3, T4))):
        db.session.add(FeaturedStatement(
            conversation_id=conversation.id, polis_statement_id=explore_tid,
            phase6_polis_statement_id=informed_tid, statement_text=f'Statement {position}',
            confirmed_by_admin=True,
        ))
    db.session.commit()


def _report_phase(conversation):
    """Before close, in the Report phase: the informed round has ended."""
    conversation.phase_public_results = True
    conversation.phase_informed_voting = False
    conversation.phase6_polis_conversation_id = INFORMED
    db.session.commit()
    _featured(conversation)


def _closed(conversation):
    conversation.active = False
    conversation.phase_public_results = True
    conversation.closed_at = datetime.now(timezone.utc)
    conversation.phase6_polis_conversation_id = INFORMED
    conversation.report_filter_snapshot = {'excluded_tids': [], 'excluded_pids': []}
    db.session.commit()
    _featured(conversation)


def _join(participant, conversation):
    participation = Participation(
        **CONSENTED, participant_id=participant.id, conversation_id=conversation.id,
        pseudonym=f'otter-{participant.id}',
    )
    db.session.add(participation)
    db.session.commit()
    return participation


def _other_participant(app, conversation, number=77777):
    other = Participant(mw_user_id=number, mw_username=f'other{number}',
                        xid=hashlib.sha256(str(number).encode()).hexdigest())
    db.session.add(other)
    db.session.commit()
    _join(other, conversation)
    browser = app.test_client()
    login(browser, other.mw_username)
    return other, browser


def _choices(response):
    """Informed-round statement id -> the viewer's own answer in the response."""
    by_featured = {
        item.id: item.phase6_polis_statement_id for item in FeaturedStatement.query.all()
    }
    return {
        by_featured[row['featuredStatementId']]: row['viewerChoice']
        for row in response.get_json()['data']['statements']
    }


MINE = {T1: AGREE, T2: DISAGREE, T3: PASS}
MY_CHOICES = {T1: 'agree', T2: 'disagree', T3: 'pass', T4: None}
NO_CHOICES = {T1: None, T2: None, T3: None, T4: None}
EVERYONE = {T1: AGREE, T2: AGREE, T3: AGREE, T4: AGREE}


# ── The marks, and the vote sign ──────────────────────────────────────────────

@pytest.mark.parametrize('stage', [_report_phase, _closed])
def test_a_participant_gets_their_own_answers_marked(
    auth_client, conversation, participant, polis, stage,
):
    stage(conversation)
    _join(participant, conversation)
    polis.crowd(INFORMED, EVERYONE, 12)
    polis.give(_subject(participant, conversation), INFORMED, MINE)

    response = auth_client.get(URL)

    assert response.status_code == 200
    data = response.get_json()['data']
    # Raw -1 is agree and 1 is disagree (#328); an unanswered statement has no mark.
    assert _choices(response) == MY_CHOICES
    assert data['dataAvailability']['personalLens'] is True
    # The own Explore answer belongs to the change table, not to this mark.
    assert all(row['personalDelta'] is None or stage is _closed for row in data['statements'])
    assert all(row['viewerGroupChoice'] is None for row in data['statements'])
    own_reads = [params for name, params in polis.calls if name == '_OWN_VOTES_BY_SUBJECT_SQL']
    assert own_reads and all(
        params[1] == _subject(participant, conversation) for params in own_reads)


@pytest.mark.parametrize('raw', [2, -2, 5])
def test_an_unknown_vote_value_is_no_mark(auth_client, conversation, participant, polis, raw):
    _report_phase(conversation)
    _join(participant, conversation)
    polis.crowd(INFORMED, EVERYONE, 12)
    polis.give(_subject(participant, conversation), INFORMED, {T1: raw})

    assert _choices(auth_client.get(URL))[T1] is None


# ── Rule 1: only in the participant's own response ────────────────────────────

def test_a_participant_never_receives_another_participants_answers(
    app, auth_client, conversation, participant, polis, monkeypatch,
):
    """Two sessions, with the shared aggregate cache switched on between them."""
    monkeypatch.setattr(app_module, '_PHASE6_AGG_TTL', 30.0)
    monkeypatch.setattr(app_module, '_phase6_agg_cache', {})
    _report_phase(conversation)
    _join(participant, conversation)
    other, other_client = _other_participant(app, conversation)
    polis.crowd(INFORMED, EVERYONE, 12)
    polis.give(_subject(participant, conversation), INFORMED, MINE)
    polis.give(_subject(other, conversation), INFORMED, {T4: DISAGREE})

    first = auth_client.get(URL)
    g.pop('participant', None)   # the test's app context outlives one request
    second = other_client.get(URL)
    g.pop('participant', None)
    again = auth_client.get(URL)

    assert _choices(first) == MY_CHOICES
    assert _choices(second) == {T1: None, T2: None, T3: None, T4: 'disagree'}
    assert _choices(again) == MY_CHOICES
    # The aggregate was fetched once (one count per round) and shared by the three
    # requests; each viewer's answers were read apart.
    assert polis.names().count('_PHASE6_VOTE_COUNTS_SQL') == 2
    assert [params[1] for name, params in polis.calls
            if name == '_OWN_VOTES_BY_SUBJECT_SQL'] == [
        _subject(participant, conversation), _subject(other, conversation),
        _subject(participant, conversation),
    ]


def _own_keys(value) -> list[str]:
    """Any key under which a viewer's own answer travels, found in ``value``."""
    return re.findall(r'my_p\d_vote|viewerChoice|personalDelta|own_answer', repr(value))


def test_the_shared_cache_holds_no_viewers_answers(
    auth_client, conversation, participant, polis, monkeypatch,
):
    monkeypatch.setattr(app_module, '_PHASE6_AGG_TTL', 30.0)
    cache = {}
    monkeypatch.setattr(app_module, '_phase6_agg_cache', cache)
    _closed(conversation)
    _join(participant, conversation)
    polis.crowd(INFORMED, EVERYONE, 30)
    polis.crowd(EXPLORE, {E1: AGREE, E2: AGREE, E3: AGREE, E4: AGREE}, 30, prefix='crowd')
    subject = _subject(participant, conversation)
    polis.give(subject, INFORMED, MINE)

    assert _choices(auth_client.get(URL)) == MY_CHOICES

    assert cache    # the aggregate is cached, so look in it
    assert _own_keys(cache) == []
    assert repr(MINE)[1:-1] not in repr(cache)    # nor the answers under any other key
    assert subject not in repr(cache)
    for key in cache:
        assert subject not in repr(key) and str(participant.id) not in [str(k) for k in key]


def test_the_answers_are_not_in_the_session_an_audit_row_or_the_snapshot(
    app, auth_client, conversation, participant, polis,
):
    _closed(conversation)
    participation = _join(participant, conversation)
    polis.crowd(INFORMED, EVERYONE, 12)
    polis.give(_subject(participant, conversation), INFORMED, MINE)
    audit_rows = AuditEvent.query.count()
    snapshot = dict(conversation.report_filter_snapshot)

    response = auth_client.get(URL)

    assert _choices(response) == MY_CHOICES
    # A statement id is a trace unless its digits sit inside a larger number (a timestamp).
    traces = re.compile(rf'(?<!\d)(?<!\d\.)(?:{T1}|{T2}|{T3})(?!\d)(?!\.\d*[1-9])|viewerChoice|my_p6_vote|disagree')
    with auth_client.session_transaction() as stored:
        assert traces.findall(repr(dict(stored))) == []
    session_dir = app.config['SESSION_CACHELIB']._path
    for name in os.listdir(session_dir):
        with open(os.path.join(session_dir, name), 'rb') as handle:
            assert traces.findall(repr(handle.read())) == []
    assert traces.findall(repr(response.headers.getlist('Set-Cookie'))) == []
    db.session.expire_all()
    assert AuditEvent.query.count() == audit_rows
    assert conversation.report_filter_snapshot == snapshot
    row = db.session.get(Participation, participation.id)
    assert traces.findall(repr({column.name: getattr(row, column.name)
                                for column in Participation.__table__.columns})) == []


def test_the_response_with_own_answers_is_not_cacheable(
    auth_client, conversation, participant, polis,
):
    _closed(conversation)
    _join(participant, conversation)
    polis.crowd(INFORMED, EVERYONE, 12)
    polis.give(_subject(participant, conversation), INFORMED, MINE)

    response = auth_client.get(URL)

    assert _choices(response) == MY_CHOICES
    assert response.headers['Cache-Control'] == 'no-store'
    assert 'Cookie' in response.headers['Vary']
    for header in ('ETag', 'Last-Modified', 'Expires'):
        assert header not in response.headers


def test_the_public_report_of_the_same_address_is_not_cacheable_either(
    client, conversation, polis,
):
    """The address is the same for every reader, so no copy of it may be kept anywhere."""
    _closed(conversation)
    polis.crowd(INFORMED, EVERYONE, 12)

    response = client.get(URL)

    assert response.status_code == 200
    assert response.headers['Cache-Control'] == 'no-store'
    assert 'Cookie' in response.headers['Vary']


def test_the_answers_are_in_no_log_record(auth_client, conversation, participant, polis, caplog):
    _report_phase(conversation)
    _join(participant, conversation)
    polis.crowd(INFORMED, EVERYONE, 12)
    polis.give(_subject(participant, conversation), INFORMED, MINE)

    with caplog.at_level(logging.DEBUG):
        response = auth_client.get(URL)

    assert _choices(response) == MY_CHOICES
    # A statement id is a trace unless its digits sit inside a larger number (a timestamp).
    traces = re.compile(rf'(?<!\d)(?<!\d\.)(?:{T1}|{T2}|{T3})(?!\d)(?!\.\d*[1-9])|viewerChoice|my_p6_vote|disagree')
    for record in caplog.records:
        assert traces.findall(record.getMessage()) == []
        assert traces.findall(repr({key: value for key, value in vars(record).items()
                                    if key not in ('exc_info', 'created', 'msecs', 'relativeCreated',
                                                   'thread', 'process')})) == []


# ── Rule 2: only for someone who joined ───────────────────────────────────────

@pytest.mark.parametrize('viewer', ['organizer', 'moderator', 'site_admin', 'signed_out'])
def test_no_own_answers_for_a_reader_who_did_not_join(
    app, conversation, participant, admin_participant, polis, viewer,
):
    _closed(conversation)
    account = admin_participant if viewer == 'site_admin' else participant
    if viewer in ('organizer', 'moderator'):
        db.session.add(AdminRole(participant_id=participant.id,
                                 conversation_id=conversation.id, role=viewer))
        db.session.commit()
    polis.crowd(INFORMED, EVERYONE, 12)
    # Votes exist under this account's subject; without a participation they are not read.
    polis.give(_subject(account, conversation), INFORMED, MINE)
    browser = app.test_client()
    if viewer != 'signed_out':
        login(browser, account.mw_username)

    response = browser.get(URL)

    assert response.status_code == 200
    data = response.get_json()['data']
    assert _choices(response) == NO_CHOICES
    assert data['dataAvailability']['personalLens'] is False
    assert '_OWN_VOTES_BY_SUBJECT_SQL' not in polis.names()
    # The aggregate figures they are entitled to are still there.
    assert all(row['informed']['percentages'] for row in data['statements'])


def test_the_report_itself_drops_own_answers_for_a_reader_without_a_participation(
    client, conversation, polis,
):
    """The second lock: even if a builder handed over marked rows, the report drops them."""
    _closed(conversation)
    marked = {
        'statements': [{
            'fs_id': 8, 'statement_id': 108, 'text': 'A statement',
            'p2': None, 'p6': {'n_agree': 14, 'n_pass': 4, 'n_disagree': 2, 'n_voters': 20},
            'shift': None, 'my_p2_vote': DISAGREE, 'my_p6_vote': AGREE,
        }],
        'p2_participants': 30, 'p6_participants': 30, 'pg_available': True,
        'personal_lens_available': True,
        'filter': app_module.Phase6ResultsFilter.empty(),
    }

    with patch('app._build_phase6_results', return_value=marked):
        data = client.get(URL).get_json()['data']

    assert data['statements'][0]['viewerChoice'] is None
    assert data['statements'][0]['personalDelta'] is None
    assert data['dataAvailability']['personalLens'] is False


@pytest.mark.parametrize('role', ['organizer', 'moderator'])
def test_before_close_a_role_without_joining_gets_no_results_at_all(
    auth_client, conversation, participant, polis, role,
):
    _report_phase(conversation)
    db.session.add(AdminRole(participant_id=participant.id,
                             conversation_id=conversation.id, role=role))
    db.session.commit()
    polis.give(_subject(participant, conversation), INFORMED, MINE)

    assert auth_client.get(URL).status_code == 403
    assert polis.calls == []


def test_the_site_admin_preview_has_no_own_answers_even_for_an_admin_who_joined(
    admin_client, conversation, admin_participant, polis,
):
    _report_phase(conversation)
    _join(admin_participant, conversation)
    polis.crowd(INFORMED, EVERYONE, 30)
    polis.give(_subject(admin_participant, conversation), INFORMED, MINE)

    response = admin_client.get(
        f'/api/v1/admin/conversations/{conversation.id}/report-preview')

    assert response.status_code == 200
    data = response.get_json()['data']
    assert data['publication'] == 'preview'
    assert _choices(response) == NO_CHOICES
    assert data['dataAvailability']['personalLens'] is False
    assert '_OWN_VOTES_BY_SUBJECT_SQL' not in polis.names()


# ── Rule 4: no subject, or a Polis database that fails or is slow ─────────────

def test_without_a_bound_subject_nothing_is_read_or_marked(
    app, auth_client, conversation, participant, polis,
):
    app.config['PARTICIAPI_SUB_SECRET'] = ''
    _report_phase(conversation)
    _join(participant, conversation)
    polis.crowd(INFORMED, EVERYONE, 12)
    polis.give(_subject(participant, conversation, 'test-secret'), INFORMED, MINE)

    response = auth_client.get(URL)

    assert response.status_code == 200
    assert _choices(response) == NO_CHOICES
    assert response.get_json()['data']['dataAvailability']['personalLens'] is False
    assert '_OWN_VOTES_BY_SUBJECT_SQL' not in polis.names()


@pytest.mark.parametrize('failure', [
    psycopg2.extensions.QueryCanceledError('canceling statement due to statement timeout'),
    psycopg2.OperationalError('connection lost'),
    RuntimeError(f'row ({T1}, agree)'),
])
def test_a_failed_or_slow_own_read_costs_the_marks_only(
    auth_client, conversation, participant, polis, failure, caplog,
):
    _report_phase(conversation)
    _join(participant, conversation)
    polis.crowd(INFORMED, EVERYONE, 12)
    polis.give(_subject(participant, conversation), INFORMED, MINE)
    polis.fail['_OWN_VOTES_BY_SUBJECT_SQL'] = failure

    with caplog.at_level(logging.DEBUG):
        response = auth_client.get(URL)

    assert response.status_code == 200
    data = response.get_json()['data']
    assert _choices(response) == NO_CHOICES
    assert data['dataAvailability']['personalLens'] is False
    # Before close the share is a band (services.reporting_rules.percent_band).
    assert data['statements'][0]['informed']['percentages']['agree'] == {'lower': 90, 'upper': 100}
    assert not any(str(T1) in record.getMessage() for record in caplog.records)


def test_without_a_polis_database_the_results_still_answer(
    app, auth_client, conversation, participant, polis,
):
    app.config['POLIS_DATABASE_URL'] = ''
    _report_phase(conversation)
    _join(participant, conversation)

    response = auth_client.get(URL)

    assert response.status_code == 200
    data = response.get_json()['data']
    assert data['dataAvailability']['detailedCounts'] is False
    assert _choices(response) == NO_CHOICES
    assert polis.calls == []


# ── View B: how the answers to two statements combine ─────────────────────────

# The viewer's answers for the pair view, and a crowd of 24 around them.
MINE_B = {T2: DISAGREE, T3: PASS, T4: AGREE}
CROWD_B = (
    (10, {T1: AGREE, T2: AGREE, T3: AGREE, T4: AGREE}),
    (8, {T1: AGREE, T2: DISAGREE, T3: DISAGREE, T4: AGREE}),
    (5, {T1: DISAGREE, T2: AGREE, T3: AGREE, T4: DISAGREE}),
    (1, {T1: DISAGREE, T2: DISAGREE, T3: PASS, T4: DISAGREE}),
)


# Seven passes in Explore on statements that are not featured: with the three answers of
# MINE_B, the viewer gave exactly the ten responses a participant needs to see the answer
# tables (reporting_rules.MIN_OWN_RESPONSES, B3-P30), passes counting.
EXTRA_PASSES = {400 + index: PASS for index in range(7)}


def _crowd_of_25(polis, subject, crowd=CROWD_B):
    """24 synthetic people plus ``subject``, who answered MINE_B (and EXTRA_PASSES in
    Explore): N is exactly 25."""
    for count, votes in crowd:
        polis.crowd(INFORMED, votes, count)
    polis.give(subject, INFORMED, MINE_B)
    polis.give(subject, EXPLORE, EXTRA_PASSES)


def _fs(tid):
    return FeaturedStatement.query.filter_by(phase6_polis_statement_id=tid).one().id


def _pair(data, tid_rows, tid_columns):
    """The pair's tables with ``tid_rows`` in the rows, whichever way the server stored it."""
    rows, columns = _fs(tid_rows), _fs(tid_columns)
    for pair in data['answerPairs']['pairs']:
        if (pair['a'], pair['b']) == (rows, columns):
            return pair
        if (pair['a'], pair['b']) == (columns, rows):
            def turn(table):
                return {**table, **{
                    key: [list(column) for column in zip(*table[key])] if table[key] else None
                    for key in ('percentages', 'counts')
                }}
            return {'a': rows, 'b': columns,
                    'grid': turn(pair['grid']), 'quadrants': turn(pair['quadrants'])}
    raise AssertionError('pair not in the response')


def _bands(matrix):
    """A matrix of whole percents as the bands of ten points served before close."""
    return [[{'lower': min(cell // 10 * 10, 90), 'upper': min(cell // 10 * 10, 90) + 10}
             for cell in row] for row in matrix]


def test_before_close_a_participant_gets_the_pairs_as_bands_without_counts(
    auth_client, conversation, participant, polis,
):
    _report_phase(conversation)
    _join(participant, conversation)
    _crowd_of_25(polis, _subject(participant, conversation))

    data = auth_client.get(URL).get_json()['data']

    assert len(data['answerPairs']['pairs']) == 6     # every two of four statements
    pair = _pair(data, T2, T4)
    # Rows: agree, disagree on the first statement; raw -1 is agree (#328).
    assert pair['quadrants'] == {
        'belowFloor': False, 'base': {'lower': 25, 'upper': 29},
        # Exact shares 40, 20, 36 and 4: each a band of ten points before close.
        'percentages': _bands([[40, 20], [36, 4]]), 'counts': None,
    }
    # With pass, in the order agree, pass, disagree.
    assert _pair(data, T2, T4)['grid']['percentages'] == _bands([[40, 0, 20], [0, 0, 0], [36, 0, 4]])
    # Only two people passed on T3, the viewer among them: that row is shown like any other.
    assert _pair(data, T3, T4)['grid']['percentages'] == _bands([[40, 0, 20], [4, 0, 4], [32, 0, 0]])
    # Their own cell follows from their own answers on the two statements.
    assert _choices_of(data) == {T1: None, T2: 'disagree', T3: 'pass', T4: 'agree'}


BELOW_FLOOR = {'belowFloor': True, 'base': None, 'percentages': None, 'counts': None}


def _choices_of(data):
    by_featured = {
        item.id: item.phase6_polis_statement_id for item in FeaturedStatement.query.all()
    }
    return {by_featured[row['featuredStatementId']]: row['viewerChoice']
            for row in data['statements']}


def test_after_close_the_full_view_has_exact_counts_and_the_smallest_cell_is_shown(
    auth_client, conversation, participant, polis,
):
    """N = 25, and a quadrant holding one person who is not the viewer: shown as 1.

    The owner accepted no per-cell suppression for this view (2026-12-10). This test
    records that disclosure: the viewer learns exactly one other person disagreed with both.
    """
    _closed(conversation)
    _join(participant, conversation)
    _crowd_of_25(polis, _subject(participant, conversation))

    data = auth_client.get(URL).get_json()['data']

    pair = _pair(data, T2, T4)
    assert pair['quadrants'] == {
        'belowFloor': False, 'base': 25,
        'percentages': [[40, 20], [36, 4]], 'counts': [[10, 5], [9, 1]],
    }
    assert pair['grid']['counts'] == [[10, 0, 5], [0, 0, 0], [9, 0, 1]]


def test_the_view_opens_on_the_most_even_pair_among_the_statements_the_viewer_answered(
    app, auth_client, conversation, participant, admin_participant, polis,
):
    _closed(conversation)
    _join(participant, conversation)
    _crowd_of_25(polis, _subject(participant, conversation))

    mine = auth_client.get(URL).get_json()['data']
    g.pop('participant', None)
    admin = app.test_client()
    login(admin, admin_participant.mw_username)
    theirs = admin.get(URL).get_json()['data']

    # T1 and T2 are the most even pair of all, but the viewer did not answer T1.
    assert mine['answerPairs']['default'] == {'a': _fs(T2), 'b': _fs(T4)}
    # A reader without own answers (a site admin who did not join) gets the most even pair.
    assert theirs['answerPairs']['default'] == {'a': _fs(T1), 'b': _fs(T2)}
    assert _choices_of(theirs) == NO_CHOICES
    # The tables themselves are the same for both: aggregate only.
    assert mine['answerPairs']['pairs'] == theirs['answerPairs']['pairs']


def test_below_25_participants_the_pairs_are_absent_and_not_read(
    auth_client, conversation, participant, polis,
):
    _report_phase(conversation)
    _join(participant, conversation)
    _crowd_of_25(polis, _subject(participant, conversation),
                 crowd=((9, CROWD_B[0][1]), *CROWD_B[1:]))     # 23 others: N = 24

    data = auth_client.get(URL).get_json()['data']

    assert data['participation']['informedRound'] == {'lower': 20, 'upper': 24}
    assert 'answerPairs' not in data
    assert '_ANSWER_PAIR_COUNTS_SQL' not in polis.names()
    # The support line's figures and the own answers are still there.
    assert _choices_of(data)[T2] == 'disagree'


@pytest.mark.parametrize('viewer', ['signed_out', 'signed_in_not_joined', 'moderator'])
def test_the_public_report_has_no_pairs(app, conversation, participant, polis, viewer):
    _closed(conversation)
    _crowd_of_25(polis, 'someone-else')
    if viewer == 'moderator':
        db.session.add(AdminRole(participant_id=participant.id,
                                 conversation_id=conversation.id, role='moderator'))
        db.session.commit()
    browser = app.test_client()
    if viewer != 'signed_out':
        login(browser, participant.mw_username)

    response = browser.get(URL)

    assert response.status_code == 200
    assert 'answerPairs' not in response.get_json()['data']
    assert '_ANSWER_PAIR_COUNTS_SQL' not in polis.names()


def test_an_organizer_who_did_not_join_gets_the_pairs_without_own_answers(
    auth_client, conversation, participant, polis,
):
    _closed(conversation)
    db.session.add(AdminRole(participant_id=participant.id,
                             conversation_id=conversation.id, role='organizer'))
    db.session.commit()
    _crowd_of_25(polis, _subject(participant, conversation))

    data = auth_client.get(URL).get_json()['data']

    assert _pair(data, T2, T4)['quadrants']['counts'] == [[10, 5], [9, 1]]
    assert _choices_of(data) == NO_CHOICES
    assert data['dataAvailability']['personalLens'] is False
    assert '_OWN_VOTES_BY_SUBJECT_SQL' not in polis.names()


def test_the_site_admin_preview_has_no_pairs(admin_client, conversation, polis):
    _report_phase(conversation)
    _crowd_of_25(polis, 'someone-else')

    response = admin_client.get(
        f'/api/v1/admin/conversations/{conversation.id}/report-preview')

    assert response.status_code == 200
    assert 'answerPairs' not in response.get_json()['data']
    assert '_ANSWER_PAIR_COUNTS_SQL' not in polis.names()


@pytest.mark.parametrize('failure', [
    psycopg2.extensions.QueryCanceledError('canceling statement due to statement timeout'),
    psycopg2.OperationalError('connection lost'),
])
def test_a_failed_or_slow_pair_read_costs_that_view_only_and_is_retried_after_a_pause(
    app, auth_client, conversation, participant, polis, failure, monkeypatch,
):
    monkeypatch.setattr(app_module, '_PHASE6_AGG_TTL', 30.0)
    cache = {}
    monkeypatch.setattr(app_module, '_phase6_agg_cache', cache)
    _report_phase(conversation)
    _join(participant, conversation)
    other, other_client = _other_participant(app, conversation)
    _crowd_of_25(polis, _subject(participant, conversation))
    polis.fail['_ANSWER_PAIR_COUNTS_SQL'] = failure

    response = auth_client.get(URL)

    assert response.status_code == 200
    data = response.get_json()['data']
    assert 'answerPairs' not in data
    assert _choices_of(data)[T2] == 'disagree'
    assert data['statements'][0]['informed']['percentages'] is not None
    # The failure is not served as a result from the aggregate cache ...
    assert not [key for key in cache if 'answer-pairs' in key]
    # ... but for a short time nobody waits for the same read again, whoever asks.
    del polis.fail['_ANSWER_PAIR_COUNTS_SQL']
    g.pop('participant', None)
    assert 'answerPairs' not in other_client.get(URL).get_json()['data']
    g.pop('participant', None)
    assert 'answerPairs' not in auth_client.get(URL).get_json()['data']
    assert polis.names().count('_ANSWER_PAIR_COUNTS_SQL') == 1
    # What is remembered names the consultation's round and statements, no viewer.
    remembered = repr(app_module._answer_read_failures)
    assert remembered != '{}'
    for account in (participant, other):
        assert _subject(account, conversation) not in remembered
    # After the pause the next request reads again.
    for key in app_module._answer_read_failures:
        app_module._answer_read_failures[key] = 0.0
    g.pop('participant', None)
    assert 'answerPairs' in auth_client.get(URL).get_json()['data']
    assert polis.names().count('_ANSWER_PAIR_COUNTS_SQL') == 2


def test_a_failed_own_read_is_not_remembered_anywhere_shared(
    auth_client, conversation, participant, polis, monkeypatch,
):
    monkeypatch.setattr(app_module, '_PHASE6_AGG_TTL', 30.0)
    cache = {}
    monkeypatch.setattr(app_module, '_phase6_agg_cache', cache)
    _report_phase(conversation)
    _join(participant, conversation)
    _crowd_of_25(polis, _subject(participant, conversation))
    polis.fail['_OWN_VOTES_BY_SUBJECT_SQL'] = psycopg2.OperationalError('connection lost')

    assert _choices_of(auth_client.get(URL).get_json()['data']) == NO_CHOICES
    assert app_module._answer_read_failures == {}
    assert _subject(participant, conversation) not in repr(cache)
    # The next request simply reads the own answers again.
    del polis.fail['_OWN_VOTES_BY_SUBJECT_SQL']
    assert _choices_of(auth_client.get(URL).get_json()['data'])[T2] == 'disagree'


def test_a_failed_change_read_is_remembered_for_a_short_time_too(
    auth_client, conversation, participant, polis,
):
    _closed(conversation)
    _join(participant, conversation)
    _both_rounds(polis, _subject(participant, conversation))
    polis.fail['_ANSWER_CHANGE_COUNTS_SQL'] = psycopg2.extensions.QueryCanceledError('timeout')

    assert 'answerChanges' not in auth_client.get(URL).get_json()['data']
    del polis.fail['_ANSWER_CHANGE_COUNTS_SQL']
    assert 'answerChanges' not in auth_client.get(URL).get_json()['data']
    assert polis.names().count('_ANSWER_CHANGE_COUNTS_SQL') == 1
    # A phase change or close drops what is remembered with the cached aggregates.
    app_module._invalidate_phase6_results_cache(conversation)
    assert 'answerChanges' in auth_client.get(URL).get_json()['data']


def test_a_pair_few_people_answered_is_withheld_as_a_whole(
    auth_client, conversation, participant, polis,
):
    _closed(conversation)
    _join(participant, conversation)
    polis.give(_subject(participant, conversation), EXPLORE,
               {400 + index: PASS for index in range(10)})
    # 25 people answered T1 and T2; only 9 of them also answered T3.
    polis.crowd(INFORMED, {T1: AGREE, T2: DISAGREE}, 16)
    polis.crowd(INFORMED, {T1: AGREE, T2: AGREE, T3: AGREE}, 9)

    data = auth_client.get(URL).get_json()['data']

    assert _pair(data, T1, T2)['grid']['base'] == 25
    assert _pair(data, T1, T3) == {
        'a': _fs(T1), 'b': _fs(T3), 'grid': BELOW_FLOOR, 'quadrants': BELOW_FLOOR,
    }


def test_the_pair_tables_keep_their_direction_whatever_the_statement_ids():
    from services.answer_views import build_answer_pairs

    # The first featured statement has the higher Polis id; 7 people agreed with it and
    # disagreed with the other, 5 the other way round.
    counts = {(50, 60): {(DISAGREE, AGREE): 7, (AGREE, DISAGREE): 5}}
    view = build_answer_pairs(counts, [(1, 60), (2, 50)], answered=set(), exact=True, floor=10)

    assert view['pairs'][0]['a'] == 1
    assert view['pairs'][0]['quadrants']['counts'] == [[0, 7], [5, 0]]
    assert view['default'] == {'a': 1, 'b': 2}


def test_the_pair_query_counts_people_and_returns_no_participant_column():
    sql = ' '.join(polis_admin._ANSWER_PAIR_COUNTS_SQL.split())
    select = sql[sql.rindex('SELECT'):sql.rindex('FROM v a')]
    assert select == 'SELECT a.tid, b.tid, a.vote, b.vote, COUNT(*) '
    assert 'GROUP BY a.tid, b.tid, a.vote, b.vote' in sql
    assert 'b.pid = a.pid AND b.tid > a.tid' in sql
    assert 'votes_latest_unique' in sql and 'NOT (v.pid = ANY(%s))' in sql


# ── View C: kept or changed between Explore and the informed round ────────────

# Explore answers of the same crowd, statement for statement (E1 is T1, and so on).
MINE_EXPLORE = {E2: AGREE, E3: PASS, E4: AGREE}


def _both_rounds(polis, subject, returning=24):
    """25 people in the informed round (CROWD_B and the viewer); ``returning`` of the
    crowd, and the viewer, also answered in Explore. In Explore everyone in the crowd
    agreed with every statement, except that the last five disagreed with the second."""
    _crowd_of_25(polis, subject)
    crowd = [name for name in polis.people if name != subject][:returning]
    for name in crowd:
        polis.give(name, EXPLORE, {E1: AGREE, E2: AGREE, E3: AGREE, E4: AGREE})
    if returning == 24:
        for name in crowd[-5:]:
            polis.give(name, EXPLORE, {E2: DISAGREE})
    polis.give(subject, EXPLORE, MINE_EXPLORE)


def _change(data, tid):
    return next({key: value for key, value in item.items() if key != 'featuredStatementId'}
                for item in data['answerChanges'] if item['featuredStatementId'] == _fs(tid))


def _delta(data, tid):
    return next(row['personalDelta'] for row in data['statements']
                if row['featuredStatementId'] == _fs(tid))


def test_a_ban_keeps_both_rounds_in_the_tallies_and_changes(
    app, auth_client, conversation, participant, polis,
):
    from db import ConversationBan

    _closed(conversation)
    _join(participant, conversation)
    banned, _ = _other_participant(app, conversation)
    # Only this participant passed in both rounds. Removing them from either
    # round would change the totals as well as that unique cell.
    _both_rounds(polis, _subject(banned, conversation))
    db.session.add(ConversationBan(conversation_id=conversation.id, participant_id=banned.id))
    db.session.commit()

    data = auth_client.get(URL).get_json()['data']
    assert data['moderation']['excludedParticipants'] == 0
    assert data['participation'] == {'initialRound': 25, 'informedRound': 25, 'matchedRounds': 25}
    row = next(item for item in data['statements'] if item['featuredStatementId'] == _fs(T3))
    assert row['initial']['counts']['pass'] == 1
    assert row['informed']['counts']['pass'] == 2
    assert _change(data, T3)['counts'][1][1] == 1


def test_the_final_report_shows_who_kept_and_who_changed_with_the_own_cell(
    auth_client, conversation, participant, polis,
):
    _closed(conversation)
    _join(participant, conversation)
    _both_rounds(polis, _subject(participant, conversation))

    data = auth_client.get(URL).get_json()['data']

    assert data['participation']['matchedRounds'] == 25
    # Rows: the Explore answer (agree, pass, disagree); columns: the informed answer.
    # T2: of 20 who agreed in Explore (the viewer among them), 11 still agree and 9 now
    # disagree; of 5 who disagreed in Explore, 4 now agree and 1 still disagrees. Every
    # cell is exact: "fewer than 5" for a small move is the page's display choice
    # (owner, 2026-12-20), not a number the server holds back.
    assert _change(data, T2) == {
        'belowFloor': False, 'counts': [[11, 0, 9], [0, 0, 0], [4, 0, 1]],
    }
    # T3: the viewer alone passed in Explore and kept it; one person moved to pass.
    assert _change(data, T3)['counts'] == [[15, 1, 8], [0, 1, 0], [0, 0, 0]]
    # Only people who answered the statement in both rounds: the viewer skipped T1.
    assert sum(map(sum, _change(data, T1)['counts'])) == 24
    # The viewer's own cell, from their own two answers; none where one is missing.
    assert _delta(data, T2) == {'initial': 'agree', 'informed': 'disagree', 'changed': True}
    assert _delta(data, T3) == {'initial': 'pass', 'informed': 'pass', 'changed': False}
    assert _delta(data, T1) is None
    explore_reads = [params for name, params in polis.calls
                     if name == '_OWN_VOTES_BY_SUBJECT_SQL' and params[0] == EXPLORE]
    assert [params[1] for params in explore_reads] == [_subject(participant, conversation)]


def test_before_close_there_is_no_change_table_and_no_own_explore_answer(
    auth_client, conversation, participant, polis,
):
    _report_phase(conversation)
    _join(participant, conversation)
    _both_rounds(polis, _subject(participant, conversation))

    data = auth_client.get(URL).get_json()['data']

    assert 'answerPairs' in data
    assert 'answerChanges' not in data
    assert all(row['personalDelta'] is None for row in data['statements'])
    assert '_ANSWER_CHANGE_COUNTS_SQL' not in polis.names()
    assert not [params for name, params in polis.calls
                if name == '_OWN_VOTES_BY_SUBJECT_SQL' and params[0] == EXPLORE]


def test_the_flows_need_no_25_people_only_10_per_statement(
    auth_client, conversation, participant, polis,
):
    _closed(conversation)
    _join(participant, conversation)
    _both_rounds(polis, _subject(participant, conversation), returning=8)   # 9 in both

    data = auth_client.get(URL).get_json()['data']

    assert data['participation']['matchedRounds'] == 9
    # T2 and T3: the 8 who came back and the viewer, 9 people: not enough information.
    assert _change(data, T2) == _change(data, T3) == {'belowFloor': True, 'counts': None}
    assert _delta(data, T2) == {'initial': 'agree', 'informed': 'disagree', 'changed': True}

    polis.crowd(INFORMED, {T2: AGREE}, 1)
    polis.give(list(polis.people)[-1], EXPLORE, {E2: AGREE})
    app_module._invalidate_phase6_results_cache(conversation)
    data = auth_client.get(URL).get_json()['data']
    # Ten people in both rounds on T2: its flow is shown, T3 still is not.
    assert _change(data, T2)['belowFloor'] is False
    assert _change(data, T3)['belowFloor'] is True


@pytest.mark.parametrize('viewer', ['signed_out', 'signed_in_not_joined', 'moderator'])
def test_every_reader_of_the_final_report_gets_the_flows_and_only_their_own_answers(
    app, auth_client, conversation, participant, polis, viewer, monkeypatch,
):
    monkeypatch.setattr(app_module, '_PHASE6_AGG_TTL', 30.0)
    monkeypatch.setattr(app_module, '_phase6_agg_cache', {})
    _closed(conversation)
    _join(participant, conversation)
    _both_rounds(polis, _subject(participant, conversation))
    # A participant reads the report first, so whatever is cached was built for them.
    mine = auth_client.get(URL).get_json()['data']
    g.pop('participant', None)
    assert _delta(mine, T2) == {'initial': 'agree', 'informed': 'disagree', 'changed': True}
    # A signed-in reader who did not join this consultation.
    other = Participant(mw_user_id=88888, mw_username='other88888',
                        xid=hashlib.sha256(b'88888').hexdigest())
    db.session.add(other)
    db.session.commit()
    if viewer == 'moderator':
        db.session.add(AdminRole(participant_id=other.id,
                                 conversation_id=conversation.id, role='moderator'))
        db.session.commit()
    browser = app.test_client()
    if viewer != 'signed_out':
        login(browser, other.mw_username)

    response = browser.get(URL)

    assert response.status_code == 200
    assert response.headers['Cache-Control'] == 'no-store'
    data = response.get_json()['data']
    assert data['answerChanges'] == mine['answerChanges']
    assert _change(data, T2)['counts'] == [[11, 0, 9], [0, 0, 0], [4, 0, 1]]
    # Nobody else's answers: no own line, and no own read for a reader who did not join.
    assert all(row['personalDelta'] is None for row in data['statements'])
    assert polis.names().count('_ANSWER_CHANGE_COUNTS_SQL') == 1


def test_an_organizer_who_did_not_join_gets_the_change_table_without_an_own_cell(
    auth_client, conversation, participant, polis,
):
    _closed(conversation)
    db.session.add(AdminRole(participant_id=participant.id,
                             conversation_id=conversation.id, role='organizer'))
    db.session.commit()
    _both_rounds(polis, _subject(participant, conversation))

    data = auth_client.get(URL).get_json()['data']

    assert _change(data, T2)['counts'] == [[11, 0, 9], [0, 0, 0], [4, 0, 1]]
    assert all(row['personalDelta'] is None for row in data['statements'])
    assert '_OWN_VOTES_BY_SUBJECT_SQL' not in polis.names()


def test_two_participants_get_the_same_change_table_and_each_their_own_cell(
    app, auth_client, conversation, participant, polis, monkeypatch,
):
    monkeypatch.setattr(app_module, '_PHASE6_AGG_TTL', 30.0)
    cache = {}
    monkeypatch.setattr(app_module, '_phase6_agg_cache', cache)
    _closed(conversation)
    _join(participant, conversation)
    other, other_client = _other_participant(app, conversation)
    _both_rounds(polis, _subject(participant, conversation))
    polis.give(_subject(other, conversation), INFORMED, {T2: AGREE})
    # Two answers and eight passes: the other participant also gave ten responses.
    polis.give(_subject(other, conversation), EXPLORE,
               {E2: DISAGREE, **{400 + index: PASS for index in range(8)}})

    mine = auth_client.get(URL).get_json()['data']
    g.pop('participant', None)
    theirs = other_client.get(URL).get_json()['data']
    g.pop('participant', None)
    again = auth_client.get(URL).get_json()['data']

    assert mine['answerChanges'] == theirs['answerChanges'] == again['answerChanges']
    assert _delta(mine, T2) == _delta(again, T2) == {
        'initial': 'agree', 'informed': 'disagree', 'changed': True}
    assert _delta(theirs, T2) == {'initial': 'disagree', 'informed': 'agree', 'changed': True}
    assert _delta(theirs, T3) is None
    # The change counts were read once and shared; no viewer's answers are in the cache.
    assert polis.names().count('_ANSWER_CHANGE_COUNTS_SQL') == 1
    assert _own_keys(cache) == []
    for subject in (_subject(participant, conversation), _subject(other, conversation)):
        assert subject not in repr(cache)


@pytest.mark.parametrize('query', ['_ANSWER_CHANGE_COUNTS_SQL', '_OWN_VOTES_BY_SUBJECT_SQL'])
def test_a_failed_change_read_or_own_read_never_breaks_the_report(
    auth_client, conversation, participant, polis, query,
):
    _closed(conversation)
    _join(participant, conversation)
    _both_rounds(polis, _subject(participant, conversation))
    polis.fail[query] = psycopg2.extensions.QueryCanceledError('statement timeout')

    response = auth_client.get(URL)

    assert response.status_code == 200
    data = response.get_json()['data']
    assert all(row['personalDelta'] is None for row in data['statements'])
    assert all(row['informed']['percentages'] for row in data['statements'])
    if query == '_ANSWER_CHANGE_COUNTS_SQL':
        assert 'answerChanges' not in data
        assert _choices_of(data)[T2] == 'disagree'
    else:
        # The flow needs no own read: it is there, without an own line.
        assert _change(data, T2)['belowFloor'] is False
        assert _choices_of(data) == NO_CHOICES


def test_a_failed_own_explore_read_keeps_the_table_and_the_informed_marks(
    auth_client, conversation, participant, polis,
):
    _closed(conversation)
    _join(participant, conversation)
    _both_rounds(polis, _subject(participant, conversation))
    real = polis._OWN_VOTES_BY_SUBJECT_SQL

    def explore_fails(zinvite, subject, issuer, tids):
        if zinvite == EXPLORE:
            raise psycopg2.OperationalError('connection lost')
        return real(zinvite, subject, issuer, tids)

    polis._OWN_VOTES_BY_SUBJECT_SQL = explore_fails

    data = auth_client.get(URL).get_json()['data']

    assert _change(data, T2)['belowFloor'] is False
    assert _choices_of(data)[T2] == 'disagree'
    assert all(row['personalDelta'] is None for row in data['statements'])


def test_a_statement_few_people_answered_in_both_rounds_is_withheld_as_a_whole():
    from services.answer_views import build_answer_changes

    view = build_answer_changes(
        {60: {(AGREE, AGREE): 6, (AGREE, DISAGREE): 3}, 61: {(DISAGREE, AGREE): 10}},
        [(1, 60), (2, 61), (3, 62)], floor=10,
    )

    assert view[0] == {'featuredStatementId': 1, 'belowFloor': True, 'counts': None}
    # Rows are the Explore answer: ten people went from disagree to agree.
    assert view[1]['counts'] == [[0, 0, 0], [0, 0, 0], [10, 0, 0]]
    assert view[2] == {'featuredStatementId': 3, 'belowFloor': True, 'counts': None}


def test_the_change_query_matches_people_by_uid_and_returns_only_counts():
    sql = ' '.join(polis_admin._ANSWER_CHANGE_COUNTS_SQL.split())
    assert 'SELECT statements.p6_tid, v2.vote, v6.vote, COUNT(*) FROM rounds' in sql
    assert 'p6.uid = p2.uid' in sql
    assert 'GROUP BY statements.p6_tid, v2.vote, v6.vote' in sql
    assert 'v2.tid = statements.p2_tid' in sql and 'v6.tid = statements.p6_tid' in sql
    assert 'NOT (p2.pid = ANY(%s))' in sql and 'NOT (p6.pid = ANY(%s))' in sql


# ── The second lock: the report itself drops a table its reader may not have ──

@pytest.mark.parametrize('closed, full_view, preview, pairs, changes', [
    (True, True, False, True, True),      # the full report after close
    (False, True, False, True, False),    # a participant before close
    (True, False, False, False, True),    # the public report: the flows, no pair table
    (True, True, True, False, False),     # a site admin's preview
    (False, True, True, False, False),
])
def test_the_report_drops_the_tables_its_reader_may_not_have(
    conversation, closed, full_view, preview, pairs, changes,
):
    from services.results_report import build_results_report

    if closed:
        conversation.active = False
        conversation.closed_at = datetime.now(timezone.utc)
        db.session.commit()
    marked = {
        'statements': [{
            'fs_id': 8, 'statement_id': 108, 'text': 'A statement', 'p2': None,
            'p6': {'n_agree': 14, 'n_pass': 4, 'n_disagree': 2, 'n_voters': 20},
            'my_p2_vote': DISAGREE, 'my_p6_vote': AGREE,
        }],
        'p6_participants': 30, 'pg_available': True, 'personal_lens_available': True,
    }
    # A preview gets a participation here on purpose: it must drop the marks regardless.
    participation = Participation(pseudonym='otter') if full_view else None

    data = build_results_report(
        conversation=conversation, phase6_results=marked,
        output_context={'phase': 'p', 'status': 'final', 'method': 'm'},
        participation=participation, reveal_state=None, self_link='/s',
        conversation_link='/c', about_link='/a', identity_reveal_link=None,
        full_view=full_view, phases=[], preview=preview,
        answer_pairs={'pairs': [], 'default': None},
        answer_changes=[{'featuredStatementId': 8, 'table': {}}],
    )

    assert ('answerPairs' in data) is pairs
    assert ('answerChanges' in data) is changes
    # The own Explore answer travels only with the flows, and only to someone who joined.
    assert (data['statements'][0]['personalDelta'] is not None) is (changes and full_view)
    assert (data['statements'][0]['viewerChoice'] is not None) is (full_view and not preview)


# ── A table is shown whole or withheld whole ─────────────────────────────────

def _expected_tables(grid, floor=10):
    """What may be shown of a three by three table of counts, worked out independently."""
    base = sum(sum(row) for row in grid)
    quadrant_base = grid[0][0] + grid[0][2] + grid[2][0] + grid[2][2]
    return {
        'grid': 'floor' if base < floor else 'shown',
        'quadrants': 'floor' if quadrant_base < floor else 'shown',
    }


def _state(table):
    if table['belowFloor']:
        assert (table['base'], table['percentages'], table['counts']) == (None, None, None)
        return 'floor'
    assert table['base'] is not None and table['percentages'] is not None
    return 'shown'


def test_every_small_table_is_shown_whole_or_withheld_whole():
    """Three by three tables with cells of 0, 1, 4, 5 or 12, in both views."""
    from itertools import product

    from services.answer_views import build_answer_changes, build_answer_pairs

    raw = (AGREE, PASS, DISAGREE)       # the tables' order: agree, pass, disagree
    seen = set()
    for cells in product((0, 1, 4, 5, 12), repeat=9):
        if cells[1] > 1 or cells[3] > 1 or cells[5] > 4 or cells[7] > 4:
            continue                    # a slice of the 5^9 tables; every state still occurs
        grid = [list(cells[0:3]), list(cells[3:6]), list(cells[6:9])]
        counts = {(raw[r], raw[c]): grid[r][c] for r in range(3) for c in range(3)}
        expected = _expected_tables(grid)

        pairs = build_answer_pairs({(50, 60): counts}, [(1, 50), (2, 60)],
                                   answered=set(), exact=True, floor=10)
        pair = pairs['pairs'][0]
        assert {'grid': _state(pair['grid']), 'quadrants': _state(pair['quadrants'])} == expected
        if expected['grid'] == 'shown':
            # Whole: every cell as counted, whatever its row and column hold.
            assert pair['grid']['counts'] == grid
        # The view opens only on a pair whose two by two table is shown.
        assert (pairs['default'] is not None) is (expected['quadrants'] == 'shown')

        # The flow: withheld whole below the floor; otherwise every cell exact, a move of
        # 1 to 4 people included ("fewer than 5" is the page's display choice, 2026-12-20).
        change = build_answer_changes({60: counts}, [(1, 60)], floor=10)[0]
        if expected['grid'] == 'floor':
            assert change == {'featuredStatementId': 1, 'belowFloor': True, 'counts': None}
        else:
            assert change['belowFloor'] is False
            assert change['counts'] == grid
            assert all(1 <= grid[r][c] <= 4 for r in range(3) for c in range(3)
                       if change['counts'][r][c] is None)
        seen.add((expected['grid'], expected['quadrants']))

    assert seen == {('floor', 'floor'), ('shown', 'floor'), ('shown', 'shown')}


def test_the_view_never_opens_on_a_withheld_pair():
    from services.answer_views import build_answer_pairs

    even = {(AGREE, AGREE): 2, (AGREE, DISAGREE): 2, (DISAGREE, AGREE): 2,
            (DISAGREE, DISAGREE): 2}                         # eight people: below the floor
    uneven = {(AGREE, AGREE): 20, (AGREE, DISAGREE): 5, (DISAGREE, AGREE): 5,
              (DISAGREE, DISAGREE): 5}
    view = build_answer_pairs(
        {(50, 60): even, (50, 70): uneven, (60, 70): even},
        [(1, 50), (2, 60), (3, 70)], answered={1, 2}, exact=True, floor=10,
    )

    # The viewer answered 1 and 2, and that pair is the most even, but it is withheld.
    assert _state(view['pairs'][0]['quadrants']) == 'floor'
    assert view['default'] == {'a': 1, 'b': 3}

    nothing = build_answer_pairs({(50, 60): even}, [(1, 50), (2, 60)],
                                 answered=set(), exact=True, floor=10)
    assert nothing['default'] is None


# ── A viewer the report leaves out gets no marks ─────────────────────────────

def test_while_the_report_leaves_a_participant_out_nobody_gets_own_marks(
    auth_client, conversation, participant, polis,
):
    _closed(conversation)
    _join(participant, conversation)
    subject = _subject(participant, conversation)
    _both_rounds(polis, subject)
    polis.crowd(INFORMED, EVERYONE, 3)      # so that 25 remain without the viewer
    # The report was published without this viewer: their informed-round pid is excluded.
    conversation.report_filter_snapshot = {
        'excluded_tids': [], 'excluded_pids': [polis._pid(subject)],
    }
    db.session.commit()

    response = auth_client.get(URL)
    assert response.status_code == 503
    assert 'data' not in response.get_json()
    assert '_OWN_VOTES_BY_SUBJECT_SQL' not in polis.names()


# ── A participant's own minimum for the answer tables (B3-P30) ───────────────

@pytest.mark.parametrize('stage', [_report_phase, _closed])
@pytest.mark.parametrize('explore, shown', [(6, False), (7, True)])
def test_a_participant_sees_the_tables_only_after_ten_responses_of_their_own(
    auth_client, conversation, participant, polis, stage, explore, shown,
):
    """Every response counts, passes included, over both rounds: MINE_B's three informed
    answers and MINE_EXPLORE's three Explore answers, plus passes on other statements."""
    stage(conversation)
    _join(participant, conversation)
    subject = _subject(participant, conversation)
    _both_rounds(polis, subject)
    polis.people[subject][EXPLORE] = {
        **MINE_EXPLORE, **{400 + index: PASS for index in range(explore - 3)},
    }
    # Nine responses in all, or ten.
    assert polis._OWN_RESPONSE_COUNT_SQL([EXPLORE, INFORMED], subject, 'wiki-polis') == [
        (explore + 3,)]

    data = auth_client.get(URL).get_json()['data']

    assert ('answerPairs' in data) is shown
    # The flows are not held to it (#728): every reader of the final report gets them.
    assert ('answerChanges' in data) is (stage is _closed)
    # The rest of the personal view does not depend on it.
    assert _choices_of(data)[T2] == 'disagree'
    assert all(row['informed']['percentages'] for row in data['statements'])
    if not shown:
        # Below the minimum the pair table is not even read.
        assert '_ANSWER_PAIR_COUNTS_SQL' not in polis.names()
    # The count is read once, by the viewer's own subject, over both rounds.
    count_reads = [params for name, params in polis.calls if name == '_OWN_RESPONSE_COUNT_SQL']
    assert count_reads == [([EXPLORE, INFORMED], subject, 'wiki-polis')]


def test_a_failed_own_count_read_leaves_the_tables_out_and_nothing_else(
    auth_client, conversation, participant, polis, caplog,
):
    _closed(conversation)
    _join(participant, conversation)
    subject = _subject(participant, conversation)
    _both_rounds(polis, subject)
    polis.fail['_OWN_RESPONSE_COUNT_SQL'] = psycopg2.OperationalError(f'subject {subject}')

    with caplog.at_level(logging.DEBUG):
        data = auth_client.get(URL).get_json()['data']

    assert 'answerPairs' not in data and 'answerChanges' in data
    assert _choices_of(data)[T2] == 'disagree'
    assert not any(subject in record.getMessage() for record in caplog.records)


def test_without_a_bound_subject_a_participant_gets_no_tables(
    app, auth_client, conversation, participant, polis,
):
    app.config['PARTICIAPI_SUB_SECRET'] = ''
    _closed(conversation)
    _join(participant, conversation)
    _both_rounds(polis, _subject(participant, conversation, 'test-secret'))

    data = auth_client.get(URL).get_json()['data']

    assert 'answerPairs' not in data and 'answerChanges' in data
    assert all(row['personalDelta'] is None for row in data['statements'])
    assert '_OWN_RESPONSE_COUNT_SQL' not in polis.names()


def test_the_own_count_is_kept_nowhere(
    app, auth_client, conversation, participant, polis, caplog, monkeypatch,
):
    """Read for the request: not in the session, a log record, the shared cache or the
    remembered failures. The count here, 16, is searched for as a whole number in the
    session and the cache; log records hold timings, so there only names are searched."""
    monkeypatch.setattr(app_module, '_PHASE6_AGG_TTL', 30.0)
    cache = {}
    monkeypatch.setattr(app_module, '_phase6_agg_cache', cache)
    _closed(conversation)
    _join(participant, conversation)
    subject = _subject(participant, conversation)
    _both_rounds(polis, subject)
    polis.give(subject, EXPLORE, {500 + index: PASS for index in range(3)})
    assert polis._OWN_RESPONSE_COUNT_SQL([EXPLORE, INFORMED], subject, 'wiki-polis') == [(16,)]

    with caplog.at_level(logging.DEBUG):
        data = auth_client.get(URL).get_json()['data']

    assert 'answerPairs' in data
    count = re.compile(r'(?<![\d.])16(?![\d.])|own_response|response_count')
    with auth_client.session_transaction() as stored:
        assert count.findall(repr(dict(stored))) == []
    for record in caplog.records:
        assert re.findall(r'own_response|response_count', record.getMessage()) == []
        assert subject not in record.getMessage()
    assert subject not in repr(cache) and count.findall(repr(list(cache))) == []
    assert subject not in repr(app_module._answer_read_failures)


@pytest.mark.parametrize('role', ['organizer', 'site_admin'])
def test_a_reader_who_did_not_join_sees_the_tables_after_close_without_a_count(
    app, conversation, participant, admin_participant, polis, role,
):
    _closed(conversation)
    account = admin_participant if role == 'site_admin' else participant
    if role == 'organizer':
        db.session.add(AdminRole(participant_id=participant.id,
                                 conversation_id=conversation.id, role='organizer'))
        db.session.commit()
    _both_rounds(polis, 'someone-else')
    browser = app.test_client()
    login(browser, account.mw_username)

    data = browser.get(URL).get_json()['data']

    assert 'answerPairs' in data and 'answerChanges' in data
    assert _choices_of(data) == NO_CHOICES
    assert all(row['personalDelta'] is None for row in data['statements'])
    assert '_OWN_RESPONSE_COUNT_SQL' not in polis.names()
    assert '_OWN_VOTES_BY_SUBJECT_SQL' not in polis.names()


def test_the_own_count_query_counts_one_subject_over_the_given_rounds_and_returns_a_count():
    sql = ' '.join(polis_admin._OWN_RESPONSE_COUNT_SQL.split())
    assert sql.startswith(
        'WITH z AS (SELECT zid FROM zinvites WHERE zinvite = ANY(%s)) SELECT COUNT(*) FROM z ')
    # Every statement answered counts once, passes included: no filter on the vote.
    assert 'votes_latest_unique' in sql and 'vote !=' not in sql and 'vote <>' not in sql
    assert 'pu.subject = %s' in sql
    client = polis_admin.PolisServerClient('', '', '', db_url='postgresql://polis')
    assert client.get_own_response_count([EXPLORE, INFORMED], None) is None
    assert client.get_own_response_count([EXPLORE, 'not a zinvite!'], 'someone') is None
    with patch.object(client, '_pg_query', return_value=[(12,)]) as query:
        assert client.get_own_response_count([EXPLORE, None], 'someone') == 12
    assert query.call_args.args[1] == ([EXPLORE], 'someone', 'wiki-polis')
    assert query.call_args.kwargs['log_error_text'] is False
    with patch.object(client, '_pg_query', return_value=None):
        assert client.get_own_response_count([EXPLORE], 'someone') is None
