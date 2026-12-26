"""An overlapping scheduler run must not fire (or abort) the same transition twice.

SQLite has no row locks, so two truly concurrent runs cannot be staged here, and the "overlap"
tests below run the per-conversation step twice in a row: they prove the re-check after locking,
not that the second run waits. The lock itself is guarded only by the first test, which checks
that each due conversation is taken with a plain ``SELECT … FOR UPDATE`` (every MariaDB version,
unlike SKIP LOCKED). Two real concurrent runs need two connections against MariaDB.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import sqlalchemy.orm
from sqlalchemy.dialects import mysql

import app as app_module
from db import AuditEvent, db


def _due(conversation, target='featured_selection'):
    conversation.phase_submission = True
    conversation.scheduled_transition_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    conversation.scheduled_transition_target = target
    db.session.commit()


def _audit(operation):
    return AuditEvent.query.filter_by(operation=operation).count()


def test_each_due_conversation_is_locked_with_a_plain_for_update(app, conversation):
    _due(conversation)
    calls = []
    original = sqlalchemy.orm.Query.with_for_update

    def spy(self, *args, **kwargs):
        calls.append(kwargs)
        query = original(self, *args, **kwargs)
        calls[-1]['sql'] = str(query.statement.compile(dialect=mysql.dialect()))
        return query

    with patch.object(sqlalchemy.orm.Query, 'with_for_update', spy), \
            patch('app.PolisServerClient.set_vis_type', return_value=True):
        result = app_module._process_due_scheduled_transitions()

    assert result == {'fired': 1, 'aborted': 0, 'statements_closed': 0, 'skipped': 0, 'failed': 0}
    assert len(calls) == 1                                    # one lock per conversation, none on the list
    assert not calls[0].get('skip_locked')
    assert 'FOR UPDATE' in calls[0]['sql'] and 'SKIP LOCKED' not in calls[0]['sql']


def test_an_overlapping_run_does_not_fire_the_same_transition_twice(app, conversation):
    _due(conversation)
    now = datetime.now(timezone.utc)
    with patch('app.PolisServerClient.set_vis_type', return_value=True):
        # Both runs read the candidate list before either acted; then each takes the lock in turn.
        first = app_module._process_one_scheduled_transition(conversation.id, now)
        second = app_module._process_one_scheduled_transition(conversation.id, now)

    assert (first, second) == ('fired', 'skipped')
    assert _audit('phase.schedule.fire') == 1


def test_an_overlapping_run_does_not_abort_the_same_schedule_twice(app, conversation):
    _due(conversation, target='informed_voting')              # not the next phase: blocked
    now = datetime.now(timezone.utc)
    first = app_module._process_one_scheduled_transition(conversation.id, now)
    second = app_module._process_one_scheduled_transition(conversation.id, now)

    assert (first, second) == ('aborted', 'skipped')
    assert _audit('phase.schedule.abort') == 1
    db.session.refresh(conversation)
    assert conversation.scheduled_transition_frozen is True


def test_a_schedule_not_yet_due_is_skipped_and_left_alone(app, conversation):
    _due(conversation)
    conversation.scheduled_transition_at = datetime.now(timezone.utc) + timedelta(hours=1)
    db.session.commit()

    result = app_module._process_due_scheduled_transitions()

    assert result == {'fired': 0, 'aborted': 0, 'statements_closed': 0, 'skipped': 1, 'failed': 0}
    db.session.refresh(conversation)
    assert conversation.scheduled_transition_at is not None and conversation.phase_submission is True


def test_one_failing_conversation_does_not_block_the_others(app, conversation):
    _due(conversation)
    other = type(conversation)(slug='other-conv', polis_id='def7654321', title='Other',
                               active=True, access_policy='public')
    db.session.add(other)
    db.session.commit()
    _due(other)
    real = app_module._process_one_scheduled_transition

    def flaky(conv_id, now):
        if conv_id == conversation.id:
            raise RuntimeError('boom')
        return real(conv_id, now)

    with patch('app._process_one_scheduled_transition', side_effect=flaky), \
            patch('app.PolisServerClient.set_vis_type', return_value=True):
        result = app_module._process_due_scheduled_transitions()

    assert result == {'fired': 1, 'aborted': 0, 'statements_closed': 0, 'skipped': 0, 'failed': 1}
    db.session.refresh(other)
    assert other.scheduled_transition_at is None                 # the other one still fired


def test_early_closure_fires_once_then_allows_manual_reopening(admin_client, conversation):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    end = now + timedelta(hours=25)
    conversation.phase_submission = True
    db.session.commit()
    endpoint = f'/api/v1/admin/conversations/{conversation.id}/schedule'
    body = {'scheduledAt': end.isoformat(), 'frozen': False, 'closeStatementsEarly': True}
    response = admin_client.put(endpoint, json=body)
    assert response.status_code == 200
    assert response.get_json()['data']['lifecycle']['schedule']['closeStatementsEarly']
    assert admin_client.put(endpoint, json=body).get_json()['data']['changed'] is False
    assert app_module._process_due_scheduled_transitions(now)['statements_closed'] == 0
    assert not conversation.new_statements_closed

    deadline = end - timedelta(hours=24)
    assert app_module._process_due_scheduled_transitions(deadline)['statements_closed'] == 1
    assert app_module._process_due_scheduled_transitions(deadline)['statements_closed'] == 0
    db.session.refresh(conversation)
    assert conversation.new_statements_closed
    assert conversation.phase_submission
    assert conversation.scheduled_transition_at
    assert not conversation.scheduled_close_statements
    assert _audit('conversation.new_statements_closed.set') == 1
    assert _audit('phase.schedule.fire') == 0

    assert admin_client.put(
        f'/api/v1/admin/conversations/{conversation.id}/new-statements', json={'closed': False},
    ).status_code == 200
    assert app_module._process_due_scheduled_transitions(deadline)['statements_closed'] == 0
    assert not conversation.new_statements_closed
    with patch('app.PolisServerClient.set_vis_type', return_value=True):
        assert app_module._process_due_scheduled_transitions(end)['fired'] == 1
    assert not conversation.phase_submission
    assert conversation.scheduled_transition_at is None


def test_early_closure_tracks_freeze_reschedule_and_cancel(admin_client, conversation):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    conversation.phase_submission = True
    db.session.commit()
    endpoint = f'/api/v1/admin/conversations/{conversation.id}/schedule'
    body = {'scheduledAt': (now + timedelta(hours=2)).isoformat(),
            'frozen': True, 'closeStatementsEarly': True}
    assert admin_client.put(endpoint, json=body).status_code == 200
    assert app_module._process_due_scheduled_transitions(now)['statements_closed'] == 0
    assert conversation.scheduled_close_statements
    body.update(scheduledAt=(now + timedelta(days=2)).isoformat(), frozen=False)
    assert admin_client.put(endpoint, json=body).status_code == 200
    assert app_module._process_due_scheduled_transitions(now)['statements_closed'] == 0
    assert not conversation.new_statements_closed
    assert admin_client.put(endpoint, json={'scheduledAt': None, 'frozen': False}).status_code == 200
    db.session.refresh(conversation)
    assert not conversation.scheduled_close_statements
    assert app_module._process_due_scheduled_transitions(now + timedelta(days=1))['statements_closed'] == 0
    assert not conversation.new_statements_closed


def test_early_closure_is_specific_to_explore_and_rejects_bad_options(admin_client, conversation):
    conversation.phase_argument_mapping = True
    db.session.commit()
    endpoint = f'/api/v1/admin/conversations/{conversation.id}/schedule'
    future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    body = {'scheduledAt': future, 'frozen': False, 'closeStatementsEarly': True}
    assert admin_client.put(endpoint, json=body).status_code == 409
    assert admin_client.put(endpoint, json={**body, 'closeStatementsEarly': 1}).status_code == 400
    assert admin_client.put(endpoint, json={**body, 'scheduledAt': None}).status_code == 400
    assert not conversation.scheduled_close_statements
    assert not conversation.new_statements_closed
