"""The "<5" rule for crossed tables (spec_results-access.md, "Subgroup tables").

``reporting_rules.suppress_cells`` is checked against a reader who knows everything the
page gives away: each shown count, each row total, each column total, that a "<5" cell holds
1 to 4, and that any other withheld cell holds 0 or at least 5. The check below lists every
table that fits that knowledge. A hidden cell is safe only if those tables disagree on it.

A second, stronger reader also knows the rule: for each table that fits, this reader runs
``suppress_cells`` and drops the table if it would have marked other cells. The hidden
cells must stay open for this reader too.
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


def _tables_a_rule_reader_keeps(table, marks):
    """Each table that fits what is shown and that the rule itself marks the same way."""
    hidden = [(r, c) for r, row in enumerate(marks) for c, mark in enumerate(row)
              if mark != 'exact']
    row_left = [sum(table[r][c] for rr, c in hidden if rr == r) for r in range(len(table))]
    col_left = [sum(table[r][c] for r, cc in hidden if cc == c) for c in range(len(table[0]))]
    trial = [list(row) for row in table]
    kept = []

    def fill(index):
        if index == len(hidden):
            if not any(row_left) and not any(col_left) and suppress_cells(trial) == marks:
                kept.append(tuple(trial[r][c] for r, c in hidden))
            return
        r, c = hidden[index]
        limit = min(row_left[r], col_left[c])
        allowed = (range(1, min(MIN_CELL - 1, limit) + 1) if marks[r][c] == 'small'
                   else [0, *range(MIN_CELL, limit + 1)])
        for value in allowed:
            trial[r][c] = value
            row_left[r] -= value
            col_left[c] -= value
            fill(index + 1)
            row_left[r] += value
            col_left[c] += value

    fill(0)
    return hidden, kept


def _assert_safe_from_a_rule_reader(table):
    marks = suppress_cells(table)
    if marks is None:
        return None
    hidden, kept = _tables_a_rule_reader_keeps(table, marks)
    for index, cell in enumerate(hidden):
        values = {values[index] for values in kept}
        assert len(values) > 1, (
            f'{table}: replaying the rule leaves cell {cell} only {values} under {marks}')
    return marks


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


def test_the_choice_of_hidden_cells_does_not_give_a_count_away():
    # Found in review. With 2, 3 or 4 passes in group 2 the cheapest choice hides agree and
    # pass. With one pass it would hide disagree and pass, and so tell a reader "one".
    assert suppress_cells([[18, 27, 11], [5, 28, 1]]) is None
    assert _assert_safe_from_a_rule_reader([[18, 28, 10], [5, 27, 2]]) is not None


@pytest.mark.parametrize('shape, counts', [
    ((2, 2), range(0, 10)),
    ((2, 3), (0, 1, 3, 5, 8)),
])
def test_a_reader_who_replays_the_rule_cannot_work_out_a_hidden_cell(shape, counts):
    rows, cols = shape
    shown = 0
    for flat in itertools.product(counts, repeat=rows * cols):
        table = [list(flat[r * cols:(r + 1) * cols]) for r in range(rows)]
        shown += _assert_safe_from_a_rule_reader(table) is not None
    assert shown


@pytest.mark.parametrize('groups', [2, 3, 4, 5])
def test_a_reader_who_replays_the_rule_cannot_work_out_a_cell_at_report_size(groups):
    # Groups of 10 to 40 responses, split at random over agree, disagree and pass.
    rng = random.Random(1322 + groups)
    shown = 0
    for _ in range({2: 150, 3: 80, 4: 25, 5: 10}[groups]):
        table = []
        for _ in range(groups):
            base = rng.randint(10, 40)
            agree = rng.randint(0, base)
            disagree = rng.randint(0, base - agree)
            table.append([agree, disagree, base - agree - disagree])
        shown += _assert_safe_from_a_rule_reader(table) is not None
    assert shown


def test_a_search_that_would_take_too_long_shows_no_table(monkeypatch, caplog):
    table = [[18, 28, 10], [5, 27, 2]]
    assert suppress_cells(table) is not None
    monkeypatch.setattr('services.reporting_rules._REPLAY_TABLES', 1)
    with caplog.at_level('WARNING', logger='services.reporting_rules'):
        assert suppress_cells(table) is None
    # A table left out for this reason can be told apart in the log, by its shape only.
    [record] = caplog.records
    assert record.levelname == 'WARNING'
    assert record.args[:2] == (2, 3)
    assert not any(str(count) in record.getMessage() for count in (18, 28, 27))


@pytest.mark.parametrize('shape, counts', [
    ((2, 2), range(0, 12)),
    ((2, 3), (0, 1, 2, 4, 5, 9)),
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
    for _ in range(300):
        table = [[rng.choice((0, 0, 1, 2, 3, 4, 5, 6, 8, 13)) for _ in range(3)]
                 for _ in range(groups)]
        shown += _assert_safe(table) is not None
    assert shown
