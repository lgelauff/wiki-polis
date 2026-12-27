"""Project Polis math aggregates through the app's reporting rules."""

from services import reporting_rules

PREVIEW_POSITIONS = 3


def visible_statement_texts(client, zinvite, *, excluded_tids=()) -> dict[int, str]:
    return statement_texts(client.get_statements(zinvite), excluded_tids=excluded_tids)


def statement_texts(rows, *, excluded_tids=()) -> dict[int, str]:
    """Approved, non-meta statement texts from one get_statements result."""
    if rows is None:
        return {}
    _, approved, _ = rows
    return {
        row['tid']: row['txt']
        for row in approved
        if row.get('txt') and not row.get('is_meta') and row['tid'] not in excluded_tids
    }


def _position(text, choice, count, base, *, banded):
    if not text or base < reporting_rules.min_total():
        return None
    return {
        'choice': choice,
        'statement': text,
        'percentage': reporting_rules.reported_percent(count, base, banded=banded),
    }


def consensus(math, texts):
    """The intermediate results' consensus list: before the final report, so in bands."""
    return [
        projected for item in math.consensus
        if (projected := _position(
            texts.get(item.tid), item.choice, item.count, item.base, banded=True,
        ))
    ]


def _group_positions(group, texts, *, limit, banded):
    projected = {}
    for item in group.positions:
        tally = group.votes.get(item.tid)
        if tally is None or item.tid in projected:
            continue
        position = _position(
            texts.get(item.tid), item.choice, tally['n_' + item.choice], tally['n_voters'],
            banded=banded,
        )
        if position:
            projected[item.tid] = position
            if len(projected) == limit:
                break
    return projected


def _group_views(math, texts, *, preview, intermediate):
    """Yield each permitted group and its positions keyed by internal statement id."""
    if math is None:
        return
    minimum = reporting_rules.min_group_members()
    if not preview and any(group.member_count < minimum for group in math.groups):
        # Exact sizes of the remaining groups and the round total could reveal a small group.
        return
    if intermediate and math.participant_count < reporting_rules.min_intermediate_participants():
        return
    for index, group in enumerate(math.groups, start=1):
        below_floor = group.member_count < minimum
        positions = {} if below_floor else _group_positions(
            group, texts, limit=PREVIEW_POSITIONS if preview else None,
            banded=preview or intermediate,
        )
        yield {
            'label': f'Group {index}',
            'memberCount': (
                None if below_floor or intermediate else
                reporting_rules.participant_count(group.member_count, exact=not preview)
            ),
            'belowFloor': below_floor,
            'positions': list(positions.values()),
        }, positions


def opinion_groups(math, texts, *, preview=False, intermediate=False):
    """The preview is rough and capped. Participant views require every group to qualify."""
    return [view for view, _ in _group_views(math, texts, preview=preview, intermediate=intermediate)]


def intermediate_groups(math, texts):
    """Identify opposing representative responses using only the visible positions.

    Keep the first published example of each direction, in Polis order. The
    same text can belong to two statements, so match by id before dropping it.
    Neither raw counts nor unreported responses influence this comparison.
    """
    groups = []
    examples = {}
    for view, positions in _group_views(math, texts, preview=False, intermediate=True):
        groups.append({'label': view['label'], 'positions': view['positions']})
        for tid, position in positions.items():
            sides = examples.setdefault(tid, {})
            sides.setdefault(position['choice'], len(groups))
    return groups, [
        {'statement': texts[tid], 'agreeGroup': sides['agree'], 'disagreeGroup': sides['disagree']}
        for tid, sides in examples.items() if 'agree' in sides and 'disagree' in sides
    ]
