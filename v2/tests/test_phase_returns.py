"""Organizer-only phase overlaps, timing and disclosure rules (#463)."""

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

import pytest

from app import _conversation_subject
from db import (AdminRole, Argument, ArgumentVote, AuditEvent, Conversation,
                FeaturedStatement, Participation, db)
from polis_admin import PolisServerClient
from services.phase_returns import build_phase_returns

OPENED = datetime(2026, 1, 1, tzinfo=timezone.utc)
OPENED_MS = int(OPENED.timestamp() * 1000)
STATS = {'n_participants': 40, 'n_votes': 120, 'avg_votes': 3.0,
         'median_votes': 3.0, 'n_statements': 8, 'n_seed': 1}


def _audit(conv, key, *, operation='phase.advance', day=0, source='submission'):
    return AuditEvent(conversation_id=conv.id, operation=operation,
                      ts=OPENED + timedelta(days=day), target_type='phase',
                      target_id=key, detail={'from_phase': source})


def _setup(app, conversation):
    app.config.update(POLIS_DATABASE_URL='postgresql://unused', PARTICIAPI_SUB_SECRET='test')
    conversation.phase_informed_voting = True
    conversation.phase6_polis_conversation_id = 'informed123'
    db.session.add_all([
        _audit(conversation, 'argument_mapping', operation='phase.schedule.fire'),
        _audit(conversation, 'informed_voting', source='argument_mapping', day=2),
    ])
    db.session.commit()


def _statistics(client, conversation):
    response = client.get(f'/api/v1/admin/conversations/{conversation.id}')
    assert response.status_code == 200
    return response.get_json()['data']['statistics']


@pytest.mark.parametrize('role', ['organizer', 'moderator'])
def test_scoped_role_and_live_return_rates(app, auth_client, participant, conversation, role):
    _setup(app, conversation)
    db.session.add(AdminRole(conversation_id=conversation.id, participant_id=participant.id, role=role))
    db.session.commit()
    with (patch('app.PolisServerClient.get_polis_stats', return_value=STATS),
          patch('app.PolisServerClient.get_phase_returns', return_value={
              'explore': 40, 'argument_mapping': (18, 123), 'informed_voting': (25, 45),
          }) as read):
        stats = _statistics(auth_client, conversation)
    if role == 'moderator':
        read.assert_not_called()
        assert 'returns' not in stats
        return
    read.assert_called_once()
    assert read.call_args.args == (conversation.polis_id, conversation.phase6_polis_conversation_id)
    assert read.call_args.kwargs['argument_opened'] == OPENED_MS
    assert read.call_args.kwargs['informed_opened'] == OPENED_MS + 2 * 86400000
    assert stats['returns'] == [
        {'phase': 'argument_mapping', 'percentage': {'lower': 40, 'upper': 50},
         'medianMinutes': 123, 'scheduled': True, 'explore': None, 'returned': None},
        {'phase': 'informed_voting', 'percentage': {'lower': 60, 'upper': 70},
         'medianMinutes': 45, 'scheduled': False, 'explore': None, 'returned': None},
    ]


@pytest.mark.parametrize('excluded', [[], [7]], ids=['whole-cohort', 'unsupported-removal'])
def test_post_publication_shares_require_consistent_participant_counts(
    app, admin_client, conversation, excluded,
):
    _setup(app, conversation)
    conversation.phase_informed_voting = False
    conversation.phase_public_results = True
    conversation.closed_at = OPENED + timedelta(days=7)
    conversation.active = False
    conversation.report_filter_snapshot = {'excluded_pids': excluded}
    db.session.add(_audit(conversation, 'public_results', day=7, source='informed_voting'))
    db.session.commit()
    with (patch('app.PolisServerClient.get_polis_stats', return_value=STATS),
          patch('app._build_phase6_results', return_value=None),
          patch('app.PolisServerClient.get_phase_returns', return_value={
              'explore': 40, 'informed_voting': (17, 100),
          }) as read):
        stats = _statistics(admin_client, conversation)
    if excluded:
        # A partial removal cannot be reconciled with the stored groups (#660).
        # Leave the admin page available, without showing inconsistent counts.
        read.assert_not_called()
        assert stats['upstreamUnavailable']
        assert 'returns' not in stats
        return
    assert read.call_args.kwargs['explore_exclusions'] == []
    assert read.call_args.kwargs['informed_exclusions'] == []
    assert stats['returns'] == [
        {'phase': 'informed_voting', 'percentage': 43, 'medianMinutes': 100,
         'scheduled': False, 'explore': 40, 'returned': 17},
    ]


def test_arguments_alone_use_the_first_retained_action_and_scoped_subject(
    app, admin_client, conversation, participant,
):
    app.config.update(POLIS_DATABASE_URL='postgresql://unused', PARTICIAPI_SUB_SECRET='test')
    conversation.phase_route = 'no_informed_vote'
    conversation.phase_argument_mapping = True
    other = Conversation(slug='elsewhere', title='Other', polis_id='other123')
    db.session.add(other)
    db.session.flush()
    db.session.add(Participation(conversation_id=conversation.id, participant_id=participant.id,
                                 pseudonym='quiet-otter'))
    featured = FeaturedStatement(conversation_id=conversation.id, polis_statement_id=5,
                                 confirmed_by_admin=True)
    foreign = FeaturedStatement(conversation_id=other.id, polis_statement_id=6,
                                confirmed_by_admin=True)
    hidden = Argument(featured_statement=featured, proposer_pseudonym='quiet-otter',
                      body='hidden', side='con', hidden=True, created_at=OPENED)
    submitted = Argument(featured_statement=featured, proposer_pseudonym='quiet-otter',
                         body='proposed', side='pro', created_at=OPENED + timedelta(minutes=10))
    seed = Argument(featured_statement=featured, body='seed', side='con', created_at=OPENED)
    outside = Argument(featured_statement=foreign, body='elsewhere', side='pro')
    db.session.add_all([
        hidden, submitted, seed, outside,
        ArgumentVote(argument=seed, participant_id=participant.id, created_at=OPENED + timedelta(minutes=4)),
        ArgumentVote(argument=hidden, participant_id=participant.id, created_at=OPENED),
        ArgumentVote(argument=outside, participant_id=participant.id, created_at=OPENED),
    ])
    db.session.commit()
    with (patch('app.PolisServerClient.get_polis_stats', return_value=STATS),
          patch('app.PolisServerClient.get_phase_returns', return_value={
              'explore': 40, 'argument_mapping': (20, 1),
          }) as read):
        stats = _statistics(admin_client, conversation)
    read.assert_called_once()
    assert read.call_args.args == (conversation.polis_id, None)
    assert read.call_args.kwargs['argument_activity'] == [
        (_conversation_subject(participant.xid, conversation), 5, OPENED_MS + 240000),
    ]
    # A legacy phase without audit dates has no timing or opening mode.
    assert stats['returns'] == [
        {'phase': 'argument_mapping', 'percentage': {'lower': 50, 'upper': 60},
         'scheduled': None, 'medianMinutes': None, 'returned': None, 'explore': None},
    ]


@pytest.mark.parametrize('reason', ['unopened', 'short', 'few', 'outage', 'no_secret'])
def test_no_extra_query_without_comparable_data(app, admin_client, conversation, reason):
    app.config.update(POLIS_DATABASE_URL='postgresql://unused', PARTICIAPI_SUB_SECRET='test')
    conversation.phase_argument_mapping = reason != 'unopened'
    if reason == 'no_secret':
        app.config['PARTICIAPI_SUB_SECRET'] = ''
    if reason == 'short':
        conversation.phase_route = 'short_results'
    db.session.commit()
    stats = None if reason == 'outage' else {**STATS, 'n_participants': 9 if reason == 'few' else 40}
    with (patch('app.PolisServerClient.get_polis_stats', return_value=stats),
          patch('app.PolisServerClient.get_phase_returns') as read):
        assert 'returns' not in _statistics(admin_client, conversation)
    read.assert_not_called()


@pytest.mark.parametrize(('base', 'returned', 'visible', 'timed'), [
    (11, 6, False, False),    # configured floor, independent of the admin tile
    (32, 1, False, False),    # small return count
    (32, 29, False, False),   # small complementary count
    (32, 8, True, False),     # enough for a rate, too few for a median
    (32, 12, True, True),
    (32, 0, True, False),
])
def test_floor_small_cells_and_timing(app, conversation, base, returned, visible, timed):
    app.config['REPORTING_MIN_TOTAL'] = 12
    conversation.phase6_polis_conversation_id = 'informed123'
    pg = Mock()
    pg.get_phase_returns.return_value = {'explore': base, 'informed_voting': (returned, 15)}
    result = build_phase_returns(
        conversation=conversation, client=pg, subject=None, explore_exclusions=(), informed_exclusions=(),
        phases=[{'key': 'submission', 'state': 'ended'},
                {'key': 'informed_voting', 'state': 'running', 'startedAt': OPENED.isoformat()}],
    )
    assert pg.get_phase_returns.call_args.kwargs['argument_activity'] is None
    assert pg.get_phase_returns.call_args.kwargs['minimum'] == 12
    assert bool(result) == visible
    if visible:
        assert result[0]['medianMinutes'] == (15 if timed else None)


def test_one_bounded_aggregate_query_only_and_missing_round_is_not_zero():
    client = PolisServerClient('', '', '', db_url='postgresql://polis')
    params = dict(argument_activity=[('scoped', 4, 60000)], argument_opened=0, informed_opened=12000,
                  explore_exclusions=[4], informed_exclusions=[8], minimum=10)
    with patch.object(client, '_pg_query', return_value=[(24, 15, 15, None, None)]) as query:
        assert client.get_phase_returns('explore123', 'informed123', **params) == {
            'explore': 24, 'argument_mapping': (15, 15),
        }
    query.assert_called_once()
    sql, values, label = query.call_args.args
    assert values == (0, 12000, 10, 'informed123', 'explore123', [4],
                      ['scoped'], [4], [60000], 'wiki-polis', [8])
    assert label == 'get_phase_returns'
    assert query.call_args.kwargs == {'timeout_ms': 2000, 'log_error_text': False}
    assert 'scoped' not in sql
    assert 'JOIN explorers e ON e.uid = p6.uid' in sql
    assert 'MIN(h.created)' in sql
    assert 'c.active AND c.mod >= 0' in sql
    with patch.object(client, '_pg_query', return_value=None):
        assert client.get_phase_returns('explore123', None, **params) is None
