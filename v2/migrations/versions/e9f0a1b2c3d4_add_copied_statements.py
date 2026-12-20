"""where a duplicated consultation's statements came from (#408)

Revision ID: e9f0a1b2c3d4
Revises: d8e9f0a1b2c3
Create Date: 2026-12-20 14:00:00.000000

Adds ``copied_statements``: one row per statement a duplicate re-created in the copy's own
Polis conversation, holding the source conversation id, the original statement id (tid) and
whether a participant wrote it. Ids only, no text, no names. A new, empty table, so nothing
changes on deploy; rollback drops it and the provenance it held.
"""
from alembic import op
import sqlalchemy as sa


revision = 'e9f0a1b2c3d4'
down_revision = 'd8e9f0a1b2c3'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'copied_statements',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('conversation_id', sa.Integer(), nullable=False),
        sa.Column('polis_statement_id', sa.Integer(), nullable=True),
        sa.Column('source_conversation_id', sa.Integer(), nullable=False),
        sa.Column('source_statement_id', sa.Integer(), nullable=False),
        sa.Column('by_participant', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ['conversation_id'], ['conversations.id'], ondelete='CASCADE',
        ),
        sa.UniqueConstraint('conversation_id', 'source_statement_id',
                            name='uq_copied_statements_conv_source_tid'),
    )


def downgrade():
    op.drop_table('copied_statements')
