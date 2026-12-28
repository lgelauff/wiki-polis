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

    @staticmethod
    def _marker_id(sid) -> str:
        # Beside the session, not in it, so a late save cannot overwrite the mark. A
        # cookie cannot name it either: those always get Flask-Session's own prefix.
        return f'retired:{sid}'

    def _retired_at(self, sid) -> float | None:
        marker = self.backend._retrieve_session_data(self._marker_id(sid))
        return marker['at'] if marker else None

    def _retire(self, app, sid) -> None:
        self.backend._upsert_session(app.permanent_session_lifetime,
                                     self.backend.session_class({'at': time.time()}),
                                     self._marker_id(sid))
        self.backend._delete_session(self.backend._get_store_id(sid))

    def open_session(self, app, request):
        session = self.backend.open_session(app, request)
        cookie_sid = request.cookies.get(app.config['SESSION_COOKIE_NAME'])
        session.opened_sid = None
        if not cookie_sid:
            return session
        retired_at = self._retired_at(cookie_sid)
        if retired_at is None:
            # Flask-Session keeps the cookie's id only when it found a stored session.
            session.opened_sid = cookie_sid if session.sid == cookie_sid else None
            return session
        session = self.backend.session_class(permanent=self.backend.permanent,
                                             sid=secrets.token_urlsafe(32))
        session.opened_sid = None
        if time.time() - retired_at <= _RETIRED_GRACE_SECONDS:
            session.sid = session.opened_sid = cookie_sid
        return session

    def save_session(self, app, session, response):
        opened_sid = getattr(session, 'opened_sid', None)
        if opened_sid and session.sid != opened_sid:
            self._retire(app, opened_sid)  # first, so a failure cannot leave the old login
        elif opened_sid:
            # MariaDB repeats what this request's transaction has already read. End it, as
            # the save below does anyway, to see what another request has stored.
            try:
                db.session.commit()
            except Exception as exc:
                db.session.rollback()
                app.logger.warning('Could not commit before saving the session: %s',
                                   type(exc).__name__)
            if self._retired_at(opened_sid) is not None:
                app.logger.info('A late request did not save its retired session (%s)',
                                request.endpoint)
                return
        self.backend.save_session(app, session, response)
