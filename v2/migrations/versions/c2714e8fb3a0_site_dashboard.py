"""Private dashboard preferences and aggregate access code entries (#664)."""
from alembic import op
import sqlalchemy as sa

from migrations.rerun import create_table, has_column


revision = 'c2714e8fb3a0'
down_revision = '89f1bace2d47'
branch_labels = None
depends_on = None


def upgrade():
    create_table(
        'dashboard_preferences',
        sa.Column('participant_id', sa.Integer(), sa.ForeignKey('participants.id', ondelete='CASCADE'),
                  primary_key=True),
        sa.Column('conversation_id', sa.Integer(), sa.ForeignKey('conversations.id', ondelete='CASCADE'),
                  primary_key=True),
        sa.Column('listing', sa.String(12), nullable=False),
    )
    for name in ('code_entries_accepted', 'code_entries_invalid'):
        if not has_column('conversations', name):
            op.add_column('conversations', sa.Column(name, sa.BigInteger(), nullable=False,
                                                     server_default='0'))


def downgrade():
    op.drop_column('conversations', 'code_entries_invalid')
    op.drop_column('conversations', 'code_entries_accepted')
    op.drop_table('dashboard_preferences')
