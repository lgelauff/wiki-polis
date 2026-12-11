"""The "<5" rule for crossed tables (spec_results-access.md, "Subgroup tables").

``reporting_rules.suppress_cells`` is checked against a reader who knows everything the
page gives away: each shown count, each row total, each column total, that a "<5" cell holds
1 to 4, and that any other withheld cell holds 0 or at least 5. The check below lists every
table that fits that knowledge. A hidden cell is safe only if those tables disagree on it.
"""

import itertools
import random

import pytest

from services.reporting_rules import MIN_CELL, suppress_cells


def _fits_another_table(table, marks, cell):
    """Whether some table the reader cannot rule out has another count in ``cell``.

    A search over every hidden cell: the totals of each row and column stay as they are, a
    "<5" cell holds 1 to 4, any other hidden cell holds 0 or at least 5.
    """
    hidden = [cell] + [(r, c) for r, row in enumerate(marks) for c, mark in enumerate(row)
                       if mark != 'exact' and (r, c) != cell]
    row_left = [sum(table[r][c] for rr, c in hidden if rr == r) for r in range(len(table))]
    col_left = [sum(table[r][c] for r, cc in hidden if cc == c) for c in range(len(table[0]))]
    last_in_row = {max(i for i, (r, _) in enumerate(hidden) if r == row)
                   for row in {r for r, _ in hidden}}
    last_in_col = {max(i for i, (_, c) in enumerate(hidden) if c == col)
                   for col in {c for _, c in hidden}}

    def fill(index):
        if index == len(hidden):
            return True
        r, c = hidden[index]
        limit = min(row_left[r], col_left[c])
        allowed = (range(1, min(MIN_CELL - 1, limit) + 1) if marks[r][c] == 'small'
                   else [0, *range(MIN_CELL, limit + 1)])
        for value in allowed:
            if index == 0 and value == table[r][c]:
                continue
            if index in last_in_row and value != row_left[r]:
                continue
            if index in last_in_col and value != col_left[c]:
                continue
            row_left[r] -= value
            col_left[c] -= value
            found = fill(index + 1)
            row_left[r] += value
            col_left[c] += value
            if found:
                return True
        return False

    return fill(0)


def _assert_safe(table):
    marks = suppress_cells(table)
    if marks is None:
        return None  # nothing of this table is shown
    for r, row in enumerate(table):
        for c, count in enumerate(row):
            assert (marks[r][c] == 'small') == (0 < count < MIN_CELL), (table, marks)
            if marks[r][c] != 'exact':
                assert _fits_another_table(table, marks, (r, c)), (
                    f'{table}: cell {(r, c)} can be worked out under {marks}')
    return marks


def test_a_table_without_small_counts_is_shown_in_full():
    assert suppress_cells([[12, 0, 5], [7, 30, 0]]) == [['exact'] * 3, ['exact'] * 3]


def test_a_small_count_takes_three_more_cells_with_it():
    marks = _assert_safe([[8, 2, 10], [9, 6, 20]])
    assert marks == [['withheld', 'small', 'exact'], ['withheld', 'withheld', 'exact']]


def test_no_safe_choice_means_no_table():
    # One person agreed: with the column total known, any "<5" there is exactly 1.
    assert suppress_cells([[1, 0, 9], [0, 0, 10]]) is None
    # Two "<5" cells that must add up to 2 are both 1.
    assert suppress_cells([[1, 10], [1, 10]]) is None


@pytest.mark.parametrize('shape, counts', [
    ((2, 2), range(0, 12)),
    ((2, 3), (0, 1, 2, 4, 5, 6, 11)),
    ((3, 2), (0, 1, 2, 5, 7)),
])
def test_no_hidden_cell_can_be_worked_out_in_any_small_table(shape, counts):
    rows, cols = shape
    shown = 0
    for flat in itertools.product(counts, repeat=rows * cols):
        table = [list(flat[r * cols:(r + 1) * cols]) for r in range(rows)]
        shown += _assert_safe(table) is not None
    assert shown  # the rule is not met by showing nothing


@pytest.mark.parametrize('groups', [2, 3, 4, 5])
def test_no_hidden_cell_can_be_worked_out_in_tables_of_report_size(groups):
    # Agree, disagree and pass per opinion group, as in the report; fixed seed.
    rng = random.Random(322 + groups)
    shown = 0
    for _ in range(1500):
        table = [[rng.choice((0, 0, 1, 2, 3, 4, 5, 6, 8, 13)) for _ in range(3)]
                 for _ in range(groups)]
        shown += _assert_safe(table) is not None
    assert shown
