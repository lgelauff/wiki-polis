"""Let a migration run again from its start after it stopped halfway.

MariaDB saves each table change at once, and Alembic records the revision only after the
last one. When a migration stops in between, `deploy.sh --migrate` runs all of it again.
Use these for each CREATE TABLE and ADD COLUMN: they skip what already exists. A change of
an existing column can simply be repeated.
"""
import sqlalchemy as sa
from alembic import op


def _existing():
    """The current schema, or None when Alembic only writes the SQL out (`--sql`)."""
    return None if op.get_context().as_sql else sa.inspect(op.get_bind())


def create_table(name, *columns):
    existing = _existing()
    if existing is None or not existing.has_table(name):
        op.create_table(name, *columns)
        return
    # An index is a statement of its own, after the table's.
    present = {index['name'] for index in existing.get_indexes(name)}
    for index in sa.Table(name, sa.MetaData(), *columns).indexes:
        if index.name not in present:
            op.create_index(index.name, name, [column.name for column in index.columns])


def has_column(table, name):
    existing = _existing()
    return existing is not None and name in {column['name'] for column in existing.get_columns(table)}
