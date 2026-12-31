"""Only site admins see the extended catalog. Each has their own listing (#664)."""
from datetime import datetime, timezone
from unittest.mock import patch

from flask import g

from db import (AdminRole, AuditEvent, ConsultationCounts, DashboardPreference,
                Participant, Participation, VoucherBatch, VoucherCode, db)
from services.vouchers import import_voucher_codes
from tests.conftest import login


def _dashboard(client):
    return client.get('/api/v1/admin').json['data']['conversations'][0]['dashboard']


def test_dashboard_uses_live_phase_local_activity_and_one_snapshot(
        app, admin_client, conversation, participant, admin_participant, monkeypatch):
    monkeypatch.setitem(app.config, 'POLIS_DATABASE_URL', 'postgres://unused')
    conversation.phase_submission = True
    db.session.add_all([
        AdminRole(conversation_id=conversation.id, participant_id=participant.id, role='organizer'),
        AdminRole(conversation_id=conversation.id, participant_id=admin_participant.id, role='moderator'),
        Participation(participant_id=participant.id, conversation_id=conversation.id, pseudonym='steady-otter',
                      accepted_at=datetime(2026, 8, 1), last_engagement=datetime(2026, 8, 3, 21, 33, 17)),
        AuditEvent(conversation_id=conversation.id, operation='phase.advance', ts=datetime(2026, 8, 2)),
        ConsultationCounts(conversation_id=conversation.id, participants=1, statements=32, responses=21,
                           taken_at=datetime.now(timezone.utc)),
    ])
    db.session.commit()
    with patch('app._polis_server_client') as make_client:
        assert _dashboard(admin_client) == {
            'organizers': [participant.mw_username], 'phases': ['submission'], 'listing': 'normal',
            'joined': 1, 'respondents': 1, 'responses': 21, 'lastActionDate': '2026-08-03',
            'codeUse': None,
        }
        make_client.assert_not_called()
    db.session.add(AuditEvent(conversation_id=conversation.id, operation='phase.set', ts=datetime(2026, 8, 5, 1, 21, 45)))
    db.session.commit()
    assert _dashboard(admin_client)['lastActionDate'] == '2026-08-05'
    for action in ('withdraw_code', 'withdraw_participant'):
        db.session.add(AuditEvent(conversation_id=conversation.id, operation=f'access_code.{action}',
                                  ts=datetime(2026, 8, 6)))
    db.session.commit()
    assert _dashboard(admin_client)['lastActionDate'] == '2026-08-05'


def test_follow_hide_and_restore_are_private_and_scoped_to_the_current_account(
        admin_client, conversation, participant, admin_participant):
    path = f'/api/v1/admin/conversations/{conversation.id}/listing'
    for invalid in [{'listing': 'sometimes'}, {'listing': 'hidden', 'participantId': participant.id}]:
        assert admin_client.put(path, json=invalid).status_code == 400
    for value in ('following', 'following', 'hidden'):
        assert admin_client.put(path, json={'listing': value}).status_code == 200
        assert _dashboard(admin_client)['listing'] == value
        assert DashboardPreference.query.one().participant_id == admin_participant.id

    g.pop('participant', None)
    login(admin_client, participant.mw_username)
    assert admin_client.put(path, json={'listing': 'normal'}).status_code == 403
    participant.is_global_admin = True
    db.session.commit()
    assert _dashboard(admin_client)['listing'] == 'normal'
    assert admin_client.put(path, json={'listing': 'following'}).status_code == 200
    assert DashboardPreference.query.count() == 2

    g.pop('participant', None)
    login(admin_client, admin_participant.mw_username)
    assert _dashboard(admin_client)['listing'] == 'hidden'
    assert admin_client.put(path, json={'listing': 'normal'}).status_code == 200
    assert DashboardPreference.query.one().participant_id == participant.id
    assert not AuditEvent.query.count()


def test_code_usage_counts_distinct_redemptions_and_submissions_separately(
        admin_client, conversation, participant, admin_participant, app):
    conversation.gated = True
    conversation.gating_type = 'voucher'
    batch = VoucherBatch(conversation_id=conversation.id)
    db.session.add(batch)
    import_voucher_codes(batch, ['ROOM-2024', 'SPARE-001'])
    db.session.commit()
    url = f'/api/v1/conversations/{conversation.slug}/access-code'

    assert _dashboard(admin_client)['codeUse'] == {'issued': 2, 'used': 0, 'accepted': 0, 'invalid': 0}
    assert admin_client.post(url, json={'code': 'ROOM-2024'}).json['error']['code'] == 'access_code_switch_required'
    g.pop('participant', None)
    visitor = app.test_client()
    for code in ('WRONG001', 'WRONG002'):
        assert visitor.post(url, json={'code': code}).status_code == 403
    for _ in range(2):
        assert visitor.post(url, json={'code': 'ROOM-2024'}).status_code == 200
    g.pop('participant', None)
    assert _dashboard(admin_client)['codeUse'] == {'issued': 2, 'used': 1, 'accepted': 2, 'invalid': 2}
    catalog = admin_client.get('/api/v1/admin').text
    for private in ('ROOM-2024', 'SPARE-001', 'WRONG001', 'WRONG002', VoucherCode.query.first().code_hmac):
        assert private not in catalog
    assert not AuditEvent.query.count()


def test_dashboard_migration_defaults_and_cascades():
    from importlib import import_module

    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    migration = import_module('migrations.versions.c2714e8fb3a0_site_dashboard')
    with sa.create_engine('sqlite://').begin() as conn:
        conn.exec_driver_sql('PRAGMA foreign_keys=ON')
        for table in ('conversations', 'participants'):
            conn.exec_driver_sql(f'CREATE TABLE {table} (id INTEGER PRIMARY KEY)')
            conn.exec_driver_sql(f'INSERT INTO {table} VALUES (7)')
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
            assert conn.exec_driver_sql('SELECT * FROM conversations').one() == (7, 0, 0)
            conn.exec_driver_sql("INSERT INTO dashboard_preferences VALUES (7, 7, 'hidden')")
            conn.exec_driver_sql('DELETE FROM participants')
            assert conn.exec_driver_sql('SELECT COUNT(*) FROM dashboard_preferences').scalar() == 0
            migration.downgrade()
            assert conn.exec_driver_sql('SELECT * FROM conversations').one() == (7,)
