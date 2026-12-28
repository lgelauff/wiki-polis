"""A login or logout starts a new session, and the old one cannot come back."""

from unittest.mock import patch

import pytest
from flask import g, request

from app import app as default_app
from tests.conftest import login
from tests.test_auth import _oauth_login


@pytest.fixture(params=['file', 'sql'])
def client_on(request, app, client):
    """The test client on both kinds of storage; staging and production use SQL."""
    if request.param == 'sql':
        # Flask-Session made this model at start-up; it works on the test's own database.
        app.session_interface.backend = default_app.session_interface.backend
    return client


def _cookie(client, app):
    cookie = client.get_cookie(app.config['SESSION_COOKIE_NAME'])
    return cookie.value if cookie else None


def _use(client, app, sid):
    client.set_cookie(app.config['SESSION_COOKIE_NAME'], sid)


def _state(client):
    # The app fixture keeps one app context open; a real request starts without these.
    g.pop('participant', None)
    g.pop('csrf_token', None)
    return client.get('/api/v1/session').get_json()['data']['state']


def _begin(app, sid):
    """A request that has read its session and is still busy."""
    context = app.test_request_context(
        '/api/v1/conversations', headers={'Cookie': f"{app.config['SESSION_COOKIE_NAME']}={sid}"})
    with context:
        return context, app.session_interface.open_session(app, request)


def _finish(app, begun):
    context, session = begun
    response = app.response_class()
    with context:
        app.session_interface.save_session(app, session, response)
    return response


def test_a_slow_request_cannot_undo_a_logout(app, client_on, participant):
    login(client_on, participant.mw_username)
    old = _cookie(client_on, app)
    slow = _begin(app, old)

    client_on.post('/logout')
    new = _cookie(client_on, app)
    response = _finish(app, slow)

    assert new != old
    assert 'Set-Cookie' not in response.headers
    assert _state(client_on) == 'anonymous'
    _use(client_on, app, old)
    assert _state(client_on) == 'anonymous'


def test_a_save_already_under_way_at_logout_does_not_restore_the_login(app, client_on, participant):
    """It passed the check just before the logout, and is written just after it."""
    login(client_on, participant.mw_username)
    old = _cookie(client_on, app)
    context, session = _begin(app, old)
    session['next'] = '/changed'
    client_on.post('/logout')
    with context:
        app.session_interface.backend.save_session(app, session, app.response_class())
    _use(client_on, app, old)
    assert _state(client_on) == 'anonymous'


def test_a_login_can_start_from_a_retired_session(app, client_on, participant):
    """The browser missed the logout's new cookie and logs in again at once."""
    login(client_on, participant.mw_username)
    old = _cookie(client_on, app)
    client_on.post('/logout')
    _use(client_on, app, old)
    app.config['OAUTH_CLIENT_ID'] = 'cid'
    client_on.get('/login')
    with client_on.session_transaction() as session:
        assert session['oauth_state']


def test_login_does_not_keep_a_session_id_from_before(app, client_on):
    """Someone who knew the id from before the login must not share the login."""
    with client_on.session_transaction() as session:
        session['next'] = '/'
    before = _cookie(client_on, app)
    _oauth_login(client_on, app, username='Newcomer', sub=777)
    after = _cookie(client_on, app)

    assert after != before
    assert _state(client_on) == 'authenticated'
    _use(client_on, app, before)
    assert _state(client_on) == 'anonymous'


def test_a_request_with_the_old_id_does_not_replace_the_new_cookie(app, client_on, participant):
    """Sent before the logout answered, handled after it."""
    login(client_on, participant.mw_username)
    old = _cookie(client_on, app)
    client_on.post('/logout')

    late = app.test_client()
    _use(late, app, old)
    assert _state(late) == 'anonymous'
    assert _cookie(late, app) == old  # no other session cookie was sent


def test_a_browser_that_missed_the_new_cookie_can_still_send_forms(app, client_on, participant):
    login(client_on, participant.mw_username)
    old = _cookie(client_on, app)
    client_on.post('/logout')

    late = app.test_client()
    _use(late, app, old)
    app.config['WTF_CSRF_ENABLED'] = True
    with patch('session_renewal._RETIRED_GRACE_SECONDS', -1):
        g.pop('participant', None)
        g.pop('csrf_token', None)
        token = late.get('/api/v1/session').get_json()['data']['csrfToken']
        response = late.post('/api/v1/conversations/missing/access-code',
                             headers={'X-CSRFToken': token}, json={'code': 'wrong'})
    assert response.status_code == 404  # past the token check, which answers 400


def test_an_ordinary_request_keeps_its_session(app, client_on, participant):
    login(client_on, participant.mw_username)
    sid = _cookie(client_on, app)
    assert _state(client_on) == 'authenticated'
    assert _cookie(client_on, app) == sid
