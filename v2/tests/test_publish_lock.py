"""Publish and the scheduled phase job on one consultation (#762).

Publish locks the consultation row and re-reads it before any check, as Move on and the
scheduled job do. The race tests stage the other writer on a second connection, between the
request's first (unlocked) read and its lock: SQLite has no row locks, so they prove the
re-read after locking, not that the second writer waits. The lock itself is guarded by the
first test, as in ``test_phase_scheduler_lock``.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
import sqlalchemy
import sqlalchemy.orm
from sqlalchemy.dialects import mysql

import app as app_module
from db import AuditEvent, Conversation, FeaturedStatement, db

PUBLICATION = '/api/v1/admin/conversations/{}/publication'
CONFIRMED = [
    'cleanup_reviewed_results', 'cleanup_moderated_flagged',
    'cleanup_reviewed_exclusions', 'cleanup_report_intro',
]


def _in_cleanup(conversation):
    conversation.phase_route = 'default_7'
    conversation.phase_cleanup = True
    db.session.add(FeaturedStatement(
        conversation_id=conversation.id, polis_statement_id=1, confirmed_by_admin=True,
    ))
    db.session.commit()


def _in_report(conversation):
    conversation.phase_route = 'no_informed_vote'
    conversation.phase_public_results = True
    db.session.commit()


def _post(client, conversation, **extra):
    with patch('app.PolisServerClient.get_statements', return_value=([], [], [])), \
            patch('app.PolisServerClient.set_vis_type', return_value=True):
        return client.post(PUBLICATION.format(conversation.id),
                           json={'confirmedPreconditionIds': CONFIRMED, **extra})


def _operations():
    return [event.operation for event in AuditEvent.query.order_by(AuditEvent.id)]


def _move_on_elsewhere(conversation_id, **columns):
    """Another writer (the scheduled job) commits on its own connection."""
    engine = sqlalchemy.create_engine(db.engine.url)
    try:
        with engine.begin() as connection:
            connection.execute(
                sqlalchemy.update(Conversation.__table__)
                .where(Conversation.__table__.c.id == conversation_id)
                .values(**columns),
            )
    finally:
        engine.dispose()


def _after_first_read(**columns):
    """Let the request read the consultation, then let the other writer commit."""
    real = app_module._require_organizer_for_conv

    def staged(conv_id):
        conv = real(conv_id)
        _move_on_elsewhere(conv_id, **columns)
        return conv

    return patch('app._require_organizer_for_conv', side_effect=staged)


def test_publish_locks_the_consultation_row_with_a_plain_for_update(admin_client, conversation):
    _in_report(conversation)
    calls = []
    original = sqlalchemy.orm.Query.with_for_update

    def spy(self, *args, **kwargs):
        query = original(self, *args, **kwargs)
        calls.append(str(query.statement.compile(dialect=mysql.dialect())))
        return query

    with patch.object(sqlalchemy.orm.Query, 'with_for_update', spy):
        response = _post(admin_client, conversation)

    assert response.status_code == 201
    locks = [sql for sql in calls if 'FROM conversation' in sql]
    assert locks and 'FOR UPDATE' in locks[0] and 'SKIP LOCKED' not in locks[0]


def test_a_phase_change_after_the_first_read_stops_publish_with_a_conflict(
    admin_client, conversation,
):
    """The page showed Report; someone moved the consultation back to Cleanup before
    Publish locked. The re-read under the lock sees it: a conflict, nothing published."""
    _in_report(conversation)

    with _after_first_read(phase_public_results=False, phase_cleanup=True):
        response = _post(admin_client, conversation, sourcePhase='public_results')

    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'transition_conflict'
    db.session.expire_all()
    conv = db.session.get(Conversation, conversation.id)
    assert conv.phase_route == 'no_informed_vote'
    assert conv.phase_cleanup is True and conv.phase_public_results is False
    assert conv.closed_at is None and conv.active is True
    assert _operations() == []


def test_a_client_without_the_source_phase_is_still_stopped_by_the_lock(
    admin_client, conversation,
):
    """BC: an old page sends no sourcePhase; the re-read finds the Report window closed."""
    _in_report(conversation)

    with _after_first_read(phase_public_results=False, phase_cleanup=True):
        response = _post(admin_client, conversation)

    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'publication_unavailable'
    db.session.expire_all()
    conv = db.session.get(Conversation, conversation.id)
    assert conv.phase_cleanup is True
    assert conv.closed_at is None
    assert _operations() == []


def test_a_page_that_shows_another_phase_gets_a_conflict_and_nothing_is_published(
    admin_client, conversation,
):
    _in_report(conversation)

    response = _post(admin_client, conversation, sourcePhase='cleanup')

    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'transition_conflict'
    db.session.refresh(conversation)
    assert conversation.closed_at is None and conversation.active is True
    assert _operations() == []


def test_a_page_that_shows_the_current_phase_publishes(admin_client, conversation):
    _in_report(conversation)

    response = _post(admin_client, conversation, sourcePhase='public_results')

    assert response.status_code == 201
    db.session.refresh(conversation)
    assert conversation.closed_at is not None


def test_publishing_from_cleanup_with_the_shown_phase_is_refused(admin_client, conversation):
    """Owner, 2026-12-24: only from Report, even when the page's phase is current."""
    _in_cleanup(conversation)

    response = _post(admin_client, conversation, sourcePhase='cleanup')

    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'publication_unavailable'
    db.session.refresh(conversation)
    assert conversation.phase_route == 'default_7'
    assert conversation.closed_at is None
    assert _operations() == []


@pytest.mark.parametrize('value', ['', 7, None])
def test_a_source_phase_that_is_no_key_is_refused(admin_client, conversation, value):
    _in_report(conversation)

    response = _post(admin_client, conversation, sourcePhase=value)

    assert response.status_code == 400
    assert response.get_json()['error']['code'] == 'validation_failed'


def test_a_scheduled_run_after_publish_skips_and_writes_no_fire_row(admin_client, conversation):
    """Publish came first: the job, holding the lock after it, finds nothing to do."""
    _in_report(conversation)
    conversation.scheduled_transition_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    conversation.scheduled_transition_target = 'informed_voting'
    db.session.commit()

    response = _post(admin_client, conversation, sourcePhase='public_results')
    assert response.status_code == 201

    with patch('app.PolisServerClient.set_vis_type', return_value=True):
        outcome = app_module._process_one_scheduled_transition(
            conversation.id, datetime.now(timezone.utc))

    assert outcome == 'skipped'
    assert 'phase.schedule.fire' not in _operations()
    db.session.expire_all()
    conv = db.session.get(Conversation, conversation.id)
    assert conv.phase_informed_voting is False and conv.closed_at is not None
