"""Opt into closing new statements before a scheduled Explore transition (#304).

Existing schedules stay unchanged. A downgrade drops the pending option but
leaves any closure already applied in the existing manual switch.
"""
from alembic import op
import sqlalchemy as sa

from migrations.rerun import has_column


revision = 'ab304e3a79cd'
down_revision = 'b759c0de0001'
branch_labels = None
depends_on = None


def upgrade():
    if has_column('conversations', 'scheduled_close_statements'):
        return
    with op.batch_alter_table('conversations') as batch:
        batch.add_column(sa.Column('scheduled_close_statements', sa.Boolean(),
                                   nullable=False, server_default=sa.false()))


def downgrade():
    with op.batch_alter_table('conversations') as batch:
        batch.drop_column('scheduled_close_statements')
