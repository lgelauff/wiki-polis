"""Requests to organize a new consultation (#291)."""
from alembic import op
import sqlalchemy as sa

from migrations.rerun import create_table

revision = '71bca1ea23d4'
down_revision = 'c2714e8fb3a0'
branch_labels = None
depends_on = None


def upgrade():
    create_table(
        'consultation_requests',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('participant_id', sa.Integer(), sa.ForeignKey('participants.id', ondelete='CASCADE'),
                  nullable=False, index=True),
        sa.Column('active_for', sa.Integer(), unique=True),
        sa.Column('conversation_id', sa.Integer(), sa.ForeignKey('conversations.id', ondelete='SET NULL')),
        sa.Column('title', sa.String(255), nullable=False),
        sa.Column('purpose', sa.Text(), nullable=False),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('reason', sa.String(500)),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )


def downgrade():
    op.drop_table('consultation_requests')
