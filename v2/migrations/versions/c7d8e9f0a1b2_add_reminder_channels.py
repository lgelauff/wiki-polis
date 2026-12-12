"""the organizer chooses the reminder channels per consultation (owner Q161-Q163)

Revision ID: c7d8e9f0a1b2
Revises: b6c7d8e9f0a1
Create Date: 2026-12-10 23:30:00.000000

Adds ``conversations.reminder_channels``: 'email' (wiki-mail only), 'talk' (talk page
only) or 'both'. Every existing consultation gets 'email', the default for new ones too
(owner Q162), through the server default. A participant gets a reminder only on the
channels they ticked that this allows; their ticks are not touched.

A string, not a check constraint, like the other reminder settings: the server checks
the value. Rollback drops the column; the old code then sends on every ticked channel.
"""
from alembic import op
import sqlalchemy as sa


revision = 'c7d8e9f0a1b2'
down_revision = 'b6c7d8e9f0a1'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('conversations') as batch:
        batch.add_column(sa.Column('reminder_channels', sa.String(length=8), nullable=False,
                                   server_default='email'))


def downgrade():
    with op.batch_alter_table('conversations') as batch:
        batch.drop_column('reminder_channels')
