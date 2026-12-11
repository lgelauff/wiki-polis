"""The staff-run marker on reminders (owner, 2026-12-10): a staff run is a moment of its own.

The migration adds ``reminders.staff_run``, puts it in the one-per-moment key, marks the
existing staff runs, and goes down again. SQLite here; MariaDB is checked on staging.
"""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory

from db import db

VERSIONS = Path(__file__).parents[1] / 'migrations' / 'versions'
REVISION = 'b6c7d8e9f0a1'


def _migration():
    spec = spec_from_file_location('staff_run_migration',
                                   VERSIONS / f'{REVISION}_add_reminder_staff_run.py')
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _old_schema(conn):
    """reminders and reminder_deliveries as the previous head has them (the parts that
    matter here), with four reminders:

    1. a staff run: recorded in the request that made it;
    2. a queued participant reminder, recorded later by a run;
    3. a queued participant reminder, not recorded yet;
    4. a staff run on another moment, with one delivery row.
    """
    metadata = sa.MetaData()
    sa.Table(
        'reminders', metadata,
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('conversation_id', sa.Integer, nullable=False),
        sa.Column('reminder_type', sa.String(32), nullable=False),
        sa.Column('phase_key', sa.String(32), nullable=False, server_default=''),
        sa.Column('send_day', sa.Date, nullable=False),
        sa.Column('created_by_id', sa.Integer, nullable=True),
        sa.Column('created_at', sa.DateTime, nullable=False),
        sa.Column('triggered_by_id', sa.Integer, nullable=True),
        sa.Column('triggered_at', sa.DateTime, nullable=True),
        sa.Column('recorded_at', sa.DateTime, nullable=True),
        sa.UniqueConstraint('conversation_id', 'reminder_type', 'phase_key', 'send_day',
                            name='uq_reminder_moment'),
    )
    sa.Index('ix_reminders_conversation_id', metadata.tables['reminders'].c.conversation_id)
    sa.Table(
        'reminder_deliveries', metadata,
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('reminder_id', sa.Integer, nullable=False),
    )
    metadata.create_all(conn)
    conn.execute(sa.text(
        'INSERT INTO reminders (id, conversation_id, reminder_type, phase_key, send_day, '
        'created_by_id, created_at, triggered_at, recorded_at) VALUES '
        "(1, 7, 'phase_opened', 'submission', '2026-12-10', 1, "
        "'2026-12-10 09:00:00.500000', '2026-12-10 09:00:00', '2026-12-10 09:00:00'), "
        "(2, 7, 'phase_closing', 'submission', '2026-12-10', 1, "
        "'2026-12-09 15:00:00', '2026-12-10 06:00:00', '2026-12-10 06:00:00'), "
        "(3, 7, 'phase_opened', 'submission', '2026-12-11', 1, "
        "'2026-12-10 08:00:00', NULL, NULL), "
        "(4, 8, 'phase_opened', 'submission', '2026-12-10', 1, "
        "'2026-12-10 10:00:00', '2026-12-10 10:00:00', '2026-12-10 10:00:00')"))
    conn.execute(sa.text('INSERT INTO reminder_deliveries (id, reminder_id) VALUES (1, 1), (2, 4)'))


def _upgraded(conn):
    migration = _migration()
    _old_schema(conn)
    migration.op = Operations(MigrationContext.configure(conn))
    migration.upgrade()
    return migration


def _insert(conn, values):
    with conn.begin_nested():
        conn.execute(sa.text(
            'INSERT INTO reminders (conversation_id, reminder_type, phase_key, send_day, '
            f'created_at, staff_run) VALUES {values}'))


def _staff(conn):
    return dict(conn.execute(sa.text('SELECT id, staff_run FROM reminders ORDER BY id')).all())


def test_the_migration_is_on_the_previous_head_and_in_the_single_line():
    migration = _migration()
    assert (migration.revision, migration.down_revision) == (REVISION, 'a5b6c7d8e9f1')
    script = ScriptDirectory(str(VERSIONS.parent))
    [head] = script.get_heads()
    assert REVISION in {rev.revision for rev in script.walk_revisions('base', head)}


def test_upgrade_marks_the_staff_runs_and_keys_the_moment_on_them():
    engine = sa.create_engine('sqlite://')
    with engine.begin() as conn:
        _upgraded(conn)
        assert _staff(conn) == {1: True, 2: False, 3: False, 4: True}
        # A participant reminder beside the staff run of the same moment.
        _insert(conn, "(7, 'phase_opened', 'submission', '2026-12-10', '2026-12-10 11:00:00', 0)")
        # A second staff run of that moment is still refused, as is a second participant one.
        for staff_run in (1, 0):
            with pytest.raises(sa.exc.IntegrityError):
                _insert(conn, "(7, 'phase_opened', 'submission', '2026-12-10', "
                              f"'2026-12-10 12:00:00', {staff_run})")
        # A new row is a participant reminder unless it says otherwise.
        conn.execute(sa.text(
            'INSERT INTO reminders (conversation_id, reminder_type, phase_key, send_day, '
            "created_at) VALUES (9, 'results', '', '2026-12-10', '2026-12-10 12:00:00')"))
        assert conn.execute(sa.text(
            'SELECT staff_run FROM reminders WHERE conversation_id = 9')).scalar() == 0


def test_downgrade_drops_only_the_staff_runs_the_old_key_cannot_hold():
    engine = sa.create_engine('sqlite://')
    with engine.begin() as conn:
        migration = _upgraded(conn)
        _insert(conn, "(7, 'phase_opened', 'submission', '2026-12-10', '2026-12-10 11:00:00', 0)")
        migration.downgrade()
        assert 'staff_run' not in {c['name'] for c in sa.inspect(conn).get_columns('reminders')}
        # Staff run 1 shared its moment with the participant reminder: gone, with its row.
        # Staff run 4 had its moment to itself: kept, with its row.
        assert [row[0] for row in conn.execute(sa.text('SELECT id FROM reminders ORDER BY id'))] \
            == [2, 3, 4, 5]
        assert conn.execute(sa.text(
            'SELECT reminder_id FROM reminder_deliveries ORDER BY id')).scalars().all() == [4]
        with pytest.raises(sa.exc.IntegrityError):
            with conn.begin_nested():
                conn.execute(sa.text(
                    'INSERT INTO reminders (conversation_id, reminder_type, phase_key, '
                    "send_day, created_at) VALUES (8, 'phase_opened', 'submission', "
                    "'2026-12-10', '2026-12-10 12:00:00')"))


def test_upgrade_after_a_downgrade_works_again():
    engine = sa.create_engine('sqlite://')
    with engine.begin() as conn:
        migration = _upgraded(conn)
        migration.downgrade()
        migration.upgrade()
        _insert(conn, "(8, 'phase_opened', 'submission', '2026-12-10', '2026-12-10 12:00:00', 0)")


def test_the_model_and_the_migration_make_the_same_column_and_key(app):
    engine = sa.create_engine('sqlite://')
    with engine.begin() as conn:
        _upgraded(conn)
        migrated = {c['name']: (str(c['type']), c['nullable'])
                    for c in sa.inspect(conn).get_columns('reminders')}
        keys = {u['name']: sorted(u['column_names'])
                for u in sa.inspect(conn).get_unique_constraints('reminders')}
    model = {c['name']: (str(c['type']), c['nullable'])
             for c in sa.inspect(db.engine).get_columns('reminders')}
    assert migrated['staff_run'] == model['staff_run']
    assert keys == {u['name']: sorted(u['column_names'])
                    for u in sa.inspect(db.engine).get_unique_constraints('reminders')}
