"""One revocable grant per author and published selection (#486)."""
from alembic import op
import sqlalchemy as sa

from migrations.rerun import create_table

revision = '47f2e65ab09c'
down_revision = '2a67bade013c'
branch_labels = None
depends_on = None


def upgrade():
    create_table(
        'recognition_links',
        sa.Column('participation_id', sa.Integer(),
                  sa.ForeignKey('participations.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('selection_id', sa.Integer(),
                  sa.ForeignKey('featured_statements.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('token', sa.String(48), nullable=False, unique=True),
        sa.Column('preview', sa.String(64), nullable=False),
    )


def downgrade():
    op.drop_table('recognition_links')
