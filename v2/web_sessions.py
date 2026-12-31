"""Keep public reads independent of writes to the ToolsDB session table (#709)."""

import sqlite3

from flask import current_app, request
from flask.sessions import SessionInterface
from itsdangerous import BadData, URLSafeTimedSerializer
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from api.v1 import error_response, is_api_request
from db import db
from error_pages import read_only_message


def _read_only_response():
    message = read_only_message()
    if is_api_request():
        response = current_app.make_response(error_response('read_only', message, 503))
    else:
        response = current_app.response_class(message, status=503, mimetype='text/plain')
    response.headers['Cache-Control'] = 'no-store'
    return response


def _is_read_only(exc: DBAPIError) -> bool:
    # MariaDB ER_OPTION_PREVENTS_STATEMENT (1290) also covers options unrelated
    # to read-only mode. Leave unrelated errors to Flask's normal 500 handling.
    cause = exc.orig
    code = cause.args[0] if getattr(cause, 'args', ()) else None
    return (code in (1792, 1836)
            or (code == 1290 and 'read-only' in str(cause).lower())
            or getattr(cause, 'sqlite_errorcode', None) == sqlite3.SQLITE_READONLY)


def _database_error(exc: DBAPIError):
    if not _is_read_only(exc):
        raise exc
    db.session.rollback()
    current_app.logger.warning('Database refused a write in read-only mode')
    return _read_only_response()


def _identity(session):
    # Starting OAuth and creating a practice guest are GETs, but neither can
    # safely report success if its new state was not saved. Read via dict.get
    # so inspecting this snapshot does not add Vary: Cookie to static assets.
    return tuple(dict.get(session, key) for key in ('username', 'xid', 'oauth_state'))


class PublicReadSessions(SessionInterface):
    """Use Flask-Session for all state except an anonymous visitor's two public fields.

    The SPA can fetch the CSRF token and the real/practice lane in parallel. Give
    each its own signed, host-only cookie so neither response can undo the other.
    A cookie can never supply an account, OAuth state, or even a session ID.
    Flask-WTF still issues and validates the normal expiring form/header token.
    """

    def __init__(self, app):
        self.backend = app.session_interface
        prefix = '__Host-' if self.get_cookie_secure(app) else ''
        self.fields = {
            field: (f'{prefix}proto-{label}', URLSafeTimedSerializer(
                app.secret_key, salt=f'proto-browser-{label}'))
            for field, label in ((app.config['WTF_CSRF_FIELD_NAME'], 'csrf'), ('space', 'space'))
        }
        app.register_error_handler(DBAPIError, _database_error)

    def open_session(self, app, request):
        try:
            session = self.backend.open_session(app, request)
        except DBAPIError as exc:
            # Flask-Session tries to DELETE an expired record during open,
            # before Flask dispatches the request. Never revive that identity.
            deleting = (exc.statement or '').lstrip().upper().startswith('DELETE ')
            if not (deleting and _is_read_only(exc)):
                raise
            db.session.rollback()
            app.logger.warning('Could not delete expired session in read-only mode')
            session = self.backend.open_session(app, app.request_class.from_values())
        session.initial_identity = _identity(session)
        # Existing sessions, even those left by a logout, always win. In
        # particular a browser cookie must never override a stored CSRF secret.
        if not session:
            initial = {}
            for field, (name, signer) in self.fields.items():
                if value := request.cookies.get(name):
                    try:
                        initial[field] = signer.loads(
                            value, max_age=app.permanent_session_lifetime.total_seconds())
                    except BadData:
                        continue
            if initial:
                session.update(initial)
                session.modified = session.accessed = False
            session.browser_fields = initial
        return session

    def save_session(self, app, session, response):
        initial = getattr(session, 'browser_fields', None)
        if initial is not None and session.keys() <= {*self.fields, '_permanent'}:
            if session.accessed:
                response.vary.add('Cookie')
            if not session.modified:
                return
            for field, (name, signer) in self.fields.items():
                if field in initial and field not in session:
                    response.delete_cookie(name, secure=self.get_cookie_secure(app))
                elif session.get(field) != initial.get(field):
                    response.set_cookie(name, signer.dumps(session[field]), httponly=True,
                                        secure=self.get_cookie_secure(app), samesite='Lax')
            return

        try:
            self.backend.save_session(app, session, response)
        except SQLAlchemyError:
            db.session.rollback()
            # The SQL backend sets the cookie only *after* a successful save.
            # Logging the exception itself can expose the serialized session.
            app.logger.warning('Could not save browser session for %s %s',
                               request.method, request.endpoint)
            if (request.method in ('GET', 'HEAD', 'OPTIONS')
                    and _identity(session) == session.initial_identity):
                return
            # Flask calls save_session after the view and after_request hooks.
            # Preserve the security headers, but never send an OAuth redirect or
            # a successful write response whose session did not persist.
            failure = _read_only_response()
            response.headers.pop('Location', None)
            response.status_code = failure.status_code
            response.headers.update(failure.headers)
            response.set_data(failure.get_data())
            return

        # A real session now carries the CSRF secret and lane, or has reset
        # them for a new identity. Retire the anonymous copies on promotion.
        for field in initial or ():
            response.delete_cookie(self.fields[field][0], secure=self.get_cookie_secure(app))
