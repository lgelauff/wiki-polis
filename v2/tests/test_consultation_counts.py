"""Admin dashboard snapshot semantics and freshness (#500)."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from db import (Argument, ArgumentVote, ConsultationCounts, Conversation, FeaturedStatement,
                Participation, db)
from polis_admin import PolisServerClient
from services.admin_labels import automatic_labels, threshold
from services.consultation_counts import consultation_counts, refresh_due_counts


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


def test_snapshot_refresh_survives_failure_and_clears_stale_counts(conversation):
    other = Conversation(slug='other', title='Other', polis_id='other123')
    db.session.add(other)
    db.session.add(ConsultationCounts(conversation_id=conversation.id, responses=100,
                                      statements=12, participants=55,
                                      taken_at=datetime.now(timezone.utc) - timedelta(minutes=16)))
    db.session.commit()
    polis = Mock()
    polis.get_consultation_counts.side_effect = [RuntimeError(), (12, [('a', 2)]), None]
    refresh_due_counts(polis=polis, subject=None)
    snapshot = ConsultationCounts.query.one()
    assert snapshot.conversation_id == other.id
    assert (snapshot.participants, snapshot.statements, snapshot.responses) == (1, 12, 2)
    refresh_due_counts(polis=polis, subject=None)
    assert polis.get_consultation_counts.call_count == 3  # fresh success skipped


def test_scheduled_transition_refreshes_even_a_recent_snapshot(app, conversation):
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
