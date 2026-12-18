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
    assert shown == {'belowFloor': True, 'base': None, 'changed': None, 'direction': None}
    # The floor itself is enough.
    at_floor = rules.answer_changes({('agree', 'agree'): 6, ('agree', 'disagree'): 4}, floor=10)
    assert at_floor['belowFloor'] is False and at_floor['base'] == 10


def test_changed_counts_every_different_answer_with_its_share_and_two_directions():
    cells = {('agree', 'agree'): 10, ('agree', 'disagree'): 6, ('disagree', 'agree'): 5,
             ('pass', 'agree'): 2, ('disagree', 'pass'): 3, ('pass', 'pass'): 3}
    shown = rules.answer_changes(cells, floor=10)
    assert shown['base'] == 29
    assert shown['changed'] == {'count': 16, 'small': False, 'percent': 55}
    # To agree: from disagree or pass (5 + 2). Away from agree: 6. Disagree to pass is a
    # change in neither direction.
    assert shown['direction'] == {
        'toAgree': {'count': 7, 'small': False},
        'awayFromAgree': {'count': 6, 'small': False},
    }


def test_nobody_changed():
    shown = rules.answer_changes({('agree', 'agree'): 12}, floor=10)
    assert shown['changed'] == {'count': 0, 'small': False, 'percent': 0}
    assert shown['direction'] == {'toAgree': {'count': 0, 'small': False},
                                  'awayFromAgree': {'count': 0, 'small': False}}


def test_a_small_changed_count_shows_no_number_and_no_share():
    shown = rules.answer_changes({('agree', 'agree'): 12, ('pass', 'agree'): 3}, floor=10)
    assert shown['changed'] == {'count': None, 'small': True, 'percent': None}
    assert shown['direction']['toAgree'] == {'count': None, 'small': True}


def test_fewer_than_five_each_way_when_that_still_hides_both():
    # 7 changed: 3 to agree, 4 away. Each is 1-4, together at most 7: many ways.
    cells = {('agree', 'agree'): 10, ('disagree', 'agree'): 3, ('agree', 'pass'): 4}
    shown = rules.answer_changes(cells, floor=10)
    assert shown['direction'] == {'toAgree': {'count': None, 'small': True},
                                  'awayFromAgree': {'count': None, 'small': True}}


def test_a_small_direction_that_could_be_worked_out_is_not_shown():
    # 6 changed: 5 to agree, 1 away. "fewer than 5" away, with at most 6 - 5 = 1 left,
    # can only be 1.
    cells = {('agree', 'agree'): 10, ('disagree', 'agree'): 5, ('agree', 'pass'): 1}
    assert rules.answer_changes(cells, floor=10)['direction'] is None
    # 7 changed (5 to agree, 1 away, 1 disagree to pass): away can be 1 or 2, so it stays.
    roomy = {**cells, ('disagree', 'pass'): 1}
    assert rules.answer_changes(roomy, floor=10)['direction'] == {
        'toAgree': {'count': 5, 'small': False}, 'awayFromAgree': {'count': None, 'small': True},
    }


def test_small_directions_stay_when_the_unshown_changes_leave_room():
    # 2 changed would be small itself; with 5 or more changed the bound is what decides:
    # 5 changed = 1 to agree + 1 away + 3 between disagree and pass: 1 and 1 are not
    # pinned, as the reader does not know the 3.
    cells = {('agree', 'agree'): 10, ('disagree', 'agree'): 1, ('agree', 'pass'): 1,
             ('disagree', 'pass'): 3}
    assert rules.answer_changes(cells, floor=10)['direction'] is not None
    # 6 changed, 5 to agree and 1 away: see above. 2 changed, 1 and 1: the total is small,
    # so its 1-4 still leaves (1, 1), (1, 2), (2, 1)...
    small_total = {('agree', 'agree'): 10, ('disagree', 'agree'): 1, ('agree', 'pass'): 1}
    assert rules.answer_changes(small_total, floor=10)['direction'] is not None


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
