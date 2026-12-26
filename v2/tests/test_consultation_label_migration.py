"""Upgrade an existing schema with no labels. Check MariaDB types and SQLite rollback."""
from importlib import import_module

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.dialects import mysql


def test_label_migration_and_rollback():
    migration = import_module('migrations.versions.89f1bace2d47_consultation_labels')
    with sa.create_engine('sqlite://').begin() as conn:
        for table in ('conversations', 'participants'):
            conn.exec_driver_sql(f'CREATE TABLE {table} (id INTEGER PRIMARY KEY)')
            conn.exec_driver_sql(f'INSERT INTO {table} VALUES (7)')
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
            assert set(sa.inspect(conn).get_table_names()) == {
                'conversations', 'participants', 'consultation_labels', 'conversation_labels',
                'consultation_counts'}
            migration.downgrade()
            assert set(sa.inspect(conn).get_table_names()) == {'conversations', 'participants'}
            assert conn.exec_driver_sql('SELECT id FROM conversations').scalar() == 7

    statements = []
    dialect = mysql.dialect()
    engine = sa.create_mock_engine('mysql+pymysql://',
        lambda sql, *_args, **_kwargs: statements.append(str(sql.compile(dialect=dialect))))
    with Operations.context(MigrationContext.configure(engine)):
        migration.upgrade()
    assert 'utf8mb4_bin' in statements[0]
