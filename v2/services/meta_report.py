"""The report's meta statements (#322): overall answers, and answers per opinion group.

A meta statement asks about the participant, not the topic. It is asked in the Explore
round only and is never featured, so the rest of the report leaves it out.

Two projections, for two audiences. The caller decides who gets which:

- ``overall``: one tally per meta statement, for everyone who reads the full report.
- ``by_group``: each meta statement crossed with the Explore round's opinion groups, for
  organizers and site admins only. It follows spec_results-access.md, "Subgroup tables".
"""

from services import reporting_rules
from services.polis_math import OpinionGroup, RoundOpinionMath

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


def _correction(item: dict) -> dict:
    # Preserve the report's original wording in new snapshots. Old snapshots have none.
    return {'originalStatement': item['originalStatement']} if 'originalStatement' in item else {}


def overall(statements: list[dict], counts: dict, *, banded: bool) -> list[dict]:
    """The overall answers. A statement with fewer responses than the floor is withheld.

    banded is true before the final report (the report preview): each percentage
    is then a band and the number of responses a range of five, as for every other tally.
    """
    return [{
        'statement': item['text'],
        **_correction(item),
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
    marks = reporting_rules.suppress_cells(checked, min_cell=reporting_rules.min_cell())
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

    banded is true before the final report (the report preview, owner Q196): a shown
    cell then carries its percentage as a band and no count, since the exact count would
    give the exact share back. Which cells are hidden is decided on the exact counts as
    before.
    """
    groups = math.groups if math is not None else ()
    block = {'status': 'withheld', 'smallCountLimit': reporting_rules.min_cell(), 'statements': []}
    if (participants_excluded or not groups
            or any(group.member_count < reporting_rules.min_group_members() for group in groups)):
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


# ── Saved at publication (B3-P20 a) ───────────────────────────────────────────
# The published report builds both projections from these inputs, so later moderation or
# regrouping in Polis does not change it. Lists, not dicts: JSON would turn the tids into
# strings.

def _saved_tally(tally: dict) -> dict:
    return {key: int(tally[key]) for key in _NO_ANSWERS}


def to_snapshot(statements: list[dict], counts: dict, math) -> dict:
    """The inputs in a JSON-safe form. ``groups`` is None when the groups could not be read.

    Per group, only the meta statements' answers are kept.
    """
    tids = [item['tid'] for item in statements]
    return {
        'statements': [{'tid': int(item['tid']), 'text': item['text'], **_correction(item)} for item in statements],
        'counts': [{'tid': int(tid), **_saved_tally(counts[tid])}
                   for tid in tids if tid in counts],
        'groups': None if math is None else [{
            'members': int(group.member_count),
            'votes': [{'tid': int(tid), **_saved_tally(group.votes[tid])}
                      for tid in tids if tid in group.votes],
        } for group in math.groups],
    }


def from_snapshot(data: dict) -> dict:
    """The inputs as ``to_snapshot`` saved them: {'statements', 'counts', 'math'}."""
    def by_tid(rows):
        return {int(row['tid']): _saved_tally(row) for row in rows}

    groups = data.get('groups')
    math = None if groups is None else RoundOpinionMath(
        sum(group['members'] for group in groups),
        tuple(OpinionGroup(group['members'], by_tid(group['votes']), ()) for group in groups),
        (),
    )
    return {
        'statements': [{'tid': int(item['tid']), 'text': item['text'], **_correction(item)}
                       for item in data.get('statements', [])],
        'counts': by_tid(data.get('counts', [])),
        'math': math,
    }
