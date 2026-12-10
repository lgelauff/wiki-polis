"""Tests for login, OAuth callback, and logout flows."""
from unittest.mock import MagicMock, patch

import pytest

from flask import session

from db import Participant, db


def test_login_without_oauth_returns_503(client):
    resp = client.get('/login')
    assert resp.status_code == 503


def test_login_with_oauth_redirects_to_wikimedia(client, app):
    app.config['OAUTH_CLIENT_ID'] = 'test-client-id'
    resp = client.get('/login')
    assert resp.status_code == 302
    assert 'meta.wikimedia.org' in resp.headers['Location']
    assert 'code_challenge' in resp.headers['Location']


def test_oauth_callback_state_mismatch_redirects_to_login(client):
    """Bad state in callback → redirect to /login, no session set."""
    resp = client.get('/oauth-callback?code=abc&state=bad-state')
    assert resp.status_code == 302
    assert '/login' in resp.headers['Location']
    with client.session_transaction() as sess:
        assert 'username' not in sess


@pytest.mark.parametrize('query', ['code=abc', 'code=abc&state='])
def test_oauth_callback_without_a_started_login_is_refused(client, app, query):
    """No state in the session and none (or an empty one) in the callback must not log anyone in."""
    app.config['OAUTH_CLIENT_ID'] = 'cid'
    token_resp = MagicMock()
    token_resp.json.return_value = {'access_token': 'tok'}
    profile_resp = MagicMock()
    profile_resp.json.return_value = {'username': 'SomeoneElse', 'sub': 99}
    with patch('app.requests.post', return_value=token_resp) as post, \
         patch('app.requests.get', return_value=profile_resp) as get, \
         patch('app._is_emailable', return_value=False):
        resp = client.get(f'/oauth-callback?{query}')
    post.assert_not_called()
    get.assert_not_called()
    assert resp.status_code == 302
    assert '/login' in resp.headers['Location']
    with client.session_transaction() as sess:
        assert 'username' not in sess


def test_oauth_callback_happy_path_creates_participant(client, app):
    """Valid callback creates a Participant row and populates session."""
    app.config['OAUTH_CLIENT_ID'] = 'cid'
    app.config['OAUTH_CLIENT_SECRET'] = 'csecret'
    app.config['OAUTH_REDIRECT_URI'] = 'http://localhost/oauth-callback'

    with client.session_transaction() as sess:
        sess['oauth_state'] = 'valid-state'
        sess['oauth_code_verifier'] = 'verifier'

    token_resp = MagicMock()
    token_resp.json.return_value = {'access_token': 'tok'}
    token_resp.raise_for_status = MagicMock()

    profile_resp = MagicMock()
    profile_resp.json.return_value = {'username': 'WikiUser', 'sub': 42}
    profile_resp.raise_for_status = MagicMock()

    with patch('app.requests.post', return_value=token_resp), \
         patch('app.requests.get', return_value=profile_resp), \
         patch('app._is_emailable', return_value=True):
        resp = client.get('/oauth-callback?code=abc&state=valid-state')

    assert resp.status_code == 302
    with client.session_transaction() as sess:
        assert sess.get('username') == 'WikiUser'
        assert sess.get('emailable') is True

    p = Participant.query.filter_by(mw_username='WikiUser').first()
    assert p is not None
    assert p.mw_user_id == 42


def test_oauth_callback_updates_username_if_changed(client, app, participant):
    """If mw_username changed since last login, it is updated in the DB."""
    app.config['OAUTH_CLIENT_ID'] = 'cid'
    app.config['OAUTH_CLIENT_SECRET'] = 'csecret'
    app.config['OAUTH_REDIRECT_URI'] = 'http://localhost/cb'

    # participant.mw_user_id=99999, mw_username='testuser'
    with client.session_transaction() as sess:
        sess['oauth_state'] = 'st'
        sess['oauth_code_verifier'] = 'v'

    token_resp = MagicMock()
    token_resp.json.return_value = {'access_token': 'tok'}
    token_resp.raise_for_status = MagicMock()

    profile_resp = MagicMock()
    profile_resp.json.return_value = {'username': 'RenamedUser', 'sub': 99999}
    profile_resp.raise_for_status = MagicMock()

    with patch('app.requests.post', return_value=token_resp), \
         patch('app.requests.get', return_value=profile_resp), \
         patch('app._is_emailable', return_value=False):
        client.get('/oauth-callback?code=x&state=st')

    db.session.refresh(participant)
    assert participant.mw_username == 'RenamedUser'


def test_oauth_callback_preserves_existing_xid_when_secret_changes(client, app, participant):
    """A secret rotation must not detach an existing participant from Polis history."""
    original_xid = participant.xid
    original_version = participant.xid_key_version
    app.config.update(
        OAUTH_CLIENT_ID='cid',
        OAUTH_CLIENT_SECRET='csecret',
        OAUTH_REDIRECT_URI='http://localhost/cb',
        XID_HASH_SECRET='rotated-secret',
    )
    with client.session_transaction() as sess:
        sess['oauth_state'] = 'st'
        sess['oauth_code_verifier'] = 'v'

    token_resp = MagicMock()
    token_resp.json.return_value = {'access_token': 'tok'}
    token_resp.raise_for_status = MagicMock()
    profile_resp = MagicMock()
    profile_resp.json.return_value = {
        'username': participant.mw_username,
        'sub': participant.mw_user_id,
    }
    profile_resp.raise_for_status = MagicMock()

    with patch('app.requests.post', return_value=token_resp), \
         patch('app.requests.get', return_value=profile_resp), \
         patch('app._is_emailable', return_value=False):
        client.get('/oauth-callback?code=x&state=st')

    db.session.refresh(participant)
    assert participant.xid == original_xid
    assert participant.xid_key_version == original_version
    with client.session_transaction() as sess:
        assert sess['xid'] == original_xid


def test_current_participant_resolves_stale_username_by_xid(app, participant):
    """A renamed user keeps the same stable xid, so old session username is ignored."""
    from app import _current_participant

    old_username = participant.mw_username
    participant.mw_username = 'RenamedUser'
    db.session.commit()

    with app.test_request_context('/'):
        session['username'] = old_username
        session['xid'] = participant.xid
        assert _current_participant().id == participant.id


def test_current_participant_rejects_invalid_xid_even_if_username_matches(app, participant):
    """Once a session has xid, username is not accepted as a fallback identity key."""
    from app import _current_participant

    with app.test_request_context('/'):
        session['username'] = participant.mw_username
        session['xid'] = 'not-the-participant-xid'
        assert _current_participant() is None


def test_login_stores_same_origin_next_for_callback(client, app):
    """A deep link's ?next= survives the OAuth round trip (#432)."""
    app.config['OAUTH_CLIENT_ID'] = 'cid'
    resp = client.get('/login?next=/c/some-slug')
    assert resp.status_code == 302
    with client.session_transaction() as sess:
        assert sess.get('next') == '/c/some-slug'


def test_login_next_rejects_external_url(client, app):
    """An absolute external ?next= falls back to '/', never an open redirect."""
    app.config['OAUTH_CLIENT_ID'] = 'cid'
    resp = client.get('/login?next=https://evil.example/steal')
    assert resp.status_code == 302
    with client.session_transaction() as sess:
        assert sess.get('next') != 'https://evil.example/steal'
        assert sess.get('next') == '/'


@pytest.mark.parametrize('target', [
    '//evil.example', '/\\evil.example', '\\\\evil.example', '/\\/evil.example',
    '/\t/evil.example', 'https://evil.example', 'evil.example',
    # Dot segments that a browser resolves to the path "//evil.example".
    '/.//evil.example', '/..//evil.example', '/c/.././/evil.example',
    '/%2e//evil.example', '/%2E%2E//evil.example',
])
def test_login_next_never_leaves_the_site(client, app, target):
    """Browsers read a backslash as a slash, so these would all leave the site."""
    app.config['OAUTH_CLIENT_ID'] = 'cid'
    client.get('/login', query_string={'next': target})
    with client.session_transaction() as sess:
        assert sess.get('next') == '/'


@pytest.mark.parametrize('target', [
    '/c/some-slug', '/c/some-slug?tab=arguments', '/accept/x?uselang=nl', '/c/v1.2', '/c/some-slug#tab-explore',
])
def test_login_next_keeps_ordinary_paths(client, app, target):
    """The dot-segment check must not reject real paths that merely contain dots."""
    app.config['OAUTH_CLIENT_ID'] = 'cid'
    client.get('/login', query_string={'next': target})
    with client.session_transaction() as sess:
        assert sess.get('next') == target


def test_login_round_trip_returns_to_the_page_it_started_on(client, app):
    """/login?next= survives the OAuth round trip and the callback lands there (#432)."""
    app.config['OAUTH_CLIENT_ID'] = 'cid'
    app.config['OAUTH_CLIENT_SECRET'] = 'csecret'
    app.config['OAUTH_REDIRECT_URI'] = 'http://localhost/oauth-callback'

    start = client.get('/login?next=/accept/community-strategy%3Fuselang%3Dnl')
    assert start.status_code == 302
    assert start.headers['Location'].startswith('https://meta.wikimedia.org/')
    with client.session_transaction() as sess:
        state = sess['oauth_state']

    token_resp = MagicMock()
    token_resp.json.return_value = {'access_token': 'tok'}
    token_resp.raise_for_status = MagicMock()
    profile_resp = MagicMock()
    profile_resp.json.return_value = {'username': 'RoundTrip', 'sub': 4321}
    profile_resp.raise_for_status = MagicMock()
    with patch('app.requests.post', return_value=token_resp), \
         patch('app.requests.get', return_value=profile_resp), \
         patch('app._is_emailable', return_value=False):
        back = client.get(f'/oauth-callback?code=abc&state={state}')

    assert back.status_code == 302
    assert back.headers['Location'] == '/accept/community-strategy?uselang=nl'
    with client.session_transaction() as sess:
        assert sess.get('username') == 'RoundTrip'
        assert 'next' not in sess


def test_login_without_next_leaves_session_clean(client, app):
    app.config['OAUTH_CLIENT_ID'] = 'cid'
    resp = client.get('/login')
    assert resp.status_code == 302
    with client.session_transaction() as sess:
        assert 'next' not in sess


def test_logout_clears_session(auth_client):
    resp = auth_client.post('/logout')
    assert resp.status_code == 302
    with auth_client.session_transaction() as sess:
        assert 'username' not in sess


def test_a_voucher_account_logs_out_instead_of_being_sent_to_the_login(client, participant):
    """A voucher session has an xid and no Wikimedia username. Its log-out button must log it
    out, not start a Wikimedia login (#511)."""
    with client.session_transaction() as sess:
        sess['xid'] = participant.xid
        sess['emailable'] = False
    resp = client.post('/logout')
    assert resp.status_code == 302
    assert resp.headers['Location'] == '/'
    with client.session_transaction() as sess:
        assert 'xid' not in sess


def test_logout_without_a_valid_csrf_token_goes_home_and_keeps_the_session(app, auth_client):
    """/logout is no longer behind login_required (#511); the global CSRF check is what
    stops another site from logging people out. Production runs with CSRF enabled.

    A refused log-out (no token, or a stale one from an expired session) is not a bare
    400 dead end (#514): it goes home, and nothing is cleared."""
    app.config['WTF_CSRF_ENABLED'] = True
    for form in ({}, {'csrf_token': 'stale-token-from-an-old-page'}):
        resp = auth_client.post('/logout', data={**form, 'next': '/c/somewhere'})
        assert resp.status_code == 302
        assert resp.headers['Location'] == '/'
        with auth_client.session_transaction() as sess:
            assert sess.get('username') == 'testuser'
            assert 'logout_notice' not in sess


def test_other_posts_without_a_csrf_token_are_still_refused(app, client, conversation):
    """Only /logout turns a CSRF failure into a redirect."""
    app.config['WTF_CSRF_ENABLED'] = True
    conversation.gated = True
    conversation.gating_type = 'voucher'
    db.session.commit()
    resp = client.post(f'/api/v1/conversations/{conversation.slug}/access-code',
                       json={'code': 'X7F3K9M2ABCD'})
    assert resp.status_code == 400
    assert resp.get_json()['error']['code'] == 'csrf_failed'


def test_protected_api_denies_unauthenticated_and_leaks_nothing(client, conversation):
    """Unauthenticated callers get no protected data.

    The Jinja version of this test asserted a 302 to /login on /accept/<slug>,
    /c/<slug> and /admin. Those are canonical SPA paths now: the shell is served
    from a before-request hook ahead of route dispatch, so every one of them
    returns 200 for anyone and the redirect is no longer observable there. The
    property itself is unchanged and still load-bearing — it is simply enforced
    at the API, which is where the SPA actually fetches data, so that is where
    it is now asserted.
    """
    expected = {
        # /admin — site administration surface: 401, so the console sends the visitor
        # to the login (a signed-in user without the role gets 403)
        '/api/v1/admin': 401,
        f'/api/v1/admin/conversations/{conversation.id}': 401,
        # /accept/<slug> — the invitation/join surface
        '/api/v1/conversations/test-conv/participation-entry': 401,
        # /c/<slug> — the conversation surface
        '/api/v1/conversations/test-conv/workspace': 401,
        '/api/v1/conversations/test-conv/explore': 401,
    }
    for path, status in expected.items():
        resp = client.get(path)
        assert resp.status_code == status, path
        # The denial must not carry the payload it denied.
        assert b'Test Conversation' not in resp.data, path
        assert b'abc1234567' not in resp.data, path


def _oauth_login(client, app, *, username, sub):
    app.config['OAUTH_CLIENT_ID'] = 'cid'
    app.config['OAUTH_CLIENT_SECRET'] = 'csecret'
    app.config['OAUTH_REDIRECT_URI'] = 'http://localhost/oauth-callback'
    with client.session_transaction() as sess:
        sess['oauth_state'] = 'valid-state'
        sess['oauth_code_verifier'] = 'verifier'
    token_resp = MagicMock()
    token_resp.json.return_value = {'access_token': 'tok'}
    profile_resp = MagicMock()
    profile_resp.json.return_value = {'username': username, 'sub': sub}
    with patch('app.requests.post', return_value=token_resp), \
         patch('app.requests.get', return_value=profile_resp), \
         patch('app._is_emailable', return_value=False):
        return client.get('/oauth-callback?code=abc&state=valid-state')


def test_someone_invited_before_their_first_login_is_admitted(client, app, conversation):
    """An invite added by username before the account exists has no user id; the
    invite-only check matches ids only, so the first login must claim it
    (production 2026-09-22: such invitees were refused)."""
    from db import ConversationInvite
    from services.access import check_access
    from services.invites import add_conversation_invites
    conversation.access_policy = 'invite_only'
    conversation.gated = True
    conversation.gating_type = 'invite_only'
    db.session.commit()
    add_conversation_invites(db.session, conversation_id=conversation.id,
                             usernames=['Newcomer'])
    assert ConversationInvite.query.one().mw_user_id is None

    assert _oauth_login(client, app, username='Newcomer', sub=777).status_code == 302

    newcomer = Participant.query.filter_by(mw_user_id=777).one()
    assert ConversationInvite.query.one().mw_user_id == 777
    assert check_access(conversation, newcomer).allowed is True


def test_login_does_not_take_over_an_invite_already_bound_to_another_account(
    client, app, conversation,
):
    """A reused or renamed username must not claim someone else's invitation."""
    from db import ConversationInvite
    db.session.add(ConversationInvite(conversation_id=conversation.id,
                                      mw_username='Samename', mw_user_id=111))
    db.session.commit()
    _oauth_login(client, app, username='Samename', sub=222)
    assert ConversationInvite.query.one().mw_user_id == 111


def _race_the_session_fetch(client, app):
    """The SPA's GET /api/v1/session, overtaken by a request that read the session before
    it and is written back after it. Flask-Session saves every request's whole session
    (SESSION_REFRESH_EACH_REQUEST), so the slower one decides what is stored. Returns the
    csrfToken the SPA was handed."""
    from flask import g, request
    cookie = client.get_cookie(app.config['SESSION_COOKIE_NAME'])
    headers = {'Cookie': f'{cookie.key}={cookie.value}'}
    with app.test_request_context('/api/v1/conversations/test-conv/participation-entry',
                                  headers=headers):
        slower = app.session_interface.open_session(app, request)
    # The app fixture keeps one app context open, so g still holds the token an earlier
    # request signed; drop it so /session signs the stored secret, as in production.
    g.pop(app.config['WTF_CSRF_FIELD_NAME'], None)
    token = client.get('/api/v1/session').get_json()['data']['csrfToken']
    with app.test_request_context('/api/v1/conversations/test-conv/participation-entry',
                                  headers=headers):
        app.session_interface.save_session(app, slower, app.response_class())
    return token


def test_the_join_form_token_survives_a_racing_request_after_login(client, app, conversation):
    """Staging 2026-10-16: right after a Wikimedia login the join form failed twice with
    the generic error, a 400 csrf_failed. The login cleared the session, CSRF secret and
    all; the first page load then fetched /session alongside other requests, and one of
    those wrote back its token-less copy of the session after /session had stored a new
    secret. The token the SPA held matched nothing until the page was reloaded."""
    _oauth_login(client, app, username='RaceUser', sub=4242)
    app.config['WTF_CSRF_ENABLED'] = True
    token = _race_the_session_fetch(client, app)
    resp = client.post('/api/v1/conversations/test-conv/participation',
                       json={'consent': True, 'pseudonym': 'calm-otter'},
                       headers={'X-CSRFToken': token})
    assert resp.status_code == 201, resp.get_json()


def test_the_csrf_token_survives_a_racing_request_after_logout(app, auth_client):
    """Logging out leaves a session behind (the one-time logout note), so the next page
    load races the same way as after a login."""
    from flask_wtf.csrf import validate_csrf
    auth_client.post('/logout')
    with auth_client.session_transaction() as sess:
        assert sess.get('logout_notice') == 'logged-out'
    app.config['WTF_CSRF_ENABLED'] = True
    token = _race_the_session_fetch(auth_client, app)
    cookie = auth_client.get_cookie(app.config['SESSION_COOKIE_NAME'])
    with app.test_request_context(headers={'Cookie': f'{cookie.key}={cookie.value}'}):
        validate_csrf(token)  # raises ValidationError when the stored secret is gone
