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
down_revision = 'dfc92a465b81'
branch_labels = None
depends_on = None

_COLUMNS = {
    'eligibility_status': sa.String(16),
    'eligibility_checked_at': sa.DateTime(),
    'eligibility_detail': sa.JSON(),
}


def _require_schema(bind):
    schema = sa.inspect(bind)
    if not schema.has_table('eligibility_verdicts') or not {
        'id', 'participant_id', 'policy_id', 'verdict', 'checked_at', 'attempted_at',
        'failed_rules', 'unmeasured_rules', 'retry_at',
    }.issubset({column['name'] for column in schema.get_columns('eligibility_verdicts')}):
        raise RuntimeError('Missing or incomplete eligibility_verdicts table. Check #406 preflight.')

    if not schema.has_table('participations') or not set(_COLUMNS).issubset(
            {column['name'] for column in schema.get_columns('participations')}):
        raise RuntimeError('Expected pre-upgrade participation fields. Check #406 preflight.')


# Constant column names above. A JSON null counts as data, unlike an SQL NULL.
_OCCUPIED = ' OR '.join(f'{name} IS NOT NULL' for name in _COLUMNS)


def preflight(bind):
    """Read-only operator counts. Empty local installs can still migrate."""
    _require_schema(bind)
    legacy = bind.execute(sa.text(
        f'SELECT COUNT(*) FROM participations WHERE {_OCCUPIED}'
    )).scalar_one()
    completed = bind.execute(sa.text(
        "SELECT COUNT(checked_at) FROM eligibility_verdicts "
        "WHERE verdict IN ('eligible', 'not_eligible', 'indeterminate')"
    )).scalar_one()
    return {'legacy_rows': legacy, 'completed_verdicts': completed}


def upgrade():
    bind = op.get_bind()
    _require_schema(bind)
    # Even a single non-NULL field needs review. Do not fetch or log its contents.
    occupied = bind.execute(sa.text(
        f'SELECT 1 FROM participations WHERE {_OCCUPIED} LIMIT 1'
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
