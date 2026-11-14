"""A stored Particiapi session is used only by the participant it was bound for (#354).

The Phase 2 and Phase 6 session states are keyed by conversation id. Before #354 nothing
recorded whose session it was, so an identity change that left the Flask session in place
(``dev_fake_login`` did, on staging 2026-09-05) cast the next participant's votes under
the previous participant's Polis uid. The state now carries its owner, and a state whose
owner is someone else, or unknown, is discarded and bound afresh.
"""

import hashlib
import hmac
import time
from unittest.mock import MagicMock, patch

import pytest

import app as app_module
from db import Conversation, FeaturedStatement, Participation, db
from services.explore import ExploreGateway, ParticiapiSessionState
from tests.conftest import particiapi_state

SECRET = 'shared-upstream-secret'
OTHER_XID = 'f' * 64


def _response(payload=None, *, status=200, cookies=None):
    response = MagicMock()
    response.status_code = status
    response.ok = status < 400
    response.content = b'{}' if payload is not None else b''
    response.json.return_value = payload or {}
    response.cookies = cookies or {}
    return response


def _session(cookie='fresh-cookie', csrf='fresh-csrf'):
    return _response({'csrf_token': csrf}, cookies={'session': cookie})


def _subject(xid, conv_id):
    return hmac.new(SECRET.encode(), f'{xid}:{conv_id}'.encode(), hashlib.sha256).hexdigest()


@pytest.fixture
def bound_app(app):
    app.config['PARTICIAPI_SUB_SECRET'] = SECRET
    return app


# ── Gateway ───────────────────────────────────────────────────────────────────

def _gateway(state, *, subject='scoped-subject', owner='me'):
    transport = MagicMock()
    transport.post.return_value = _session()
    transport.get.return_value = _response({'votes': [1], 'statements': []})
    return ExploreGateway(
        base_url='https://particiapi.example', transport=transport, state=state,
        subject=subject, subject_secret='binding-secret' if subject else None,
        owner=owner,
    ), transport


@pytest.mark.parametrize('stored_owner', ['someone-else', None], ids=['other', 'unknown'])
@pytest.mark.parametrize('subject', ['scoped-subject', None], ids=['bound', 'unbound'])
@pytest.mark.parametrize('csrf', ['their-csrf', None], ids=['whole', 'cookie-only'])
def test_a_session_not_owned_by_the_participant_is_never_used(stored_owner, subject, csrf):
    state = ParticiapiSessionState('their-cookie', csrf, bound_at=time.time(),
                                   owner=stored_owner)
    gateway, transport = _gateway(state, subject=subject)

    assert gateway.rebind_reason() == 'owner'
    gateway.read_participant('zinvite1')

    transport.post.assert_called_once()
    # Not even an unbound bind may carry the other participant's cookie on.
    assert transport.post.call_args.kwargs['cookies'] == {}
    assert transport.get.call_args.kwargs['cookies'] == {'session': 'fresh-cookie'}
    assert gateway.state.owner == 'me'
    assert ParticiapiSessionState.from_dict(gateway.state.to_dict()).owner == 'me'


def test_own_session_is_used_as_it_is():
    state = ParticiapiSessionState('my-cookie', 'my-csrf', bound_at=time.time(), owner='me')
    gateway, transport = _gateway(state)
    assert gateway.rebind_reason() is None
    gateway.read_participant('zinvite1')
    transport.post.assert_not_called()


# ── Through the app: Phase 2 and Phase 6 ──────────────────────────────────────

def test_explore_vote_does_not_use_another_participants_stored_session(
    bound_app, auth_client, participant, conversation,
):
    db.session.add(Participation(participant_id=participant.id,
                                 conversation_id=conversation.id, pseudonym='owner-otter'))
    conversation.phase_submission = True
    db.session.commit()
    with auth_client.session_transaction() as browser_session:
        browser_session['particiapi_api_sessions'] = {
            str(conversation.id): particiapi_state('their-cookie', 'their-csrf',
                                                   owner=OTHER_XID),
        }

    with (
        patch('app.polis_http.post', return_value=_session()) as post,
        patch('app.polis_http.get', side_effect=[
            _response({'7': {'id': 7, 'text': 'Vote on this'}}),
            _response({'votes': [3], 'statements': []}),
        ]),
        patch('app.polis_http.put', return_value=_response({})) as put,
    ):
        response = auth_client.put('/api/v1/conversations/test-conv/statements/7/vote',
                                   json={'choice': 'agree'})

    assert response.status_code == 200
    post.assert_called_once()
    assert post.call_args.kwargs['headers']['X-Particiapi-Sub'] == _subject(
        participant.xid, conversation.id,
    )
    assert put.call_args.kwargs['cookies'] == {'session': 'fresh-cookie'}
    with auth_client.session_transaction() as browser_session:
        stored = browser_session['particiapi_api_sessions'][str(conversation.id)]
    assert stored['cookie'] == 'fresh-cookie'
    assert stored['owner'] == participant.xid


def test_informed_vote_does_not_use_another_participants_stored_session(
    bound_app, auth_client, participant,
):
    conversation = Conversation(
        slug='owner-p6', polis_id='ownerp2round', title='Owner P6', active=True,
        access_policy='public', phase_informed_voting=True,
        phase6_polis_conversation_id='ownerp6round',
    )
    db.session.add(conversation)
    db.session.flush()
    featured = FeaturedStatement(
        conversation_id=conversation.id, polis_statement_id=11,
        phase6_polis_statement_id=51, statement_text='Featured', confirmed_by_admin=True,
    )
    db.session.add_all([featured, Participation(
        participant_id=participant.id, conversation_id=conversation.id,
        pseudonym='owner-fox',
    )])
    db.session.commit()
    with auth_client.session_transaction() as browser_session:
        browser_session['phase6_api_sessions'] = {
            str(conversation.id): particiapi_state('their-p6-cookie', 'their-p6-csrf',
                                                   owner=OTHER_XID),
        }

    with (
        patch('app.polis_http.post', return_value=_session()) as post,
        patch('app.polis_http.put', return_value=_response({})) as put,
    ):
        response = auth_client.put(
            f'/api/v1/conversations/owner-p6/featured-statements/{featured.id}'
            '/informed-vote',
            json={'choice': 'pass'},
        )

    assert response.status_code == 200
    post.assert_called_once()
    assert post.call_args.kwargs['headers']['X-Particiapi-Sub'] == _subject(
        participant.xid, conversation.id,
    )
    assert put.call_args.kwargs['cookies'] == {'session': 'fresh-cookie'}
    with auth_client.session_transaction() as browser_session:
        stored = browser_session['phase6_api_sessions'][str(conversation.id)]
    assert stored['owner'] == participant.xid
    cached = app_module._p6_session_cache[(participant.xid, conversation.id)]
    assert cached['owner'] == participant.xid
