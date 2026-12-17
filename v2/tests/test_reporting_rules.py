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


# The consensus list (#699): at least two thirds of all responses agree; each listed
# statement tested (one-sided exact binomial, agree share > 2/3), Holm across the list.

def test_binomial_tail_is_exact():
    # 3 of 3 at p = 2/3: (2/3)^3. At least 0: certain. More than n: impossible.
    assert rules.binomial_tail(3, 3) == Fraction(8, 27)
    assert rules.binomial_tail(0, 5) == 1
    assert rules.binomial_tail(6, 5) == 0
    # 2 or more of 3: 3 * (2/3)^2 * (1/3) + (2/3)^3 = 20/27.
    assert rules.binomial_tail(2, 3) == Fraction(20, 27)


def test_consensus_lists_exactly_two_thirds_and_not_just_under():
    marks = rules.consensus({'at': (20, 30), 'under': (19, 30), 'above': (21, 30)}, floor=10)
    assert set(marks) == {'at', 'above'}
    # Exactly two thirds is listed but never significant: its p-value is about one half.
    assert marks['at'] is False


def test_consensus_base_includes_pass():
    # 7 agree, 0 disagree, 4 pass: 7 of 11 is under two thirds, though no one disagreed.
    assert rules.consensus({'s': (7, 11)}, floor=10) == {}


def test_consensus_respects_the_floor():
    assert rules.consensus({'s': (9, 9)}, floor=10) == {}
    # 10 of 10: listed, and (2/3)^10 = 0.017 is below 0.05, so marked.
    assert rules.consensus({'s': (10, 10)}, floor=10) == {'s': True}


def test_consensus_none_qualifies():
    assert rules.consensus({'a': (5, 10), 'b': (60, 100)}, floor=10) == {}


def test_consensus_marks_a_clear_majority_and_not_a_borderline_one():
    marks = rules.consensus({'clear': (95, 100), 'borderline': (70, 100)}, floor=10)
    assert marks == {'clear': True, 'borderline': False}


def test_consensus_holm_tests_in_order_of_p_and_stops_at_the_first_failure():
    # p-values: 'a' tiny, 'b' about 0.02, 'c' tiny. Holm with m = 3: the smallest must be
    # <= 0.05/3, the next <= 0.05/2, the last <= 0.05.
    counts = {'b': (25, 30), 'a': (60, 60), 'c': (58, 60)}
    p = {key: rules.binomial_tail(*value) for key, value in counts.items()}
    assert p['a'] < p['c'] < Fraction(5, 100) / 2 < p['b'] < Fraction(5, 100)
    # 'b' alone would pass at 0.05, but it is third in Holm's order only when nothing
    # failed before it; here both before it pass, so it is tested at 0.05 and passes.
    assert rules.consensus(counts, floor=10) == {'a': True, 'b': True, 'c': True}
    # Add a fourth listed statement that fails: 'b' is then tested at 0.05/2 and fails,
    # and the statement after it is not tested at all.
    counts['d'] = (20, 30)
    marks = rules.consensus(counts, floor=10)
    assert marks == {'a': True, 'c': True, 'b': False, 'd': False}


def test_consensus_holm_is_stricter_than_testing_each_alone():
    # The same statement, alone and among many clear ones that come first in Holm's order:
    # with m listed, the first is tested at 0.05/m.
    alone = rules.consensus({'s': (26, 30)}, floor=10)
    p = rules.binomial_tail(26, 30)
    assert p < Fraction(5, 100) / 2 and p > Fraction(5, 100) / 20
    assert alone == {'s': True}
    many = {f'w{i}': (26, 30) for i in range(20)}
    assert set(rules.consensus(many, floor=10).values()) == {False}
