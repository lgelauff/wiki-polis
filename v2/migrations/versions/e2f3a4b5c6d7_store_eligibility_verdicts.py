"""store eligibility verdicts per account and policy (#406 part a)

Revision ID: e2f3a4b5c6d7
Revises: d0e1f2a3b4c5
Create Date: 2026-12-03 09:00:00.000000

Adds eligibility_verdicts: canivote's last answer for one participant and one policy,
reused across consultations (an eligible verdict until the next UTC day, a refusal for an
hour). It holds the verdict, the rules not met or not measured (position and metric id),
and the times; no observed values, prose or username.

Drops participations.eligibility_status, eligibility_checked_at and eligibility_detail:
the join-time copy that nothing read after joining. Their contents are not carried over;
the next check makes a verdict row.

Rollback: a downgrade drops eligibility_verdicts and re-adds the three columns empty.
What they held before the upgrade is not restored.
"""
from alembic import op
import sqlalchemy as sa


revision = 'e2f3a4b5c6d7'
down_revision = 'd0e1f2a3b4c5'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'eligibility_verdicts',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('participant_id', sa.Integer(),
                  sa.ForeignKey('participants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('policy_id', sa.String(length=80), nullable=False),
        sa.Column('verdict', sa.String(length=16), nullable=True),
        sa.Column('failed_rules', sa.JSON(), nullable=False),
        sa.Column('unmeasured_rules', sa.JSON(), nullable=False),
        sa.Column('checked_at', sa.DateTime(), nullable=True),
        sa.Column('attempted_at', sa.DateTime(), nullable=False),
        sa.Column('retry_at', sa.DateTime(), nullable=True),
        sa.UniqueConstraint('participant_id', 'policy_id',
                            name='uq_eligibility_verdicts_participant_policy'),
    )
    op.create_index('ix_eligibility_verdicts_attempted_at', 'eligibility_verdicts',
                    ['attempted_at'])
    with op.batch_alter_table('participations') as batch:
        batch.drop_column('eligibility_detail')
        batch.drop_column('eligibility_checked_at')
        batch.drop_column('eligibility_status')


def downgrade():
    with op.batch_alter_table('participations') as batch:
        batch.add_column(sa.Column('eligibility_status', sa.String(length=16), nullable=True))
        batch.add_column(sa.Column('eligibility_checked_at', sa.DateTime(), nullable=True))
        batch.add_column(sa.Column('eligibility_detail', sa.JSON(), nullable=True))
    op.drop_index('ix_eligibility_verdicts_attempted_at', table_name='eligibility_verdicts')
    op.drop_table('eligibility_verdicts')
