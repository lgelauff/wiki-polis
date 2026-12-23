"""username linking opens when participation ends (#770)

Revision ID: c770a1b2c3d4
Revises: b759c0de0001
Create Date: 2026-12-23 17:00:00.000000

Adds ``conversations.linking_opens_at``: the moment participation ended and username
linking opened (owner D1, 2026-12-22). Linking then stays open until 30 days after
publication. Consultations published before this migration keep the column empty and
with it their old timeline (a 30-day wait after publication, then 30 days to link).

Consultations already in their Report phase and not yet published have ended
participation: they get the migration's time, so linking opens for them at deploy.

Rollback drops the column. Everything published by then falls back to the old timeline,
and any username linked during the Report window stays linked (linking is irreversible).
"""
from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa


revision = 'c770a1b2c3d4'
down_revision = 'b759c0de0001'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('conversations', schema=None) as batch_op:
        batch_op.add_column(sa.Column('linking_opens_at', sa.DateTime(), nullable=True))
    op.get_bind().execute(
        sa.text(
            'UPDATE conversations SET linking_opens_at = :now '
            'WHERE closed_at IS NULL AND phase_public_results = :true_'
        ),
        {'now': datetime.now(timezone.utc).replace(tzinfo=None), 'true_': True},
    )


def downgrade():
    with op.batch_alter_table('conversations', schema=None) as batch_op:
        batch_op.drop_column('linking_opens_at')
