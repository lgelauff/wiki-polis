"""Follow one Wikimedia account through two consultations and both voting rounds (#261)."""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from db import Conversation, FeaturedStatement, Participation, db


def test_pseudonyms_and_reveal_stay_with_their_consultation(auth_client, participant, conversation):
    other = Conversation(slug='another', polis_id='second1234', title='Another',
                         active=True, access_policy='public', phase_submission=True)
    db.session.add(other)
    conversation.phase_submission = True
    db.session.commit()

    def join(conv, name):
        return auth_client.post(f'/api/v1/conversations/{conv.slug}/participation',
                                json={'pseudonym': name, 'consent': True})

    first, second = 'quiet-owl', 'bright-hare'
    assert join(conversation, first).status_code == 201
    assert join(other, first).status_code == 409
    assert join(other, second).status_code == 201
    assert join(conversation, second).get_json()['data']['pseudonym'] == first
    assert Participation.query.count() == 2

    private = {'uid': 'private-uid', 'issuer': 'private-issuer', 'subject': 'private-subject',
               'username': 'private-seed-author'}
    seed = {'id': 8, 'is_seed': True, 'text': 'A seed statement', **private}
    upstream = {'votes': [], 'statements': [], **private}
    base = f'/api/v1/conversations/{conversation.slug}'
    with patch('app.ExploreGateway.read', return_value=({'8': seed}, upstream)):
        explore = auth_client.get(f'{base}/explore')
    assert explore.get_json()['data']['currentStatement']['isSeed'] is True

    conversation.phase_submission = False
    conversation.phase_informed_voting = True
    conversation.phase6_polis_conversation_id = 'secondround'
    db.session.add(FeaturedStatement(
        conversation_id=conversation.id, polis_statement_id=8, phase6_polis_statement_id=2,
        statement_text=seed['text'], confirmed_by_admin=True,
    ))
    db.session.commit()
    with (
        patch('app.ExploreGateway.ensure_session'),
        patch('app.ExploreGateway.read_participant', return_value=upstream),
        patch('app._own_informed_votes', return_value=None),
    ):
        informed = auth_client.get(f'{base}/informed-voting')
    for response in (explore, informed):
        assert response.status_code == 200
        assert response.get_json()['data']['pseudonym'] == first
        for marker in (*private.values(), second, participant.mw_username, participant.xid):
            assert marker not in response.text

    for conv in (conversation, other):
        conv.phase_submission = conv.phase_informed_voting = False
        conv.closed_at = datetime.now(timezone.utc) - timedelta(days=40)
        conv.active = False
    db.session.commit()
    assert auth_client.post(f'{base}/identity-reveal', json={'confirm': True}).status_code == 201
    assert Participation.query.filter_by(pseudonym=first).one().public_username == participant.mw_username
    assert Participation.query.filter_by(pseudonym=second).one().public_username is None
    own = auth_client.get('/api/v1/conversations/another/identity-reveal').get_json()['data']
    assert own['state'] == 'open' and own['pseudonym'] == second


def test_results_hide_author_metadata_even_after_another_person_reveals(
    auth_client, participant, conversation, admin_participant,
):
    conversation.closed_at = datetime.now(timezone.utc) - timedelta(days=40)
    conversation.active = False
    conversation.phase_public_results = True
    conversation.phase6_polis_conversation_id = 'secondround'
    db.session.add_all([
        Participation(conversation_id=conversation.id, participant_id=participant.id,
                      pseudonym='own-pseudonym'),
        Participation(conversation_id=conversation.id, participant_id=admin_participant.id,
                      pseudonym='staff-pseudonym', public_username=admin_participant.mw_username,
                      revealed_at=datetime.now(timezone.utc)),
    ])
    db.session.commit()
    metadata = {'uid': 'private-uid', 'issuer': 'private-issuer', 'subject': 'private-subject',
                'author': admin_participant.mw_username, 'pseudonym': 'staff-pseudonym'}
    results = {'statements': [{'fs_id': 3, 'statement_id': 8, 'text': 'A seed', **metadata}]}
    with patch('app._build_phase6_results', return_value=results):
        response = auth_client.get(f'/api/v1/conversations/{conversation.slug}/results')
    assert response.status_code == 200
    data = response.get_json()['data']
    assert data['viewer']['pseudonym'] == 'own-pseudonym'
    assert data['statements'][0]['statement'] == 'A seed'
    for marker in (*metadata.values(), participant.xid, participant.mw_username):
        assert marker not in response.text
