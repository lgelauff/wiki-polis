"""A person's own reminder settings (#576 part b): per consultation, channel and message type.

What is guarded here: every setting is stored and read back; the send path's recipient
selection follows each setting; a person only ever reads or changes their own; an
access-code or practice account has none; nothing tells organizers or admins what a person
chose; and the migration keeps everyone's join ticks as they were, both ways.
"""

import json
from datetime import date, datetime
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory

from db import (
    ACCOUNT_KIND_VOUCHER, AdminRole, AuditEvent, Conversation, Participant, Participation,
    REMINDER_CHANNELS, Reminder, ReminderDelivery, ReminderOptIn, db,
)
from services import reminder_settings
from services.reminder_batch import DryRunSender, run_batch
from services.reminders import (
    JOIN_TICK_TYPES, PHASE_CLOSING, PHASE_OPENED, REMINDER_TYPES, RESULTS, recipients,
)
from tests.conftest import _xid, login

LIST = '/api/v1/reminder-settings'
ONE = '/api/v1/reminder-settings/{}'
EVERY = [(channel, kind) for channel in REMINDER_CHANNELS for kind in REMINDER_TYPES]
_ids = iter(range(40000, 50000))


def _matrix(*on):
    """Every channel and type, true only for the (channel, type) pairs given."""
    return {channel: {kind: (channel, kind) in on for kind in REMINDER_TYPES}
            for channel in REMINDER_CHANNELS}


def _person(username=None, **fields):
    n = next(_ids)
    person = Participant(mw_user_id=n, mw_username=username or f'User{n}', xid=_xid(n), **fields)
    db.session.add(person)
    db.session.commit()
    return person


def _conversation(slug, **fields):
    conv = Conversation(slug=slug, polis_id=f'p{next(_ids)}', title=f'Title of {slug}',
                        active=True, **{'access_policy': 'public',
                                        # Both channels: see test_reminder_channels.py.
                                        'reminder_channels': 'both', **fields})
    db.session.add(conv)
    db.session.commit()
    return conv


def _join(conv, person, *on):
    joined = Participation(participant_id=person.id, conversation_id=conv.id,
                           pseudonym=f'pseudo{next(_ids)}')
    db.session.add(joined)
    db.session.flush()
    for channel, kind in on:
        db.session.add(ReminderOptIn(participation_id=joined.id, channel=channel,
                                     reminder_type=kind))
    db.session.commit()
    return joined


def _stored(participation):
    return sorted((row.channel, row.reminder_type)
                  for row in ReminderOptIn.query.filter_by(participation_id=participation.id))


@pytest.fixture
def anna(app):
    return _person('Anna')


@pytest.fixture
def bram(app):
    return _person('Bram')


# ── The send path follows each setting ────────────────────────────────────────

@pytest.mark.parametrize(('channel', 'kind'), EVERY)
def test_recipients_follow_each_setting_and_no_other(conversation, anna, channel, kind):
    conversation.reminder_channels = 'both'     # see test_reminder_channels.py
    joined = _join(conversation, anna, (channel, kind))
    for other_channel, other_kind in EVERY:
        expected = [joined] if (other_channel, other_kind) == (channel, kind) else []
        assert recipients(conversation, other_channel, other_kind) == expected


@pytest.mark.parametrize(('channel', 'kind'), EVERY)
def test_a_practice_consultation_has_no_recipients(conversation, anna, channel, kind):
    conversation.reminder_channels = 'both'     # see test_reminder_channels.py
    """A consultation switched to practice after people opted in: the settings page no
    longer lists it, so its choices are never used."""
    joined = _join(conversation, anna, *EVERY)
    assert recipients(conversation, channel, kind) == [joined]
    conversation.access_policy = 'demo'
    db.session.commit()
    assert recipients(conversation, channel, kind) == []


def test_an_unknown_message_type_is_refused(conversation):
    with pytest.raises(ValueError):
        recipients(conversation, 'email', 'newsletter')


def test_the_batch_records_only_people_who_asked_for_that_message_type(app, anna, bram):
    conv = _conversation('by-type', reminder_wiki='metawiki')
    asked = _join(conv, anna, ('email', PHASE_OPENED))
    _join(conv, bram, ('email', RESULTS), ('talk', PHASE_CLOSING))
    reminder = Reminder(conversation_id=conv.id, reminder_type=PHASE_OPENED,
                        phase_key='submission', send_day=date(2026, 12, 10))
    db.session.add(reminder)
    db.session.commit()
    run_batch(date(2026, 12, 10), now=datetime(2026, 12, 10, 6, 0),
              active_phases=lambda c: {'submission'}, sender=DryRunSender(), email_cap=20,
              approved={'metawiki': 'test'})
    rows = ReminderDelivery.query.filter_by(reminder_id=reminder.id).all()
    assert [(row.participation_id, row.channel, row.status) for row in rows] == [
        (asked.id, 'email', 'dry_run')]


def test_a_type_switched_off_after_recording_is_not_sent(app, anna):
    conv = _conversation('switched-off', reminder_wiki='metawiki')
    joined = _join(conv, anna, ('email', PHASE_OPENED), ('email', RESULTS))
    reminder = Reminder(conversation_id=conv.id, reminder_type=PHASE_OPENED,
                        phase_key='submission', send_day=date(2026, 12, 10),
                        recorded_at=datetime(2026, 12, 10, 5, 0))
    db.session.add(reminder)
    db.session.flush()
    db.session.add(ReminderDelivery(reminder_id=reminder.id, participation_id=joined.id,
                                    channel='email'))
    db.session.commit()
    reminder_settings.replace(joined, _matrix(('email', RESULTS)))   # another type stays on

    class Never:
        def send(self, **kw):
            raise AssertionError('sent a message type the person switched off')

    run_batch(date(2026, 12, 10), now=datetime(2026, 12, 10, 6, 0),
              active_phases=lambda c: {'submission'}, sender=Never(), email_cap=20,
              approved={'metawiki': 'test'})
    assert [row.status for row in ReminderDelivery.query] == ['skipped_optout']


# ── Joining ───────────────────────────────────────────────────────────────────

JOIN = '/api/v1/conversations/test-conv/participation'


def _joined(participant):
    return Participation.query.filter_by(participant_id=participant.id).one()


def test_the_join_ticks_switch_a_channel_on_for_the_message_types_of_the_join_screen(
        auth_client, participant, conversation):
    response = auth_client.post(JOIN, json={'consent': True, 'pseudonym': 'calm-otter',
                                            'notifyTalkPage': True})
    assert response.status_code == 201
    assert response.get_json()['data']['notifications'] == {'email': False, 'talkPage': True}
    assert _stored(_joined(participant)) == sorted(('talk', kind) for kind in JOIN_TICK_TYPES)


def test_joining_without_ticks_stores_no_choice(auth_client, participant, conversation):
    auth_client.post(JOIN, json={'consent': True, 'pseudonym': 'calm-otter'})
    assert _stored(_joined(participant)) == []


def test_a_wiki_mail_tick_is_not_stored_at_join_for_an_account_that_cannot_receive_it(
        client, participant, conversation):
    login(client, 'testuser', emailable=False)
    client.post(JOIN, json={'consent': True, 'pseudonym': 'calm-otter', 'notifyEmail': True})
    assert _stored(_joined(participant)) == []


def test_an_access_code_account_has_no_ticks_at_join(app, client, conversation):
    code = Participant(account_kind=ACCOUNT_KIND_VOUCHER, conversation_id=conversation.id,
                       xid='c' * 64)
    db.session.add(code)
    db.session.commit()
    with client.session_transaction() as sess:
        sess['xid'] = code.xid
        sess['emailable'] = True          # even if a session claimed it
    response = client.post(JOIN, json={'consent': True, 'pseudonym': 'code-otter',
                                       'notifyEmail': True, 'notifyTalkPage': True})
    assert response.status_code == 201, response.get_json()
    assert response.get_json()['data']['notifications'] == {'email': False, 'talkPage': False}
    assert ReminderOptIn.query.count() == 0


# ── The page's read ───────────────────────────────────────────────────────────

def test_the_list_holds_only_the_callers_own_consultations(client, anna, bram):
    mine, shared, theirs = (_conversation(slug) for slug in ('mine', 'shared', 'theirs'))
    _join(mine, anna, ('email', RESULTS))
    _join(shared, anna)
    _join(shared, bram, ('talk', PHASE_OPENED))
    _join(theirs, bram, ('email', PHASE_OPENED))
    login(client, 'Anna')
    response = client.get(LIST)
    assert response.status_code == 200
    assert response.headers['Cache-Control'] == 'no-store'
    assert response.get_json()['data'] == {'consultations': [
        {'slug': 'mine', 'title': 'Title of mine', 'settings': _matrix(('email', RESULTS))},
        # Bram's talk-page choice on the shared consultation is not Anna's.
        {'slug': 'shared', 'title': 'Title of shared', 'settings': _matrix()},
    ], 'mailPaused': False, 'unansweredThreshold': 5}


def test_the_list_names_no_pseudonym_and_no_username(client, anna):
    joined = _join(_conversation('mine'), anna, ('email', RESULTS))
    login(client, 'Anna')
    body = client.get(LIST).get_data(as_text=True)
    assert joined.pseudonym not in body and 'Anna' not in body


def test_a_practice_consultation_is_not_listed_and_cannot_be_set(client, anna):
    practice = _conversation('practice', access_policy='demo')
    joined = _join(practice, anna)
    login(client, 'Anna')
    assert client.get(LIST).get_json()['data']['consultations'] == []
    response = client.put(ONE.format('practice'), json={'settings': _matrix(('email', RESULTS))})
    assert response.status_code == 404 and _stored(joined) == []


# ── The page's write ──────────────────────────────────────────────────────────

@pytest.mark.parametrize(('channel', 'kind'), EVERY)
def test_every_setting_round_trips_on_its_own(client, anna, channel, kind):
    joined = _join(_conversation('mine'), anna)
    login(client, 'Anna')
    wanted = _matrix((channel, kind))
    response = client.put(ONE.format('mine'), json={'settings': wanted})
    assert response.status_code == 200, response.get_json()
    assert response.headers['Cache-Control'] == 'no-store'
    assert response.get_json()['data'] == {
        'slug': 'mine', 'title': 'Title of mine', 'settings': wanted}
    assert _stored(joined) == [(channel, kind)]
    assert client.get(LIST).get_json()['data']['consultations'][0]['settings'] == wanted
    # And off again: everything else was never switched on.
    client.put(ONE.format('mine'), json={'settings': _matrix()})
    assert _stored(joined) == []


def test_all_on_and_all_off_round_trip_and_a_repeat_changes_nothing(client, anna):
    joined = _join(_conversation('mine'), anna, ('talk', RESULTS))
    login(client, 'Anna')
    for _ in range(2):
        client.put(ONE.format('mine'), json={'settings': _matrix(*EVERY)})
        assert _stored(joined) == sorted(EVERY)
    client.put(ONE.format('mine'), json={'settings': _matrix()})
    assert _stored(joined) == []


def test_a_change_touches_one_consultation_only(client, anna):
    one = _join(_conversation('one'), anna, ('email', RESULTS))
    two = _join(_conversation('two'), anna, ('email', RESULTS))
    login(client, 'Anna')
    client.put(ONE.format('one'), json={'settings': _matrix()})
    assert _stored(one) == [] and _stored(two) == [('email', RESULTS)]


@pytest.mark.parametrize('body', [
    None,
    {},
    {'settings': None},
    {'settings': {'email': {kind: True for kind in REMINDER_TYPES}}},                 # no talk
    {'settings': {**_matrix(), 'sms': {kind: True for kind in REMINDER_TYPES}}},
    {'settings': {**_matrix(), 'talk': {PHASE_OPENED: True}}},                        # types missing
    {'settings': {**_matrix(), 'talk': {**_matrix()['talk'], 'newsletter': True}}},
    {'settings': {**_matrix(), 'talk': {**_matrix()['talk'], RESULTS: 'yes'}}},
    {'settings': {**_matrix(), 'talk': {**_matrix()['talk'], RESULTS: 1}}},
    {'settings': _matrix(), 'participationId': 1},
    {'settings': _matrix(), 'participantId': 1},
])
def test_an_incomplete_or_unknown_body_is_refused_and_changes_nothing(client, anna, body):
    joined = _join(_conversation('mine'), anna, ('email', RESULTS))
    login(client, 'Anna')
    response = client.put(ONE.format('mine'), json=body)
    assert response.status_code == 400
    assert response.get_json()['error']['code'] == 'validation_failed'
    assert _stored(joined) == [('email', RESULTS)]


# ── Never another person's settings ───────────────────────────────────────────

def test_another_persons_settings_cannot_be_written(client, anna, bram):
    conv = _conversation('annas')
    hers = _join(conv, anna, ('email', RESULTS))
    login(client, 'Bram')
    refused = client.put(ONE.format('annas'), json={'settings': _matrix(*EVERY)})
    assert refused.status_code == 404
    assert _stored(hers) == [('email', RESULTS)]
    assert ReminderOptIn.query.count() == 1


def test_not_joined_and_no_such_consultation_answer_alike(client, anna, bram):
    _join(_conversation('annas'), anna, ('email', RESULTS))
    login(client, 'Bram')
    not_joined = client.put(ONE.format('annas'), json={'settings': _matrix()})
    missing = client.put(ONE.format('no-such-consultation'), json={'settings': _matrix()})
    assert not_joined.status_code == missing.status_code == 404
    assert not_joined.get_json() == missing.get_json()
    # Nor does the read say that anyone joined it.
    assert client.get(LIST).get_json()['data']['consultations'] == []


def test_a_person_who_also_joined_changes_only_their_own_row(client, anna, bram):
    conv = _conversation('shared')
    hers = _join(conv, anna, ('email', RESULTS))
    his = _join(conv, bram)
    login(client, 'Bram')
    client.put(ONE.format('shared'), json={'settings': _matrix(('talk', PHASE_OPENED))})
    assert _stored(hers) == [('email', RESULTS)]
    assert _stored(his) == [('talk', PHASE_OPENED)]


@pytest.mark.parametrize('role', ['organizer', 'moderator', 'site admin'])
def test_staff_get_no_way_to_another_persons_settings(client, anna, role):
    conv = _conversation('annas')
    hers = _join(conv, anna, ('email', RESULTS))
    staff = _person('Staff', is_global_admin=(role == 'site admin'))
    if role != 'site admin':
        db.session.add(AdminRole(participant_id=staff.id, conversation_id=conv.id, role=role))
        db.session.commit()
    login(client, 'Staff')
    assert client.get(LIST).get_json()['data']['consultations'] == []
    assert client.put(ONE.format('annas'),
                      json={'settings': _matrix()}).status_code == 404
    assert _stored(hers) == [('email', RESULTS)]
    # The participant list staff do see says nothing about reminders.
    listing = client.get(f'/api/v1/admin/conversations/{conv.id}/participants')
    assert listing.status_code == 200
    text = listing.get_data(as_text=True).lower()
    assert 'remind' not in text and 'notif' not in text and 'optin' not in text


def test_a_change_leaves_no_record_of_who_changed_what(client, anna):
    _join(_conversation('mine'), anna)
    login(client, 'Anna')
    before = AuditEvent.query.count()
    assert client.put(ONE.format('mine'),
                      json={'settings': _matrix(*EVERY)}).status_code == 200
    assert AuditEvent.query.count() == before
    assert {c.name for c in ReminderOptIn.__table__.columns} == {
        'id', 'participation_id', 'channel', 'reminder_type'}


# ── Who has settings at all ───────────────────────────────────────────────────

def test_signed_out_callers_are_refused(client, anna):
    joined = _join(_conversation('mine'), anna, ('email', RESULTS))
    for response in (client.get(LIST),
                     client.put(ONE.format('mine'), json={'settings': _matrix()})):
        assert response.status_code == 401
        assert response.get_json()['error']['code'] == 'unauthorized'
    assert _stored(joined) == [('email', RESULTS)]


def test_an_access_code_account_has_no_settings(app, client):
    conv = _conversation('coded')
    code = Participant(account_kind=ACCOUNT_KIND_VOUCHER, conversation_id=conv.id, xid='c' * 64)
    db.session.add(code)
    db.session.commit()
    joined = _join(conv, code)
    with client.session_transaction() as sess:
        sess['xid'] = code.xid
    for response in (client.get(LIST),
                     client.put(ONE.format('coded'), json={'settings': _matrix(*EVERY)})):
        assert response.status_code == 403
        assert response.get_json()['error']['code'] == 'logout_required'
    assert _stored(joined) == []


def test_a_practice_account_has_no_settings(app, client):
    conv = _conversation('practice', access_policy='demo')
    guest = _person('Demo-guest-576', is_demo=True)
    joined = _join(conv, guest)
    with client.session_transaction() as sess:
        sess['xid'] = guest.xid
        sess['demo_conversation_id'] = conv.id
    assert client.get(LIST).status_code == 403
    assert client.put(ONE.format('practice'),
                      json={'settings': _matrix(*EVERY)}).status_code == 403
    assert _stored(joined) == []


# ── CSRF, as every other write ────────────────────────────────────────────────

def test_a_write_without_the_csrf_token_is_refused(app, client, anna):
    joined = _join(_conversation('mine'), anna)
    login(client, 'Anna')
    app.config['WTF_CSRF_ENABLED'] = True
    refused = client.put(ONE.format('mine'), json={'settings': _matrix(*EVERY)})
    assert refused.status_code == 400
    assert refused.get_json()['error']['code'] == 'csrf_failed'
    assert _stored(joined) == []
    token = client.get('/api/v1/session').get_json()['data']['csrfToken']
    accepted = client.put(ONE.format('mine'), json={'settings': _matrix(*EVERY)},
                          headers={'X-CSRFToken': token})
    assert accepted.status_code == 200 and _stored(joined) == sorted(EVERY)


def test_the_settings_routes_take_no_token_and_no_person_in_the_url(app):
    rules = sorted(rule.rule for rule in app.url_map.iter_rules()
                   if 'reminder-settings' in rule.rule)
    assert rules == ['/api/v1/reminder-settings', '/api/v1/reminder-settings/<slug>']


# ── Deleting a consultation ───────────────────────────────────────────────────

def test_deleting_a_consultation_deletes_its_reminder_choices(admin_client, anna):
    from unittest.mock import MagicMock, patch
    gone, kept = _conversation('gone'), _conversation('kept')
    _join(gone, anna, ('email', RESULTS))
    stays = _join(kept, anna, ('talk', RESULTS))
    server = MagicMock()
    server.get_valid_vote_count.return_value = 0
    with patch('app._polis_server_client', return_value=server):
        response = admin_client.delete(f'/api/v1/admin/conversations/{gone.id}')
    assert response.status_code == 200, response.get_json()
    assert [(row.participation_id, row.channel) for row in ReminderOptIn.query] == [
        (stays.id, 'talk')]


# ── Migration ─────────────────────────────────────────────────────────────────

VERSIONS = Path(__file__).parents[1] / 'migrations' / 'versions'
REVISION = 'f3a4b5c6d7e8'


def _migration():
    spec = spec_from_file_location('reminder_optins_migration',
                                   VERSIONS / f'{REVISION}_add_reminder_optins.py')
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _old_schema(conn):
    metadata = sa.MetaData()
    sa.Table('participations', metadata, sa.Column('id', sa.Integer, primary_key=True),
             sa.Column('pseudonym', sa.String(80)),
             sa.Column('notify_email', sa.Boolean, nullable=False),
             sa.Column('notify_talk_page', sa.Boolean, nullable=False))
    metadata.create_all(conn)
    conn.execute(sa.text(
        'INSERT INTO participations (id, pseudonym, notify_email, notify_talk_page) VALUES '
        "(1, 'both', 1, 1), (2, 'mail', 1, 0), (3, 'talk', 0, 1), (4, 'none', 0, 0)"))


def _ticks(conn):
    return [tuple(row) for row in conn.execute(sa.text(
        'SELECT id, notify_email, notify_talk_page FROM participations ORDER BY id'))]


def _optins(conn):
    return [tuple(row) for row in conn.execute(sa.text(
        'SELECT participation_id, channel, reminder_type FROM reminder_optins '
        'ORDER BY participation_id, channel, reminder_type'))]


def test_the_migration_sits_on_the_previous_head():
    # The single-head check moved with the head: test_reminder_not_emailable.py (#579).
    migration = _migration()
    assert (migration.revision, migration.down_revision) == (REVISION, 'e2f3a4b5c6d7')
    script = ScriptDirectory(str(VERSIONS.parent))
    assert script.get_revision(REVISION) is not None


def test_the_migration_names_the_message_types_that_exist_today():
    assert _migration()._TYPES == JOIN_TICK_TYPES


def test_upgrade_keeps_every_join_tick_as_a_choice_for_every_message_type():
    engine = sa.create_engine('sqlite://')
    migration = _migration()
    with engine.begin() as conn:
        _old_schema(conn)
        migration.op = Operations(MigrationContext.configure(conn))
        migration.upgrade()
        kinds = sorted(JOIN_TICK_TYPES)
        assert _optins(conn) == (
            [(1, 'email', kind) for kind in kinds] + [(1, 'talk', kind) for kind in kinds]
            + [(2, 'email', kind) for kind in kinds] + [(3, 'talk', kind) for kind in kinds])
        # The old columns and their values are left as they were.
        assert _ticks(conn) == [(1, 1, 1), (2, 1, 0), (3, 0, 1), (4, 0, 0)]
        # The migrated table enforces its own constraints, not only the model's.
        for bad in ("(1, 'email', 'results')", "(4, 'sms', 'results')"):
            with pytest.raises(sa.exc.IntegrityError):
                with conn.begin_nested():
                    conn.execute(sa.text('INSERT INTO reminder_optins '
                                         f'(participation_id, channel, reminder_type) VALUES {bad}'))


def test_upgrade_then_downgrade_gives_back_the_same_ticks():
    engine = sa.create_engine('sqlite://')
    migration = _migration()
    with engine.begin() as conn:
        _old_schema(conn)
        migration.op = Operations(MigrationContext.configure(conn))
        migration.upgrade()
        migration.downgrade()
        assert 'reminder_optins' not in sa.inspect(conn).get_table_names()
        assert _ticks(conn) == [(1, 1, 1), (2, 1, 0), (3, 0, 1), (4, 0, 0)]
        assert conn.execute(sa.text(
            'SELECT pseudonym FROM participations ORDER BY id')).scalars().all() == [
                'both', 'mail', 'talk', 'none']


def test_downgrade_writes_back_choices_made_after_the_upgrade():
    """A tick comes back only when all three message types are on for the channel, so
    nobody gets a type they switched off; the stale tick of before is overwritten."""
    engine = sa.create_engine('sqlite://')
    migration = _migration()
    with engine.begin() as conn:
        _old_schema(conn)
        migration.op = Operations(MigrationContext.configure(conn))
        migration.upgrade()
        # 1 switches one mail type off; 2 stops mail; 4 switches all talk types on;
        # 3 adds one mail type.
        conn.execute(sa.text("DELETE FROM reminder_optins WHERE participation_id = 1 "
                             "AND channel = 'email' AND reminder_type = 'phase_closing'"))
        conn.execute(sa.text('DELETE FROM reminder_optins WHERE participation_id = 2'))
        for kind in JOIN_TICK_TYPES:
            conn.execute(sa.text('INSERT INTO reminder_optins (participation_id, channel, '
                                 "reminder_type) VALUES (4, 'talk', :kind)"), {'kind': kind})
        conn.execute(sa.text('INSERT INTO reminder_optins (participation_id, channel, '
                             "reminder_type) VALUES (3, 'email', 'results')"))
        migration.downgrade()
        assert _ticks(conn) == [(1, 0, 1), (2, 0, 0), (3, 0, 1), (4, 0, 1)]


def test_the_model_and_the_migration_make_the_same_table(app):
    engine = sa.create_engine('sqlite://')
    migration = _migration()
    with engine.begin() as conn:
        _old_schema(conn)
        migration.op = Operations(MigrationContext.configure(conn))
        migration.upgrade()
        migrated = {c['name']: (str(c['type']), c['nullable'])
                    for c in sa.inspect(conn).get_columns('reminder_optins')}
    model = {c['name']: (str(c['type']), c['nullable'])
             for c in sa.inspect(db.engine).get_columns('reminder_optins')}
    assert migrated == model
    assert json.dumps(sorted(migrated)) == json.dumps(
        ['channel', 'id', 'participation_id', 'reminder_type'])
