"""A site admin can withdraw an earlier version of a published report (#766).

Structural only: from then on the version answers everyone else as an unknown one does.
"""

from importlib import import_module

from alembic.migration import MigrationContext
from alembic.operations import Operations
from flask import g
import pytest
import sqlalchemy as sa

from db import (ACCOUNT_KIND_VOUCHER, AdminRole, AuditEvent, Participant, Participation,
                PublishedReport, PublishedReportPDF, db)
from tests.conftest import login
from tests.test_published_report_stored import LATER, REGENERATE, RESULTS, _polis, _publish


def _withdraw(client, version_id):
    g.pop('participant', None)
    return client.post(f'{RESULTS}/versions/{version_id}/withdrawal')


def _get(client, path):
    g.pop('participant', None)   # the test's app context outlives one request
    with _polis():
        return client.get(path)


@pytest.fixture
def versions(app, admin_client, conversation):
    """A published report with one earlier version, each with a stored PDF: their ids."""
    app.config['REPORT_PDF_MODE'] = 'job'
    _publish(admin_client, conversation)
    with _polis(LATER):
        assert admin_client.post(REGENERATE).status_code == 200
    ids = [row.id for row in PublishedReport.query.order_by(PublishedReport.id)]
    db.session.add_all([PublishedReportPDF(report_id=i, content=b'pdf') for i in ids])
    db.session.commit()
    return ids


@pytest.fixture
def readers(app, conversation):
    """One client per kind of reader who is not a site admin."""
    clients = {'signed out': app.test_client()}
    for uid, role in enumerate(('no role', 'joined', 'moderator', 'organizer'), start=900):
        person = Participant(mw_user_id=uid, mw_username=role, xid=str(uid) * 16)
        db.session.add(person)
        db.session.flush()
        if role == 'joined':
            db.session.add(Participation(participant_id=person.id, pseudonym='blue heron',
                                         conversation_id=conversation.id))
        elif role != 'no role':
            db.session.add(AdminRole(participant_id=person.id, role=role,
                                     conversation_id=conversation.id))
        clients[role] = app.test_client()
        login(clients[role], role)
    code = Participant(account_kind=ACCOUNT_KIND_VOUCHER, conversation_id=conversation.id,
                       xid='v' * 64)
    db.session.add(code)
    db.session.commit()
    clients['access code'] = app.test_client()
    with clients['access code'].session_transaction() as session:
        session['xid'] = code.xid
    return clients


def _reads(version_id):
    page = f'{RESULTS}/versions/{version_id}'
    return page, f'{page}?anon=1', f'{page}/pdf'


def _listed(client, query=''):
    return _get(client, RESULTS + query).get_json()['data']['earlierVersions']


def test_a_withdrawn_version_is_gone_for_everyone_but_site_admins(admin_client, versions, readers):
    first, second = versions
    for role, client in readers.items():
        assert [set(row) for row in _listed(client)] == [{'id', 'builtAt', 'link'}], role
        assert [_get(client, url).status_code for url in _reads(first)] == [200] * 3, role
    [before] = _listed(admin_client)
    assert before['withdraw'] == f'{RESULTS}/versions/{first}/withdrawal'

    response = _withdraw(admin_client, first)
    assert response.status_code == 200, response.get_json()
    [after] = response.get_json()['data']['earlierVersions']
    assert after == {**{key: before[key] for key in ('id', 'builtAt', 'link')}, 'withdrawn': True}

    for role, client in readers.items():
        assert _listed(client) == [], role
        for url, unknown in zip(_reads(first), _reads(999), strict=True):
            got, expected = _get(client, url), _get(client, unknown)
            assert got.status_code == expected.status_code == 404, (role, url)
            assert got.get_json()['error']['message'] == expected.get_json()['error']['message']
        # The published version is untouched.
        assert [_get(client, url).status_code for url in _reads(second)] == [200] * 3, role

    assert _listed(admin_client) == [after]
    # The anonymous report is what the public reads, also for a site admin.
    assert _listed(admin_client, '?anon=1') == []
    for url in _reads(first):
        read = _get(admin_client, url)
        assert read.status_code == 200 and read.headers['Cache-Control'] == 'no-store'
    assert db.session.get(PublishedReportPDF, first).content == b'pdf'


def test_only_a_site_admin_withdraws_and_only_an_earlier_version(admin_client, versions, readers):
    first, second = versions
    for role, client in readers.items():
        assert _withdraw(client, first).status_code == (401 if role == 'signed out' else 403), role
    assert _withdraw(admin_client, second).status_code == 409
    assert _withdraw(admin_client, 999).status_code == 404
    assert PublishedReport.query.filter(PublishedReport.withdrawn_at.isnot(None)).count() == 0
    assert AuditEvent.query.filter_by(operation='report.version.withdraw').count() == 0


def test_withdrawing_needs_the_csrf_token(app, admin_client, versions):
    app.config['WTF_CSRF_ENABLED'] = True
    assert _withdraw(admin_client, versions[0]).status_code == 400
    assert db.session.get(PublishedReport, versions[0]).withdrawn_at is None


def test_a_withdrawal_is_logged_once_without_report_content(
        admin_client, conversation, versions, readers):
    first, _ = versions
    assert _withdraw(admin_client, first).status_code == 200
    withdrawn_at = db.session.get(PublishedReport, first).withdrawn_at
    assert _withdraw(admin_client, first).status_code == 200
    db.session.expire_all()
    assert db.session.get(PublishedReport, first).withdrawn_at == withdrawn_at
    event = AuditEvent.query.filter_by(operation='report.version.withdraw').one()
    assert (event.conversation_id, event.target_type, event.target_id, event.outcome) == (
        conversation.id, 'conversation', str(conversation.id), 'ok')
    assert event.detail.pop('actor_kind', 'env_admin') == 'env_admin'
    assert event.detail == {'version_id': first}
    db.session.rollback()

    log = _get(readers['signed out'], '/api/v1/conversations/test-conv/moderation-log').get_json()
    [row] = [row for row in log['data']['events'] if row['action'] == 'ReportVersionWithdrawn']
    assert row['statementId'] is row['statementText'] is row['pseudonym'] is row['occurredAt'] is None
    staff = _get(readers['organizer'],
                 f'/api/v1/admin/conversations/{conversation.id}/audit?category=moderation')
    assert 'ReportVersionWithdrawn' in [row['action'] for row in staff.get_json()['data']['events']]


def test_the_migration_can_run_again_after_stopping_halfway():
    migration = import_module('migrations.versions.c1d766ab40e2_withdraw_report_versions')
    with sa.create_engine('sqlite://').begin() as conn:
        conn.exec_driver_sql('CREATE TABLE published_reports (id INTEGER PRIMARY KEY)')
        conn.exec_driver_sql('INSERT INTO published_reports VALUES (1)')
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
            migration.upgrade()
            assert conn.exec_driver_sql(
                'SELECT id, withdrawn_at FROM published_reports').all() == [(1, None)]
            migration.downgrade()
            migration.downgrade()
        assert [c['name'] for c in sa.inspect(conn).get_columns('published_reports')] == ['id']
