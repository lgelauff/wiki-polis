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
    traces = re.compile(rf'{T1}|{T2}|{T3}|viewerChoice|my_p6_vote|disagree')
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
    traces = re.compile(rf'{T1}|{T2}|{T3}|viewerChoice|my_p6_vote|disagree')
    for record in caplog.records:
        assert traces.findall(record.getMessage()) == []
        assert traces.findall(repr({key: value for key, value in vars(record).items()
                                    if key != 'exc_info'})) == []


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
            'fs_id': 8, 'text': 'A statement',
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
    assert data['statements'][0]['informed']['percentages']['agree'] == 100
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
