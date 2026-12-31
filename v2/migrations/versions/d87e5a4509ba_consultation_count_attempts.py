"""Retain the last attempt when aggregate counts are unavailable (#500)."""
from alembic import op
import sqlalchemy as sa

from migrations.rerun import has_column

revision = 'd87e5a4509ba'
down_revision = '71bca1ea23d4'
branch_labels = None
depends_on = None

_COUNTERS = ('participants', 'statements', 'responses')


def upgrade():
    generation_exists = has_column('consultation_counts', 'generation')
    with op.batch_alter_table('consultation_counts') as batch:
        if not generation_exists:
            batch.add_column(sa.Column('generation', sa.Integer(), nullable=False, server_default='0'))
        batch.alter_column('taken_at', existing_type=sa.DateTime(), nullable=True)
        for column in _COUNTERS:
            batch.alter_column(column, existing_type=sa.Integer(), nullable=True)


def downgrade():
    # Earlier versions represent unavailable counts by an absent row.
    op.execute('DELETE FROM consultation_counts '
               'WHERE taken_at IS NULL OR participants IS NULL OR statements IS NULL OR responses IS NULL')
    with op.batch_alter_table('consultation_counts') as batch:
        for column in _COUNTERS:
            batch.alter_column(column, existing_type=sa.Integer(), nullable=False)
        batch.alter_column('taken_at', existing_type=sa.DateTime(), nullable=False)
        batch.drop_column('generation')
