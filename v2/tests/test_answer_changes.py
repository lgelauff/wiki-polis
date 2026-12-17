"""Changed answers between the rounds (#700): the Postgres read, the reporting rules
(floor of 10, counts of 1-4 as "fewer than 5", directions that cannot be worked back),
and the published report's payload."""

from datetime import datetime, timezone
from unittest.mock import patch

from db import FeaturedStatement, db
from polis_admin import PolisServerClient
from services import reporting_rules as rules
from tests.test_results_report_api import _results


def test_the_read_maps_raw_polis_answers_and_passes_the_pairs():
    client = PolisServerClient('', '', '', db_url='postgresql://polis')
    rows = [(31, -1, -1, 9), (31, -1, 1, 3), (31, 0, -1, 2), (32, 1, 1, 4), (31, 5, -1, 1)]
    with patch.object(client, '_pg_query', return_value=rows) as query:
        changes = client.get_answer_changes(
            'Explore123', 'Informed12', [(3, 31), (4, 32)], p6_excluded_pids=[8],
        )
    # Raw Polis values: -1 agree, 1 disagree, 0 pass; an unknown value is dropped.
    assert changes == {
        31: {('agree', 'agree'): 9, ('agree', 'disagree'): 3, ('pass', 'agree'): 2},
        32: {('disagree', 'disagree'): 4},
    }
    _, params, _ = query.call_args.args
    assert params == ('Explore123', 'Informed12', [3, 4], [31, 32], [], [8])


def test_the_read_says_when_it_cannot_read():
    client = PolisServerClient('', '', '', db_url='postgresql://polis')
    with patch.object(client, '_pg_query', return_value=None):
        assert client.get_answer_changes('Explore123', 'Informed12', [(3, 31)]) is None
    assert PolisServerClient('', '', '', db_url='').get_answer_changes(
        'Explore123', 'Informed12', [(3, 31)]) is None


def test_below_the_floor_nothing_is_shown():
    shown = rules.answer_changes({('agree', 'agree'): 5, ('agree', 'disagree'): 4}, floor=10)
    assert shown == {'belowFloor': True, 'base': None, 'changed': None, 'directions': None}


def test_changed_counts_every_different_answer_with_its_share():
    cells = {('agree', 'agree'): 10, ('agree', 'disagree'): 6, ('disagree', 'agree'): 5,
             ('pass', 'pass'): 3}
    shown = rules.answer_changes(cells, floor=10)
    assert shown['base'] == 24
    assert shown['changed'] == {'count': 11, 'small': False, 'percent': 46}
    # Largest first; direction counts are not shares.
    assert shown['directions'] == [
        {'from': 'agree', 'to': 'disagree', 'count': 6, 'small': False},
        {'from': 'disagree', 'to': 'agree', 'count': 5, 'small': False},
    ]


def test_nobody_changed():
    shown = rules.answer_changes({('agree', 'agree'): 12}, floor=10)
    assert shown['changed'] == {'count': 0, 'small': False, 'percent': 0}
    assert shown['directions'] == []


def test_a_small_changed_count_shows_no_number_and_no_share():
    shown = rules.answer_changes({('agree', 'agree'): 12, ('pass', 'agree'): 3}, floor=10)
    assert shown['changed'] == {'count': None, 'small': True, 'percent': None}
    # One direction of 1-4 under a total of "fewer than 5": still 1 to 4.
    assert shown['directions'] == [{'from': 'pass', 'to': 'agree', 'count': None, 'small': True}]


def test_one_small_direction_beside_an_exact_total_is_not_shown():
    # 9 changed: 6 one way, 3 another. "fewer than 5" for the 3 would be 9 - 6 = 3.
    cells = {('agree', 'agree'): 10, ('agree', 'disagree'): 6, ('pass', 'agree'): 3}
    shown = rules.answer_changes(cells, floor=10)
    assert shown['changed']['count'] == 9
    assert shown['directions'] is None


def test_two_small_directions_that_still_hide_each_other_are_shown():
    # 11 changed: 6, 3 and 2. The hidden two add up to 5: (1,4), (2,3), (3,2), (4,1).
    cells = {('agree', 'agree'): 10, ('agree', 'disagree'): 6, ('pass', 'agree'): 3,
             ('disagree', 'pass'): 2}
    shown = rules.answer_changes(cells, floor=10)
    assert [d['count'] for d in shown['directions']] == [6, None, None]
    assert all(d['small'] for d in shown['directions'][1:])


def test_two_small_directions_that_can_only_be_one_and_one_are_not_shown():
    # 8 changed: 6, 1 and 1. The hidden two add up to 2, so both are 1.
    cells = {('agree', 'agree'): 10, ('agree', 'disagree'): 6, ('pass', 'agree'): 1,
             ('disagree', 'pass'): 1}
    assert rules.answer_changes(cells, floor=10)['directions'] is None


def _close_with_featured(conversation):
    conversation.active = False
    conversation.phase_public_results = True
    conversation.closed_at = datetime.now(timezone.utc)
    conversation.phase6_polis_conversation_id = 'Informed12'
    conversation.report_filter_snapshot = {'excluded_tids': [], 'excluded_pids': [8]}
    db.session.add(FeaturedStatement(
        id=8, conversation_id=conversation.id, polis_statement_id=3,
        phase6_polis_statement_id=31, statement_text='Communities should share infrastructure.',
    ))
    db.session.commit()


def test_the_published_full_report_carries_changed_answers(admin_client, conversation):
    _close_with_featured(conversation)
    cells = {('agree', 'agree'): 10, ('agree', 'disagree'): 6, ('disagree', 'agree'): 5}
    with (
        patch('app._build_phase6_results', return_value=_results()),
        patch('app.PolisServerClient.get_matched_round_participant_count', return_value=21),
        patch('app._report_opinion_groups', return_value=[]),
        patch('app.PolisServerClient.get_answer_changes', return_value={31: cells}) as read,
    ):
        data = admin_client.get('/api/v1/conversations/test-conv/results').get_json()['data']

    assert data['statements'][0]['answerChanges'] == rules.answer_changes(cells)
    args, kwargs = read.call_args
    assert args[2] == [(3, 31)]
    assert kwargs == {'p6_excluded_pids': [8]}


def test_the_public_report_has_no_changed_answers(client, conversation):
    _close_with_featured(conversation)
    with (
        patch('app._build_phase6_results', return_value=_results()),
        patch('app.PolisServerClient.get_answer_changes') as read,
    ):
        data = client.get('/api/v1/conversations/test-conv/results').get_json()['data']

    assert data['statements'][0]['answerChanges'] is None
    read.assert_not_called()
