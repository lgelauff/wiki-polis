"""featured statements can be corrected between the voting rounds (#600)

Revision ID: e9f0a1b2c3d4
Revises: c7d8e9f0a1b2
Create Date: 2026-12-14 03:00:00.000000

Adds ``featured_statements.original_text`` (NULL until the first correction) and the
``featured_statement_revisions`` table: one row per correction, with the text before and
after and who made it. Existing rows are untouched. Rollback drops both; the corrected
text stays in ``statement_text``, so the round keeps showing it, without its history.
"""
from alembic import op
import sqlalchemy as sa


revision = 'e9f0a1b2c3d4'
down_revision = 'c7d8e9f0a1b2'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('featured_statements') as batch:
        batch.add_column(sa.Column('original_text', sa.Text(), nullable=True))
    op.create_table(
        'featured_statement_revisions',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('featured_statement_id', sa.Integer(),
                  sa.ForeignKey('featured_statements.id', ondelete='CASCADE'), nullable=False),
        sa.Column('old_text', sa.Text(), nullable=False),
        sa.Column('new_text', sa.Text(), nullable=False),
        sa.Column('actor_participant_id', sa.Integer(),
                  sa.ForeignKey('participants.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_featured_statement_revisions_featured_statement_id',
                    'featured_statement_revisions', ['featured_statement_id'])


def downgrade():
    op.drop_index('ix_featured_statement_revisions_featured_statement_id',
                  table_name='featured_statement_revisions')
    op.drop_table('featured_statement_revisions')
    with op.batch_alter_table('featured_statements') as batch:
        batch.drop_column('original_text')
