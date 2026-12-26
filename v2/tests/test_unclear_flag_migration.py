"""The flag enum survives a round trip, including the explanation on a downgrade."""

from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory


def test_unclear_flags_keep_the_reason_and_detail_on_downgrade():
    script = ScriptDirectory(str(Path(__file__).parents[1] / 'migrations'))
    migration = script.get_revision('ab287f1a900d').module
    engine = sa.create_engine('sqlite://')
    with engine.begin() as conn:
        metadata = sa.MetaData()
        flags = sa.Table(
            'content_flags', metadata, sa.Column('id', sa.Integer, primary_key=True),
            sa.Column('category', migration.old_categories, nullable=False),
            sa.Column('detail', sa.Text),
        )
        metadata.create_all(conn)
        conn.execute(flags.insert().values(id=1, category='privacy', detail='Keep this.'))
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
            conn.execute(sa.text("INSERT INTO content_flags VALUES "
                                 "(2, 'unclear', NULL), (3, 'unclear', 'Which town?')"))
            migration.downgrade()
        assert conn.execute(sa.text(
            'SELECT category, detail FROM content_flags ORDER BY id')).all() == [
                ('privacy', 'Keep this.'), ('other', 'Unclear wording'),
                ('other', 'Unclear wording: Which town?'),
            ]
