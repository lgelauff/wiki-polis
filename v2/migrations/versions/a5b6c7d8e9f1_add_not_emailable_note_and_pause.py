"""one talk-page note when wiki-mail cannot reach an account, then pause (#579)

Revision ID: a5b6c7d8e9f1
Revises: f3a4b5c6d7e8
Create Date: 2026-12-10 12:00:00.000000

Adds the delivery status ``delayed_not_emailable`` (a wiki-mail held back one day because
the account could not receive it) and the table ``reminder_mail_states``: per person, the
one talk-page note they got about it and whether wiki-mail is paused for them.

``reminder_deliveries.status`` grows from 16 to 32 characters, because the new status
does not fit in 16, and its status check is replaced by one that knows the new status.
The checks that tie ``reason`` and ``error_code`` to ``failed`` are not touched: a delayed
row has neither.

Rollback: rolling back the code needs this downgrade first, because the old code does not
know the new status. The downgrade records every delayed row as what the old code would
have written for it, ``failed`` with ``not_emailable`` (it is then not tried again), and
drops ``reminder_mail_states`` with its rows. That forgets who already got the note and
who is paused: after a later upgrade a person could get the note a second time. Dump the
table first if the upgrade is to be repeated.
"""
from alembic import op
import sqlalchemy as sa


revision = 'a5b6c7d8e9f1'
down_revision = 'f3a4b5c6d7e8'
branch_labels = None
depends_on = None

# Fixed here, not imported: a status or reason added later must not change this migration.
_OLD_STATUSES = ('pending', 'sent', 'dry_run', 'combined', 'skipped_expired',
                 'skipped_optout', 'not_sent_limit', 'failed')
_DELAYED = 'delayed_not_emailable'
_REASONS = ('not_emailable', 'refused', 'nobots', 'throttled', 'blocked', 'lagged',
            'outcome_unknown', 'api_error')
_STATUS_CHECK = 'ck_reminder_delivery_status'

_deliveries = sa.table(
    'reminder_deliveries', sa.column('status', sa.String), sa.column('reason', sa.String))


def _in_list(column, values):
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade():
    with op.batch_alter_table('reminder_deliveries') as batch:
        batch.drop_constraint(_STATUS_CHECK, type_='check')
        batch.alter_column('status', type_=sa.String(length=32),
                           existing_type=sa.String(length=16), existing_nullable=False,
                           existing_server_default='pending')
        batch.create_check_constraint(
            _STATUS_CHECK, _in_list('status', _OLD_STATUSES + (_DELAYED,)))

    op.create_table(
        'reminder_mail_states',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('participant_id', sa.Integer(), nullable=False),
        sa.Column('note_claimed_at', sa.DateTime(), nullable=False),
        sa.Column('note_wiki', sa.String(length=32), nullable=False),
        sa.Column('note_status', sa.String(length=16), nullable=True),
        sa.Column('note_reason', sa.String(length=16), nullable=True),
        sa.Column('paused_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['participant_id'], ['participants.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('participant_id', name='uq_reminder_mail_state_participant'),
        sa.CheckConstraint(
            "(note_status IS NULL AND note_reason IS NULL) "
            "OR (note_status = 'failed' AND note_reason IS NOT NULL "
            f"AND {_in_list('note_reason', _REASONS)}) "
            "OR (note_status IN ('sent', 'dry_run') AND note_reason IS NULL)",
            name='ck_reminder_mail_state_note',
        ),
    )


def downgrade():
    # drop_table removes the table's own index (the unique key backs the foreign key on
    # MariaDB, so it is not dropped first).
    op.drop_table('reminder_mail_states')
    # While the wide check is still in place: the old check refuses the new status, and
    # the reason check wants a reason on every failed row.
    op.execute(_deliveries.update().where(_deliveries.c.status == _DELAYED)
               .values(status='failed', reason='not_emailable'))
    with op.batch_alter_table('reminder_deliveries') as batch:
        batch.drop_constraint(_STATUS_CHECK, type_='check')
        batch.alter_column('status', type_=sa.String(length=16),
                           existing_type=sa.String(length=32), existing_nullable=False,
                           existing_server_default='pending')
        batch.create_check_constraint(_STATUS_CHECK, _in_list('status', _OLD_STATUSES))
