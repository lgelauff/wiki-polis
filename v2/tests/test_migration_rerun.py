"""The migrations of the December 2026 release run again after they stopped halfway.

MariaDB keeps every table change made before the stop. SQLite does the same here: Python's
driver opens no transaction for a CREATE or ALTER.
"""
import io
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory

SCRIPTS = ScriptDirectory(str(Path(__file__).parents[1] / 'migrations'))
CHAIN = ['ab304e3a79cd', 'ab287f1a900d', 'ab677fe19a0d', '89f1bace2d47', 'c2714e8fb3a0', '71bca1ea23d4',
         'd87e5a4509ba', '2a67bade013c', '47f2e65ab09c', 'b84afc5812ad', 'dfc92a465b81']
# SQLite rebuilds the whole table for these; MariaDB changes one column per statement.
REBUILT = ('ab304e3a79cd', 'ab287f1a900d', 'd87e5a4509ba')


class Stopped(Exception):
    pass


def _upgrade(engine, revision, stop_before=None):
    """Run one upgrade; stop before the given CREATE or ALTER. Return how many it ran."""
    ran = 0

    def count(_conn, _cursor, statement, *_rest):
        nonlocal ran
        if statement.lstrip().upper().startswith(('CREATE', 'ALTER')):
            if ran == stop_before:
                raise Stopped()
            ran += 1

    with engine.connect() as conn:
        sa.event.listen(conn, 'before_cursor_execute', count)
        with Operations.context(MigrationContext.configure(conn)):
            SCRIPTS.get_revision(revision).module.upgrade()
        conn.commit()
    return ran


def _database(before):
    """The tables the chain builds on, with every migration before this one applied."""
    engine = sa.create_engine('sqlite://', poolclass=sa.StaticPool)
    with engine.begin() as conn:
        for table in ('conversations', 'participants', 'participations', 'featured_statements',
                      'published_reports'):
            conn.exec_driver_sql(f'CREATE TABLE {table} (id INTEGER NOT NULL PRIMARY KEY)')
            conn.exec_driver_sql(f'INSERT INTO {table} VALUES (7)')
        conn.exec_driver_sql('CREATE TABLE content_flags (id INTEGER NOT NULL PRIMARY KEY, '
                             'category VARCHAR(15) NOT NULL, detail TEXT)')
        conn.exec_driver_sql("INSERT INTO content_flags VALUES (7, 'privacy', 'Keep this.')")
    for revision in CHAIN[:CHAIN.index(before)]:
        _upgrade(engine, revision)
    return engine


def _schema(engine):
    with engine.connect() as conn:
        rows = conn.exec_driver_sql('SELECT type, name, sql FROM sqlite_master ORDER BY type, name').all()
        kept = conn.exec_driver_sql('SELECT id FROM conversations').all()
        flags = conn.exec_driver_sql('SELECT * FROM content_flags').all()
    return rows, kept, flags


def test_the_list_is_the_whole_chain_since_the_last_release():
    assert [script.revision for script in SCRIPTS.walk_revisions('b759c0de0001', CHAIN[-1])] == [
        *reversed(CHAIN), 'b759c0de0001']


@pytest.mark.parametrize('revision', CHAIN)
def test_an_upgrade_finishes_from_every_point_where_it_can_stop(revision):
    complete = _database(revision)
    statements = _upgrade(complete, revision)
    expected = _schema(complete)
    assert statements

    # Everything ran, but the revision was not recorded.
    _upgrade(complete, revision)
    assert _schema(complete) == expected

    for stop_before in range(0 if revision in REBUILT else statements):
        engine = _database(revision)
        with pytest.raises(Stopped):
            _upgrade(engine, revision, stop_before)
        _upgrade(engine, revision)
        assert _schema(engine) == expected, stop_before


def test_the_count_attempts_upgrade_finishes_when_only_its_new_column_exists():
    complete, engine = _database('d87e5a4509ba'), _database('d87e5a4509ba')
    _upgrade(complete, 'd87e5a4509ba')
    with engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE consultation_counts ADD COLUMN generation INTEGER "
                             "DEFAULT '0' NOT NULL")
    _upgrade(engine, 'd87e5a4509ba')
    columns = [{c['name']: (str(c['type']), c['nullable'], c['default'])
                for c in sa.inspect(db).get_columns('consultation_counts')} for db in (complete, engine)]
    assert columns[0] == columns[1]


@pytest.mark.parametrize('revision', REBUILT)
def test_on_mariadb_a_second_run_only_repeats_column_changes(revision, monkeypatch):
    """The statements MariaDB gets when every step before the stop is kept."""
    def statements():
        sql = io.StringIO()
        context = MigrationContext.configure(
            dialect_name='mysql', opts={'as_sql': True, 'output_buffer': sql})
        with Operations.context(context):
            SCRIPTS.get_revision(revision).module.upgrade()
        return [line.strip() for line in sql.getvalue().split(';') if line.strip()]

    first = statements()
    module = SCRIPTS.get_revision(revision).module
    if hasattr(module, 'has_column'):
        monkeypatch.setattr(module, 'has_column', lambda *_: True)
    again = statements()
    assert all(' MODIFY ' in line or ' CHANGE ' in line for line in again)
    assert again == [line for line in first if ' ADD ' not in line]
