"""add participations.consent_at and consent_version (#517)

Revision ID: d0e1f2a3b4c5
Revises: c9d0e1f2a3b4
Create Date: 2026-11-27 07:00:00.000000

Records when a participant ticked the join page's consent box (which also grants the CC0
licence on what they write) and to which wording: '<message key>@<first 8 hex of the
sha256 of the English text>'. Both columns are nullable and existing rows stay NULL: there
is no record of when or to what those participants agreed, so none is made up.

Rollback: additive. A downgrade drops both columns and with them every consent record
made since.
"""
from alembic import op
import sqlalchemy as sa


revision = 'd0e1f2a3b4c5'
down_revision = 'c9d0e1f2a3b4'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('participations') as batch:
        batch.add_column(sa.Column('consent_at', sa.DateTime(), nullable=True))
        batch.add_column(sa.Column('consent_version', sa.String(length=80), nullable=True))


def downgrade():
    with op.batch_alter_table('participations') as batch:
        batch.drop_column('consent_version')
        batch.drop_column('consent_at')
