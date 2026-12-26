"""A request is private to the requester and site administrators (#291)."""
from unittest.mock import patch

import pytest
from flask import g

from db import AdminRole, AuditEvent, ConsultationRequest, Conversation, db
from tests.conftest import login
from tests.test_admin_catalog_api import _creation_body

SUBMIT = '/api/v1/consultation-requests'
REVIEW = '/api/v1/admin/consultation-requests/'
CREATE = '/api/v1/admin/conversations'
REQUEST = {'title': 'Town trees', 'purpose': 'Choose the species for our square.'}


def _submit(client, participant, admin_participant):
    g.pop('participant', None)
    login(client, participant.mw_username)
    assert client.post(SUBMIT, json=REQUEST).status_code == 201
    assert client.post(SUBMIT, json=REQUEST).status_code == 409
    row = ConsultationRequest.query.one()
    assert client.put(REVIEW + str(row.id), json={'action': 'block', 'reason': ''}).status_code == 403
    g.pop('participant', None)
    login(client, admin_participant.mw_username)
    return row


def test_a_request_is_private_and_a_block_can_be_lifted(client, participant, admin_participant):
    row = _submit(client, participant, admin_participant)
    url = REVIEW + str(row.id)
    queue = client.get('/api/v1/admin').get_json()['data']['organizerRequests']
    assert queue[0]['username'] == participant.mw_username
    assert queue[0]['purpose'] == REQUEST['purpose']
    assert client.get('/api/v1/conversations').get_json()['data']['ownRequest'] is None
    blocked = client.put(url, json={'action': 'block', 'reason': 'Please contact us'})
    assert blocked.status_code == 200
    assert client.put(url, json={'action': 'decline', 'reason': ''}).status_code == 409
    g.pop('participant', None)
    login(client, participant.mw_username)
    assert client.post(SUBMIT, json=REQUEST).status_code == 409
    assert client.get('/api/v1/conversations').get_json()['data']['ownRequest'] == {
        'status': 'blocked', 'reason': 'Please contact us', 'title': REQUEST['title'],
    }
    g.pop('participant', None)
    login(client, admin_participant.mw_username)
    assert client.put(url, json={'action': 'unblock', 'reason': ''}).status_code == 200
    g.pop('participant', None)
    login(client, participant.mw_username)
    assert client.post(SUBMIT, json=REQUEST).status_code == 201


@pytest.mark.parametrize('grant', [True, False])
def test_approval_is_atomic_and_cannot_be_replayed(client, participant, admin_participant, grant):
    row = _submit(client, participant, admin_participant)
    approval = {'requestId': row.id, 'grantOrganizer': grant}
    body = _creation_body(approval=approval)
    assert client.post(CREATE, json={**body, 'accessPolicy': 'demo'}).status_code == 400
    assert client.post(CREATE, json=body).status_code == 201
    created = Conversation.query.filter_by(slug=body['slug']).one()
    assert row.status == 'approved' and row.conversation_id == created.id
    assert bool(AdminRole.query.filter_by(participant_id=participant.id, conversation_id=created.id,
                                          role='organizer').count()) is grant
    assert client.get('/api/v1/admin').get_json()['data']['organizerRequests'] == []
    with patch('app.PolisServerClient.create_conversation') as create:
        assert client.post(CREATE, json={**body, 'slug': 'replay'}).status_code == 409
        create.assert_not_called()
    assert AuditEvent.query.filter_by(operation='consultation_request.approve').count() == 1
    assert AuditEvent.query.filter_by(operation='role.grant', conversation_id=created.id).count() == int(grant)


def test_failed_creation_leaves_request_actionable(client, participant, admin_participant, conversation):
    row = _submit(client, participant, admin_participant)
    body = _creation_body(polisId=conversation.polis_id, approval={'requestId': row.id, 'grantOrganizer': True})
    assert client.post(CREATE, json=body).status_code == 409
    db.session.refresh(row)
    assert row.status == 'pending' and row.conversation_id is None and row.active_for == participant.id
    assert client.put(REVIEW + str(row.id), json={'action': 'decline', 'reason': 'Try again'}).status_code == 200
    g.pop('participant', None)
    login(client, participant.mw_username)
    assert client.get('/api/v1/conversations').get_json()['data']['ownRequest']['reason'] == 'Try again'


def test_invalid_request_never_creates_a_row(auth_client):
    for changes in ({'title': '\u0958' * 255}, {'title': ' '}, {'purpose': None}, {'purpose': 'a' * 2001}, {'participantId': 7}):
        assert auth_client.post(SUBMIT, json={**REQUEST, **changes}).status_code == 400
    assert ConsultationRequest.query.count() == 0


def test_request_migration_preserves_existing_rows_and_cascades_deletion():
    from importlib import import_module

    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    migration = import_module('migrations.versions.71bca1ea23d4_consultation_requests')
    with sa.create_engine('sqlite://').begin() as conn:
        conn.exec_driver_sql('PRAGMA foreign_keys=ON')
        for table in ('conversations', 'participants'):
            conn.exec_driver_sql(f'CREATE TABLE {table} (id INTEGER PRIMARY KEY)')
            conn.exec_driver_sql(f'INSERT INTO {table} VALUES (7)')
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
            conn.exec_driver_sql(
                "INSERT INTO consultation_requests "
                "(participant_id, active_for, status, title, purpose, created_at) "
                "VALUES (7, 7, 'pending', 'Trees', 'Decide what to plant', CURRENT_TIMESTAMP)"
            )
            conn.exec_driver_sql('DELETE FROM participants WHERE id = 7')
            assert conn.exec_driver_sql('SELECT count(*) FROM consultation_requests').scalar() == 0
            migration.downgrade()
            assert set(sa.inspect(conn).get_table_names()) == {'conversations', 'participants'}
            assert conn.exec_driver_sql('SELECT id FROM conversations').scalar() == 7
