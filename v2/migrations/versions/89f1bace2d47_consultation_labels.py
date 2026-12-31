"""Private consultation labels and aggregate snapshots (#499, #500)."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

from migrations.rerun import create_table


revision = '89f1bace2d47'
down_revision = 'ab677fe19a0d'
branch_labels = None
depends_on = None


def upgrade():
    create_table(
        'consultation_labels',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('name', sa.String(50), nullable=False),
        sa.Column('name_key', sa.String(150).with_variant(
            mysql.VARCHAR(150, charset='utf8mb4', collation='utf8mb4_bin'), 'mysql', 'mariadb'),
            nullable=False, unique=True),
        sa.Column('kind', sa.String(16), nullable=False),
        sa.Column('colour', sa.String(16), nullable=False),
        sa.Column('description', sa.String(255), nullable=False),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('participants.id', ondelete='SET NULL')),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    create_table(
        'conversation_labels',
        sa.Column('conversation_id', sa.Integer(), sa.ForeignKey('conversations.id', ondelete='CASCADE'),
                  primary_key=True),
        sa.Column('label_id', sa.Integer(), sa.ForeignKey('consultation_labels.id', ondelete='CASCADE'),
                  primary_key=True),
    )
    create_table(
        'consultation_counts',
        sa.Column('conversation_id', sa.Integer(), sa.ForeignKey('conversations.id', ondelete='CASCADE'),
                  primary_key=True),
        sa.Column('participants', sa.Integer(), nullable=False),
        sa.Column('statements', sa.Integer(), nullable=False),
        sa.Column('responses', sa.Integer(), nullable=False),
        sa.Column('taken_at', sa.DateTime(), nullable=False),
    )


def downgrade():
    op.drop_table('consultation_counts')
    op.drop_table('conversation_labels')
    op.drop_table('consultation_labels')
