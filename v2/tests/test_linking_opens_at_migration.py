"""The linking_opens_at migration (#770): up, the Report-window backfill, and down."""

from datetime import datetime
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

MIGRATION_PATH = (
    Path(__file__).parents[1] / 'migrations' / 'versions'
    / 'c770a1b2c3d4_add_linking_opens_at.py'
)


def _migration_module():
    spec = spec_from_file_location('linking_opens_at_migration', MIGRATION_PATH)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _columns(connection):
    return {column['name'] for column in sa.inspect(connection).get_columns('conversations')}


def test_upgrade_opens_linking_only_for_unpublished_report_windows_and_downgrade_drops_it():
    migration = _migration_module()
    metadata = sa.MetaData()
    sa.Table(
        'conversations', metadata,
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('closed_at', sa.DateTime, nullable=True),
        sa.Column('phase_public_results', sa.Boolean, nullable=False),
    )
    engine = sa.create_engine('sqlite://')
    metadata.create_all(engine)
    published = datetime(2026, 11, 1, 12, 0)

    with engine.begin() as connection:
        connection.execute(sa.text(
            'INSERT INTO conversations (id, closed_at, phase_public_results) VALUES '
            '(1, NULL, 1), '         # in the Report window, not published
            '(2, :published, 1), '   # published before the rule: legacy
            '(3, NULL, 0)'           # participation still running
        ), {'published': published})
        migration.op = Operations(MigrationContext.configure(connection))

        migration.upgrade()

        rows = dict(connection.execute(sa.text(
            'SELECT id, linking_opens_at FROM conversations ORDER BY id'
        )).all())
        assert rows[1] is not None
        assert rows[2] is None and rows[3] is None

        migration.downgrade()

        assert 'linking_opens_at' not in _columns(connection)
        assert connection.execute(sa.text('SELECT COUNT(*) FROM conversations')).scalar() == 3
