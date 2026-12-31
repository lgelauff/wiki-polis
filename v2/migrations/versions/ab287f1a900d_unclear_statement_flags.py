"""Add unclear wording to statement flags (#287).

Append the enum value to preserve the numbering of existing categories in
MariaDB. On rollback retain both the reason and any note under Other.

Older code cannot read an "unclear" flag. After a rollback of only the code, run the
statement in guide_deployment.md ("If something goes wrong"); no downgrade is needed.
"""
from alembic import op
import sqlalchemy as sa


revision = 'ab287f1a900d'
down_revision = 'ab304e3a79cd'
branch_labels = None
depends_on = None

old_categories = sa.Enum('personal_attack', 'privacy', 'off_topic', 'other', name='flag_category')
new_categories = sa.Enum(*old_categories.enums, 'unclear', name='flag_category')


def _change_categories(before, after):
    with op.batch_alter_table('content_flags') as batch:
        batch.alter_column('category', existing_type=before, type_=after, existing_nullable=False)


def upgrade():
    _change_categories(old_categories, new_categories)


def downgrade():
    flags = sa.table('content_flags', sa.column('category', sa.String), sa.column('detail', sa.Text))
    op.execute(flags.update().where(flags.c.category == 'unclear').values(
        category='other',
        detail=sa.literal('Unclear wording') + sa.func.coalesce(sa.literal(': ') + flags.c.detail, ''),
    ))
    _change_categories(new_categories, old_categories)
