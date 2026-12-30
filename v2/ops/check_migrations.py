"""Exit 3 when the database lacks migrations of the checked-out code (deploy.sh without --migrate).

A database ahead of the code (a rollback of only the code) passes, as in the
``process-phase-schedules`` command. Run from ``v2/``: ``python -m ops.check_migrations``.
"""
import sys

from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory

from app import create_app
from db import db

MIGRATIONS_PENDING = 3


def main():
    app = create_app()
    with app.app_context(), db.engine.connect() as connection:
        current = set(MigrationContext.configure(connection).get_current_heads())
        script = ScriptDirectory.from_config(app.extensions['migrate'].migrate.get_config())
    heads = set(script.get_heads())
    known = {revision.revision for revision in script.walk_revisions()}
    behind = current != heads and current <= known
    print(f'database at {sorted(current)}, code expects {sorted(heads)}: '
          f'{"migrations pending" if behind else "ok"}')
    return MIGRATIONS_PENDING if behind else 0


if __name__ == '__main__':
    sys.exit(main())
