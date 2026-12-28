"""Give the browser a new session at every login and logout.

Flask-Session writes back the whole session at the end of every request. A slow request
that began before a logout would therefore store the old login again, and send its cookie.
So a login or logout moves on to a new session id, and the old id is marked as retired:
a request that still carries it can neither read the old login nor save anything.
"""

import secrets
import time

from flask import request
from flask.sessions import SessionInterface

from db import db

_RETIRED_AT = '_retired_at'
# How long a retired id still answers with an empty session that is not saved. That covers
# requests already on their way, which must not replace the new cookie. After that the
# browser evidently never got the new cookie, and it gets a fresh session.
_RETIRED_GRACE_SECONDS = 60


def renew_session_id(session) -> None:
    """Store this session under a new id; ``save_session`` retires the old one."""
    session.sid = secrets.token_urlsafe(32)
    session.modified = True


class RenewableSessions(SessionInterface):
    """Flask-Session, plus the retired ids."""

    def __init__(self, backend):
        self.backend = backend

    def __getattr__(self, name):
        return getattr(self.backend, name)

    def _stored(self, sid):
        return self.backend._retrieve_session_data(self.backend._get_store_id(sid))

    def _is_retired_now(self, sid) -> bool:
        # MariaDB repeats what this request's transaction has already read. End it, as
        # the save that follows does anyway, to see what another request has stored.
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
        return _RETIRED_AT in (self._stored(sid) or {})

    def _retire(self, app, sid) -> None:
        marker = self.backend.session_class({_RETIRED_AT: time.time()}, sid=sid)
        self.backend._upsert_session(
            app.permanent_session_lifetime, marker, self.backend._get_store_id(sid))

    def open_session(self, app, request):
        session = self.backend.open_session(app, request)
        # Flask-Session keeps the cookie's id only when it found a stored session.
        cookie_sid = request.cookies.get(app.config['SESSION_COOKIE_NAME'])
        session.opened_sid = session.sid if session.sid == cookie_sid else None
        retired_at = session.get(_RETIRED_AT)
        if retired_at is not None:
            session = self.backend.session_class(sid=cookie_sid, permanent=self.backend.permanent)
            session.opened_sid = cookie_sid
            if time.time() - retired_at > _RETIRED_GRACE_SECONDS:
                session.sid = secrets.token_urlsafe(32)
                session.opened_sid = None
        return session

    def save_session(self, app, session, response):
        opened_sid = getattr(session, 'opened_sid', None)
        if opened_sid and session.sid == opened_sid and self._is_retired_now(opened_sid):
            app.logger.info('A late request did not save its retired session (%s)', request.endpoint)
            return
        self.backend.save_session(app, session, response)
        if opened_sid and session.sid != opened_sid:
            self._retire(app, opened_sid)
