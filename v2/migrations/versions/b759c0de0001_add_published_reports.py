"""the published report, stored at publication (#759)

Revision ID: b759c0de0001
Revises: 4a0816c3d9e2
Create Date: 2026-12-21 02:00:00.000000

Adds ``published_reports``: one row per version of a published report, holding the report
payload as it stood when built (one copy as organizers read it, one as the public reads it),
when it was built, and whether a site admin's regeneration built it. The newest row of a
consultation is its published report; earlier rows are its archive. A new, empty table:
reports published before this deploy keep being computed live until a site admin regenerates
them. Rollback drops the table and the archive, and published reports fall back to the live
computation.
"""
from alembic import op
import sqlalchemy as sa


revision = 'b759c0de0001'
down_revision = '4a0816c3d9e2'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'published_reports',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('conversation_id', sa.Integer(), nullable=False),
        sa.Column('full_payload', sa.JSON(), nullable=False),
        sa.Column('public_payload', sa.JSON(), nullable=False),
        sa.Column('built_at', sa.DateTime(), nullable=False),
        sa.Column('regenerated_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ['conversation_id'], ['conversations.id'], ondelete='CASCADE',
        ),
    )


def downgrade():
    op.drop_table('published_reports')
