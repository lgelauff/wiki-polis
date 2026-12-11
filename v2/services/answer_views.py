"""Cross tables of answers for the results (#229, scope of 2026-12-10).

Two aggregate views of the featured statements, without opinion groups:

- answer pairs: for two statements, how many people gave each combination of answers
  in the informed opinion round;
- answer changes: for one statement, the answer in Explore against the answer in the
  informed opinion round, for people who answered it in both rounds.

Both are counts over many people. This module only shapes counts that the Polis database
already aggregated; it never sees a participant's row. The rules applied here:

- a view is offered only when at least ``MIN_BREAKDOWN_PARTICIPANTS`` (25) people took
  part, the results-access spec's threshold for breakdowns. Below it the view is absent;
- a table whose own base is below the reporting floor (10) is withheld, like any figure;
- a table is also withheld as a whole when one of its answers was given by only a few
  people (``MIN_ANSWER_TOTAL``, see there). No single cell is suppressed (owner,
  2026-12-10): a table is shown whole or not at all;
- exact counts only where the report shows exact counts (the full report after close);
  before close a table carries whole percentages and its base as a range of five.
"""

from fractions import Fraction

from services import reporting_rules

MIN_BREAKDOWN_PARTICIPANTS = reporting_rules.MIN_INTERMEDIATE_PARTICIPANTS

# A table is withheld as a whole when a row or a column of its three by three form
# (agree, pass, disagree) holds at least one person but fewer than this many. Such a row
# is nearly one person's answers: across the tables of every pair it would give that
# person's answer to every other statement. Zero is fine: an empty row names nobody.
# A conservative default pending the owner's decision; this constant is the one place
# to change it, and 1 switches the rule off.
MIN_ANSWER_TOTAL = 5

# Raw Polis votes in the order the tables use: agree, pass, disagree.
# Polis stores an agree as -1 and a disagree as 1 (a pass is 0).
_RAW_ORDER = (-1, 0, 1)
_QUADRANT_ORDER = (-1, 1)


def breakdown_offered(participants: int | None) -> bool:
    """Whether a consultation with this many participants may show a cross table."""
    return participants is not None and participants >= MIN_BREAKDOWN_PARTICIPANTS


def _matrix(cells: dict, order: tuple[int, ...]) -> list[list[int]]:
    return [[int(cells.get((row, column), 0)) for column in order] for row in order]


def _few_per_answer(grid: list[list[int]]) -> bool:
    """Whether a row or column total of a three by three table is 1 to MIN_ANSWER_TOTAL - 1."""
    totals = [sum(row) for row in grid] + [sum(column) for column in zip(*grid)]
    return any(0 < total < MIN_ANSWER_TOTAL for total in totals)


def _table(matrix: list[list[int]], *, exact: bool, floor: int, few_per_answer: bool) -> dict:
    """One cross table for the API: percentages of its base, and counts where allowed.

    Withheld as a whole, without any number, below ``floor`` people (``belowFloor``) or
    when ``few_per_answer`` says its three by three form has a small row or column
    (``fewPerAnswer``).
    """
    base = sum(sum(row) for row in matrix)
    if base < floor or few_per_answer:
        return {
            'belowFloor': base < floor, 'fewPerAnswer': base >= floor,
            'base': None, 'percentages': None, 'counts': None,
        }
    return {
        'belowFloor': False,
        'fewPerAnswer': False,
        'base': reporting_rules.participant_count(base, exact=exact),
        'percentages': [[reporting_rules.percent(cell, base) for cell in row] for row in matrix],
        'counts': matrix if exact else None,
    }


def _evenness(quadrants: list[list[int]]) -> Fraction:
    """How far four quadrants are from a quarter each: 0 is perfectly even."""
    base = sum(sum(row) for row in quadrants)
    return sum(abs(Fraction(cell, base) - Fraction(1, 4)) for row in quadrants for cell in row)


def build_answer_pairs(
    pair_counts: dict[tuple[int, int], dict[tuple[int, int], int]] | None,
    featured: list[tuple[int, int]],
    *, answered: set[int], exact: bool, floor: int | None = None,
) -> dict | None:
    """The answer-pair tables for every two featured statements.

    ``pair_counts`` maps (tid_a, tid_b), tid_a < tid_b, to {(vote_a, vote_b): people}.
    ``featured`` lists (featured statement id, informed-round tid) in report order.
    ``answered`` holds the featured statement ids the viewer answered; it only chooses
    the pair the view opens on and is empty for a viewer without own answers.

    Each pair has ``grid`` (agree, pass, disagree on both statements, of everyone who
    answered both) and ``quadrants`` (agree and disagree only, of those who chose one of
    the two on both). Rows are statement ``a``'s answers, columns statement ``b``'s.
    A pair whose ``grid`` has a small row or column is withheld in both forms.
    """
    if pair_counts is None or len(featured) < 2:
        return None
    floor = reporting_rules.min_total() if floor is None else floor
    pairs = []
    best = None      # (answered by the viewer first, then evenness, then ids)
    for index, (fs_a, tid_a) in enumerate(featured):
        for fs_b, tid_b in featured[index + 1:]:
            cells = pair_counts.get((min(tid_a, tid_b), max(tid_a, tid_b)), {})
            if tid_a > tid_b:
                cells = {(vote_b, vote_a): count for (vote_a, vote_b), count in cells.items()}
            grid = _matrix(cells, _RAW_ORDER)
            quadrants = _matrix(cells, _QUADRANT_ORDER)
            # Both forms of a pair are shown or withheld together: the two by two form
            # is part of the three by three one.
            few = _few_per_answer(grid)
            pair = {
                'a': fs_a, 'b': fs_b,
                'grid': _table(grid, exact=exact, floor=floor, few_per_answer=few),
                'quadrants': _table(quadrants, exact=exact, floor=floor, few_per_answer=few),
            }
            pairs.append(pair)
            # The view opens on a pair that is shown.
            if pair['quadrants']['percentages'] is not None:
                rank = (
                    0 if fs_a in answered and fs_b in answered else 1,
                    _evenness(quadrants), fs_a, fs_b,
                )
                if best is None or rank < best[0]:
                    best = (rank, {'a': fs_a, 'b': fs_b})
    return {'pairs': pairs, 'default': best[1] if best else None}


def build_answer_changes(
    change_counts: dict[int, dict[tuple[int, int], int]] | None,
    featured: list[tuple[int, int]],
    *, floor: int | None = None,
) -> list[dict] | None:
    """Per featured statement, the Explore answer (rows) against the informed answer.

    ``change_counts`` maps an informed-round tid to {(explore vote, informed vote):
    people}, counting only people who answered the statement in both rounds. This view
    belongs to the full report after close, which shows exact counts.
    """
    if change_counts is None:
        return None
    floor = reporting_rules.min_total() if floor is None else floor
    tables = []
    for fs_id, tid in featured:
        grid = _matrix(change_counts.get(tid, {}), _RAW_ORDER)
        tables.append({
            'featuredStatementId': fs_id,
            'table': _table(grid, exact=True, floor=floor, few_per_answer=_few_per_answer(grid)),
        })
    return tables
