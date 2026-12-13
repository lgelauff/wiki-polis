"""The reporting rules for opinion numbers, enforced on the server (#233).

Every opinion number the app serves goes through here, so a payload never carries more
than its page shows and the client never applies a floor itself; it gets the floor value
only to print "fewer than N". Decided by the
owner on 2026-10-30/31 (DECISIONS.md, D1-D10); the names match polis_report and
METHODOLOGY, although polis_report keeps its own rule (exact counts).

- ``min_total`` (10): a number is shown only if its own base is at least this. The base of
  a "% of responses" is all responses; of an agreement share, agree + disagree; of a shift,
  each round's responses (both must pass).
- ``label_share`` (0.7): agree share of agree + disagree at which a statement is marked.
- ``MIN_GROUP_MEMBERS`` (10): an opinion group's positions and size are shown only if it
  has at least this many members (D10). Outside the site-admin preview the groups are
  shown only if every group has at least this many members; if any group is smaller,
  all groups are withheld.
- ``MIN_OWN_RESPONSES`` (10, the base minimum ``MIN_TOTAL``): a participant sees the
  tables that cross two answers (#229) only if they themself gave at least this many
  responses in the consultation, every response counting, passes included, over all its
  rounds (owner, B3-P30). Organizers and site admins who did not join are not held to it.
- ``MIN_INTERMEDIATE_PARTICIPANTS`` (25): intermediate results show opinion groups only once
  the round has at least this many participants (D10).
- ``min_cell`` (5): not used yet. A table that crosses opinion with a subgroup (opinion
  group, role answer, a participant's own group) shows counts 1-4 as "<5", plus
  complementary suppression. No app surface prints a count in such a cell today; the first
  one (#228/#229) adds it here.

Percentages are whole numbers, rounded once, from integers, with halves rounded away from
zero: 12.5 -> 13 and -12.5 -> -13, so a fall and a rise of the same size look the same.

Before the final report (intermediate and preliminary results, a site admin's preview) a
percentage of responses is served as a band of ``PERCENT_BAND_WIDTH`` points instead of a
whole percent, and the shift between rounds is withheld: an exact figure says more than a
small group supports (owner, 2026-12-11; provisional, the band edges will be fine-tuned).
The final report, after close, keeps whole percentages and shifts.

What the bands do not hide (owner, 2026-12-12, accepted): agree, pass and disagree add up
to 100%, so when all three shares are multiples of ten the lower edges of the three bands
add up to 100 and the exact shares follow. A band is a coarser figure, not a guarantee
that the exact share cannot be inferred. For that reason a site admin's preview carries
the number of responses as a range of five before close, never the exact number: bands
beside an exact number of responses would give the exact counts back.

Named exceptions, both organizer work tools and not results views, which keep exact
figures before close and are not banded (owner, 2026-12-12, for the Featured page):

- the moderation Statements page shows exact agree/pass/disagree counts (owner,
  2026-10-30, D6); see ``services.admin_statements``;
- the admin Featured selection page shows moderators each candidate's whole agreement
  percent and its agree/disagree/pass counts; see ``services.admin_featured``.
"""

from fractions import Fraction

from flask import current_app, has_app_context

MIN_TOTAL = 10
LABEL_SHARE = 0.7
MIN_GROUP_MEMBERS = 10
MIN_INTERMEDIATE_PARTICIPANTS = 25
MIN_OWN_RESPONSES = MIN_TOTAL
PERCENT_BAND_WIDTH = 10


def min_total() -> int:
    """REPORTING_MIN_TOTAL, default 10; never below 1."""
    value = current_app.config.get('REPORTING_MIN_TOTAL', MIN_TOTAL) if has_app_context() else MIN_TOTAL
    try:
        return max(1, int(value))
    except (TypeError, ValueError):
        return MIN_TOTAL


def label_share() -> float:
    """REPORTING_LABEL_SHARE, default 0.7, clamped to 0..1."""
    value = current_app.config.get('REPORTING_LABEL_SHARE', LABEL_SHARE) if has_app_context() else LABEL_SHARE
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return LABEL_SHARE


def _round_half_away(value: Fraction) -> int:
    """Round to the nearest integer; halves go away from zero, so a shift of -12.5 and
    +12.5 round to the same size."""
    magnitude = (2 * abs(value.numerator) + value.denominator) // (2 * value.denominator)
    return magnitude if value >= 0 else -magnitude


def percent(n: int, base: int) -> int | None:
    """``n`` of ``base`` as a whole percent, rounded once (halves away from zero). None for
    an empty base."""
    if base <= 0:
        return None
    return _round_half_away(Fraction(100 * int(n), int(base)))


def percent_band(n: int, base: int) -> dict[str, int] | None:
    """``n`` of ``base`` as a band of ``PERCENT_BAND_WIDTH`` points, for results before the
    final report. None for an empty base.

    The bands are 0-10, 10-20, ..., 90-100. A share exactly on an edge goes into the upper
    band (10 -> 10-20), and 100 into the last one (90-100). Computed from the integers, so
    a share just under an edge (9.99) is never rounded up into the next band.

    Raises ValueError for a count that cannot be a share of ``base`` (negative, or more
    than ``base``): such input would otherwise get a band that looks valid.
    """
    if base <= 0:
        return None
    if not 0 <= n <= base:
        raise ValueError(f'percent_band: {n!r} is not a share of {base!r}')
    last = 100 - PERCENT_BAND_WIDTH
    lower = min(100 * int(n) // (int(base) * PERCENT_BAND_WIDTH) * PERCENT_BAND_WIDTH, last)
    return {'lower': lower, 'upper': lower + PERCENT_BAND_WIDTH}


def reported_percent(n: int, base: int, *, banded: bool) -> int | dict[str, int] | None:
    """A percentage of responses as the results API serves it: a band before the final
    report (``banded``), a whole percent in it."""
    return percent_band(n, base) if banded else percent(n, base)


def shift(n_before: int, base_before: int, n_after: int, base_after: int,
          *, floor: int | None = None) -> int | None:
    """Change in share between two rounds, in whole points.

    Computed from the exact shares and rounded once, never as a difference of rounded
    values. Withheld (None) unless both rounds have at least ``floor`` responses.
    """
    floor = min_total() if floor is None else floor
    if base_before < floor or base_after < floor:
        return None
    return _round_half_away(
        Fraction(100 * int(n_after), int(base_after))
        - Fraction(100 * int(n_before), int(base_before))
    )


def tally(counts: dict | None, *, exact_counts: bool, banded: bool = False,
          floor: int | None = None) -> dict | None:
    """A statement's agree/pass/disagree for the results API.

    ``counts`` holds n_agree, n_pass, n_disagree and n_voters. Below ``floor`` responses the
    tally is withheld: counts and percentages are null and ``belowFloor`` is true, so the
    page says "fewer than 10 responses" and nothing can be worked back. ``exact_counts``
    is false for the public, who see percentages only (decision 4, D8). ``banded`` is true
    before the final report: each percentage is then a band (see ``percent_band``), and the
    counts hold only the number of responses, as a range of five (``participant_count``):
    bands beside the exact number would give the exact counts back.
    """
    if counts is None:
        return None
    floor = min_total() if floor is None else floor
    agree = int(counts.get('n_agree') or 0)
    pass_ = int(counts.get('n_pass') or 0)
    disagree = int(counts.get('n_disagree') or 0)
    voters = int(counts.get('n_voters') or 0)
    if voters < floor:
        return {'counts': None, 'percentages': None, 'belowFloor': True}
    if not exact_counts:
        shown_counts = None
    elif banded:
        shown_counts = {
            'agree': None, 'pass': None, 'disagree': None,
            'voters': participant_count(voters, exact=False),
        }
    else:
        shown_counts = {'agree': agree, 'pass': pass_, 'disagree': disagree, 'voters': voters}
    return {
        'counts': shown_counts,
        'percentages': {
            'agree': reported_percent(agree, voters, banded=banded),
            'pass': reported_percent(pass_, voters, banded=banded),
            'disagree': reported_percent(disagree, voters, banded=banded),
        },
        'belowFloor': False,
    }


def agreement(agree: int, disagree: int, *, floor: int | None = None,
              mark_share: float | None = None) -> tuple[int | None, bool]:
    """Agreement share of agree + disagree as a whole percent, and whether it is marked.

    Withheld (None, False) below ``floor`` agree + disagree responses. Marked when the exact
    share is at least ``mark_share``.
    """
    floor = min_total() if floor is None else max(1, floor)
    mark_share = label_share() if mark_share is None else mark_share
    position = agree + disagree
    if position < floor:
        return None, False
    return percent(agree, position), Fraction(agree, position) >= Fraction(str(mark_share))


def participant_count(count: int | None, *, exact: bool) -> int | dict[str, int] | None:
    """D9: counts in live participant views use ranges of five."""
    if count is None or exact:
        return count
    lower = count // 5 * 5
    return {'lower': lower, 'upper': lower + 4}
