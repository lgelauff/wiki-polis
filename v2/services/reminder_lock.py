"""The reminder run lock (#589): one reminder run at a time.

On MariaDB the lock is a named lock, named per database, held on a connection
of its own for the whole run. SQLite (tests, local) has one process, so there
the lock is always held. ``services.reminder_batch`` takes it around a run and
checks ``held()`` before each message.
"""

import hashlib
import logging
from contextlib import contextmanager

import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError

from db import db

log = logging.getLogger(__name__)

_LOCK_NAME = 'proto-reminder-batch'
_LOCK_NAME_MAX = 64           # MySQL/MariaDB limit on a named lock


def lock_name(database: str | None) -> str:
    """The run lock's name for one database (#589).

    Named locks are server-wide, and production and staging use databases on
    the same ToolsDB server, so the name carries the database: it differs per
    tool and stays the same within one. A name that would pass the 64-character
    limit carries a hash of the database name instead.
    """
    if not database:
        return _LOCK_NAME
    name = f'{_LOCK_NAME}:{database}'
    if len(name) <= _LOCK_NAME_MAX:
        return name
    digest = hashlib.sha256(database.encode('utf-8')).hexdigest()
    return f'{_LOCK_NAME}:{digest}'[:_LOCK_NAME_MAX]


class BatchBusy(RuntimeError):
    """Another reminder run holds the lock."""


class LockLost(RuntimeError):
    """The run no longer holds the lock, so another run may have started."""


class _NoLock:
    """SQLite (tests, local) has one process anyway."""

    def held(self) -> bool:
        return True


class _NamedLock:
    """A MariaDB named lock on a connection of its own.

    A named lock belongs to the connection that took it. The session hands its
    connection back to the pool at every commit, so the lock is held on a
    separate connection that stays open for the whole run.
    """

    def __init__(self, connection, name):
        self._connection = connection
        self._name = name

    def held(self) -> bool:
        try:
            return self._connection.execute(
                sa.text('SELECT IS_USED_LOCK(:n) = CONNECTION_ID()'), {'n': self._name}
            ).scalar() == 1
        except DBAPIError:
            return False        # the connection died, and the lock with it


@contextmanager
def single_flight(engine=None):
    """One reminder run at a time. Yields the lock; check ``held()`` before each send."""
    engine = engine or db.engine
    if engine.dialect.name not in ('mysql', 'mariadb'):
        yield _NoLock()
        return
    connection = engine.connect()
    try:
        database = connection.execute(sa.text('SELECT DATABASE()')).scalar()
        if not database:
            log.warning('reminders: no database selected; the run lock is not per tool')
        name = lock_name(database)
        got = connection.execute(sa.text('SELECT GET_LOCK(:n, 0)'), {'n': name}).scalar()
        if got != 1:
            raise BatchBusy()
        try:
            yield _NamedLock(connection, name)
        finally:
            try:
                connection.execute(sa.text('SELECT RELEASE_LOCK(:n)'), {'n': name})
            except DBAPIError:
                # A rollback on return to the pool does not release a GET_LOCK, so a
                # pooled connection would keep holding it. Discard the connection: the
                # lock ends when the server closes it.
                connection.invalidate()
                log.warning('reminders: could not release the run lock; '
                            'the connection is discarded, and the lock ends with it')
    finally:
        connection.close()
