"""a staff run is a reminder moment of its own (#576; owner, 2026-12-10)

Revision ID: b6c7d8e9f0a1
Revises: a5b6c7d8e9f1
Create Date: 2026-12-10 22:00:00.000000

Adds ``reminders.staff_run`` and puts it in the one-per-moment key
``uq_reminder_moment``: a super admin's staff run (dry or real) no longer takes the
day's slot of the participant reminder of the same type and phase, and the reverse.

Existing rows: a staff run records its reminder in the request that creates it, so its
``recorded_at`` (the request's start) is not later than its ``created_at`` (the insert).
A queued participant reminder is recorded by a later run, after it was created. Rows
that fit the first pattern are marked as staff runs; every other row stays a
participant reminder, which is what the old key already treated it as.

``ix_reminders_conversation_id`` keeps the foreign key on ``conversation_id`` indexed
on MariaDB while the unique key is replaced.

Rollback: the old key cannot hold a staff run and a participant reminder of the same
moment. The downgrade deletes such staff-run reminders, with their delivery rows, first;
a staff run that has no participant reminder beside it stays, unmarked.
"""
from alembic import op
import sqlalchemy as sa


revision = 'b6c7d8e9f0a1'
down_revision = 'a5b6c7d8e9f1'
branch_labels = None
depends_on = None

_KEY = 'uq_reminder_moment'
_OLD_COLUMNS = ['conversation_id', 'reminder_type', 'phase_key', 'send_day']

_reminders = sa.table(
    'reminders', sa.column('id', sa.Integer), sa.column('conversation_id', sa.Integer),
    sa.column('reminder_type', sa.String), sa.column('phase_key', sa.String),
    sa.column('send_day', sa.Date), sa.column('created_at', sa.DateTime),
    sa.column('recorded_at', sa.DateTime), sa.column('staff_run', sa.Boolean))
_deliveries = sa.table('reminder_deliveries', sa.column('reminder_id', sa.Integer))


def upgrade():
    with op.batch_alter_table('reminders') as batch:
        batch.add_column(sa.Column('staff_run', sa.Boolean(), nullable=False,
                                   server_default=sa.false()))
        batch.drop_constraint(_KEY, type_='unique')
        batch.create_unique_constraint(_KEY, _OLD_COLUMNS + ['staff_run'])
    op.execute(_reminders.update()
               .where(_reminders.c.recorded_at.isnot(None),
                      _reminders.c.created_at >= _reminders.c.recorded_at)
               .values(staff_run=sa.true()))


def downgrade():
    staff = _reminders.alias('staff')
    other = _reminders.alias('other')
    colliding = [row[0] for row in op.get_bind().execute(
        sa.select(staff.c.id).select_from(staff.join(other, sa.and_(
            other.c.conversation_id == staff.c.conversation_id,
            other.c.reminder_type == staff.c.reminder_type,
            other.c.phase_key == staff.c.phase_key,
            other.c.send_day == staff.c.send_day,
            other.c.staff_run == sa.false(),
        ))).where(staff.c.staff_run == sa.true()))]
    if colliding:
        op.execute(_deliveries.delete().where(_deliveries.c.reminder_id.in_(colliding)))
        op.execute(_reminders.delete().where(_reminders.c.id.in_(colliding)))
    with op.batch_alter_table('reminders') as batch:
        batch.drop_constraint(_KEY, type_='unique')
        batch.create_unique_constraint(_KEY, _OLD_COLUMNS)
        batch.drop_column('staff_run')
