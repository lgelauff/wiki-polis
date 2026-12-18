"""The organizer's reminder channels per consultation (owner Q161-Q163, 2026-12-10).

A participant gets a reminder only on the channels they ticked that the organizer allows:
wiki-mail only (the default), talk page only, or both. Their ticks are not touched. Only
an organizer or a site admin may change the choice.

Synthetic people and dry runs only.
"""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory

from db import AdminRole, AuditEvent, Conversation, ReminderOptIn, db
from services import reminder_participant_run
from services.reminders import PHASE_OPENED, allowed_channels, recipients
from tests.conftest import login
from tests.test_reminder_participant_run import _conversation as _any_conversation, _join, _person

URL = '/api/v1/admin/conversations/{}/reminder-channels'
SETTINGS = '/api/v1/admin/conversations/{}/settings'

OPT_INS = {'none': (), 'email': ('email',), 'talk': ('talk',), 'both': ('email', 'talk')}

# (organizer's choice, participant's ticks) -> the channels they get a reminder on.
ALLOWS = {'email': ('email',), 'talk': ('talk',), 'both': ('email', 'talk')}
MATRIX = [
    (choice, ticks, tuple(c for c in ('email', 'talk')
                          if c in OPT_INS[ticks] and c in ALLOWS[choice]))
    for choice in ALLOWS for ticks in OPT_INS
]


def _conversation(**fields):
    """A consultation with the stored default unless a test says otherwise (the helper
    it wraps allows both channels for the batch tests)."""
    return _any_conversation(**{'reminder_channels': 'email', **fields})


def _joined(conv, ticks):
    return _join(conv, _person(), email='email' in OPT_INS[ticks], talk='talk' in OPT_INS[ticks])


@pytest.mark.parametrize('choice, ticks, gets', MATRIX,
                         ids=[f'{c}-allowed+{t}-ticked' for c, t, _ in MATRIX])
def test_a_reminder_goes_only_on_ticked_channels_the_organizer_allows(app, choice, ticks, gets):
    conv = _conversation(reminder_channels=choice)
    person = _joined(conv, ticks)
    got = tuple(channel for channel in ('email', 'talk')
                if person.id in {p.id for p in recipients(conv, channel, PHASE_OPENED)})
    assert got == gets
    # The person's own ticks are not touched by the organizer's choice.
    assert sorted({row.channel for row in ReminderOptIn.query.filter_by(
        participation_id=person.id)}) == sorted(OPT_INS[ticks])


def test_counts_before_queueing_follow_the_choice(app):
    conv = _conversation(reminder_channels='email')
    for ticks in ('email', 'talk', 'both', 'both'):
        _joined(conv, ticks)

    def counts():
        return reminder_participant_run._counts(conv, PHASE_OPENED)

    assert counts() == {'email': 3, 'talk': 0}
    conv.reminder_channels = 'talk'
    assert counts() == {'email': 0, 'talk': 3}
    conv.reminder_channels = 'both'
    assert counts() == {'email': 3, 'talk': 3}


def test_a_new_consultation_allows_wiki_mail_only(app):
    conv = Conversation(slug='new-channels', polis_id='newchan001', title='New')
    db.session.add(conv)
    db.session.commit()
    assert conv.reminder_channels == 'email'
    assert allowed_channels(conv) == ('email',)


def test_an_unknown_stored_value_allows_wiki_mail_only(app):
    conv = _conversation()
    conv.reminder_channels = 'fax'
    assert allowed_channels(conv) == ('email',)


# ── Who may change it ─────────────────────────────────────────────────────────

def _staff(conv, role):
    person = _person()
    db.session.add(AdminRole(participant_id=person.id, conversation_id=conv.id, role=role))
    db.session.commit()
    return person


def test_an_organizer_chooses_and_the_settings_say_so(app, client):
    conv = _conversation()
    login(client, _staff(conv, 'organizer').mw_username)
    assert client.get(SETTINGS.format(conv.id)).get_json()['data']['conversation'][
        'reminderChannels'] == 'email'

    response = client.put(URL.format(conv.id), json={'channels': 'both'})
    assert response.status_code == 200, response.get_json()
    data = response.get_json()['data']
    assert data['changed'] is True
    assert data['settings']['conversation']['reminderChannels'] == 'both'
    db.session.expire_all()
    assert db.session.get(Conversation, conv.id).reminder_channels == 'both'
    event = AuditEvent.query.filter_by(operation='conversation.reminder_channels.set').one()
    assert event.detail == {'channels': 'both'}
    again = client.put(URL.format(conv.id), json={'channels': 'both'})
    assert again.get_json()['data']['changed'] is False


def test_a_site_admin_may_choose(admin_client, app):
    conv = _conversation()
    assert admin_client.put(URL.format(conv.id), json={'channels': 'talk'}).status_code == 200


@pytest.mark.parametrize('role', ['moderator', 'participant'])
def test_a_moderator_or_participant_may_not_choose(app, client, role):
    conv = _conversation()
    person = _staff(conv, 'moderator') if role == 'moderator' else _person()
    login(client, person.mw_username)
    response = client.put(URL.format(conv.id), json={'channels': 'both'})
    assert response.status_code == 403
    db.session.expire_all()
    assert db.session.get(Conversation, conv.id).reminder_channels == 'email'


@pytest.mark.parametrize('body', [
    {'channels': 'sms'}, {'channels': None}, {'channels': 'email', 'extra': 1}, {}, ['email'],
])
def test_only_the_three_choices_are_taken(admin_client, app, body):
    conv = _conversation()
    response = admin_client.put(URL.format(conv.id), json=body)
    assert response.status_code == 400
    assert response.get_json()['error']['code'] == 'validation_failed'
    db.session.expire_all()
    assert db.session.get(Conversation, conv.id).reminder_channels == 'email'


# ── Migration ─────────────────────────────────────────────────────────────────

VERSIONS = Path(__file__).parents[1] / 'migrations' / 'versions'
REVISION = 'c7d8e9f0a1b2'


def _migration():
    spec = spec_from_file_location('reminder_channels_migration',
                                   VERSIONS / f'{REVISION}_add_reminder_channels.py')
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_migration_is_on_the_staff_run_migration_and_in_the_single_line():
    migration = _migration()
    assert (migration.revision, migration.down_revision) == (REVISION, 'b6c7d8e9f0a1')
    script = ScriptDirectory(str(VERSIONS.parent))
    [head] = script.get_heads()
    assert REVISION in {rev.revision for rev in script.walk_revisions('base', head)}


def test_existing_consultations_get_wiki_mail_only_and_the_downgrade_drops_it(app):
    engine = sa.create_engine('sqlite://')
    with engine.begin() as conn:
        metadata = sa.MetaData()
        sa.Table('conversations', metadata, sa.Column('id', sa.Integer, primary_key=True),
                 sa.Column('slug', sa.String(80), nullable=False))
        metadata.create_all(conn)
        conn.execute(sa.text("INSERT INTO conversations (id, slug) VALUES (1, 'a'), (2, 'b')"))
        migration = _migration()
        migration.op = Operations(MigrationContext.configure(conn))
        migration.upgrade()
        assert conn.execute(sa.text(
            'SELECT reminder_channels FROM conversations ORDER BY id')).scalars().all() \
            == ['email', 'email']
        migrated = {c['name']: (str(c['type']), c['nullable'])
                    for c in sa.inspect(conn).get_columns('conversations')}
        migration.downgrade()
        assert 'reminder_channels' not in {
            c['name'] for c in sa.inspect(conn).get_columns('conversations')}
    model = {c['name']: (str(c['type']), c['nullable'])
             for c in sa.inspect(db.engine).get_columns('conversations')}
    assert migrated['reminder_channels'] == model['reminder_channels']
