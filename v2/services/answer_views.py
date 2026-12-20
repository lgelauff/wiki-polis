"""Cross tables of answers for the results (#229, scope of 2026-12-10).

Two aggregate views of the featured statements, without opinion groups:

- answer pairs: for two statements, how many people gave each combination of answers
  in the informed opinion round;
- answer changes: for one statement, the answer in Explore against the answer in the
  informed opinion round, for people who answered it in both rounds (the flows of the
  final report, #728: every reader, its own rules in ``build_answer_changes``).

Both are counts over many people. This module only shapes counts that the Polis database
already aggregated; it never sees a participant's row. The rules applied to the answer
pairs (the answer changes follow their own, below):

- a view is offered only when at least ``MIN_BREAKDOWN_PARTICIPANTS`` (25) people took
  part, the results-access spec's threshold for breakdowns. Below it the view is absent;
- a table whose own base is below the reporting floor (10) is withheld, like any figure;
- no single cell is suppressed (owner, 2026-12-10), and there is no rule for small rows
  or columns (owner, 2026-12-11): a table is shown whole or not at all;
- exact counts and whole percentages only where the report shows them (the full report
  after close); before close a table carries each cell as a band of ten points and its
  base as a range of five, like every other percentage before the final report
  (services.reporting_rules).
"""

from fractions import Fraction

from services import reporting_rules

MIN_BREAKDOWN_PARTICIPANTS = reporting_rules.MIN_INTERMEDIATE_PARTICIPANTS

# Raw Polis votes in the order the tables use: agree, pass, disagree.
# Polis stores an agree as -1 and a disagree as 1 (a pass is 0).
_RAW_ORDER = (-1, 0, 1)
_QUADRANT_ORDER = (-1, 1)


def breakdown_offered(participants: int | None) -> bool:
    """Whether a consultation with this many participants may show a cross table."""
    return participants is not None and participants >= MIN_BREAKDOWN_PARTICIPANTS


def _matrix(cells: dict, order: tuple[int, ...]) -> list[list[int]]:
    return [[int(cells.get((row, column), 0)) for column in order] for row in order]


def _table(matrix: list[list[int]], *, exact: bool, floor: int) -> dict:
    """One cross table for the API: percentages of its base, and counts where allowed.

    ``exact`` is the final report: whole percentages and counts. Otherwise each cell is a
    band (reporting_rules.percent_band) and the base a range of five. Withheld as a
    whole, without any number, below ``floor`` people (``belowFloor``).
    """
    base = sum(sum(row) for row in matrix)
    if base < floor:
        return {'belowFloor': True, 'base': None, 'percentages': None, 'counts': None}
    return {
        'belowFloor': False,
        'base': reporting_rules.participant_count(base, exact=exact),
        'percentages': [
            [reporting_rules.reported_percent(cell, base, banded=not exact) for cell in row]
            for row in matrix
        ],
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
            quadrants = _matrix(cells, _QUADRANT_ORDER)
            pair = {
                'a': fs_a, 'b': fs_b,
                'grid': _table(_matrix(cells, _RAW_ORDER), exact=exact, floor=floor),
                'quadrants': _table(quadrants, exact=exact, floor=floor),
            }
            pairs.append(pair)
            # The view opens on a pair that is shown.
            if not pair['quadrants']['belowFloor']:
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
    """Per featured statement, the flow from the Explore answer (rows) to the informed
    answer (columns), for every reader of the final report (#728; owner, 2026-12-19).

    ``change_counts`` maps an informed-round tid to {(explore vote, informed vote):
    people}, counting only people who answered the statement in both rounds. A statement
    with fewer than ``floor`` such people (10 by default) gets ``belowFloor`` and no
    numbers. Otherwise ``counts`` is the table in the order agree, pass, disagree, with
    every move (a cell off the diagonal) of 1 to ``MIN_CELL`` - 1 people sent as None:
    "fewer than 5" is decided here, not in the browser. No total goes out beside it, so
    a small move cannot be worked back from one; the diagonal (people who kept their
    response) is exact.
    """
    if change_counts is None:
        return None
    floor = reporting_rules.min_total() if floor is None else floor
    flows = []
    for fs_id, tid in featured:
        matrix = _matrix(change_counts.get(tid, {}), _RAW_ORDER)
        if sum(sum(row) for row in matrix) < floor:
            flows.append({'featuredStatementId': fs_id, 'belowFloor': True, 'counts': None})
            continue
        flows.append({
            'featuredStatementId': fs_id, 'belowFloor': False,
            'counts': [
                [None if row != column and 0 < cell < reporting_rules.MIN_CELL else cell
                 for column, cell in enumerate(cells)]
                for row, cells in enumerate(matrix)
            ],
        })
    return flows
