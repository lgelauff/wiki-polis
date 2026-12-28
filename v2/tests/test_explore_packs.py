"""Explore pack boundaries, private review and gated comparisons (#505, #568)."""

import sqlite3
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from db import AuditEvent, CommandReceipt, Participation, db
from polis_admin import PolisServerClient
from services import explore_packs
from services.explore import ExploreGateway
from services.featured_correction import Correction
from tests.test_explore_api import _join

_PATH = '/api/v1/conversations/test-conv'
_PACK = _PATH + '/explore/packs'
_COMPARE = {'number': 1, 'compare': True}
_REVIEW = {'number': 1, 'compare': False}


def test_vote_locks_participation_before_reading_answer_count(
    app, auth_client, participant, conversation, monkeypatch,
):
    _join(participant, conversation)
    app.config.update(PARTICIAPI_SUB_SECRET='bound')
    order = []
    query_type = type(Participation.query)
    original = query_type.one

    def one(query):
        row = original(query)
        if isinstance(row, Participation) and query.statement._for_update_arg is not None:
            order.append('lock')
        return row

    def read(_):
        order.append('read')
        return {'1': {'text': 'First'}}, {'votes': []}

    monkeypatch.setattr(query_type, 'one', one)
    with (patch.object(ExploreGateway, 'read', side_effect=read),
          patch.object(ExploreGateway, 'vote')):
        response = auth_client.put(f'{_PATH}/statements/1/vote', json={'choice': 'agree'})
    assert response.status_code == 200
    assert order == ['lock', 'read']


def test_pack_boundaries_votes_and_log(app, auth_client, participant, conversation):
    _join(participant, conversation)
    app.config.update(PARTICIAPI_SUB_SECRET='bound', POLIS_DATABASE_URL='configured')
    deck = {str(tid): {'text': f'Statement {tid}'} for tid in range(24)}
    # The author's automatic agree is not a response.
    person = {'votes': [23], 'statements': [23]}

    def answer(tid):
        response = auth_client.put(f'{_PATH}/statements/{tid}/vote', json={'choice': 'pass'})
        assert response.status_code == 200
        person['votes'].append(tid)
        return response.json['data'].get('pack')

    with (patch.object(ExploreGateway, 'read', return_value=(deck, person)),
          patch.object(ExploreGateway, 'vote')):
        for tid in range(9):
            assert answer(tid) is None
        assert answer(9) == {'number': 1, 'size': 10, 'next': 10, 'reviewable': True}
        assert answer(3) is None
        with auth_client.session_transaction() as browser:
            assert browser['explore_recent_answers'][str(conversation.id)] == [9]
        for tid in range(10, 19):
            assert answer(tid) is None
        assert answer(19) == {'number': 2, 'size': 10, 'next': 3, 'reviewable': True}
        assert answer(20) is None
        assert answer(21) is None
        assert answer(22) == {'number': 3, 'size': 3, 'next': 0, 'reviewable': True}
        assert answer(22) is None
        deck['24'] = {'text': 'New arrival'}
        assert answer(24) == {'number': 4, 'size': 1, 'next': 0, 'reviewable': True}

    events = AuditEvent.query.order_by(AuditEvent.id).all()
    assert [event.target_id for event in events] == ['1', '2', '3', '4']
    assert [event.detail for event in events] == [
        {'offset': 0, 'size': 10}, {'offset': 10, 'size': 10},
        {'offset': 20, 'size': 3}, {'offset': 23, 'size': 1},
    ]
    assert all(event.ts and event.operation == 'explore.pack_completed'
               and event.actor_participant_id == participant.id
               and event.conversation_id == conversation.id for event in events)


def test_own_waiting_statements_and_rewordings_are_not_responses(
    app, auth_client, participant, conversation,
):
    participation = _join(participant, conversation)
    app.config.update(PARTICIAPI_SUB_SECRET='bound', POLIS_DATABASE_URL='configured')
    participation.new_stmt_ids = [20]
    db.session.add(CommandReceipt(
        participant_id=participant.id, conversation_id=conversation.id,
        command='statement.create', idempotency_key='reworded', request_hash='0' * 64,
        state='completed', response={'statementId': 21, 'kind': 'derivative'},
        completed_at=datetime.now(timezone.utc),
    ))
    db.session.commit()
    deck = {str(tid): {'text': f'Statement {tid}'} for tid in range(3)}
    # Neither is approved: upstream lists the automatic agrees, not the statements.
    # Statement 9 was answered and then hidden; the stored offsets still count it.
    person = {'votes': [20, 21, 9, 0, 1], 'statements': []}
    with (patch.object(ExploreGateway, 'read', return_value=(deck, person)),
          patch.object(ExploreGateway, 'vote')):
        response = auth_client.put(f'{_PATH}/statements/2/vote', json={'choice': 'agree'})
    assert response.json['data']['pack'] == {
        'number': 1, 'size': 4, 'next': 0, 'reviewable': True,
    }


@pytest.fixture
def pack(app, conversation, participant):
    participation = _join(participant, conversation)
    app.config.update(PARTICIAPI_SUB_SECRET='bound', POLIS_DATABASE_URL='configured')
    explore_packs.complete(participation, previous=2, remaining=0)
    # A second receipt based on the same initial read cannot create another pack.
    assert explore_packs.complete(participation, previous=2, remaining=0) is None
    db.session.commit()
    with patch('app._polis_server_client') as get_client:
        client = get_client.return_value
        client.get_own_explore_pack.return_value = [
            {'tid': 9, 'txt': 'Old', 'is_meta': False, 'vote': 1},
            {'tid': 0, 'txt': 'Seed', 'is_meta': False, 'vote': -1},
            {'tid': 7, 'txt': 'Meta', 'is_meta': True, 'vote': 0},
        ]
        client.get_round_vote_counts.return_value = {
            9: {'n_voters': 9, 'n_agree': 8, 'n_disagree': 1, 'n_pass': 0},
            0: {'n_voters': 10, 'n_agree': 8, 'n_disagree': 1, 'n_pass': 1},
        }
        yield client


def test_private_pack_has_no_live_results_even_in_advanced_mode(
    pack, auth_client, participant, conversation,
):
    conversation.phase_public_results = True
    db.session.commit()
    assert auth_client.post(_PACK, json=_COMPARE).status_code == 409
    pack.get_own_explore_pack.assert_not_called()
    with patch('app.corrections', return_value={9: Correction('Old', 'Corrected')}):
        for _ in range(2):
            response = auth_client.post(_PACK, json=_REVIEW)
            assert response.status_code == 200 and response.cache_control.no_store
            assert response.json['data'] == {'answers': [
                {'text': 'Corrected', 'choice': 'disagree'},
                {'text': 'Seed', 'choice': 'agree'},
                {'text': 'Meta', 'choice': 'pass'},
            ]}
    pack.get_round_vote_counts.assert_not_called()
    read = pack.get_own_explore_pack.call_args
    assert read.kwargs == {'offset': 0, 'size': 3}
    assert read.args[0] == conversation.polis_id
    assert read.args[1] and read.args[1] != participant.xid
    assert read.args[1] not in response.text
    event = AuditEvent.query.filter_by(operation='explore.pack_review').one()
    assert event.target_id == '1' and event.detail == {}
    assert AuditEvent.query.filter_by(operation='explore.pack_results').count() == 0


def test_comparison_only_during_intermediate_results(pack, conversation, auth_client):
    conversation.phase_submission = False
    conversation.phase_public_results = True
    db.session.commit()
    assert auth_client.post(_PACK, json=_REVIEW).status_code == 409
    with patch('app._load_intermediate_results', return_value=(None, None)):
        results = auth_client.get(_PATH + '/intermediate-results')
    assert results.json['data']['packs'] == [1]
    pack.get_own_explore_pack.assert_not_called()

    response = auth_client.post(_PACK, json=_COMPARE)
    assert response.status_code == 200 and response.cache_control.no_store
    data = response.json['data']
    assert data['floor'] == 10
    few, shown, meta = data['answers']
    assert few['tally'] == {'belowFloor': True, 'percentages': None, 'counts': None}
    assert shown['tally'] == {
        'belowFloor': False,
        'counts': {'agree': None, 'pass': None, 'disagree': None,
                   'voters': {'lower': 10, 'upper': 14}},
        'percentages': {'agree': {'lower': 80, 'upper': 90},
                        'pass': {'lower': 10, 'upper': 20},
                        'disagree': {'lower': 10, 'upper': 20}},
    }
    assert 'tally' not in meta
    pack.get_round_vote_counts.assert_called_once_with(conversation.polis_id, [9, 0])
    assert AuditEvent.query.filter_by(operation='explore.pack_results').one().detail == {}

    conversation.active = False
    conversation.closed_at = datetime.now(timezone.utc)
    db.session.commit()
    assert auth_client.post(_PACK, json=_COMPARE).status_code == 409
    assert pack.get_round_vote_counts.call_count == 1


def test_pack_access_fails_closed(pack, auth_client):
    for body in ({}, {**_REVIEW, 'number': True}, {**_REVIEW, 'compare': 'true'},
                 {**_REVIEW, 'participant': 1}):
        assert auth_client.post(_PACK, json=body).status_code == 400
    assert auth_client.post(_PACK, json={**_REVIEW, 'number': 2}).status_code == 404
    pack.get_own_explore_pack.assert_not_called()
    pack.get_own_explore_pack.return_value = None
    assert auth_client.post(_PACK, json=_REVIEW).status_code == 503
    assert AuditEvent.query.count() == 1


def test_another_joined_account_cannot_open_this_pack(
    pack, admin_client, conversation, admin_participant,
):
    from db import Participation
    db.session.add(Participation(conversation_id=conversation.id, participant_id=admin_participant.id,
                                 pseudonym='other-otter'))
    db.session.commit()
    assert admin_client.post(_PACK, json=_REVIEW).status_code == 404
    pack.get_own_explore_pack.assert_not_called()


def test_unjoined_account_cannot_compare_even_with_a_staff_role(
    pack, admin_client, conversation,
):
    conversation.phase_submission = False
    conversation.phase_public_results = True
    db.session.commit()
    assert admin_client.post(_PACK, json=_COMPARE).status_code == 403
    pack.get_own_explore_pack.assert_not_called()


def test_pack_query_uses_original_order_latest_answer_and_current_visibility():
    # SQLite can execute the same query after adapting only parameter placeholders.
    database = sqlite3.connect(':memory:')
    database.executescript("""
        CREATE TABLE zinvites (zinvite, zid);
        INSERT INTO zinvites VALUES ('abc1234567', 1);
        CREATE TABLE particiapi_users (subject, issid, uid);
        INSERT INTO particiapi_users VALUES ('mine', 4, 17);
        CREATE TABLE particiapi_issuers (issid, issuer);
        INSERT INTO particiapi_issuers VALUES (4, 'wiki-polis');
        CREATE TABLE participants (uid, zid, pid);
        INSERT INTO participants VALUES (17, 1, 0);
        CREATE TABLE comments (zid, tid, pid, txt, is_meta, active, mod);
        INSERT INTO comments VALUES (1, 1, 0, 'Authored', 0, 1, 1), (1, 2, 1, 'A', 0, 1, 1),
          (1, 3, 1, 'Hidden', 0, 1, -1), (1, 0, 1, 'B', 1, 1, 1), (1, 4, 1, 'C', 0, 1, 1);
        CREATE TABLE votes (zid, tid, pid, created, vote);
        INSERT INTO votes VALUES (1, 1, 0, 1, -1), (1, 2, 0, 2, 0), (1, 3, 0, 3, -1),
          (1, 0, 0, 4, 1), (1, 2, 0, 5, 1), (1, 4, 0, 6, -1), (1, 4, 2, 1, 1);
        CREATE VIEW votes_latest_unique AS
          SELECT zid, tid, pid, MAX(created), vote FROM votes GROUP BY zid, tid, pid;
    """)
    def query(sql, params, label, *, timeout_ms, log_error_text):
        assert timeout_ms and not log_error_text
        return database.execute(sql.replace('%s', '?'), params).fetchall()

    client = PolisServerClient('', '', '', 'configured')
    with patch.object(client, '_pg_query', side_effect=query):
        assert client.get_own_explore_pack('abc1234567', 'mine', offset=0, size=3) == [
            {'tid': 2, 'txt': 'A', 'is_meta': False, 'vote': 1},
            {'tid': 0, 'txt': 'B', 'is_meta': True, 'vote': 1},
        ]
        assert client.get_own_explore_pack('abc1234567', 'mine', offset=3, size=1)[0]['tid'] == 4
        assert client.get_own_explore_pack('abc1234567', 'other', offset=0, size=3) == []
        assert client.get_own_explore_pack('abc1234567', None, offset=0, size=3) is None
    database.close()


def test_comparison_uses_the_same_floor_as_the_other_results(app):
    """One setting decides the minimum everywhere, so the page never announces another one."""
    row = {'tid': 1, 'txt': 'Seed', 'vote': 0, 'is_meta': False}
    counts = {1: {'n_agree': 2, 'n_disagree': 1, 'n_pass': 0, 'n_voters': 3}}
    with app.app_context():
        assert explore_packs.review([row], {}, counts=counts)['floor'] == 10
        app.config['REPORTING_MIN_TOTAL'] = 3
        try:
            lowered = explore_packs.review([row], {}, counts=counts)
        finally:
            del app.config['REPORTING_MIN_TOTAL']
    assert lowered['floor'] == 3
    assert lowered['answers'][0]['tally']['belowFloor'] is False
