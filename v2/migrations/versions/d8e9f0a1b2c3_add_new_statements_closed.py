"""an organizer closes new statements by hand (#304 part a)

Revision ID: d8e9f0a1b2c3
Revises: c7d8e9f0a1b2
Create Date: 2026-12-13 02:15:00.000000

Adds ``conversations.new_statements_closed``. While it is true, the server refuses a new
participant statement; rewordings, votes and staff seeding are not affected. Every existing
consultation reads false through the server default, so nothing changes on deploy. Rollback
drops the column; the old code then accepts new statements again.
"""
from alembic import op
import sqlalchemy as sa


revision = 'd8e9f0a1b2c3'
down_revision = 'c7d8e9f0a1b2'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('conversations') as batch:
        batch.add_column(sa.Column('new_statements_closed', sa.Boolean(), nullable=False,
                                   server_default=sa.false()))


def downgrade():
    with op.batch_alter_table('conversations') as batch:
        batch.drop_column('new_statements_closed')
