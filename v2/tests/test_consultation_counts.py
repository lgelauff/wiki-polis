"""Admin dashboard snapshot semantics and freshness (#500)."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from db import (Argument, ArgumentVote, ConsultationCounts, Conversation, FeaturedStatement,
                Participation, db)
from polis_admin import PolisServerClient
from services import consultation_counts as snapshots
from services.admin_labels import automatic_labels, threshold
from services.consultation_counts import (consultation_counts, refresh_counts,
                                          refresh_due_counts, snapshots_by_id)


@pytest.fixture()
def configured(app, monkeypatch):
    monkeypatch.setitem(app.config, 'POLIS_DATABASE_URL', 'postgres://unused')


@pytest.mark.parametrize('n,size,responses', [
    (9, None, None), (10, 10, 10), (19, 10, 10), (20, 20, 20), (50, 50, 50),
    (100, 100, 100), (250, 250, 250), (500, 500, 500), (999, 500, 500),
    (1000, 1000, 1000), (2499, 1000, 1000), (2500, 1000, 2500), (10000, 1000, 10000),
])
def test_highest_threshold(n, size, responses):
    assert threshold(n) == size
    assert threshold(n, responses=True) == responses


def test_only_current_action_phases():
    conv = SimpleNamespace(active=True, paused=False, closed_at=None)
    def phases(*keys):
        return automatic_labels(conv, keys, None)['phases']
    assert phases('cleanup', 'closed', 'preparation') == []
    for key in ('submission', 'argument_mapping', 'informed_voting'):
        assert phases(key) == [key]
    assert phases('submission', 'informed_voting') == ['informed_voting', 'submission']
    for field in ('paused', 'active', 'closed_at'):
        setattr(conv, field, field != 'active')
        assert not phases('submission')
        setattr(conv, field, field == 'active')


def test_response_per_statement_across_arguments_and_rounds(participant, conversation):
    db.session.add(Participation(participant_id=participant.id, conversation_id=conversation.id,
                                 pseudonym='alice'))
    for i in range(2):
        statement = FeaturedStatement(conversation_id=conversation.id, polis_statement_id=i)
        db.session.add(statement)
        for side in ['pro', 'con']:
            argument = Argument(featured_statement=statement, side=side, proposer_pseudonym='alice',
                                body='Point', hidden=side == 'con')
            db.session.add(ArgumentVote(argument=argument, participant_id=participant.id, value=1))
    db.session.commit()
    polis = Mock()
    polis.get_consultation_counts.return_value = (10, [('a', 6), ('b', 4)])
    counts = consultation_counts(conversation, polis=polis, subject=lambda *_: 'a')
    assert counts == {'participants': 2, 'statements': 10, 'responses': 12}
    assert consultation_counts(conversation, polis=polis, subject=lambda *_: None) is None


def test_polis_snapshot_groups_by_person_and_round_and_keeps_non_author_responses():
    polis = PolisServerClient('', '', '', db_url='postgres://unused')
    with patch.object(polis, '_pg_query', return_value=[(22, 'a', 3), (22, 'b', 5)]) as query:
        assert polis.get_consultation_counts('abcdef', '123456') == (22, [('a', 3), ('b', 5)])
        sql, params, _ = query.call_args.args
        assert 'votes_latest_unique' in sql
        assert 'DISTINCT (v.zid, v.tid)' in sql
        assert 'c.pid IS DISTINCT FROM v.pid' in sql
        assert 'c.active AND c.mod = 1' in sql
        assert 'sc.owner' in sql
        assert params == (['abcdef', '123456'], 'abcdef', 'wiki-polis', 2)
        query.return_value = [(7, None, None)]
        assert polis.get_consultation_counts('abcdef', None) == (7, [])
        query.return_value = []
        assert polis.get_consultation_counts('abcdef', None) is None


def test_snapshot_refresh_survives_failure_and_clears_stale_counts(conversation, configured):
    other = Conversation(slug='other', title='Other', polis_id='other123')
    db.session.add(other)
    db.session.add(ConsultationCounts(conversation_id=conversation.id, responses=100,
                                      statements=12, participants=55,
                                      taken_at=datetime.now(timezone.utc) - timedelta(minutes=16)))
    db.session.commit()
    polis = Mock()
    polis.get_consultation_counts.side_effect = [(12, [('a', 2)]), RuntimeError()]
    refresh_due_counts(polis=polis, subject=None)
    visible = snapshots_by_id([conversation.id, other.id])
    assert list(visible) == [other.id]
    snapshot = visible[other.id]
    assert (snapshot.participants, snapshot.statements, snapshot.responses) == (1, 12, 2)
    failed = db.session.get(ConsultationCounts, conversation.id)
    assert failed.participants is failed.statements is failed.responses is None
    refresh_due_counts(polis=polis, subject=None)
    assert polis.get_consultation_counts.call_count == 2  # both attempts are recent
    failed.taken_at -= timedelta(minutes=16)
    db.session.commit()
    polis.get_consultation_counts.side_effect = [(20, [])]
    refresh_due_counts(polis=polis, subject=None)
    assert polis.get_consultation_counts.call_count == 3
    assert snapshots_by_id([conversation.id])[conversation.id].statements == 20


def test_scheduled_transition_refreshes_even_a_recent_snapshot(app, conversation, configured):
    conversation.phase_submission = True
    conversation.scheduled_transition_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    conversation.scheduled_transition_target = 'featured_selection'
    db.session.add(ConsultationCounts(conversation_id=conversation.id, responses=0,
                                      statements=0, participants=0, taken_at=datetime.now(timezone.utc)))
    db.session.commit()
    with patch('app.PolisServerClient.get_consultation_counts', return_value=(17, [])) as query, \
            patch('app.PolisServerClient.set_vis_type', return_value=True):
        result = app.test_cli_runner().invoke(args=['process-phase-schedules'])
        assert result.exit_code == 0, result.output
        query.assert_called_once()
    assert ConsultationCounts.query.one().statements == 17


def test_no_database_skips_the_whole_refresh_and_hides_old_totals(conversation):
    polis = Mock()
    cid = conversation.id
    with patch.object(db.session, 'query', side_effect=AssertionError('unexpected scan')):
        refresh_due_counts(polis=polis, subject=None)
        assert refresh_counts(cid, polis=polis, subject=None) is None
        assert not snapshots_by_id([cid])
    polis.get_consultation_counts.assert_not_called()


def test_expired_counts_are_unavailable_even_when_the_job_stops(conversation, configured):
    now = snapshots._now()
    db.session.add(ConsultationCounts(conversation_id=conversation.id, responses=20,
                                      statements=12, participants=11, taken_at=now))
    db.session.commit()
    with patch.object(snapshots, '_now', return_value=now + snapshots.MAX_AGE):
        assert not snapshots_by_id([conversation.id])


def _many_consultations():
    db.session.add_all(Conversation(slug=f'sample-{i}', title=f'Other {i}', polis_id=f'other12{i}')
                       for i in range(5))
    db.session.commit()


def test_outage_and_limit_leave_room_for_other_consultations(configured, monkeypatch):
    _many_consultations()
    polis = Mock()
    polis.get_consultation_counts.return_value = None
    refresh_due_counts(polis=polis, subject=None)
    assert polis.get_consultation_counts.call_count == 2
    assert ConsultationCounts.query.count() == 2
    # Failed attempts are not at the front of the queue on the next tick.
    monkeypatch.setattr(snapshots, 'MAX_BATCH', 2)
    polis.get_consultation_counts.return_value = (2, [])
    refresh_due_counts(polis=polis, subject=None)
    assert polis.get_consultation_counts.call_count == 4
    assert ConsultationCounts.query.count() == 4
    assert ConsultationCounts.query.filter_by(statements=2).count() == 2


def test_scheduler_stops_starting_reads_when_time_runs_out(configured):
    _many_consultations()
    polis = Mock()
    polis.get_consultation_counts.return_value = (2, [])
    with patch.object(snapshots, 'monotonic', side_effect=[0, 0, snapshots.BATCH_SECONDS]):
        refresh_due_counts(polis=polis, subject=None)
    polis.get_consultation_counts.assert_called_once()


def test_a_concurrent_refresh_is_skipped_and_a_late_result_cannot_overwrite_a_phase_change(
        conversation, configured):
    cid = conversation.id
    cutoff = snapshots._now() - snapshots.REFRESH_INTERVAL
    polis = Mock()
    newer = Mock()
    newer.get_consultation_counts.return_value = (20, [])

    def during_read(*_):
        # A second scheduler read the same list before the first took the row lock.
        assert refresh_counts(cid, polis=newer, subject=None, due_before=cutoff) is None
        newer.get_consultation_counts.assert_not_called()
        assert snapshots_by_id([cid]) == {}
        # A phase change, however, supersedes the pending request.
        assert refresh_counts(cid, polis=newer, subject=None)
        return (10, [])

    polis.get_consultation_counts.side_effect = during_read
    assert refresh_counts(cid, polis=polis, subject=None, due_before=cutoff) is None
    newer.get_consultation_counts.assert_called_once()
    assert snapshots_by_id([cid])[cid].statements == 20


def test_retry_migration_keeps_successes_and_discards_only_attempts_on_downgrade():
    from importlib import import_module

    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    initial = import_module('migrations.versions.89f1bace2d47_consultation_labels')
    migration = import_module('migrations.versions.d87e5a4509ba_consultation_count_attempts')
    with sa.create_engine('sqlite://').begin() as conn:
        conn.exec_driver_sql('PRAGMA foreign_keys=ON')
        for table in ('conversations', 'participants'):
            conn.exec_driver_sql(f'CREATE TABLE {table} (id INTEGER PRIMARY KEY)')
            conn.exec_driver_sql(f'INSERT INTO {table} VALUES (7), (8)')
        with Operations.context(MigrationContext.configure(conn)):
            initial.upgrade()
            conn.exec_driver_sql("INSERT INTO consultation_counts VALUES (7, 9, 10, 11, '2026-03-04')")
            migration.upgrade()
            conn.exec_driver_sql("INSERT INTO consultation_counts (conversation_id, taken_at) "
                                 "VALUES (8, '2026-03-05')")
            assert conn.exec_driver_sql('SELECT generation FROM consultation_counts').all() == [(0,), (0,)]
            migration.downgrade()
            assert conn.exec_driver_sql('SELECT * FROM consultation_counts').one() == (
                7, 9, 10, 11, '2026-03-04')
            migration.upgrade()
            conn.exec_driver_sql('DELETE FROM conversations')
            assert conn.exec_driver_sql('SELECT COUNT(*) FROM consultation_counts').scalar() == 0
