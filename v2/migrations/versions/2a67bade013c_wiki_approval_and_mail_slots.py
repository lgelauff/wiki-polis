"""Require local wiki confirmation and reserve anonymous mail capacity (#725, #589)."""
from alembic import op
import sqlalchemy as sa

from migrations.rerun import create_table

revision = '2a67bade013c'
down_revision = 'd87e5a4509ba'
branch_labels = None
depends_on = None


def upgrade():
    create_table('reminder_wiki_approvals',
                 sa.Column('wiki', sa.String(64), primary_key=True),
                 sa.Column('reference', sa.String(512), nullable=False))
    create_table('reminder_mail_slots',
                 sa.Column('id', sa.Integer(), primary_key=True),
                 sa.Column('expires_at', sa.DateTime(), nullable=False))


def downgrade():
    op.drop_table('reminder_mail_slots')
    op.drop_table('reminder_wiki_approvals')
