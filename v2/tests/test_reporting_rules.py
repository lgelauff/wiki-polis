"""The shared reporting rules (#233): floor on the base, half-up rounding once."""

from fractions import Fraction

import pytest

from services import reporting_rules as rules


def test_percent_is_whole_and_rounds_half_up_once():
    assert rules.percent(1, 8) == 13        # 12.5 -> 13, not banker's 12
    assert rules.percent(3, 8) == 38        # 37.5 -> 38
    assert rules.percent(1, 3) == 33
    assert rules.percent(2, 3) == 67
    assert rules.percent(0, 10) == 0
    assert rules.percent(10, 10) == 100
    assert rules.percent(5, 0) is None


def test_percent_band_puts_every_share_in_a_ten_point_band():
    band = lambda lower: {'lower': lower, 'upper': lower + rules.PERCENT_BAND_WIDTH}
    assert rules.PERCENT_BAND_WIDTH == 10
    assert rules.percent_band(0, 100) == band(0)
    assert rules.percent_band(9, 100) == band(0)
    assert rules.percent_band(10, 100) == band(10)      # on an edge: the upper band
    assert rules.percent_band(53, 100) == band(50)
    assert rules.percent_band(89, 100) == band(80)
    assert rules.percent_band(90, 100) == band(90)
    assert rules.percent_band(99, 100) == band(90)
    assert rules.percent_band(100, 100) == band(90)     # no band above 90-100
    assert rules.percent_band(0, 10) == band(0)
    assert rules.percent_band(10, 10) == band(90)
    assert rules.percent_band(5, 0) is None


@pytest.mark.parametrize('n, base', [(-1, 10), (11, 10), (101, 100), (-5, 100)])
def test_percent_band_refuses_a_count_that_is_not_a_share_of_the_base(n, base):
    with pytest.raises(ValueError):
        rules.percent_band(n, base)


def test_percent_band_of_an_empty_base_is_nothing_whatever_the_count():
    assert rules.percent_band(0, 0) is None
    assert rules.percent_band(3, 0) is None
    assert rules.percent_band(0, -1) is None


def test_percent_band_comes_from_the_integers_not_from_a_rounded_percent():
    # 999/10000 = 9.99% rounds to 10, which would land in 10-20; the exact share is below 10.
    assert rules.percent(999, 10000) == 10
    assert rules.percent_band(999, 10000) == {'lower': 0, 'upper': 10}
    # 199/1000 = 19.9% rounds to 20.
    assert rules.percent_band(199, 1000) == {'lower': 10, 'upper': 20}
    assert rules.percent_band(1, 3) == {'lower': 30, 'upper': 40}


def test_every_share_falls_in_exactly_its_own_band():
    for base in (10, 13, 97, 100):
        for n in range(base + 1):
            band = rules.percent_band(n, base)
            assert band['upper'] - band['lower'] == rules.PERCENT_BAND_WIDTH
            assert 0 <= band['lower'] and band['upper'] <= 100
            assert band['lower'] * base <= 100 * n
            assert 100 * n < band['upper'] * base or (n == base and band['upper'] == 100)


def test_banded_tally_carries_bands_and_no_whole_percent():
    shown = rules.tally(_counts(53, 9, 38), exact_counts=False, banded=True)
    assert shown == {
        'counts': None,
        'percentages': {
            'agree': {'lower': 50, 'upper': 60},
            'pass': {'lower': 0, 'upper': 10},
            'disagree': {'lower': 30, 'upper': 40},
        },
        'belowFloor': False,
    }


def test_banded_tally_with_counts_carries_only_a_range_of_responses():
    shown = rules.tally(_counts(53, 9, 38), exact_counts=True, banded=True)
    assert shown['counts'] == {
        'agree': None, 'pass': None, 'disagree': None, 'voters': {'lower': 100, 'upper': 104},
    }


def test_banded_tally_below_the_floor_stays_withheld():
    withheld = rules.tally(_counts(6, 1, 2), exact_counts=False, banded=True)
    assert withheld == {'counts': None, 'percentages': None, 'belowFloor': True}


def test_shift_comes_from_exact_shares_and_rounds_once():
    # 1/8 = 12.5% and 1/3 = 33.33%: the exact difference is 20.83 -> 21. Rounding each
    # share first (13 and 33) would give 20.
    assert rules.shift(1 * 10, 8 * 10, 1 * 10, 3 * 10) == 21
    # Halves go away from zero in both directions, so a fall and a rise of the same size match.
    assert rules.shift(0, 16, 2, 16) == 13
    assert rules.shift(2, 16, 0, 16) == -13


def test_shift_needs_the_floor_in_both_rounds():
    assert rules.shift(5, 9, 8, 20) is None
    assert rules.shift(5, 20, 8, 9) is None
    assert rules.shift(5, 10, 8, 10) == 30


def _counts(agree, pass_, disagree):
    return {'n_agree': agree, 'n_pass': pass_, 'n_disagree': disagree,
            'n_voters': agree + pass_ + disagree}


def test_tally_below_the_floor_carries_no_number():
    withheld = rules.tally(_counts(6, 1, 2), exact_counts=True)
    assert withheld == {'counts': None, 'percentages': None, 'belowFloor': True}


def test_tally_at_the_floor_shows_whole_percentages():
    shown = rules.tally(_counts(5, 2, 3), exact_counts=True)
    assert shown == {
        'counts': {'agree': 5, 'pass': 2, 'disagree': 3, 'voters': 10},
        'percentages': {'agree': 50, 'pass': 20, 'disagree': 30},
        'belowFloor': False,
    }


def test_public_tally_has_percentages_but_no_counts():
    public = rules.tally(_counts(5, 2, 3), exact_counts=False)
    assert public['counts'] is None
    assert public['percentages'] == {'agree': 50, 'pass': 20, 'disagree': 30}


def test_tally_of_nothing_stays_nothing():
    assert rules.tally(None, exact_counts=True) is None


def test_agreement_floors_on_agree_plus_disagree_not_on_all_responses():
    # 9 agree or disagree plus 30 passes: the share rests on 9, so it is withheld.
    assert rules.agreement(6, 3, floor=10, mark_share=0.7) == (None, False)
    assert rules.agreement(7, 3, floor=10, mark_share=0.7) == (70, True)
    assert rules.agreement(6, 4, floor=10, mark_share=0.7) == (60, False)


def test_settings_change_the_floor_and_share(app):
    app.config['REPORTING_MIN_TOTAL'] = 4
    app.config['REPORTING_LABEL_SHARE'] = 0.75
    try:
        with app.app_context():
            assert rules.min_total() == 4
            assert rules.label_share() == 0.75
            assert rules.tally(_counts(2, 1, 1), exact_counts=True)['belowFloor'] is False
    finally:
        app.config.pop('REPORTING_MIN_TOTAL')
        app.config.pop('REPORTING_LABEL_SHARE')


def test_defaults_outside_an_app():
    assert rules.min_total() == 10
    assert rules.label_share() == 0.7


def test_live_participant_counts_use_five_person_ranges():
    assert rules.participant_count(None, exact=False) is None
    assert rules.participant_count(0, exact=False) == {'lower': 0, 'upper': 4}
    assert rules.participant_count(4, exact=False) == {'lower': 0, 'upper': 4}
    assert rules.participant_count(5, exact=False) == {'lower': 5, 'upper': 9}
    assert rules.participant_count(12, exact=False) == {'lower': 10, 'upper': 14}
    assert rules.participant_count(12, exact=True) == 12


# The clear-majority list (#699): at least 70% of all responses agree (for) or disagree
# (against), everywhere (owner, 2026-12-24). Observed shares only, no significance test
# (owner, 2026-12-18).

def test_clear_majority_lists_exactly_70_percent_and_not_just_under():
    sides = rules.clear_majority({
        'at': (21, 5, 30), 'under': (20, 5, 30), 'above': (22, 5, 30),
    }, floor=10)
    assert sides == {'at': 'for', 'above': 'for'}


def test_clear_majority_lists_against_on_disagree():
    sides = rules.clear_majority({
        'no': (2, 25, 30), 'just-no': (5, 21, 30), 'not-quite': (5, 20, 30),
    }, floor=10)
    assert sides == {'no': 'against', 'just-no': 'against'}


def test_clear_majority_base_includes_no_opinion():
    # 7 agree, 0 disagree, 4 no opinion: 7 of 11 is under 70%, though no one disagreed.
    assert rules.clear_majority({'s': (7, 0, 11)}, floor=10) == {}
    assert rules.clear_majority({'s': (0, 7, 11)}, floor=10) == {}


def test_clear_majority_respects_the_floor():
    assert rules.clear_majority({'s': (9, 0, 9)}, floor=10) == {}
    assert rules.clear_majority({'s': (10, 0, 10)}, floor=10) == {'s': 'for'}


def test_clear_majority_none_qualifies():
    assert rules.clear_majority({'a': (5, 5, 10), 'b': (60, 30, 100)}, floor=10) == {}


def test_clear_majority_lists_at_the_70_percent_edge_not_at_two_thirds():
    # 20 of 30 is two thirds, inside the 60-70% band: listed nowhere, so the list cannot
    # split that band (owner, 2026-12-18 and 2026-12-24).
    counts = {'two-thirds': (20, 5, 30), 'edge': (21, 5, 30), 'edge-against': (2, 21, 30),
              'under-edge': (20, 0, 29)}
    assert rules.clear_majority(counts, floor=10) == {
        'edge': 'for', 'edge-against': 'against'}


def test_a_participants_own_minimum_for_the_answer_tables_is_the_base_minimum():
    # B3-P30: the same 10 as the reporting floor, not a separate number to keep in step.
    assert rules.MIN_OWN_RESPONSES == rules.MIN_TOTAL == 10


# The paired shift (#728): raw Polis votes, -1 agree, 0 no opinion, 1 disagree.
SIX_START_AGREEING = {(-1, -1): 4, (0, -1): 6, (1, 1): 10}       # 20 people, p = 2/64


def test_paired_shift_is_the_change_in_agree_among_people_in_both_rounds():
    assert rules.paired_shifts({'s': SIX_START_AGREEING}, floor=10) == {'s': 30}


def test_paired_shift_counts_no_opinion_as_not_agree():
    assert rules.paired_shifts({'s': {(-1, 0): 6, (0, 0): 14}}, floor=10) == {'s': -30}
    # Moving between no opinion and disagree changes nothing in agree.
    assert rules.paired_shifts({'s': {(0, 1): 10, (1, 0): 0, (1, 1): 10}}, floor=10) == {'s': None}


def test_the_card_shift_is_the_observed_change_without_a_test():
    # Five of five moving the same way fails the paired test (p = 2/32) but is measured: 25 points.
    assert rules.measured_shifts({'s': {(0, -1): 5, (1, 1): 15}}, floor=10) == {'s': 25}
    assert rules.measured_shifts({'s': {(-1, 0): 1, (0, 0): 19}}, floor=10) == {'s': -5}
    assert rules.measured_shifts({'s': {(1, 0): 10}}, floor=10) == {'s': 0}


def test_the_card_shift_needs_the_floor_and_does_not_depend_on_other_statements():
    changes = {'a': SIX_START_AGREEING, 'b': SIX_START_AGREEING, 'few': {(0, -1): 9}, 'none': {}}
    assert rules.measured_shifts(changes, floor=10) == {'a': 30, 'b': 30, 'few': None, 'none': None}


def test_paired_shift_is_withheld_when_not_significant():
    # Five of five moving the same way: p = 2/32, above 5%.
    assert rules.paired_shifts({'s': {(0, -1): 5, (1, 1): 15}}, floor=10) == {'s': None}


def test_paired_shift_is_corrected_over_every_statement_tested():
    # Each alone is significant (p = 1/32); two together are not after Holm (2 x 1/32 > 5%).
    assert rules.paired_shifts({'a': SIX_START_AGREEING, 'b': SIX_START_AGREEING}, floor=10) == {
        'a': None, 'b': None}
    # A statement with too few people is not tested, so it does not enter the correction.
    assert rules.paired_shifts({'a': SIX_START_AGREEING, 'few': {(0, -1): 9}}, floor=10) == {
        'a': 30, 'few': None}


def test_holm_steps_down_and_stops_at_the_first_failure():
    assert rules.holm({'a': Fraction(1, 100), 'b': Fraction(2, 100), 'c': Fraction(4, 100)}) == {'a', 'b', 'c'}
    assert rules.holm({'a': Fraction(1, 100), 'b': Fraction(6, 100), 'c': Fraction(1, 1000)}) == {'a', 'c'}
    # b alone would pass (4% x 1), but the step before it failed (3% x 2).
    assert rules.holm({'a': Fraction(3, 100), 'b': Fraction(4, 100)}) == set()
