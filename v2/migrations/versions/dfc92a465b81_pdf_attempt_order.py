"""Rotate missing public PDFs after a worker attempt (#766)."""
from alembic import op
import sqlalchemy as sa

from migrations.rerun import has_column

revision = 'dfc92a465b81'
down_revision = 'b84afc5812ad'
branch_labels = None
depends_on = None


def upgrade():
    if has_column('published_reports', 'pdf_last_attempt_at'):
        return
    op.add_column('published_reports', sa.Column('pdf_last_attempt_at', sa.DateTime(), nullable=True))


def downgrade():
    op.drop_column('published_reports', 'pdf_last_attempt_at')
