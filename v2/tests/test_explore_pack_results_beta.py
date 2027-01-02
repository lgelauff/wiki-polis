"""Results of each pack during Explore (#505, Settings > Beta): the setting, the pause,
the live results and the lock on the answers they cover. Synthetic data only."""

import logging
import sqlite3
from unittest.mock import patch

import pytest
from flask import g

from db import AuditEvent, Conversation, StatementPassSignal, db
from polis_admin import PolisServerClient
from services import explore_packs
from services.admin_catalog import duplicate_fields
from services.explore import ExploreGateway
from tests.conftest import login
from tests.test_arguments_beta import _person, _staff
from tests.test_explore_api import _join

PATH = '/api/v1/conversations/test-conv'
PACKS = f'{PATH}/explore/packs'
RESULTS = {'number': 1, 'compare': True}


# ── The setting ──────────────────────────────────────────────────────────────

def _url(conversation):
    return f'/api/v1/admin/conversations/{conversation.id}/beta-features/explore_packs'


def _feature(client, conversation):
    g.pop('participant', None)
    data = client.get(f'/api/v1/admin/conversations/{conversation.id}/settings').json['data']
    return next(row for row in data['betaFeatures'] if row['key'] == 'explore_packs')


@pytest.mark.parametrize('role, status', [('organizer', 200), ('site admin', 200), ('moderator', 403)])
def test_who_may_switch_it(client, conversation, admin_participant, role, status):
    login(client, 'adminuser' if role == 'site admin' else _staff(conversation, role, 1).mw_username)
    assert _feature(client, conversation) == {
        'key': 'explore_packs', 'enabled': False, 'changeable': True}
    assert client.put(_url(conversation), json={'enabled': True}).status_code == status
    assert _feature(client, conversation)['enabled'] is (status == 200)
    db.session.expire_all()
    # The other settings in the same column stay, also after switching off.
    assert db.session.get(Conversation, conversation.id).argument_vote_data['K'] == 2
    if status == 200:
        client.put(_url(conversation), json={'enabled': False})
        db.session.expire_all()
        assert db.session.get(Conversation, conversation.id).argument_vote_data == {'K': 2}
        assert [event.detail for event in AuditEvent.query.filter_by(
            operation='conversation.beta_feature.set')] == [
                {'feature': 'explore_packs', 'enabled': True},
                {'feature': 'explore_packs', 'enabled': False}]


def _closed(conversation):
    conversation.active = False
    conversation.closed_at = conversation.created_at


def _explore_ran_and_the_round_went_back(conversation):
    db.session.add_all([AuditEvent(operation='phase.set', outcome='ok',
                                   conversation_id=conversation.id, detail={'active_keys': keys})
                        for keys in (['submission'], [])])


@pytest.mark.parametrize('start', [
    lambda conv: setattr(conv, 'phase_submission', True),
    lambda conv: setattr(conv, 'phase_personal_results', True),
    lambda conv: setattr(conv, 'phase_public_results', True),
    _closed, _explore_ran_and_the_round_went_back,
])
def test_it_is_fixed_once_explore_has_started(admin_client, conversation, start):
    start(conversation)
    db.session.commit()
    response = admin_client.put(_url(conversation), json={'enabled': True})
    assert (response.status_code, response.json['error']['code']) == (409, 'beta_feature_locked')
    assert _feature(admin_client, conversation) == {
        'key': 'explore_packs', 'enabled': False, 'changeable': False}


def test_a_duplicate_starts_with_it_off(conversation):
    explore_packs.set_shows_pack_results(conversation, True)
    fields = duplicate_fields(conversation, access_policy=conversation.access_policy)
    assert fields['argument_vote_data'] == {'K': 2}
    assert explore_packs.shows_pack_results(conversation)


# ── Taking part ──────────────────────────────────────────────────────────────

class Round:
    """One participant's round: the upstream services with a deck of ``size`` statements."""

    def __init__(self, client, polis, size):
        self.client, self.polis = client, polis
        self.deck = {str(tid): {'text': f'Statement {tid}'} for tid in range(size)}
        self.choices, self.hidden = {}, set()
        self.up = True
        polis.get_own_explore_order.side_effect = lambda *_: list(self.choices) if self.up else None
        polis.get_own_explore_pack.side_effect = self._pack
        polis.get_own_votes.side_effect = lambda _zinvite, _subject, tids: {}
        polis.get_round_vote_counts.side_effect = lambda _zinvite, tids: {
            tid: {'n_voters': 9 if tid == 0 else 12, 'n_agree': 8, 'n_disagree': 1,
                  'n_pass': 0 if tid == 0 else 3} for tid in tids} if self.up else None

    def _pack(self, _zinvite, _subject, *, offset, size):
        if not self.up:
            return None
        return [{'tid': tid, 'txt': f'Statement {tid}', 'is_meta': False, 'vote': self.choices[tid]}
                for tid in list(self.choices)[offset:offset + size] if tid not in self.hidden]

    def read(self, *_):
        return ({tid: row for tid, row in self.deck.items() if int(tid) not in self.hidden},
                {'votes': list(self.choices), 'statements': []})

    def vote(self, _zinvite, tid, value):
        self.choices[tid] = value

    def answer(self, tid, choice='agree', **body):
        return self.client.put(f'{PATH}/statements/{tid}/vote', json={'choice': choice, **body})

    def answers(self, tids):
        for tid in tids:
            response = self.answer(tid, 'pass' if tid % 2 else 'agree')
            assert response.status_code == 200 and 'pack' not in response.json['data']

    def state(self, **query):
        response = self.client.get(f'{PATH}/explore', query_string=query)
        assert response.status_code == 200, response.json
        return response.json['data']

    def open(self, number=1):
        return self.client.post(PACKS, json={'number': number, 'compare': True})


@pytest.fixture
def explore(app, auth_client, participant, conversation):
    _join(participant, conversation)
    explore_packs.set_shows_pack_results(conversation, True)
    db.session.commit()
    app.config.update(PARTICIAPI_SUB_SECRET='bound', POLIS_DATABASE_URL='configured')
    with patch('app._polis_server_client') as get_client:
        current = Round(auth_client, get_client.return_value, 23)
        with (patch.object(ExploreGateway, 'read', side_effect=current.read),
              patch.object(ExploreGateway, 'vote', side_effect=current.vote)):
            yield current


def _locks():
    return [(event.target_id, event.detail) for event in
            AuditEvent.query.filter_by(operation='explore.pack_results').order_by(AuditEvent.id)]


def test_the_pause_comes_after_ten_answers_and_lasts_until_the_next(explore):
    explore.answers(range(9))
    assert 'pack' not in explore.state()
    explore.answers([9])
    pause = {'number': 1, 'size': 10, 'next': 10, 'locked': False}
    # Read twice: a reload or another device stops at the same point.
    assert explore.state()['pack'] == explore.state()['pack'] == pause
    assert explore.open().status_code == 200
    assert explore.state()['pack'] == {**pause, 'locked': True}
    explore.answers([10])
    assert 'pack' not in explore.state()
    explore.answers(range(11, 20))
    assert explore.state()['pack'] == {'number': 2, 'size': 10, 'next': 3, 'locked': False}
    explore.answers(range(20, 23))
    assert explore.state()['pack'] == {'number': 3, 'size': 3, 'next': 0, 'locked': False}


def test_results_are_the_persons_own_pack_in_ranges(explore, participant, caplog):
    explore.answers(range(11))
    with caplog.at_level(logging.DEBUG):
        response = explore.open()
    assert response.status_code == 200 and response.cache_control.no_store
    data = response.json['data']
    assert [row['text'] for row in data['answers']] == [f'Statement {tid}' for tid in range(10)]
    assert [row['choice'] for row in data['answers']] == ['agree', 'pass'] * 5
    assert data['answers'][0]['tally'] == {'belowFloor': True, 'percentages': None, 'counts': None}
    assert data['answers'][1]['tally'] == {
        'belowFloor': False,
        'percentages': {'agree': {'lower': 60, 'upper': 70}, 'pass': {'lower': 20, 'upper': 30},
                        'disagree': {'lower': 0, 'upper': 10}},
        'counts': {'agree': None, 'pass': None, 'disagree': None,
                   'voters': {'lower': 10, 'upper': 14}},
    }
    # Only the statements this person answered are looked up.
    assert explore.polis.get_round_vote_counts.call_args.args[1] == list(range(10))
    assert _locks() == [('1', {'locked': True})]
    assert 'Statement' not in caplog.text and participant.mw_username not in caplog.text
    assert explore.open().status_code == 200
    assert len(_locks()) == 1


def test_opening_fixes_the_answers_in_that_pack_only(explore):
    explore.answers(range(11))
    assert explore.answer(3, 'disagree').status_code == 200
    explore.open()
    for tid in range(10):
        for choice in ('agree', 'pass', 'disagree'):
            response = explore.answer(tid, choice)
            assert (response.status_code, response.json['error']['code']) == (409, 'answer_locked')
    assert explore.answer(1, 'pass', passReason='confusing').status_code == 409
    assert StatementPassSignal.query.count() == 0
    assert explore.choices[3] == 1 and explore.choices[1] == 0
    assert explore.answer(10, 'disagree').status_code == 200
    rows = explore.state(includeAnswers='true')['answers']
    assert {row['statement']['id'] for row in rows if row.get('locked')} == set(range(10))


def test_going_on_without_looking_fixes_nothing(explore):
    explore.answers(range(23))
    assert explore.answer(0, 'disagree').status_code == 200
    assert explore.client.post(PACKS, json={'number': 1, 'compare': False}).status_code == 200
    assert explore.answer(0, 'agree').status_code == 200
    assert _locks() == []
    # Packs are independent: the second can be opened without the first.
    assert explore.open(2).status_code == 200
    assert explore.answer(10, 'agree').status_code == 409
    assert explore.answer(0, 'disagree').status_code == 200


def test_new_and_hidden_statements_do_not_move_a_pack(explore):
    explore.answers(range(10))
    explore.hidden = {4}
    explore.deck['99'] = {'text': 'New'}
    assert explore.state()['pack']['number'] == 1
    texts = [row['text'] for row in explore.open().json['data']['answers']]
    assert len(texts) == 9 and 'Statement 4' not in texts
    explore.answers([99, *range(10, 19)])
    assert explore.state()['pack']['number'] == 2
    # Back again: it belongs to the opened pack, and 99 does not.
    explore.hidden = set()
    assert explore.answer(4, 'disagree').status_code == 409
    assert explore.answer(99, 'disagree').status_code == 200


def test_a_pack_with_nothing_left_to_show_fixes_nothing(explore):
    explore.answers(range(10))
    explore.hidden = set(range(10))
    assert explore.open().json['data']['answers'] == []
    assert _locks() == []


def test_someone_who_had_answers_already_starts_with_the_next_full_ten(explore):
    explore.choices = {tid: -1 for tid in range(14)}
    assert 'pack' not in explore.state()
    explore.answers(range(14, 20))
    assert explore.state()['pack'] == {'number': 1, 'size': 10, 'next': 3, 'locked': False}
    explore.open()
    assert explore.answer(9, 'disagree').status_code == 200
    assert explore.answer(10, 'disagree').status_code == 409


def test_without_polis_nothing_is_fixed_and_a_fixed_answer_stays_fixed(explore):
    explore.answers(range(10))
    explore.up = False
    assert explore.open().status_code == 503
    assert _locks() == []
    explore.up = True
    # The answers can be read and the totals cannot.
    explore.polis.get_round_vote_counts.side_effect = lambda *_: None
    assert explore.open().status_code == 503
    assert _locks() == []
    assert explore.answer(0, 'disagree').status_code == 200

    explore.polis.get_round_vote_counts.side_effect = lambda *_: {}
    assert explore.open().status_code == 200
    explore.up = False
    assert explore.answer(0, 'agree').status_code == 503
    assert explore.choices[0] == 1
    explore.answers([10])  # going on does not need that check
    assert not any('locked' in row for row in explore.state(includeAnswers='true')['answers'])


def test_an_order_that_misses_answers_refuses_the_change(explore):
    explore.answers(range(10))
    explore.open()
    explore.polis.get_own_explore_order.side_effect = lambda *_: [1, 2]
    assert explore.answer(0, 'disagree').status_code == 503


def test_the_results_wait_for_a_vote_in_progress(explore):
    """Both take the participation row first, and the results read the answers after it."""
    explore.answers(range(10))
    order = []
    query_type = type(AuditEvent.query)
    original = query_type.one
    pack = explore.polis.get_own_explore_pack.side_effect

    def one(query):
        if query.statement._for_update_arg is not None:
            order.append('lock')
        return original(query)

    def read(*args, **kwargs):
        order.append('read')
        return pack(*args, **kwargs)

    explore.polis.get_own_explore_pack.side_effect = read
    with patch.object(query_type, 'one', one):
        explore.open()
    assert order[:2] == ['lock', 'read']


def test_who_cannot_open_results(explore, app, conversation):
    explore.answers(range(10))
    assert explore.open(2).status_code == 404
    g.pop('participant', None)
    with app.test_client() as signed_out:
        assert signed_out.post(PACKS, json=RESULTS).status_code == 401
    for joined, status in ((None, 409), (conversation, 404)):
        other = _person(40 if joined else 41, joined)
        with app.test_client() as client:
            login(client, other.mw_username)
            g.pop('participant', None)
            assert client.post(PACKS, json=RESULTS).status_code == status
    g.pop('participant', None)
    conversation.paused = True
    db.session.commit()
    assert explore.open().status_code == 409
    assert _locks() == []
    explore.polis.get_round_vote_counts.assert_not_called()


def test_without_the_beta_nothing_changes(explore, conversation):
    explore_packs.set_shows_pack_results(conversation, False)
    db.session.commit()
    for tid in range(10):
        response = explore.answer(tid)
    assert response.json['data']['pack'] == {'number': 1, 'size': 10, 'next': 10, 'reviewable': True}
    assert 'pack' not in explore.state()
    assert explore.open().status_code == 409
    assert explore.answer(0, 'disagree').status_code == 200


def test_the_whole_order_and_a_pack_agree():
    database = sqlite3.connect(':memory:')
    database.executescript("""
        CREATE TABLE zinvites (zinvite, zid); INSERT INTO zinvites VALUES ('abc1234567', 1);
        CREATE TABLE particiapi_users (subject, issid, uid);
        INSERT INTO particiapi_users VALUES ('mine', 4, 17);
        CREATE TABLE particiapi_issuers (issid, issuer);
        INSERT INTO particiapi_issuers VALUES (4, 'wiki-polis');
        CREATE TABLE participants (uid, zid, pid); INSERT INTO participants VALUES (17, 1, 0);
        CREATE TABLE comments (zid, tid, pid);
        INSERT INTO comments VALUES (1, 1, 0), (1, 2, 1), (1, 3, 1), (1, 0, 1);
        CREATE TABLE votes (zid, tid, pid, created, vote);
        INSERT INTO votes VALUES (1, 1, 0, 1, -1), (1, 3, 0, 2, 0), (1, 2, 0, 3, -1),
          (1, 3, 0, 5, 1), (1, 0, 0, 4, 1), (1, 0, 2, 0, 1);
    """)
    client = PolisServerClient('', '', '', 'configured')
    with patch.object(client, '_pg_query', side_effect=lambda sql, params, label, **_: (
            database.execute(sql.replace('%s', '?'), params).fetchall())):
        # Hidden or not is not asked; the automatic vote on an own statement is left out.
        assert client.get_own_explore_order('abc1234567', 'mine') == [3, 2, 0]
        assert client.get_own_explore_order('abc1234567', None) is None
    database.close()


def test_upstream_failure_while_voting_is_not_a_lock(explore):
    from services.explore import ExploreUpstreamError
    with patch.object(ExploreGateway, 'read', side_effect=ExploreUpstreamError('down')):
        assert explore.answer(0).status_code == 502
    assert AuditEvent.query.count() == 0
