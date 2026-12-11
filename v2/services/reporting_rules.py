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

Named exception: the moderation Statements page shows exact agree/pass/disagree counts
(owner, 2026-10-30, D6); see ``services.admin_statements``.
"""

from fractions import Fraction

from flask import current_app, has_app_context

MIN_TOTAL = 10
LABEL_SHARE = 0.7
MIN_GROUP_MEMBERS = 10
MIN_INTERMEDIATE_PARTICIPANTS = 25
MIN_CELL = 5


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


def tally(counts: dict | None, *, exact_counts: bool, floor: int | None = None) -> dict | None:
    """A statement's agree/pass/disagree for the results API.

    ``counts`` holds n_agree, n_pass, n_disagree and n_voters. Below ``floor`` responses the
    tally is withheld: counts and percentages are null and ``belowFloor`` is true, so the
    page says "fewer than 10 responses" and nothing can be worked back. ``exact_counts``
    is false for the public, who see percentages only (decision 4, D8).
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
    return {
        'counts': (
            {'agree': agree, 'pass': pass_, 'disagree': disagree, 'voters': voters}
            if exact_counts else None
        ),
        'percentages': {
            'agree': percent(agree, voters),
            'pass': percent(pass_, voters),
            'disagree': percent(disagree, voters),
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


def suppress_cells(table, *, min_cell: int = MIN_CELL) -> list[list[str]] | None:
    """Mark each cell of a crossed table: 'exact', 'small' or 'withheld'.

    ``table`` is a list of rows of counts. The reader is assumed to know every row total and
    every column total (from totals shown, from percentages, or from another section).

    - A count from 1 to ``min_cell`` - 1 is 'small': shown as "<5", never as a number.
    - Other cells are 'withheld' where needed, so that every hidden cell, small or withheld,
      still has at least two possible values. Hidden cells are chosen as 2 x 2 blocks
      (two rows, two columns) in which counts can move without changing any total; see
      ``_rectangle_hides``. Among the safe choices the one hiding the fewest cells wins,
      then the one hiding the smallest counts.
    - None when no such choice exists; the caller then shows no cell of this table.

    Pure: no configuration, no I/O.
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
