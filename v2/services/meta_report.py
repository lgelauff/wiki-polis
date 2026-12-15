"""The report's meta statements (#322): overall answers, and answers per opinion group.

A meta statement asks about the participant, not the topic. It is asked in the Explore
round only and is never featured, so the rest of the report leaves it out.

Two projections, for two audiences. The caller decides who gets which:

- ``overall``: one tally per meta statement, for everyone who reads the full report.
- ``by_group``: each meta statement crossed with the Explore round's opinion groups, for
  organizers and site admins only. It follows spec_results-access.md, "Subgroup tables".
"""

from services import reporting_rules

_CHOICES = ('agree', 'disagree', 'pass')
_NO_ANSWERS = {'n_agree': 0, 'n_disagree': 0, 'n_pass': 0, 'n_voters': 0}


def meta_statements(statement_rows, *, frozen_excluded_tids=None) -> list[dict]:
    """Meta statements with a text, in statement order, from one get_statements result.

    Without ``frozen_excluded_tids`` these are the statements approved now. With it (the
    Explore moderation filter saved at publication) the saved filter decides instead of
    today's moderation: a statement hidden after publication stays, and one that was hidden
    at publication stays out.
    """
    _, approved, hidden = statement_rows
    if frozen_excluded_tids is None:
        rows = approved
    else:
        rows = [row for row in [*approved, *hidden] if row['tid'] not in frozen_excluded_tids]
    return sorted(
        ({'tid': row['tid'], 'text': row['txt']}
         for row in rows if row.get('is_meta') and row.get('txt')),
        key=lambda item: item['tid'],
    )


def overall(statements: list[dict], counts: dict, *, banded: bool) -> list[dict]:
    """The overall answers. A statement with fewer responses than the floor is withheld.

    banded is true before the final report (a site admin's preview): each percentage
    is then a band and the number of responses a range of five, as for every other tally.
    """
    return [{
        'statement': item['text'],
        'tally': reporting_rules.tally(
            counts.get(item['tid'], _NO_ANSWERS), exact_counts=True, banded=banded,
        ),
    } for item in statements]


def _statement_by_group(text: str, tallies: list, overall_counts: dict, *, banded: bool) -> dict:
    withheld = {'statement': text, 'status': 'withheld', 'groups': []}
    floor = reporting_rules.min_total()
    # Percentages need a base of at least the floor in every group. A group without a
    # tally cannot be shown as zero.
    if any(tally is None or tally['n_voters'] < floor for tally in tallies):
        return withheld
    table = [[tally['n_' + choice] for choice in _CHOICES] for tally in tallies]
    # The overall answers count every voter; the groups only the voters Polis clustered.
    # A reader can subtract one from the other, so the voters in no group form one more
    # row of the table. It is checked with the others and never shown. A negative count
    # means the two reads are out of step, and nothing can be said safely.
    residual = [overall_counts['n_' + choice] - sum(row[i] for row in table)
                for i, choice in enumerate(_CHOICES)]
    if any(count < 0 for count in residual):
        return withheld
    checked = [*table, residual] if any(residual) else table
    marks = reporting_rules.suppress_cells(checked)
    if marks is None:
        return withheld
    marks = marks[:len(table)]
    return {
        'statement': text,
        'status': 'shown',
        'groups': [{
            choice: {
                'display': mark,
                'count': count if mark == 'exact' and not banded else None,
                'percentage': (
                    reporting_rules.reported_percent(count, tally['n_voters'], banded=banded)
                    if mark == 'exact' else None
                ),
            }
            for choice, count, mark in zip(_CHOICES, counts, row_marks)
        } for tally, counts, row_marks in zip(tallies, table, marks)],
    }


def by_group(statements: list[dict], math, counts: dict, *, participants_excluded: bool,
             banded: bool) -> dict:
    """Answers to each meta statement per Explore opinion group.

    ``counts`` are the overall counts that ``overall`` was given: the voters in no group
    are checked as a hidden row of each table.

    The whole table is withheld when moderation excluded a participant (the groups are not
    recomputed without them), when the groups cannot be read, or when any group has fewer
    than ``MIN_GROUP_MEMBERS`` members. The withheld form carries no number and no group.
    One statement's table is withheld when a group has too few responses to it, or when no
    safe choice of hidden cells exists.

    banded is true before the final report (a site admin's preview, owner Q196): a shown
    cell then carries its percentage as a band and no count, since the exact count would
    give the exact share back. Which cells are hidden is decided on the exact counts as
    before.
    """
    groups = math.groups if math is not None else ()
    block = {'status': 'withheld', 'smallCountLimit': reporting_rules.MIN_CELL, 'statements': []}
    if (participants_excluded or not groups
            or any(group.member_count < reporting_rules.MIN_GROUP_MEMBERS for group in groups)):
        return block
    block['status'] = 'shown'
    block['statements'] = [
        _statement_by_group(
            item['text'], [group.votes.get(item['tid']) for group in groups],
            counts.get(item['tid'], _NO_ANSWERS), banded=banded,
        )
        for item in statements
    ]
    return block
