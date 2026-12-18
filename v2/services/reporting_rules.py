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
- ``MIN_INTERMEDIATE_PARTICIPANTS`` (25): intermediate results show opinion groups only once
  the round has at least this many participants (D10).
- ``MIN_CELL`` (5): a table that crosses answers with a subgroup (opinion group, role
  answer, a participant's own group) shows counts 1-4 as "<5", and withholds further cells
  so that no hidden count can be worked back from the row and column totals; see
  ``suppress_cells``. First used by the report's meta statements per opinion group (#322).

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

import logging
from fractions import Fraction

from flask import current_app, has_app_context

logger = logging.getLogger(__name__)

MIN_TOTAL = 10
LABEL_SHARE = 0.7
MIN_GROUP_MEMBERS = 10
MIN_INTERMEDIATE_PARTICIPANTS = 25
MIN_CELL = 5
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


CLEAR_MAJORITY_SHARE = Fraction(2, 3)
CLEAR_MAJORITY_ALPHA = Fraction(5, 100)


def binomial_tail(k: int, n: int, share: Fraction = CLEAR_MAJORITY_SHARE) -> Fraction:
    """P(X >= k) for X ~ Binomial(n, share), exactly: the one-sided p-value of k agrees
    out of n responses against an agree share of ``share``. Exact fractions, so the
    test gives the same answer on every machine and at every size."""
    share = Fraction(share)
    if k <= 0:
        return Fraction(1)
    if k > n:
        return Fraction(0)
    num, den = share.numerator, share.denominator
    rest = den - num
    # The terms comb(n, i) num^i rest^(n-i), from i = n down to k, each from the one before:
    # term(i-1) = term(i) * i * rest / ((n - i + 1) * num). Integers throughout, and no
    # binomial coefficient or power is computed twice.
    term = num ** n
    total = term
    for i in range(n, k, -1):
        term = term * i * rest // ((n - i + 1) * num)
        total += term
    return Fraction(total, den ** n)


def clear_majority(counts: dict, *, floor: int | None = None) -> dict:
    """The clear-majority list (#699; owner 2026-12-17 and 2026-12-18): which statements
    are listed, on which side, and which of those are marked.

    ``counts`` maps a key (a statement) to (agree, disagree, responses), where responses
    are all answers to it, pass included: the base the report's percentages already use.
    A statement is listed FOR when at least two thirds of those responses agree, and
    AGAINST when at least two thirds disagree (both cannot hold), with no condition per
    opinion group, and only if its tally is shown (``floor``, #233).

    Every listed statement is tested: a one-sided exact binomial test of its side's share
    above two thirds (``binomial_tail``), with Holm's correction across both lists together
    at ``CLEAR_MAJORITY_ALPHA``. The result maps each listed key to
    ``{'side': 'for' | 'against', 'significant': bool}``; a key that is not listed is left
    out. Deterministic: equal p-values keep the order of ``counts``.
    """
    floor = min_total() if floor is None else floor
    listed = {}
    for key, (agree, disagree, responses) in counts.items():
        if responses < floor or responses <= 0:
            continue
        for side, count in (('for', agree), ('against', disagree)):
            if Fraction(count, responses) >= CLEAR_MAJORITY_SHARE:
                listed[key] = (side, binomial_tail(count, responses))
    marks = {key: {'side': side, 'significant': False} for key, (side, _) in listed.items()}
    # Holm: smallest p first; the i-th (from 0) must be at most alpha / (m - i), and the
    # first one that is not ends the run. sorted() is stable, so ties keep the order of
    # ``counts``.
    ordered = sorted(listed, key=lambda key: listed[key][1])
    for index, key in enumerate(ordered):
        if listed[key][1] > CLEAR_MAJORITY_ALPHA / (len(ordered) - index):
            break
        marks[key]['significant'] = True
    return marks


def participant_count(count: int | None, *, exact: bool) -> int | dict[str, int] | None:
    """D9: counts in live participant views use ranges of five."""
    if count is None or exact:
        return count
    lower = count // 5 * 5
    return {'lower': lower, 'upper': lower + 4}


def _other_value(old: int, new: int, min_cell: int) -> bool:
    """Whether ``new`` fits what a reader is told about a hidden cell that holds ``old``.

    A cell shown as "<5" holds 1 to ``min_cell`` - 1. A cell withheld for another reason
    holds 0 or at least ``min_cell``; otherwise it would be shown as "<5".
    """
    if 0 < old < min_cell:
        return 0 < new < min_cell
    return new == 0 or new >= min_cell


def _rectangle_hides(table, r1: int, r2: int, c1: int, c2: int, min_cell: int) -> bool:
    """Whether hiding these four cells leaves each of them with a second possible value.

    Moving ``d`` from one diagonal to the other keeps both row totals and both column
    totals. If some ``d`` other than 0 keeps every cell inside what its mark says, a reader
    cannot tell the true table from the moved one.
    """
    a, b, c, d = table[r1][c1], table[r1][c2], table[r2][c1], table[r2][c2]
    return any(
        _other_value(a, a + move, min_cell) and _other_value(b, b - move, min_cell)
        and _other_value(c, c - move, min_cell) and _other_value(d, d + move, min_cell)
        for move in range(-min(a, d), min(b, c) + 1) if move
    )


def _choose_marks(table, min_cell: int) -> list[list[str]] | None:
    """The first step of ``suppress_cells``: pick the cells to hide for this one table.

    Hidden cells are chosen as 2 x 2 blocks (two rows, two columns) in which counts can
    move without changing any total; see ``_rectangle_hides``. Among the safe choices the
    one hiding the fewest cells wins, then the one hiding the smallest counts. The choice
    depends on the hidden counts, so it is not safe on its own: ``_survives_replay`` checks
    it against a reader who knows this rule.
    """
    cells = [(r, c) for r, row in enumerate(table) for c in range(len(row))]
    small = {(r, c) for r, c in cells if 0 < table[r][c] < min_cell}
    blocks = [
        frozenset({(r1, c1), (r1, c2), (r2, c1), (r2, c2)})
        for r1 in range(len(table)) for r2 in range(r1 + 1, len(table))
        for c1 in range(len(table[r1])) for c2 in range(c1 + 1, len(table[r1]))
        if _rectangle_hides(table, r1, r2, c1, c2, min_cell)
    ]

    def cost(hidden):
        return len(hidden), sum(table[r][c] for r, c in hidden)

    best = None
    seen = set()
    pending = [frozenset()]
    while pending:
        hidden = pending.pop()
        if hidden in seen or (best is not None and cost(hidden) >= cost(best)):
            continue
        seen.add(hidden)
        uncovered = sorted(small - hidden)
        if not uncovered:
            best = hidden
            continue
        pending.extend(hidden | block for block in blocks if uncovered[0] in block)
    if best is None:
        return None
    return [
        ['small' if (r, c) in small else 'withheld' if (r, c) in best else 'exact'
         for c in range(len(row))]
        for r, row in enumerate(table)
    ]


# Most tables the replay check may try, and most search steps it may take, per table.
_REPLAY_TABLES = 2000
_REPLAY_STEPS = 100000


def _survives_replay(table, marks, min_cell: int) -> bool:
    """Whether the marks still hide every hidden cell from a reader who knows the rule.

    Such a reader lists the tables that fit what is shown (shown counts, row totals, column
    totals, what each mark says) and drops every table for which ``_choose_marks`` would
    have marked other cells. This does the same, and asks that each hidden cell takes at
    least two values among the tables that remain.

    The search uses only what the reader has. So every remaining table gets the same answer
    here, and a reader who also replays this check learns nothing more. When the search
    would take too long the answer is False, and a warning names the table's shape (never
    its counts), so a statement left out for this reason can be told apart.
    """
    hidden = [(r, c) for r, row in enumerate(marks) for c, mark in enumerate(row)
              if mark != 'exact']
    budget = {'tables': _REPLAY_TABLES, 'steps': _REPLAY_STEPS}
    same_marks = {}  # one answer per tried table; the budget counts repeats too

    class TooLarge(Exception):
        pass

    def allowed(cell, limit):
        if marks[cell[0]][cell[1]] == 'small':
            return range(1, min(min_cell - 1, limit) + 1)
        return [0, *range(min_cell, limit + 1)]

    def values_of(first):
        """How many values ``first`` takes among the remaining tables: 0, 1 or 2 (enough)."""
        order = [first] + [cell for cell in hidden if cell != first]
        row_left = [sum(table[r][c] for r, c in order if r == row) for row in range(len(table))]
        col_left = [sum(table[r][c] for r, c in order if c == col)
                    for col in range(len(table[0]))]
        last_in_row = {max(i for i, (r, _) in enumerate(order) if r == row)
                       for row in {r for r, _ in order}}
        last_in_col = {max(i for i, (_, c) in enumerate(order) if c == col)
                       for col in {c for _, c in order}}
        trial = [list(row) for row in table]

        def fill(index):
            """Whether some remaining table continues the counts filled in so far."""
            if index == len(order):
                budget['tables'] -= 1
                if budget['tables'] < 0:
                    raise TooLarge
                key = tuple(trial[r][c] for r, c in hidden)
                if key not in same_marks:
                    same_marks[key] = _choose_marks(trial, min_cell) == marks
                return same_marks[key]
            r, c = order[index]
            for value in allowed((r, c), min(row_left[r], col_left[c])):
                budget['steps'] -= 1
                if budget['steps'] < 0:
                    raise TooLarge
                if index in last_in_row and value != row_left[r]:
                    continue
                if index in last_in_col and value != col_left[c]:
                    continue
                trial[r][c] = value
                row_left[r] -= value
                col_left[c] -= value
                found = fill(index + 1)
                row_left[r] += value
                col_left[c] += value
                if found:
                    return True
            return False

        r, c = first
        found = 0
        for value in allowed(first, min(row_left[r], col_left[c])):
            if 0 in last_in_row and value != row_left[r]:
                continue
            if 0 in last_in_col and value != col_left[c]:
                continue
            trial[r][c] = value
            row_left[r] -= value
            col_left[c] -= value
            found += fill(1)
            row_left[r] += value
            col_left[c] += value
            if found == 2:
                break
        return found

    try:
        return all(values_of(cell) == 2 for cell in hidden)
    except TooLarge:
        logger.warning('suppress_cells: replay check too large for a %dx%d table with %d hidden'
                       ' cells; the table is withheld', len(table), len(table[0]), len(hidden))
        return False


def suppress_cells(table, *, min_cell: int = MIN_CELL) -> list[list[str]] | None:
    """Mark each cell of a crossed table: 'exact', 'small' or 'withheld'.

    ``table`` is a list of rows of counts. The reader is assumed to know every row total and
    every column total (from totals shown, from percentages, or from another section), and
    this rule itself.

    - A count from 1 to ``min_cell`` - 1 is 'small': shown as "<5", never as a number.
    - Other cells are 'withheld' where needed (``_choose_marks``).
    - The marks are used only if every hidden cell, small or withheld, still has at least
      two possible values for a reader who replays the rule (``_survives_replay``).
    - Otherwise None; the caller then shows no cell of this table.

    Pure apart from one warning log when the replay check is too large: no configuration.
    """
    marks = _choose_marks(table, min_cell)
    if marks is None or not _survives_replay(table, marks, min_cell):
        return None
    return marks
