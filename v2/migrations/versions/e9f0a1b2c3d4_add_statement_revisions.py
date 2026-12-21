"""statements can be corrected; corrections are kept per statement (#600)

Revision ID: e9f0a1b2c3d4
Revises: ec8d7db6715c
Create Date: 2026-12-14 03:00:00.000000

Adds the ``statement_revisions`` table: one row per correction of a statement's text,
with the text before and after and who made it. A row belongs to the statement
(conversation and Polis statement id), not to a featured selection, so removing and
re-selecting a featured statement keeps its corrections (owner, 2026-12-20). Existing
rows are untouched. Rollback: export statement_revisions first, as the corrections'
history is dropped; a featured statement's cached text keeps its latest correction.
"""
from alembic import op
import sqlalchemy as sa


revision = 'e9f0a1b2c3d4'
down_revision = 'ec8d7db6715c'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'statement_revisions',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('conversation_id', sa.Integer(),
                  sa.ForeignKey('conversations.id', ondelete='CASCADE'), nullable=False),
        sa.Column('polis_statement_id', sa.Integer(), nullable=False),
        sa.Column('old_text', sa.Text(), nullable=False),
        sa.Column('new_text', sa.Text(), nullable=False),
        sa.Column('actor_participant_id', sa.Integer(),
                  sa.ForeignKey('participants.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_statement_revisions_statement',
                    'statement_revisions', ['conversation_id', 'polis_statement_id'])


def downgrade():
    # No drop_index first: MariaDB refuses to drop an index a foreign key uses (1553);
    # drop_table removes it with the table.
    op.drop_table('statement_revisions')
