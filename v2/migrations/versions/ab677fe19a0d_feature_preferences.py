"""Store optional interface settings on the account (#677).

Only explicit choices get a row. Downgrade discards those choices.
"""
from alembic import op
import sqlalchemy as sa

from migrations.rerun import create_table


revision = 'ab677fe19a0d'
down_revision = 'ab287f1a900d'
branch_labels = None
depends_on = None


def upgrade():
    create_table(
        'feature_preferences',
        sa.Column('participant_id', sa.Integer(), sa.ForeignKey('participants.id', ondelete='CASCADE'),
                  primary_key=True),
        sa.Column('feature', sa.String(64), primary_key=True),
        sa.Column('enabled', sa.Boolean(), nullable=False),
    )


def downgrade():
    op.drop_table('feature_preferences')
