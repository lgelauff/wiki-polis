"""Organizer-only activity history. No participant-level data leaves the server."""

from datetime import date, datetime
from unittest.mock import patch

from db import AuditEvent, Conversation, Participation, Reminder, ReminderDelivery, db
from polis_admin import PolisServerClient


def _url(conversation):
    return f'/api/v1/admin/conversations/{conversation.id}/activity'


def test_cumulative_daily_counts_and_separate_rounds(admin_client, conversation, participant):
    conversation.created_at = datetime(2026, 8, 1)
    conversation.phase6_polis_conversation_id = 'informed6'
    conversation.phase_informed_voting = True
    db.session.add(Participation(conversation_id=conversation.id, participant_id=participant.id,
                                 pseudonym='private-pseudonym', accepted_at=datetime(2026, 8, 2, 1, 23)))
    db.session.commit()
    with patch('app._polis_server_client') as server:
        server.return_value.get_daily_activity.side_effect = [
            {'2026-08-02': (1, 0), '2026-08-04': (0, 3)},
            {'2026-08-05': (1, 2)},
        ]
        response = admin_client.get(_url(conversation))
    assert response.status_code == 200 and 'no-store' in response.headers['Cache-Control']
    data = response.get_json()['data']
    assert data['informedVisible'] is True
    points = {row['day']: row for row in data['points']}
    assert points['2026-08-01']['joined'] == 0
    assert points['2026-08-02']['joined'] == 1
    assert points['2026-08-02']['explore'] == {'responded': 1, 'responses': 0}
    assert points['2026-08-05'] == {
        'day': '2026-08-05', 'joined': 1,
        'explore': {'responded': 1, 'responses': 3},
        'informed': {'responded': 1, 'responses': 2},
    }
    assert 'private-pseudonym' not in response.text
    assert '01:23' not in response.text
    assert 'testuser' not in response.text


def test_unavailable_round_never_appears_as_zero(admin_client, conversation):
    with patch('app._polis_server_client') as server:
        server.return_value.get_daily_activity.return_value = None
        data = admin_client.get(_url(conversation)).get_json()['data']
    assert data['informedVisible'] is False
    assert data['points'] and all(row['explore'] is None for row in data['points'])
    server.return_value.get_daily_activity.assert_called_once_with(conversation.polis_id)


def test_events_only_expose_staff_actions_and_actual_sends(
    admin_client, conversation, admin_participant, participant,
):
    other = Conversation(slug='unrelated', polis_id='other99', title='Unrelated')
    db.session.add(other)
    db.session.flush()
    at = datetime(2026, 9, 15, 12)

    def audit(operation, *, actor=admin_participant, detail=None, target=None,
              conv=conversation, outcome='ok'):
        db.session.add(AuditEvent(
            operation=operation, conversation_id=conv.id, ts=at, target_id=target,
            detail=detail or {}, outcome=outcome, actor_participant_id=actor.id if actor else None,
        ))

    audit('phase.advance', target='submission', detail={'private': 'private note'})
    audit('conversation.pause', detail={'paused': True})
    audit('conversation.pause', detail={'paused': False})
    audit('phase.schedule.set', target='featured_selection', detail={'frozen': True})
    audit('phase.schedule.fire', target='featured_selection', actor=participant)
    audit('phase.schedule.abort', actor=None, outcome='blocked')
    audit('phase.set', detail={'active_keys': ['submission', 'private note']})
    audit('conversation.archive', actor=None, detail={'actor_kind': 'env_admin'})
    audit('conversation.reopen', actor=None)
    audit('phase.advance', outcome='refused')
    audit('conversation.pause', conv=other, detail={'paused': True})
    audit('statement.create', actor=participant)
    audit('reminder.participant_run')

    for i, (status, staff, attempt) in enumerate((
        ('sent', False, at), ('sent', True, at), ('dry_run', False, at), ('sent', False, None),
    )):
        reminder = Reminder(conversation_id=conversation.id, phase_key='submission',
                            send_day=date(2026, 9, 15 + i), staff_run=staff,
                            reminder_type='phase_opened', triggered_by_id=admin_participant.id,
                            triggered_at=at)
        reminder.deliveries.append(ReminderDelivery(
            status=status, attempted_at=attempt, channel='email', sent_via='private note',
        ))
        db.session.add(reminder)
    db.session.commit()
    response = admin_client.get(_url(conversation))
    events = response.get_json()['data']['events']
    assert [row['kind'] for row in events] == [
        'advance', 'pause', 'resume', 'freeze', 'automatic', 'blocked',
        'phases', 'archive', 'reopen', 'reminder',
    ]
    assert events[0] == {'at': '2026-09-15T12:00:00Z', 'kind': 'advance', 'actor': 'adminuser',
                         'actorKind': 'account', 'phases': ['submission']}
    assert events[4]['actorKind'] == 'system'
    assert events[7]['actorKind'] == 'site_admin'
    assert events[8]['actorKind'] == 'unknown'
    assert 'private note' not in response.text
    assert 'testuser' not in response.text


def test_statistics_read_distinguishes_empty_round_from_missing_and_slow_sources():
    client = PolisServerClient('', '', '', db_url='postgresql://test.invalid/polis')
    with patch.object(client, '_pg_query', side_effect=[
        [(date(2026, 8, 12), 2, 5)], [(None, 0, 0)], [], None,
    ]) as query:
        assert client.get_daily_activity('explore1') == {'2026-08-12': (2, 5)}
        assert client.get_daily_activity('explore1') == {}
        assert client.get_daily_activity('explore1') is None
        assert client.get_daily_activity('explore1') is None
    sql, params, _ = query.call_args.args
    assert params == ('explore1',)
    assert 'sp.uid = sc.owner' in sql and 'v.vote != 0' in sql
    assert "AT TIME ZONE 'UTC'" in sql and 'v.created / 1000' in sql
    assert query.call_args.kwargs == {'timeout_ms': 2000, 'log_error_text': False}
