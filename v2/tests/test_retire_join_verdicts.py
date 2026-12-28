"""#406 item 3. Refuse data loss and leave per-policy verdicts alone."""

from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory

from db import EligibilityVerdict


LEGACY = {'eligibility_status', 'eligibility_checked_at', 'eligibility_detail'}


@pytest.fixture
def database():
    script = ScriptDirectory(str(Path(__file__).parents[1] / 'migrations'))
    migration = script.get_revision('ab406e3c991d').module
    metadata = sa.MetaData()
    sa.Table('participants', metadata, sa.Column('id', sa.Integer, primary_key=True))
    sa.Table(
        'participations', metadata,
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('pseudonym', sa.String(80), nullable=False, unique=True),
        sa.Column('eligibility_status', sa.String(16)),
        sa.Column('eligibility_checked_at', sa.DateTime),
        sa.Column('eligibility_detail', sa.JSON),
        sa.CheckConstraint('pseudonym = LOWER(pseudonym)', name='pseudonym_lowercase'),
    )
    verdicts = EligibilityVerdict.__table__.to_metadata(metadata)
    with sa.create_engine('sqlite://').begin() as conn:
        metadata.create_all(conn)
        conn.execute(sa.text("INSERT INTO participants VALUES (1)"))
        conn.execute(sa.text("INSERT INTO participations (id, pseudonym) VALUES (1, 'calm-otter')"))
        conn.execute(verdicts.insert().values(
            participant_id=1, policy_id='demo', verdict='eligible',
            attempted_at=sa.func.now(), checked_at=sa.func.now(),
        ))
        with Operations.context(MigrationContext.configure(conn)):
            yield conn, migration


def _columns(conn):
    return {col['name']: col for col in sa.inspect(conn).get_columns('participations')}


def test_only_empty_fields_are_removed_and_the_schema_can_be_restored(database):
    conn, migration = database
    verdicts = sa.text('SELECT * FROM eligibility_verdicts')
    before = conn.execute(verdicts).one()
    migration.upgrade()
    assert set(_columns(conn)) == {'id', 'pseudonym'}
    assert conn.execute(sa.text('SELECT pseudonym FROM participations')).scalar_one() == 'calm-otter'
    assert conn.execute(verdicts).one() == before
    for name in ('calm-otter', 'Uppercase'):
        with pytest.raises(sa.exc.IntegrityError):
            conn.execute(sa.text('INSERT INTO participations (pseudonym) VALUES (:name)'), {'name': name})
    migration.downgrade()
    fields = _columns(conn)
    assert set(fields) == {'id', 'pseudonym', *LEGACY}
    assert all(fields[name]['nullable'] for name in LEGACY)
    restored = conn.execute(sa.text('SELECT * FROM participations')).mappings().one()
    assert all(restored[name] is None for name in LEGACY)
    assert conn.execute(verdicts).one() == before


@pytest.mark.parametrize(('field', 'value'), [
    ('eligibility_status', 'eligible'),
    ('eligibility_checked_at', '2026-01-03 14:06:30'),
    ('eligibility_detail', '{"note": "private"}'),
    ('eligibility_detail', 'null'),  # JSON null is still a stored value.
])
def test_refuses_any_populated_field_without_exposing_or_changing_it(database, field, value):
    conn, migration = database
    conn.execute(sa.text(f'UPDATE participations SET {field} = :value'), {'value': value})
    with pytest.raises(RuntimeError, match='still contain data') as error:
        migration.upgrade()
    assert value not in str(error.value)
    assert LEGACY <= _columns(conn).keys()
    assert conn.execute(sa.text(f'SELECT {field} FROM participations')).scalar_one() == value


@pytest.mark.parametrize('incomplete', [False, True])
def test_requires_the_replacement_table_before_removing_anything(database, incomplete):
    conn, migration = database
    conn.execute(sa.text('DROP TABLE eligibility_verdicts'))
    if incomplete:
        conn.execute(sa.text('CREATE TABLE eligibility_verdicts (id INTEGER PRIMARY KEY)'))
    with pytest.raises(RuntimeError, match='eligibility_verdicts'):
        migration.upgrade()
    assert LEGACY <= _columns(conn).keys()


def test_preflight_returns_only_aggregate_counts_and_preserves_every_field(database):
    conn, migration = database
    assert migration.preflight(conn) == {'completed_verdicts': 1, 'legacy_rows': 0}
    conn.exec_driver_sql("UPDATE participations SET eligibility_detail = 'null'")
    conn.exec_driver_sql("UPDATE eligibility_verdicts SET verdict = NULL, checked_at = NULL")
    assert migration.preflight(conn) == {'completed_verdicts': 0, 'legacy_rows': 1}
    with pytest.raises(RuntimeError, match='still contain data'):
        migration.upgrade()
    assert LEGACY <= _columns(conn).keys()


def test_preflight_rejects_already_upgraded_schema(database):
    conn, migration = database
    migration.upgrade()
    with pytest.raises(RuntimeError, match='pre-upgrade'):
        migration.preflight(conn)


def test_preflight_cli_reads_only_existing_files_and_never_logs_credentials(
        database, tmp_path, monkeypatch, capsys):
    import json
    import sys

    from tools import eligibility_preflight as check

    monkeypatch.setattr(sys, 'argv', ['preflight'])
    monkeypatch.setenv('DATABASE_URL', 'unsafe://user:Private@localhost/Private')
    assert check.main() == 2
    assert 'Private' not in capsys.readouterr().err
    path = tmp_path / 'readonly.sqlite'
    monkeypatch.setenv('DATABASE_URL', f'sqlite:///{path}')
    assert check.main() == 2 and not path.exists()
    conn, _ = database
    # Export an isolated snapshot of the transaction without committing it.
    with sa.create_engine(f'sqlite:///{path}').begin() as copy:
        copy.connection.driver_connection.executescript(
            '\n'.join(conn.connection.driver_connection.iterdump()))
    before = path.read_bytes()
    assert check.main() == 0
    assert json.loads(capsys.readouterr().out) == {'completed_verdicts': 1, 'legacy_rows': 0}
    with check._engine(f'sqlite:///{path}').connect() as readonly:
        with pytest.raises(sa.exc.OperationalError, match='readonly'):
            readonly.exec_driver_sql('DELETE FROM participations')
    assert path.read_bytes() == before
    with sa.create_engine(f'sqlite:///{path}').begin() as copy:
        copy.exec_driver_sql("UPDATE participations SET eligibility_status='Private'")
    assert check.main() == 1
    output = capsys.readouterr()
    assert json.loads(output.out)['legacy_rows'] == 1
    assert 'Private' not in output.out + output.err
