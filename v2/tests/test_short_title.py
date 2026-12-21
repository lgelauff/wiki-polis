"""A short title per consultation, for update mails and reminders (#688)."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory

from db import AuditEvent, db
from services.reminder_messages import build_email, build_talk
from services.reminders import PHASE_OPENED, mail_title
from tests.test_admin_settings_api import _settings_body
from tests.test_reminder_send_path import SETTINGS as MESSAGE_SETTINGS, _conv, _rem

URL = '/api/v1/admin/conversations/{}/settings'
REVISION = 'ec8d7db6715c'
VERSIONS = Path(__file__).parents[1] / 'migrations' / 'versions'


# ── The setting ───────────────────────────────────────────────────────────────

def test_the_setting_is_empty_until_given_and_saved_trimmed(admin_client, conversation):
    assert admin_client.get(URL.format(conversation.id)).get_json()['data'][
        'conversation']['shortTitle'] == ''

    response = admin_client.put(URL.format(conversation.id),
                                json=_settings_body(conversation, shortTitle='  blocking users '))

    assert response.status_code == 200, response.get_json()
    assert conversation.short_title == 'blocking users'
    assert 'short_title' in AuditEvent.query.filter_by(
        operation='conversation.settings.update').one().detail['fields']
    assert response.get_json()['data']['settings']['conversation']['shortTitle'] == 'blocking users'


def test_emptying_it_clears_it_and_leaving_it_out_keeps_it(admin_client, conversation):
    conversation.short_title = 'blocking users'
    db.session.commit()

    # A client from before the field sends no shortTitle: the stored one stays.
    assert admin_client.put(URL.format(conversation.id),
                            json=_settings_body(conversation)).status_code == 200
    assert conversation.short_title == 'blocking users'

    assert admin_client.put(URL.format(conversation.id),
                            json=_settings_body(conversation, shortTitle='   ')).status_code == 200
    assert conversation.short_title is None


@pytest.mark.parametrize('value', ['x' * 41, 5, None])
def test_more_than_forty_characters_or_no_text_is_refused_at_the_field(
    admin_client, conversation, value,
):
    response = admin_client.put(URL.format(conversation.id),
                                json=_settings_body(conversation, shortTitle=value))

    assert response.status_code == 400
    assert 'shortTitle' in response.get_json()['error']['details']['fields']
    assert conversation.short_title is None


# ── Where it is used ──────────────────────────────────────────────────────────

def test_mail_title_falls_back_to_the_full_title():
    assert mail_title(_conv(title='Long title')) == 'Long title'
    conv = _conv(title='Long title')
    conv.short_title = ' '
    assert mail_title(conv) == 'Long title'
    conv.short_title = 'blocking users'
    assert mail_title(conv) == 'blocking users'


def test_reminders_name_the_consultation_by_its_short_title(app):
    conv = _conv(title='A long title nobody wants in a subject line', named=True)
    conv.short_title = 'blocking users'

    mail = build_email([_rem(PHASE_OPENED, conversation=conv)], MESSAGE_SETTINGS)
    talk = build_talk([_rem(PHASE_OPENED, conversation=conv)], MESSAGE_SETTINGS)

    assert 'blocking users' in mail.subject and 'blocking users' in mail.body
    assert 'blocking users' in talk.body
    assert 'A long title' not in mail.subject + mail.body + talk.body


def test_a_reminder_that_leaves_the_name_out_still_does(app):
    conv = _conv(title='Long title', named=False)
    conv.short_title = 'blocking users'

    talk = build_talk([_rem(PHASE_OPENED, conversation=conv)], MESSAGE_SETTINGS)

    assert 'blocking users' not in talk.subject + talk.body + talk.summary


# ── The migration ─────────────────────────────────────────────────────────────

def _migration():
    [path] = VERSIONS.glob(f'{REVISION}_*.py')
    spec = spec_from_file_location('short_title_migration', path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_migration_is_on_the_single_line():
    migration = _migration()
    assert (migration.revision, migration.down_revision) == (REVISION, 'd8e9f0a1b2c3')
    script = ScriptDirectory(str(VERSIONS.parent))
    [head] = script.get_heads()
    assert REVISION in {rev.revision for rev in script.walk_revisions('base', head)}


def test_existing_consultations_get_no_short_title_and_the_downgrade_drops_it(app):
    engine = sa.create_engine('sqlite://')
    with engine.begin() as conn:
        metadata = sa.MetaData()
        sa.Table('conversations', metadata, sa.Column('id', sa.Integer, primary_key=True),
                 sa.Column('title', sa.String(255), nullable=False))
        metadata.create_all(conn)
        conn.execute(sa.text("INSERT INTO conversations (id, title) VALUES (1, 'a'), (2, 'b')"))
        migration = _migration()
        migration.op = Operations(MigrationContext.configure(conn))
        migration.upgrade()
        assert list(conn.execute(sa.text(
            'SELECT short_title FROM conversations ORDER BY id')).scalars()) == [None, None]
        migrated = {c['name']: (str(c['type']), c['nullable'])
                    for c in sa.inspect(conn).get_columns('conversations')}
        migration.downgrade()
        assert 'short_title' not in {
            c['name'] for c in sa.inspect(conn).get_columns('conversations')}
        assert conn.execute(sa.text('SELECT COUNT(*) FROM conversations')).scalar() == 2
    model = {c['name']: (str(c['type']), c['nullable'])
             for c in sa.inspect(db.engine).get_columns('conversations')}
    assert migrated['short_title'] == model['short_title']
