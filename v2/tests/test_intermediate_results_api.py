"""Intermediate-results HTTP contract tests."""

import json
from unittest.mock import patch

from db import Participation, db


def _results():
    return {
        'majority': {
            'agree': [{'statement_text': 'Shared maintenance matters', 'value': .82}],
            'disagree': [{'statement_text': 'Centralize every budget', 'value': .64}],
        },
        'groups': [{
            'agree': [{'statement_text': 'Local autonomy matters', 'value': .76}],
            'disagree': [],
        }],
        'conversation_id': 'private-upstream-id',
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
        return_value=(_results(), {'n_participants': 12}, False),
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
        'percentage': 82,
    }
    assert data['groups'] == []
    serialized = json.dumps(data)
    assert conversation.polis_id not in serialized
    assert 'private-upstream-id' not in serialized


def test_intermediate_results_api_projects_recomputing_state(auth_client, conversation, participant):
    _join(conversation, participant)
    conversation.phase_public_results = True
    db.session.commit()
    with patch(
        'app._load_intermediate_results', return_value=(None, None, True),
    ):
        data = auth_client.get(
            '/api/v1/conversations/test-conv/intermediate-results',
        ).get_json()['data']

    assert data['state'] == 'recomputing'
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
    assert operation['operationId'] == 'getIntermediateResults'
    assert operation['responses']['200']['content']['application/json'][
        'schema'
    ]['$ref'].endswith('/IntermediateResultsResponse')
