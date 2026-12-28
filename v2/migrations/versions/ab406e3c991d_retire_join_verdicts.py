"""Retire the unused participation-level eligibility fields (#406 item 3).

Deploy only after verifying the per-policy verdicts in production, as required by
e2f3a4b5c6d7. See the preflight in guide_deployment.md. Old join-time verdicts
cannot be mapped safely to today's account and policy. Never overwrite the
replacement verdicts or silently discard data left in any of the legacy fields.

Downgrade recreates the three nullable columns. They were empty before upgrade.
"""
from alembic import op
import sqlalchemy as sa


revision = 'ab406e3c991d'
down_revision = 'ab287f1a900d'
branch_labels = None
depends_on = None

_COLUMNS = {
    'eligibility_status': sa.String(16),
    'eligibility_checked_at': sa.DateTime(),
    'eligibility_detail': sa.JSON(),
}


def upgrade():
    bind = op.get_bind()
    schema = sa.inspect(bind)
    if not schema.has_table('eligibility_verdicts') or not {
        'id', 'participant_id', 'policy_id', 'verdict', 'checked_at', 'attempted_at',
        'failed_rules', 'unmeasured_rules', 'retry_at',
    }.issubset({column['name'] for column in schema.get_columns('eligibility_verdicts')}):
        raise RuntimeError('Missing or incomplete eligibility_verdicts table. Check #406 preflight.')

    # Even a single non-NULL field needs review. Do not fetch or log its contents.
    occupied = bind.execute(sa.text(
        'SELECT 1 FROM participations WHERE eligibility_status IS NOT NULL '
        'OR eligibility_checked_at IS NOT NULL OR eligibility_detail IS NOT NULL LIMIT 1'
    )).first()
    if occupied is not None:
        raise RuntimeError(
            'Legacy eligibility fields still contain data. No fields were removed. '
            'Follow the #406 preflight in guide_deployment.md.'
        )

    if bind.dialect.name in ('mysql', 'mariadb'):
        # DDL commits implicitly on Toolforge. Use one operation for all three columns.
        op.execute('ALTER TABLE participations DROP COLUMN eligibility_status, '
                   'DROP COLUMN eligibility_checked_at, DROP COLUMN eligibility_detail')
    else:
        with op.batch_alter_table('participations') as batch:
            for name in _COLUMNS:
                batch.drop_column(name)


def downgrade():
    with op.batch_alter_table('participations') as batch:
        for name, kind in _COLUMNS.items():
            batch.add_column(sa.Column(name, kind, nullable=True))
