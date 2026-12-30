"""Upgrade an existing schema with no labels. Check MariaDB types and SQLite rollback."""
import io
from importlib import import_module

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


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

    sql = io.StringIO()
    with Operations.context(MigrationContext.configure(
            dialect_name='mysql', opts={'as_sql': True, 'output_buffer': sql})):
        migration.upgrade()
    assert 'utf8mb4_bin' in sql.getvalue().split(';')[0]
