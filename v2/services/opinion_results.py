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
    projected = []
    seen = set()
    for item in group.positions:
        tally = group.votes.get(item.tid)
        if tally is None or item.tid in seen:
            continue
        position = _position(
            texts.get(item.tid), item.choice, tally['n_' + item.choice], tally['n_voters'],
            banded=banded,
        )
        if position:
            projected.append(position)
            seen.add(item.tid)
            if len(projected) == limit:
                break
    return projected


def opinion_groups(math, texts, *, preview=False, intermediate=False):
    """The preview is rough and capped. The participant view requires all P2 groups.

    The preview and the intermediate results come before the final report, so their
    percentages are bands (``reporting_rules.percent_band``)."""
    if math is None:
        return []
    minimum = reporting_rules.min_group_members()
    small_group = any(group.member_count < minimum for group in math.groups)
    if not preview and small_group:
        # Exact sizes of the remaining groups and the round total could reveal a small group.
        return []
    if intermediate and math.participant_count < reporting_rules.min_intermediate_participants():
        return []
    projected = []
    for index, group in enumerate(math.groups, start=1):
        below_floor = group.member_count < minimum
        projected.append({
            'label': f'Group {index}',
            'memberCount': (
                None if below_floor or intermediate else
                reporting_rules.participant_count(group.member_count, exact=not preview)
            ),
            'belowFloor': below_floor,
            'positions': [] if below_floor else _group_positions(
                group, texts, limit=PREVIEW_POSITIONS if preview else None,
                banded=preview or intermediate,
            ),
        })
    return projected
