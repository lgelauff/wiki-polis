"""One stored public PDF per report version (#766). Existing reports are untouched."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

from migrations.rerun import create_table

revision = 'b84afc5812ad'
down_revision = '47f2e65ab09c'
branch_labels = None
depends_on = None


def upgrade():
    create_table(
        'published_report_pdfs',
        sa.Column('report_id', sa.Integer(), sa.ForeignKey('published_reports.id', ondelete='CASCADE'),
                  primary_key=True, autoincrement=False),
        sa.Column('content', sa.LargeBinary().with_variant(
            mysql.MEDIUMBLOB(), 'mysql', 'mariadb'), nullable=False),
    )


def downgrade():
    op.drop_table('published_report_pdfs')
