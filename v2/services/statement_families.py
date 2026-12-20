"""Statement families for the final report (#729).

A family starts with an original submission and holds every wording based on it, through
the "based on" links of statement provenance (#143). Every wording is its own statement
with its own count: nothing is merged. Only published Explore statements are shown; an
edit whose parent was not published hangs under the nearest published ancestor, and starts
its own family when there is none.

An edit is compared with the wording it came from among the people who responded to both:
agree against not agree, the paired test of the report's shift (reporting_rules.paired_shifts,
at least the floor of people, Holm-corrected over every edit tested). Most edits have too
few such people to test; an untested edit says nothing either way.

This module only shapes counts the Polis database already aggregated.
"""

from services import reporting_rules


def _published_parent(tid, parents: dict, published) -> int | None:
    """The nearest published ancestor of ``tid``, or None. Cycle-safe."""
    seen = {tid}
    cur = parents.get(tid)
    while cur is not None and cur not in seen:
        if cur in published:
            return cur
        seen.add(cur)
        cur = parents.get(cur)
    return None


def _agree(counts: dict | None, floor: int) -> int | None:
    shown = reporting_rules.tally(counts, exact_counts=False, floor=floor) if counts else None
    return shown['percentages']['agree'] if shown and shown['percentages'] else None


def build_families(
    published: dict[int, dict], parents: dict[int, int],
    counts: dict[int, dict] | None, pair_counts: dict | None,
    *, floor: int | None = None,
) -> dict:
    """The families block of the report.

    ``published`` maps an Explore tid to its row (``txt``, ``is_seed``): the published,
    non-meta statements. ``parents`` maps a tid to the tid it was based on. ``counts`` maps
    a tid to its Explore tally (n_agree, n_pass, n_disagree, n_voters). ``pair_counts``
    maps (tid_a, tid_b), tid_a < tid_b, to {(vote_a, vote_b): people}. Either may be None
    when it cannot be read: percentages and marks are then left out.
    """
    floor = reporting_rules.min_total() if floor is None else floor
    parent = {tid: _published_parent(tid, parents, published) for tid in published}
    # A cycle of links has no original: its lowest number stands in for one.
    for tid in sorted(published):
        path, cur = [], tid
        while cur is not None and cur not in path:
            path.append(cur)
            cur = parent[cur]
        if cur is not None:
            parent[min(path[path.index(cur):])] = None
    children: dict[int, list[int]] = {}
    for tid in sorted(published):
        if parent[tid] is not None:
            children.setdefault(parent[tid], []).append(tid)
    roots = [tid for tid in sorted(published) if parent[tid] is None]

    # Each edit against the wording above it, among the people who responded to both.
    changes = {}
    for tid, above in parent.items():
        if above is None or pair_counts is None:
            continue
        cells = pair_counts.get((min(tid, above), max(tid, above)), {})
        if above > tid:
            cells = {(vote_b, vote_a): people for (vote_a, vote_b), people in cells.items()}
        changes[tid] = cells
    shifts = reporting_rules.paired_shifts(changes, floor=floor)

    def wordings(root):
        rows, stack = [], [(root, 0)]
        while stack:
            tid, depth = stack.pop()
            shift = shifts.get(tid)
            rows.append({
                'number': tid,
                'statement': published[tid].get('txt') or '',
                'originalStatement': None,
                'depth': depth,
                'seed': bool(published[tid].get('is_seed')),
                'agree': _agree((counts or {}).get(tid), floor),
                'change': None if not shift else 'up' if shift > 0 else 'down',
            })
            stack.extend((child, depth + 1) for child in reversed(children.get(tid, [])))
        return rows

    families = [(root, wordings(root)) for root in roots]
    edits = {'organizers': [0, 0, 0], 'participants': [0, 0, 0]}
    for root, rows in families:
        row = edits['organizers' if published[root].get('is_seed') else 'participants']
        for wording in rows[1:]:
            row[0] += 1
            row[1] += wording['change'] == 'up'
            row[2] += wording['change'] == 'down'
    larger = sorted((item for item in families if len(item[1]) > 1),
                    key=lambda item: (-len(item[1]), item[0]))
    return {
        'statements': len(published),
        'families': len(families),
        'list': [{'wordings': rows} for _root, rows in larger],
        'edits': [{'start': start, 'edits': made, 'more': more, 'less': less}
                  for start, (made, more, less) in edits.items()],
    }


def with_corrections(block: dict | None, corrected: dict) -> dict | None:
    """The families block with each corrected statement (#600) in its latest wording and
    its round-1 wording as ``originalStatement``, as the report's statement cards show it.
    ``corrected`` maps a tid to a featured_correction.Correction. The block is copied: the
    cached one is left as the voting service has it."""
    if not block or not corrected:
        return block

    def wording(row):
        found = corrected.get(row['number'])
        return {**row, 'statement': found.latest, 'originalStatement': found.original} if found else row

    return {**block, 'list': [{**family, 'wordings': [wording(row) for row in family['wordings']]}
                              for family in block['list']]}
