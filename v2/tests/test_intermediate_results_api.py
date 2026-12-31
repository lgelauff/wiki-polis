"""Intermediate-results HTTP contract tests."""

import json
from unittest.mock import patch

from db import Participation, db


def _results():
    return {
        'consensus': [
            {'statement': 'Shared maintenance matters', 'choice': 'agree',
             'percentage': {'lower': 80, 'upper': 90}},
        ],
        'groups': [],
        'smallSample': True,
    }


def _join(conversation, participant):
    db.session.add(Participation(conversation_id=conversation.id, participant_id=participant.id,
                                 pseudonym="steady-otter"))


def test_intermediate_results_api_projects_ready_state(auth_client, conversation, participant):
    _join(conversation, participant)
    conversation.phase_public_results = True
    db.session.commit()

    with patch(
        'app._load_intermediate_results',
        return_value=(_results(), {'n_participants': 12}),
    ):
        response = auth_client.get(
            '/api/v1/conversations/test-conv/intermediate-results',
        )

    assert response.status_code == 200
    assert response.headers['Cache-Control'] == 'no-store'
    data = response.get_json()['data']
    assert data['state'] == 'ready'
    assert data['participantCount'] == {'lower': 10, 'upper': 14}
    assert data['smallSample'] is True
    assert data['consensus'][0] == {
        'choice': 'agree', 'statement': 'Shared maintenance matters',
        'percentage': {'lower': 80, 'upper': 90},
    }
    assert data['groups'] == []
    serialized = json.dumps(data)
    assert conversation.polis_id not in serialized
    assert 'private-upstream-id' not in serialized


def test_intermediate_results_api_projects_pending_state(auth_client, conversation, participant):
    _join(conversation, participant)
    conversation.phase_public_results = True
    db.session.commit()
    with patch(
        'app._load_intermediate_results', return_value=(None, None),
    ):
        data = auth_client.get(
            '/api/v1/conversations/test-conv/intermediate-results',
        ).get_json()['data']

    assert data['state'] == 'pending'
    assert data['consensus'] == []
    assert data['groups'] == []


def test_intermediate_results_api_rejects_unpublished_state(auth_client, conversation, participant):
    _join(conversation, participant)
    db.session.commit()
    response = auth_client.get(
        '/api/v1/conversations/test-conv/intermediate-results',
    )
    assert response.status_code == 409


def test_openapi_documents_intermediate_results(client):
    spec = client.get('/api/v1/openapi.json').get_json()
    operation = spec['paths'][
        '/conversations/{slug}/intermediate-results'
    ]['get']
    assert spec['components']['schemas']['IntermediateResults']['properties']['state']['enum'] == [
        'ready', 'pending',
    ]
    assert operation['operationId'] == 'getIntermediateResults'
    assert operation['responses']['200']['content']['application/json'][
        'schema'
    ]['$ref'].endswith('/IntermediateResultsResponse')


def test_intermediate_results_leave_out_statements_a_moderator_hid(conversation):
    """pr-check Batch 2 must-fix 4: the hidden-statement filter reaches groups and consensus."""
    from unittest.mock import MagicMock

    import app as app_module
    from services.polis_math import (
        ConsensusPosition, OpinionGroup, OpinionPosition, RoundOpinionMath,
    )

    votes = {tid: {'n_agree': 9, 'n_voters': 10} for tid in (1, 2)}
    group = OpinionGroup(15, votes, (OpinionPosition(1, 'agree'), OpinionPosition(2, 'agree')))
    server = MagicMock()
    server.get_round_opinion_math.return_value = RoundOpinionMath(
        30, (group, group),
        (ConsensusPosition(1, 'agree', 9, 10), ConsensusPosition(2, 'agree', 9, 10)),
    )
    server.get_polis_stats.return_value = None
    # The hidden statement is in the approved list too, so only the hidden list
    # (the third element) can keep it out.
    server.get_statements.return_value = (
        [],
        [{'tid': 1, 'txt': 'Hidden statement'}, {'tid': 2, 'txt': 'Kept statement'}],
        [{'tid': 1, 'txt': 'Hidden statement'}],
    )

    with patch('app._polis_server_client', return_value=server):
        results, _stats = app_module._load_intermediate_results(conversation)

    assert [row['statement'] for row in results['consensus']] == ['Kept statement']
    assert [[row['statement'] for row in g['positions']] for g in results['groups']] == [
        ['Kept statement'], ['Kept statement'],
    ]
    assert 'Hidden statement' not in json.dumps(results)
    server.get_statements.assert_called_once_with(conversation.polis_id)


def test_breaking_points_use_only_opposing_visible_positions(auth_client, conversation, participant):
    from services.polis_math import OpinionGroup, OpinionPosition, RoundOpinionMath

    _join(conversation, participant)
    conversation.phase_public_results = True
    db.session.commit()

    def group(size, choice, tids):
        return OpinionGroup(
            size,
            {tid: {'n_' + choice: 8, 'n_voters': 9 if tid == 5 else 10} for tid in tids},
            tuple(OpinionPosition(tid, choice) for tid in tids),
        )

    # The first two statements share their text but have different ids. Only
    # statement 3 appears in both directions and clears every publication rule.
    approved = [
        {'tid': 1, 'txt': 'Same text'}, {'tid': 2, 'txt': 'Same text'},
        {'tid': 3, 'txt': 'Shared budget'}, {'tid': 4, 'txt': 'Private', 'is_meta': True},
        {'tid': 5, 'txt': 'Too few answers'}, {'tid': 6, 'txt': 'Hidden'},
    ]
    with patch('app._polis_server_client') as get_client:
        client = get_client.return_value
        client.get_polis_stats.return_value = None
        client.get_statements.return_value = ([], approved, [approved[-1]])

        def results(first, second):
            client.get_round_opinion_math.return_value = RoundOpinionMath(first + second, (
                group(first, 'disagree', (1, 3, 4, 5, 6)),
                group(second, 'agree', (2, 3, 4, 5, 6)),
            ), ())
            response = auth_client.get('/api/v1/conversations/test-conv/intermediate-results')
            assert response.status_code == 200
            return response.get_json()['data']

        for sizes in ((12, 12), (16, 9)):
            data = results(*sizes)
            assert data['groups'] == data['breakingPoints'] == []
        data = results(15, 10)
        assert data['breakingPoints'] == [
            {'statement': 'Shared budget', 'agreeGroup': 2, 'disagreeGroup': 1},
        ]
        for group_view in data['groups']:
            assert set(group_view) == {'label', 'positions'}
            assert [position['statement'] for position in group_view['positions']] == [
                'Same text', 'Shared budget',
            ]
        # Group summaries do not assign a group to this reader (#229).
        client.get_own_votes.assert_not_called()
        assert 'tid' not in json.dumps(data)
