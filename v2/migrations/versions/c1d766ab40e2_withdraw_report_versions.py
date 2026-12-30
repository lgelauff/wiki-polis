"""Let a site admin withdraw an earlier version of a published report (#766)."""
from alembic import op
import sqlalchemy as sa

revision = 'c1d766ab40e2'
down_revision = 'dfc92a465b81'
branch_labels = None
depends_on = None


def _has_column():
    columns = sa.inspect(op.get_bind()).get_columns('published_reports')
    return 'withdrawn_at' in {column['name'] for column in columns}


def upgrade():
    # MariaDB commits DDL at once: a run stopped before the revision was recorded left the column.
    if not _has_column():
        op.add_column('published_reports', sa.Column('withdrawn_at', sa.DateTime(), nullable=True))


def downgrade():
    # Without the column every withdrawn version is public again.
    if _has_column():
        op.drop_column('published_reports', 'withdrawn_at')
