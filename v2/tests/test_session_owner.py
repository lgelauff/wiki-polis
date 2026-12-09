"""A stored Particiapi session is used only by the participant it was bound for (#354).

The Phase 2 and Phase 6 session states are keyed by conversation id. Before #354 nothing
recorded whose session it was, so an identity change that left the Flask session in place
(``dev_fake_login`` did, on staging 2026-09-05) cast the next participant's votes under
the previous participant's Polis uid. The state now carries its owner, and a state whose
owner is someone else is discarded and bound afresh. A state stored before the owner
field existed has no owner: the first participant to use it adopts it, once, and keeps
its cookie (owner decision B5-1, 2026-12-09).
"""

import hashlib
import hmac
import time
from unittest.mock import MagicMock, patch

import pytest
from flask import g

import app as app_module
from db import (
    ACCOUNT_KIND_VOUCHER,
    Conversation,
    FeaturedStatement,
    Participant,
    Participation,
    VoucherBatch,
    VoucherCode,
    db,
)
from services.explore import ExploreGateway, ParticiapiSessionState
from services.vouchers import voucher_code_hmac
from tests.conftest import CONSENTED, login, particiapi_state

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


def _cookies_sent(transport):
    return [call.kwargs['cookies'] for method in (transport.post, transport.get, transport.put)
            for call in method.call_args_list]


@pytest.mark.parametrize('subject', ['scoped-subject', None], ids=['bound', 'unbound'])
@pytest.mark.parametrize('csrf', ['their-csrf', None], ids=['whole', 'cookie-only'])
def test_a_session_owned_by_someone_else_is_never_used(subject, csrf):
    state = ParticiapiSessionState('their-cookie', csrf, bound_at=time.time(),
                                   owner='someone-else')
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


# ── Gateway: a state stored before the owner field existed (B5-1) ─────────────

@pytest.mark.parametrize('subject', ['scoped-subject', None], ids=['bound', 'unbound'])
def test_an_unowned_legacy_session_keeps_its_cookie_and_gains_the_owner(subject):
    legacy = ParticiapiSessionState.from_dict(
        {'cookie': 'legacy-cookie', 'csrfToken': 'legacy-csrf', 'boundAt': time.time()},
    )
    assert legacy.owner is None
    gateway, transport = _gateway(legacy, subject=subject)

    assert gateway.rebind_reason() is None
    gateway.read_participant('zinvite1')

    transport.post.assert_not_called()
    assert transport.get.call_args.kwargs['cookies'] == {'session': 'legacy-cookie'}
    assert gateway.state.to_dict()['cookie'] == 'legacy-cookie'
    assert gateway.state.to_dict()['owner'] == 'me'


def test_an_unowned_undated_session_is_refreshed_under_its_own_cookie():
    """Without trusted-sub the anonymous Polis uid lives in the cookie: adopting keeps it."""
    legacy = ParticiapiSessionState.from_dict({'cookie': 'legacy-cookie', 'csrfToken': 't'})
    gateway, transport = _gateway(legacy, subject=None)
    transport.post.return_value = _response({'csrf_token': 'new-csrf'})  # no Set-Cookie

    assert gateway.rebind_reason() == 'legacy'
    gateway.read_participant('zinvite1')

    transport.post.assert_called_once()
    assert transport.post.call_args.kwargs['cookies'] == {'session': 'legacy-cookie'}
    assert gateway.state.cookie == 'legacy-cookie'
    assert gateway.state.owner == 'me'


@pytest.mark.parametrize('subject', ['scoped-subject', None], ids=['bound', 'unbound'])
def test_an_adopted_session_is_not_adopted_a_second_time(subject):
    legacy = ParticiapiSessionState.from_dict(
        {'cookie': 'legacy-cookie', 'csrfToken': 'legacy-csrf', 'boundAt': time.time()},
    )
    first, _ = _gateway(legacy, subject=subject, owner='first')
    first.read_participant('zinvite1')
    stored = first.state.to_dict()

    second, transport = _gateway(ParticiapiSessionState.from_dict(stored),
                                 subject=subject, owner='second')
    assert second.rebind_reason() == 'owner'
    second.read_participant('zinvite1')

    transport.post.assert_called_once()
    assert {'session': 'legacy-cookie'} not in _cookies_sent(transport)
    assert second.state.owner == 'second'


def test_an_empty_state_is_not_stamped_before_its_first_bind():
    gateway, transport = _gateway(ParticiapiSessionState())
    assert gateway.state.owner is None
    assert gateway.rebind_reason() == 'missing'
    gateway.read_participant('zinvite1')
    assert gateway.state.owner == 'me'


def test_adopting_logs_phase_and_conversation_only(caplog):
    legacy = ParticiapiSessionState('legacy-cookie', 'legacy-csrf', bound_at=time.time())
    transport = MagicMock()
    with caplog.at_level('INFO', logger='services.explore'):
        ExploreGateway(
            base_url='https://particiapi.example', transport=transport, state=legacy,
            subject='scoped-subject', subject_secret='binding-secret', owner=OTHER_XID,
            log_context='phase=explore conversation_id=7',
        )
    adopted = [record.getMessage() for record in caplog.records
               if 'adopted' in record.getMessage()]
    assert len(adopted) == 1
    assert adopted[0].endswith('phase=explore conversation_id=7')
    for secret in (OTHER_XID, 'legacy-cookie', 'legacy-csrf', 'scoped-subject'):
        assert secret not in caplog.text


# ── Through the app: Phase 2 and Phase 6 ──────────────────────────────────────

def test_explore_vote_does_not_use_another_participants_stored_session(
    bound_app, auth_client, participant, conversation,
):
    db.session.add(Participation(participant_id=participant.id,
                                 conversation_id=conversation.id, pseudonym='owner-otter',
                                 **CONSENTED))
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
        pseudonym='owner-fox', **CONSENTED,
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


# ── Through the app: adoption of a state stored before #354 (B5-1) ────────────

def _legacy_state(cookie, csrf):
    """A session state as stored before the owner field existed."""
    return {'cookie': cookie, 'csrfToken': csrf, 'boundAt': time.time()}


def _explore_vote(client, *, session_response=None):
    with (
        patch('app.polis_http.post', return_value=session_response or _session()) as post,
        patch('app.polis_http.get', side_effect=[
            _response({'7': {'id': 7, 'text': 'Vote on this'}}),
            _response({'votes': [3], 'statements': []}),
        ]) as get,
        patch('app.polis_http.put', return_value=_response({})) as put,
    ):
        response = client.put('/api/v1/conversations/test-conv/statements/7/vote',
                              json={'choice': 'agree'})
    assert response.status_code == 200, response.get_data(as_text=True)
    return post, get, put


@pytest.mark.parametrize('with_secret', [True, False], ids=['bound', 'unbound'])
def test_explore_adopts_an_unowned_stored_session_once_and_never_for_the_next_participant(
    app, auth_client, participant, conversation, with_secret,
):
    if with_secret:
        app.config['PARTICIAPI_SUB_SECRET'] = SECRET
    second = Participant(mw_user_id=77777, mw_username='seconduser', xid=OTHER_XID)
    db.session.add(second)
    db.session.flush()
    db.session.add_all([
        Participation(participant_id=participant.id, conversation_id=conversation.id,
                      pseudonym='first-otter', **CONSENTED),
        Participation(participant_id=second.id, conversation_id=conversation.id,
                      pseudonym='second-otter', **CONSENTED),
    ])
    conversation.phase_submission = True
    db.session.commit()
    with auth_client.session_transaction() as browser_session:
        browser_session['particiapi_api_sessions'] = {
            str(conversation.id): _legacy_state('legacy-cookie', 'legacy-csrf'),
        }

    # The participant holding the session adopts it: same cookie, no new bind.
    post, get, put = _explore_vote(auth_client)
    post.assert_not_called()
    assert put.call_args.kwargs['cookies'] == {'session': 'legacy-cookie'}
    with auth_client.session_transaction() as browser_session:
        stored = browser_session['particiapi_api_sessions'][str(conversation.id)]
    assert stored['cookie'] == 'legacy-cookie'
    assert stored['owner'] == participant.xid

    # The identity changes and the Flask session is left in place (what the dev logins
    # did before #354): the adopted state is the first participant's, never the second's.
    login(auth_client, 'seconduser')
    g.pop('participant', None)  # the app fixture's one app context outlives a request
    post, get, put = _explore_vote(auth_client)
    post.assert_called_once()
    sent = [call.kwargs['cookies'] for mock in (post, get, put)
            for call in mock.call_args_list]
    assert {'session': 'legacy-cookie'} not in sent
    assert put.call_args.kwargs['cookies'] == {'session': 'fresh-cookie'}
    if with_secret:
        assert post.call_args.kwargs['headers']['X-Particiapi-Sub'] == _subject(
            OTHER_XID, conversation.id,
        )
    with auth_client.session_transaction() as browser_session:
        stored = browser_session['particiapi_api_sessions'][str(conversation.id)]
    assert stored['cookie'] == 'fresh-cookie'
    assert stored['owner'] == OTHER_XID


def test_informed_voting_adopts_an_unowned_stored_session(app, auth_client, participant):
    conversation = Conversation(
        slug='adopt-p6', polis_id='adoptp2round', title='Adopt P6', active=True,
        access_policy='public', phase_informed_voting=True,
        phase6_polis_conversation_id='adoptp6round',
    )
    db.session.add(conversation)
    db.session.flush()
    featured = FeaturedStatement(
        conversation_id=conversation.id, polis_statement_id=11,
        phase6_polis_statement_id=51, statement_text='Featured', confirmed_by_admin=True,
    )
    db.session.add_all([featured, Participation(
        participant_id=participant.id, conversation_id=conversation.id,
        pseudonym='adopt-fox', **CONSENTED,
    )])
    db.session.commit()
    with auth_client.session_transaction() as browser_session:
        browser_session['phase6_api_sessions'] = {
            str(conversation.id): _legacy_state('legacy-p6-cookie', 'legacy-p6-csrf'),
        }

    with (
        patch('app.polis_http.post', return_value=_session()) as post,
        patch('app.polis_http.put', return_value=_response({})) as put,
    ):
        response = auth_client.put(
            f'/api/v1/conversations/adopt-p6/featured-statements/{featured.id}'
            '/informed-vote',
            json={'choice': 'pass'},
        )

    assert response.status_code == 200
    post.assert_not_called()
    assert put.call_args.kwargs['cookies'] == {'session': 'legacy-p6-cookie'}
    with auth_client.session_transaction() as browser_session:
        stored = browser_session['phase6_api_sessions'][str(conversation.id)]
    assert stored['cookie'] == 'legacy-p6-cookie'
    assert stored['owner'] == participant.xid


# ── An access-code account: an xid and no username ────────────────────────────

ACCESS_CODE = 'X7F3K9M2ABCD'


def test_access_code_account_does_not_use_another_participants_stored_session(
    bound_app, client, conversation,
):
    conversation.gated = True
    conversation.gating_type = 'voucher'
    conversation.phase_submission = True
    batch = VoucherBatch(conversation_id=conversation.id)
    db.session.add(batch)
    db.session.flush()
    db.session.add(VoucherCode(
        batch_id=batch.id, code_hmac=voucher_code_hmac(ACCESS_CODE, conversation.id),
    ))
    db.session.commit()
    assert client.post(f'/c/{conversation.slug}/v',
                       data={'code': ACCESS_CODE}).status_code == 302
    account = Participant.query.filter_by(account_kind=ACCOUNT_KIND_VOUCHER).one()
    db.session.add(Participation(participant_id=account.id,
                                 conversation_id=conversation.id, pseudonym='code-otter',
                                 **CONSENTED))
    db.session.commit()
    with client.session_transaction() as browser_session:
        assert browser_session['xid'] == account.xid
        assert 'username' not in browser_session  # the account has none
        browser_session['particiapi_api_sessions'] = {
            str(conversation.id): particiapi_state('their-cookie', 'their-csrf',
                                                   owner=OTHER_XID),
        }

    post, get, put = _explore_vote(client)

    post.assert_called_once()
    assert post.call_args.kwargs['cookies'] == {}
    assert post.call_args.kwargs['headers']['X-Particiapi-Sub'] == _subject(
        account.xid, conversation.id,
    )
    assert put.call_args.kwargs['cookies'] == {'session': 'fresh-cookie'}
    with client.session_transaction() as browser_session:
        stored = browser_session['particiapi_api_sessions'][str(conversation.id)]
    assert stored['owner'] == account.xid
