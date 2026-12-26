"""New statements closed by hand (#304 part a).

An organizer or a site admin closes new statements for a consultation. The server then
refuses a new participant statement with its own code, and still accepts a rewording and a
vote. The Explore state says it is closed, so the page can say why. Synthetic data only.
"""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import patch

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory

from db import AdminRole, AuditEvent, CommandReceipt, Conversation, StatementProvenance, db
from services.explore import build_explore_state
from tests.conftest import login
from tests.test_explore_api import _join, _response, _store_upstream_session
from tests.test_reminder_participant_run import _person

URL = '/api/v1/admin/conversations/{}/new-statements'
SETTINGS = '/api/v1/admin/conversations/{}/settings'
STATEMENTS = '/api/v1/conversations/test-conv/statements'


def _staff(conv, role):
    person = _person()
    db.session.add(AdminRole(participant_id=person.id, conversation_id=conv.id, role=role))
    db.session.commit()
    return person


def _closed(conv, closed=True):
    conv.new_statements_closed = closed
    db.session.commit()


# ── The switch ────────────────────────────────────────────────────────────────

def test_an_organizer_closes_and_reopens_and_each_change_is_audited(app, client, conversation):
    login(client, _staff(conversation, 'organizer').mw_username)
    assert client.get(SETTINGS.format(conversation.id)).get_json()['data']['conversation'][
        'newStatementsClosed'] is False

    response = client.put(URL.format(conversation.id), json={'closed': True})
    assert response.status_code == 200, response.get_json()
    data = response.get_json()['data']
    assert data['changed'] is True
    assert data['settings']['conversation']['newStatementsClosed'] is True
    db.session.expire_all()
    assert db.session.get(Conversation, conversation.id).new_statements_closed is True
    assert client.put(URL.format(conversation.id), json={'closed': True}).get_json()[
        'data']['changed'] is False

    assert client.put(URL.format(conversation.id), json={'closed': False}).status_code == 200
    db.session.expire_all()
    assert db.session.get(Conversation, conversation.id).new_statements_closed is False
    events = AuditEvent.query.filter_by(
        operation='conversation.new_statements_closed.set').order_by(AuditEvent.id).all()
    assert [event.detail for event in events] == [{'closed': True}, {'closed': False}]


def test_a_site_admin_may_close(admin_client, app, conversation):
    assert admin_client.put(URL.format(conversation.id), json={'closed': True}).status_code == 200


@pytest.mark.parametrize('role', ['moderator', 'participant'])
def test_a_moderator_or_participant_may_not_close(app, client, conversation, role):
    person = _staff(conversation, 'moderator') if role == 'moderator' else _person()
    login(client, person.mw_username)
    assert client.put(URL.format(conversation.id), json={'closed': True}).status_code == 403
    db.session.expire_all()
    assert db.session.get(Conversation, conversation.id).new_statements_closed is False


@pytest.mark.parametrize('body', [
    {'closed': 'yes'}, {'closed': 1}, {'closed': None}, {'closed': True, 'extra': 1}, {}, [True],
])
def test_only_true_or_false_is_taken(admin_client, app, conversation, body):
    response = admin_client.put(URL.format(conversation.id), json=body)
    assert response.status_code == 400
    assert response.get_json()['error']['code'] == 'validation_failed'
    db.session.expire_all()
    assert db.session.get(Conversation, conversation.id).new_statements_closed is False


# ── What participants can still do ────────────────────────────────────────────

def test_a_new_statement_is_refused_with_its_own_code_before_anything_is_sent(
    auth_client, participant, conversation,
):
    _join(participant, conversation)
    _closed(conversation)
    _store_upstream_session(auth_client, conversation)

    # The voting service would accept it: only the switch may refuse it.
    with patch('app.polis_http.post', return_value=_response({'id': 48}, status=201)) as post:
        response = auth_client.post(STATEMENTS, json={'text': 'A new claim.'},
                                    headers={'Idempotency-Key': 'closed-key-1'})

    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'new_statements_closed'
    post.assert_not_called()
    assert CommandReceipt.query.count() == 0



def test_closed_is_said_even_when_the_quota_is_also_used_up(auth_client, participant, conversation):
    # Closed is checked before the quota: the participant is told the consultation closed,
    # not that they used their own allowance.
    _join(participant, conversation)
    conversation.argument_vote_data = {**(conversation.argument_vote_data or {}), 'new_stmt_max': 0}
    _closed(conversation)
    _store_upstream_session(auth_client, conversation)

    with patch('app.polis_http.post') as post:
        response = auth_client.post(STATEMENTS, json={'text': 'A new claim.'},
                                    headers={'Idempotency-Key': 'closed-key-quota'})

    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'new_statements_closed'
    post.assert_not_called()

def test_a_rewording_is_still_accepted_while_new_statements_are_closed(
    auth_client, participant, conversation,
):
    _join(participant, conversation)
    _closed(conversation)
    _store_upstream_session(auth_client, conversation)

    with (
        patch('app._statement_text_and_meta', return_value=({7: 'Original claim'}, set())),
        patch('app._statement_similarity_scores', return_value={'char': 0.9}),
        patch('app.polis_http.post', return_value=_response({'id': 46}, status=201)),
    ):
        response = auth_client.post(
            STATEMENTS, json={'text': 'Clearer original claim', 'derivedFromStatementId': 7},
            headers={'Idempotency-Key': 'closed-key-2'},
        )

    assert response.status_code == 201, response.get_json()
    assert response.get_json()['data']['kind'] == 'derivative'
    assert StatementProvenance.query.one().derived_from_tid == 7


def test_reopening_accepts_a_new_statement_again(auth_client, participant, conversation):
    _join(participant, conversation)
    _closed(conversation)
    _closed(conversation, False)
    _store_upstream_session(auth_client, conversation)

    with patch('app.polis_http.post', return_value=_response({'id': 47}, status=201)):
        response = auth_client.post(STATEMENTS, json={'text': 'A new claim.'},
                                    headers={'Idempotency-Key': 'closed-key-3'})

    assert response.status_code == 201


def test_a_vote_is_not_affected(auth_client, participant, conversation):
    _join(participant, conversation)
    _closed(conversation)
    _store_upstream_session(auth_client, conversation)

    with (
        patch('app.polis_http.get', side_effect=[
            _response({'7': {'id': 7, 'text': 'Vote on this'}}),
            _response({'votes': [3], 'statements': []}),
        ]),
        patch('app.polis_http.put', return_value=_response({})),
    ):
        response = auth_client.put('/api/v1/conversations/test-conv/statements/7/vote',
                                   json={'choice': 'agree'})

    assert response.status_code == 200


# ── What the Explore state says ───────────────────────────────────────────────

def test_the_projection_locks_new_statements_whatever_the_quota_says():
    common = dict(
        statements_payload={'1': {'id': 1, 'text': 'A claim'}},
        participant_payload={'votes': [1], 'statements': []},
        ordering_key='k', new_statement_unlock_at=0, new_statement_max=3, new_statements_used=0,
    )
    open_state = build_explore_state(**common)['newStatement']
    closed_state = build_explore_state(**common, new_statements_closed=True)['newStatement']
    assert (open_state['unlocked'], open_state['closed']) == (True, False)
    assert (closed_state['unlocked'], closed_state['closed']) == (False, True)
    assert closed_state['remaining'] == 3


def test_the_explore_state_says_closed_and_still_offers_rewording(
    auth_client, participant, conversation,
):
    _join(participant, conversation)
    _closed(conversation)
    _store_upstream_session(auth_client, conversation)

    with patch('app.polis_http.get', side_effect=[
        _response({'10': {'id': 10, 'text': 'A claim'}, '11': {'id': 11, 'text': 'Another'}}),
        _response({'votes': [3], 'statements': []}),
    ]):
        response = auth_client.get('/api/v1/conversations/test-conv/explore')

    assert response.status_code == 200, response.get_json()
    data = response.get_json()['data']
    assert data['newStatement']['closed'] is True
    assert data['newStatement']['unlocked'] is False
    assert data['capabilities']['submitNewStatement'] is False
    assert data['capabilities']['suggestWording'] is True


# ── Migration ─────────────────────────────────────────────────────────────────

VERSIONS = Path(__file__).parents[1] / 'migrations' / 'versions'
REVISION = 'd8e9f0a1b2c3'


def _migration():
    spec = spec_from_file_location('new_statements_closed_migration',
                                   VERSIONS / f'{REVISION}_add_new_statements_closed.py')
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_migration_is_on_the_reminder_channels_migration_and_in_the_single_line():
    migration = _migration()
    assert (migration.revision, migration.down_revision) == (REVISION, 'c7d8e9f0a1b2')
    script = ScriptDirectory(str(VERSIONS.parent))
    [head] = script.get_heads()
    assert REVISION in {rev.revision for rev in script.walk_revisions('base', head)}


def test_existing_consultations_stay_open_and_the_downgrade_drops_the_column(app):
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
        assert [bool(value) for value in conn.execute(sa.text(
            'SELECT new_statements_closed FROM conversations ORDER BY id')).scalars()] \
            == [False, False]
        migrated = {c['name']: (str(c['type']), c['nullable'])
                    for c in sa.inspect(conn).get_columns('conversations')}
        migration.downgrade()
        assert 'new_statements_closed' not in {
            c['name'] for c in sa.inspect(conn).get_columns('conversations')}
    model = {c['name']: (str(c['type']), c['nullable'])
             for c in sa.inspect(db.engine).get_columns('conversations')}
    assert migrated['new_statements_closed'] == model['new_statements_closed']


def test_scheduled_closure_migration_preserves_existing_schedules():
    script = ScriptDirectory(str(VERSIONS.parent))
    migration = script.get_revision('ab304e3a79cd').module
    engine = sa.create_engine('sqlite://')
    with engine.begin() as conn:
        conn.execute(sa.text('CREATE TABLE conversations (id INTEGER PRIMARY KEY, '
                             'new_statements_closed BOOLEAN NOT NULL)'))
        conn.execute(sa.text('INSERT INTO conversations VALUES (1, 0), (2, 1)'))
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
            assert conn.execute(sa.text(
                'SELECT new_statements_closed, scheduled_close_statements '
                'FROM conversations ORDER BY id')).all() == [(0, 0), (1, 0)]
            migration.downgrade()
            assert [column['name'] for column in sa.inspect(conn).get_columns('conversations')] == [
                'id', 'new_statements_closed']
