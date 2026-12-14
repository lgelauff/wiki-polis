"""reminder choices per channel and message type (#576 part b)

Revision ID: f3a4b5c6d7e8
Revises: e2f3a4b5c6d7
Create Date: 2026-12-10 09:00:00.000000

Adds reminder_optins: one row per participation, channel and message type the person
asked for. A row means yes, no row means no. It replaces the two join ticks on
participations (notify_email, notify_talk_page), which covered every message type at once.

Upgrade copies each existing tick to one row per message type known today (phase opened,
phase closing soon, results), so everyone keeps exactly what they chose: a ticked channel
stays on for all three, an unticked channel stays off.

Keeps participations.notify_email and notify_talk_page (deprecate, don't drop, as with the
eligibility columns). The application no longer reads or writes them; new rows get false.
A later migration drops them once reminder_optins is proven in production.

Rollback: rolling back the code needs this downgrade first. The old code reads the two
ticks, and without the downgrade they still hold what they held at upgrade, so someone who
has since switched a channel off on the settings page would be messaged again. The
downgrade writes the choices back: a channel's tick is set only when all three message
types are on for it, and cleared otherwise, so nobody gets a message type they switched
off. Choices per message type are lost.
"""
from alembic import op
import sqlalchemy as sa


revision = 'f3a4b5c6d7e8'
down_revision = 'e2f3a4b5c6d7'
branch_labels = None
depends_on = None

# The message types that exist at this revision. Fixed here, not imported: a type added
# later must not change what this migration copies.
_TYPES = ('phase_opened', 'phase_closing', 'results')
_TICKS = (('email', 'notify_email'), ('talk', 'notify_talk_page'))

_participations = sa.table(
    'participations', sa.column('id', sa.Integer),
    sa.column('notify_email', sa.Boolean), sa.column('notify_talk_page', sa.Boolean))
_optins = sa.table(
    'reminder_optins', sa.column('participation_id', sa.Integer),
    sa.column('channel', sa.String), sa.column('reminder_type', sa.String))


def upgrade():
    op.create_table(
        'reminder_optins',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('participation_id', sa.Integer(), nullable=False),
        sa.Column('channel', sa.String(length=8), nullable=False),
        sa.Column('reminder_type', sa.String(length=32), nullable=False),
        sa.ForeignKeyConstraint(['participation_id'], ['participations.id'],
                                ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('participation_id', 'channel', 'reminder_type',
                            name='uq_reminder_optin'),
        sa.CheckConstraint("channel IN ('email', 'talk')", name='ck_reminder_optin_channel'),
    )
    for channel, tick in _TICKS:
        for reminder_type in _TYPES:
            op.execute(_optins.insert().from_select(
                ['participation_id', 'channel', 'reminder_type'],
                sa.select(_participations.c.id, sa.literal(channel),
                          sa.literal(reminder_type))
                .where(_participations.c[tick] == sa.true())))


def downgrade():
    for channel, tick in _TICKS:
        all_on = (
            sa.select(_optins.c.participation_id)
            .where(_optins.c.channel == channel, _optins.c.reminder_type.in_(_TYPES))
            .group_by(_optins.c.participation_id)
            .having(sa.func.count(sa.distinct(_optins.c.reminder_type)) == len(_TYPES))
        )
        op.execute(_participations.update().values({tick: sa.false()}))
        op.execute(_participations.update().values({tick: sa.true()})
                   .where(_participations.c.id.in_(all_on)))
    # drop_table removes the table's own index (the unique key backs the foreign key on
    # MariaDB, so it is not dropped first).
    op.drop_table('reminder_optins')
