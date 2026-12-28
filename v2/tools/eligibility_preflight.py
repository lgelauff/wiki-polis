"""Read-only counts before retiring legacy eligibility fields (#406).

Run from v2 with DATABASE_URL injected. The owner must still confirm real
production use, daily reuse and rechecks, and a verified backup.
"""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys

import sqlalchemy as sa

from migrations.versions.ab406e3c991d_retire_join_verdicts import preflight


def _engine(value):
    """Use a separate read-only connection without initializing Flask or sessions."""
    url = sa.engine.make_url(value)
    if url.drivername == 'mysql+pymysql':
        return sa.create_engine(url, hide_parameters=True, connect_args={'connect_timeout': 10})
    if url.drivername in ('sqlite', 'sqlite+pysqlite') and url.database and not url.query:
        path = Path(url.database)
        if path.is_absolute() and path.is_file():
            uri = path.resolve().as_uri() + '?mode=ro'
            return sa.create_engine('sqlite://', creator=lambda: sqlite3.connect(uri, uri=True))
    raise ValueError('Expected ToolsDB or an existing absolute SQLite path')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        engine = _engine(os.environ.get('DATABASE_URL', ''))
        with engine.connect() as conn:
            if conn.dialect.name == 'mysql':
                conn.exec_driver_sql('START TRANSACTION READ ONLY')
            counts = preflight(conn)
    except (sa.exc.SQLAlchemyError, OSError, RuntimeError, ValueError, ImportError):
        # Driver errors can include credentials, object names and other private data.
        print('Check DATABASE_URL, read access and the pre-upgrade schema. No counts returned.',
              file=sys.stderr)
        return 2
    print(json.dumps(counts, sort_keys=True))
    if counts['legacy_rows'] or not counts['completed_verdicts']:
        print('Stop. Review legacy data or missing evidence of completed verdicts.', file=sys.stderr)
        return 1
    print('Counts checked. Confirm production reuse, rechecks and backup separately.', file=sys.stderr)
    return 0


if __name__ == '__main__':
    sys.exit(main())
