"""a short title per consultation, for update mails and reminders (#688)

Revision ID: ec8d7db6715c
Revises: d8e9f0a1b2c3
Create Date: 2026-12-19 23:00:00.000000

Adds conversations.short_title, nullable, at most 40 characters. Every existing
consultation reads NULL, and then reminders and the updates download use the full title,
as before, so nothing changes on deploy. Rollback drops the column and the short titles
typed since; the old code uses the full title again.
"""
from alembic import op
import sqlalchemy as sa


revision = 'ec8d7db6715c'
down_revision = 'd8e9f0a1b2c3'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('conversations') as batch:
        batch.add_column(sa.Column('short_title', sa.String(length=40), nullable=True))


def downgrade():
    with op.batch_alter_table('conversations') as batch:
        batch.drop_column('short_title')
