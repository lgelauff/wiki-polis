"""Public reads, CSRF and failed session writes in ToolsDB read-only mode (#709)."""

from datetime import datetime
import logging
from unittest.mock import patch

from flask import g, session
import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError

from app import app as default_app
from db import db
from tests.conftest import login


@pytest.fixture
def sql_sessions(app):
    # Flask-Session creates a model at startup. Reuse that model under the test
    # app context, where Flask-SQLAlchemy binds it to this test's SQLite file.
    backend = default_app.session_interface.backend
    app.session_interface.backend = backend
    app.config['WTF_CSRF_ENABLED'] = True
    with patch('flask_session._utils.time.sleep'):
        yield backend.sql_session_model


def _read_only():
    # Keep every connection read-only across session retries and rollbacks.
    g.pop('participant', None)
    db.session.remove()
    event.listen(db.engine, 'checkout',
                 lambda connection, *_: connection.execute('PRAGMA query_only=ON'))


def _token(client):
    # This fixture's app context outlives requests. Do what a fresh request
    # does in production so Flask-WTF never reuses a previous browser's token.
    g.pop('csrf_token', None)
    return client.get('/api/v1/session').get_json()['data']['csrfToken']


def test_signed_out_reads_never_write_rows(app, client, sql_sessions, caplog):
    _read_only()
    with caplog.at_level(logging.WARNING):
        token = _token(client)
        response = client.get('/api/v1/conversations?space=demo')
        assert response.status_code == 200
        assert _token(client)
    assert 'Could not save' not in caplog.text
    assert client.get_cookie('session') is None
    assert sql_sessions.query.count() == 0
    with client.session_transaction() as state:
        assert state['space'] == 'demo'
    # Browser-bound token persists alongside the independently fetched lane.
    assert client.post('/api/v1/conversations/missing/access-code',
                       headers={'X-CSRFToken': token}, json={'code': 'wrong'}).status_code == 404


def test_anonymous_token_needs_its_own_signed_cookie(app, client, sql_sessions):
    token = _token(client)
    cookie = client.get_cookie('__Host-proto-csrf')
    assert cookie.secure and cookie.http_only and cookie.same_site == 'Lax'
    other = app.test_client()
    _token(other)
    for browser in (other, client):
        if browser is client:
            client.set_cookie(cookie.key, 'x' + cookie.value)
        response = browser.post('/api/v1/conversations/missing/access-code',
                                headers={'X-CSRFToken': token}, json={'code': 'wrong'})
        assert response.get_json()['error']['code'] == 'csrf_failed'
    assert sql_sessions.query.count() == 0


def test_account_state_is_always_server_side(app, client, sql_sessions):
    old_token = _token(client)
    old_cookie = client.get_cookie('__Host-proto-csrf')
    login(client, 'tester')
    assert sql_sessions.query.count() == 1
    assert client.get_cookie('__Host-proto-csrf') is None
    assert 'tester' not in client.get_cookie('session').value
    # Simulate a delayed anonymous response after a login with a rotated token.
    with client.session_transaction() as state:
        state['csrf_token'] = 'authenticated-secret'
    client.set_cookie(old_cookie.key, old_cookie.value)
    response = client.post('/api/v1/conversations/missing/access-code',
                           headers={'X-CSRFToken': old_token}, json={'code': 'wrong'})
    assert response.get_json()['error']['code'] == 'csrf_failed'


def test_signed_in_refresh_can_fail_and_the_read_still_succeeds(
        app, client, participant, sql_sessions, caplog):
    login(client, participant.mw_username)
    _token(client)
    _read_only()
    with caplog.at_level(logging.WARNING):
        response = client.get('/api/v1/session')
    assert response.status_code == 200
    assert response.get_json()['data']['state'] == 'authenticated'
    assert 'Set-Cookie' not in response.headers
    assert 'Could not save browser session' in caplog.text


def test_expired_cookie_cannot_break_public_reads_or_restore_identity(
        app, client, participant, sql_sessions):
    login(client, participant.mw_username)
    sql_sessions.query.one().expiry = datetime(2000, 1, 1)
    db.session.commit()
    _read_only()
    response = client.get('/api/v1/session')
    assert response.status_code == 200
    assert response.get_json()['data']['state'] == 'anonymous'


def test_login_cannot_redirect_if_oauth_state_was_not_saved(app, client, sql_sessions):
    app.config['OAUTH_CLIENT_ID'] = 'test-client'
    _read_only()
    response = client.get('/login')
    assert response.status_code == 503
    assert 'temporarily read-only' in response.text
    assert 'Location' not in response.headers
    assert 'Set-Cookie' not in response.headers
    assert response.headers['X-Content-Type-Options'] == 'nosniff'


def test_session_write_failure_has_an_api_error(app, client, sql_sessions):
    @app.post('/api/v1/_save')
    def save():
        session['private'] = 'sensitive'
        return {'ok': True}, 201

    token = _token(client)
    _read_only()
    response = client.post('/api/v1/_save', headers={'X-CSRFToken': token})
    assert response.status_code == 503
    assert response.get_json()['error']['code'] == 'read_only'
    assert 'temporarily read-only' in response.text
    assert 'sensitive' not in response.text
    assert 'Set-Cookie' not in response.headers
    assert response.headers['Cache-Control'] == 'no-store'


def test_database_write_in_a_view_is_also_reported(app, client, sql_sessions):
    @app.post('/api/v1/_write')
    def write():
        db.session.execute(text('DELETE FROM sessions'))
        return {'ok': True}

    token = _token(client)
    _read_only()
    response = client.post('/api/v1/_write', headers={'X-CSRFToken': token})
    assert response.status_code == 503
    assert response.get_json()['error']['code'] == 'read_only'


@pytest.mark.parametrize('message, read_only', [
    ('The MariaDB server is running with the --read-only option', True),
    ('The MariaDB server is running with the --secure-file-priv option', False),
])
def test_only_read_only_option_errors_are_relabelled(app, client, message, read_only):
    @app.post('/api/v1/_write')
    def write():
        raise OperationalError(None, None, Exception(1290, message))

    if read_only:
        response = client.post('/api/v1/_write')
        assert response.status_code == 503
        assert response.get_json()['error']['code'] == 'read_only'
    else:
        with pytest.raises(OperationalError):
            client.post('/api/v1/_write')
