"""Identity-reveal application service and browser API contract tests."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from db import Participant, Participation, db
from services.identity import create_voucher_participant


def _join_closed(participant, conversation, *, days_ago: int = 45):
    conversation.active = False
    conversation.closed_at = datetime.now(timezone.utc) - timedelta(days=days_ago)
    participation = Participation(
        participant_id=participant.id,
        conversation_id=conversation.id,
        pseudonym='quiet-otter',
    )
    db.session.add(participation)
    db.session.commit()
    return participation


def test_identity_reveal_read_exposes_timeline_and_server_capability(
    auth_client, participant, conversation,
):
    _join_closed(participant, conversation)

    response = auth_client.get(
        '/api/v1/conversations/test-conv/identity-reveal',
    )

    assert response.status_code == 200
    assert response.headers['Cache-Control'] == 'no-store'
    data = response.get_json()['data']
    assert data['state'] == 'open'
    assert data['pseudonym'] == 'quiet-otter'
    assert data['wikimediaUsername'] == 'testuser'
    assert data['publicUsername'] is None
    assert data['capabilities'] == {'revealIdentity': True}
    assert data['timeline']['closedAt'].endswith('Z')
    assert data['timeline']['opensAt'].endswith('Z')
    assert data['timeline']['closesAt'].endswith('Z')
    assert data['timeline']['nextBoundaryAt'].endswith('Z')
    assert data['links']['about'] == '/c/test-conv/about'
    serialized = json.dumps(data)
    assert participant.xid not in serialized
    assert str(participant.mw_user_id) not in serialized


def test_identity_reveal_command_is_irreversible_and_idempotent(
    auth_client, participant, conversation,
):
    participation = _join_closed(participant, conversation)

    first = auth_client.post(
        '/api/v1/conversations/test-conv/identity-reveal',
        json={'confirm': True},
    )
    replay = auth_client.post(
        '/api/v1/conversations/test-conv/identity-reveal',
        json={'confirm': True},
    )

    assert first.status_code == 201
    assert replay.status_code == 200
    assert first.get_json()['data']['state'] == 'revealed'
    assert replay.get_json()['data']['state'] == 'revealed'
    assert replay.get_json()['data']['publicUsername'] == 'testuser'
    db.session.refresh(participation)
    assert participation.public_username == 'testuser'
    assert participation.revealed_at is not None


def test_identity_reveal_command_rejects_closed_window_with_typed_state(
    auth_client, participant, conversation,
):
    participation = _join_closed(participant, conversation, days_ago=10)

    response = auth_client.post(
        '/api/v1/conversations/test-conv/identity-reveal',
        json={'confirm': True},
    )

    assert response.status_code == 409
    assert response.get_json()['error'] == {
        'code': 'identity_reveal_unavailable',
        'message': 'Identity reveal is not available in the current timeline state.',
        'details': {'state': 'pending'},
    }
    db.session.refresh(participation)
    assert participation.public_username is None


@pytest.mark.parametrize('confirmation', [False, 1, 1.0, 'true', None])
def test_identity_reveal_requires_explicit_true_confirmation(
    auth_client, participant, conversation, confirmation,
):
    participation = _join_closed(participant, conversation)

    response = auth_client.post(
        '/api/v1/conversations/test-conv/identity-reveal',
        json={'confirm': confirmation},
    )

    assert response.status_code == 400
    assert response.get_json()['error']['code'] == 'validation_failed'
    db.session.refresh(participation)
    assert participation.public_username is None


def test_identity_reveal_requires_authentication(client, conversation):
    conversation.active = False
    conversation.closed_at = datetime.now(timezone.utc) - timedelta(days=45)
    db.session.commit()

    response = client.get('/api/v1/conversations/test-conv/identity-reveal')

    assert response.status_code == 401


def test_identity_reveal_requires_participation(
    auth_client, conversation,
):
    conversation.active = False
    conversation.closed_at = datetime.now(timezone.utc) - timedelta(days=45)
    db.session.commit()

    response = auth_client.get('/api/v1/conversations/test-conv/identity-reveal')

    assert response.status_code == 409


def test_openapi_documents_identity_reveal_read_and_idempotent_command(client):
    spec = client.get('/api/v1/openapi.json').get_json()
    path = spec['paths']['/conversations/{slug}/identity-reveal']

    assert path['get']['operationId'] == 'getIdentityReveal'
    assert path['post']['operationId'] == 'createIdentityReveal'
    assert 'idempotent' in path['post']['description'].lower()
    assert spec['components']['schemas']['CreateIdentityRevealRequest'][
        'properties'
    ]['confirm']['const'] is True


@pytest.mark.parametrize('practice', [False, True], ids=['access-code', 'practice'])
def test_non_wikimedia_accounts_have_no_reveal_action(client, conversation, practice):
    if practice:
        conversation.access_policy = 'demo'
        person = Participant(is_demo=True, mw_username='Demo-guest-example', xid='d' * 64)
    else:
        person = create_voucher_participant(conversation_id=conversation.id, xid='v' * 64)
    db.session.add(person)
    db.session.commit()
    membership = _join_closed(person, conversation)
    with client.session_transaction() as session:
        session['xid'] = person.xid
        if practice:
            session['demo_conversation_id'] = conversation.id

    base = f'/api/v1/conversations/{conversation.slug}'
    workspace = client.get(f'{base}/workspace')
    assert workspace.status_code == 200
    assert workspace.get_json()['data']['reveal'] is None
    # The access-code sign-out guard runs before the reveal eligibility check.
    for response in (client.get(f'{base}/identity-reveal'),
                     client.post(f'{base}/identity-reveal', json={'confirm': True})):
        assert response.status_code == (409 if practice else 403)
        if not practice:
            assert response.get_json()['error']['code'] == 'logout_required'
    db.session.refresh(membership)
    assert membership.public_username is None
    assert membership.revealed_at is None
