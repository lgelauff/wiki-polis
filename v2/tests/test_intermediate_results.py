"""Phase 2 intermediate-results projection and opinion-group floors."""

from services.intermediate_results import build_intermediate_results
from services.opinion_results import consensus, opinion_groups
from services.polis_math import ConsensusPosition, OpinionGroup, OpinionPosition, RoundOpinionMath


class Conversation:
    slug = 'initial-round'
    title = 'Initial round'


def _build(results, stats=None, recomputing=False):
    return build_intermediate_results(
        conversation=Conversation(), results=results, polis_stats=stats,
        recomputing=recomputing, self_link='/self',
        conversation_link='/conversation', about_link='/about',
    )


def test_consensus_uses_each_statement_base_and_rounds_once():
    math = RoundOpinionMath(30, (), (
        ConsensusPosition(1, 'agree', 15, 16),
        ConsensusPosition(2, 'disagree', 8, 9),
        ConsensusPosition(3, 'agree', 11, 12),
    ))
    assert consensus(math, {1: 'Visible text', 2: 'Below floor'}) == [
        {'choice': 'agree', 'statement': 'Visible text', 'percentage': 94},
    ]


def _group(size):
    return OpinionGroup(size, {
        1: {'n_agree': 8, 'n_voters': 10},
        2: {'n_agree': 9, 'n_voters': 9},
        3: {'n_agree': 8, 'n_voters': 10},
        4: {'n_agree': 8, 'n_voters': 10},
        5: {'n_agree': 8, 'n_voters': 10},
        6: {'n_agree': 8, 'n_voters': 10},
    }, tuple(OpinionPosition(i, 'agree') for i in range(1, 7)))


def test_intermediate_groups_require_the_round_and_every_group_to_clear_the_floor():
    texts = {1: 'Visible text', 2: 'Below floor'}
    assert opinion_groups(RoundOpinionMath(24, (_group(12), _group(12)), ()),
                          texts, intermediate=True) == []
    assert opinion_groups(RoundOpinionMath(25, (_group(16), _group(9)), ()),
                          texts, intermediate=True) == []
    groups = opinion_groups(RoundOpinionMath(25, (_group(15), _group(10)), ()),
                            texts, intermediate=True)
    assert len(groups) == 2
    assert groups[0]['positions'] == [
        {'choice': 'agree', 'statement': 'Visible text', 'percentage': 80},
    ]
    assert groups[0]['memberCount'] is None


def test_preview_shows_only_rough_sizes_and_three_eligible_positions():
    texts = {i: 'Statement ' + str(i) for i in range(1, 6)}
    groups = opinion_groups(RoundOpinionMath(24, (_group(17), _group(7)), ()),
                            texts, preview=True)
    assert groups[0]['memberCount'] == {'lower': 15, 'upper': 19}
    assert [row['statement'] for row in groups[0]['positions']] == [
        'Statement 1', 'Statement 3', 'Statement 4',
    ]
    assert groups[1] == {
        'label': 'Group 2', 'memberCount': None, 'belowFloor': True, 'positions': [],
    }


def test_distinguishes_recomputing_pending_and_unknown_sample_size():
    assert _build(None, recomputing=True)['state'] == 'recomputing'
    pending = _build(None)
    assert pending['state'] == 'pending'
    assert pending['participantCount'] is None
    assert pending['smallSample'] is False
