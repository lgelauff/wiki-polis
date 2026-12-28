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
