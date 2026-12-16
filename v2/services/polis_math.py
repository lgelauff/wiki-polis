"""Normalize server-internal aggregates from Polis's saved math output."""

from dataclasses import dataclass


@dataclass(frozen=True)
class OpinionPosition:
    tid: int
    choice: str


@dataclass(frozen=True)
class ConsensusPosition(OpinionPosition):
    count: int
    base: int


@dataclass(frozen=True)
class OpinionGroup:
    member_count: int
    votes: dict[int, dict[str, int]]
    positions: tuple[OpinionPosition, ...]


@dataclass(frozen=True)
class RoundOpinionMath:
    participant_count: int
    groups: tuple[OpinionGroup, ...]
    consensus: tuple[ConsensusPosition, ...]


# Raw Polis vote sign: -1 = agree, +1 = disagree, 0 = pass.
_VOTE_CHOICE = {-1: 'agree', 1: 'disagree', 0: 'pass'}


class _Unreadable(Exception):
    """Taking the system account out does not fit the saved numbers."""


@dataclass(frozen=True)
class _SystemAccount:
    """The Polis system account's own part of the math (spec_results-access.md, Q173).

    It creates and seeds the round; its automatic passes are not responses. Polis counts
    it and clusters it like anyone else, so its share is taken back out of the figures.
    """
    group_id: int | None
    voted: bool
    votes: dict[int, str]


def _system_account(group_ids: object, voted: object, votes: object) -> _SystemAccount | None:
    """None when the values cannot be read; a no-op account when none were given."""
    if group_ids is None and voted is None and votes is None:
        return _SystemAccount(None, False, {})
    if not (isinstance(group_ids, list) and all(_is_count(gid) for gid in group_ids)
            and len(group_ids) <= 1 and type(voted) is bool and isinstance(votes, list)):
        return None
    choices = {}
    for pair in votes:
        if not (isinstance(pair, list) and len(pair) == 2 and _is_count(pair[0])
                and type(pair[1]) is int and pair[1] in _VOTE_CHOICE and pair[0] not in choices):
            return None
        choices[pair[0]] = _VOTE_CHOICE[pair[1]]
    group_id = group_ids[0] if group_ids else None
    # `voted` says whether the saved math counted it; its votes are those the math saw
    # (polis_admin reads them up to the math's last vote). Clustered, it must have been
    # counted. Not counted, its votes change nothing.
    if group_id is not None and not voted:
        return None
    # Counted, it voted at least once before the math ran. No such vote means the votes
    # could not be matched to the math (no last vote time, say): taking it out of the
    # participants but out of no tally would be a silent half-correction.
    if voted and not choices:
        return None
    return _SystemAccount(group_id, voted, choices if voted else {})


def _is_count(value: object) -> bool:
    return type(value) is int and value >= 0


def _without_system_vote(counts: dict, choice: str | None) -> dict:
    """Take one response out of the counts: always from 'base', and from ``choice`` when
    the counts track that choice. Raise when a count would go below zero."""
    if choice is None:
        return counts
    counts = {**counts, 'base': counts['base'] - 1}
    if choice in counts:
        counts[choice] -= 1
    if any(value < 0 for value in counts.values()):
        raise _Unreadable
    return counts


def _group_votes(votes: dict, member_count: int,
                 system_votes: dict[int, str] | None = None) -> dict[int, dict[str, int]]:
    tallies = {}
    for tid, tally in votes.items():
        if not (tid.isascii() and tid.isdecimal() and len(tid) <= 10 and isinstance(tally, dict)):
            continue
        agree, disagree, base = (tally.get(key) for key in ('A', 'D', 'S'))
        if not all(_is_count(count) for count in (agree, disagree, base)):
            continue
        if system_votes:
            counts = _without_system_vote(
                {'agree': agree, 'disagree': disagree, 'base': base}, system_votes.get(int(tid)),
            )
            agree, disagree, base = counts['agree'], counts['disagree'], counts['base']
        if not agree + disagree <= base <= member_count:
            continue
        tallies[int(tid)] = {
            'n_agree': agree,
            'n_disagree': disagree,
            'n_pass': base - agree - disagree,
            'n_voters': base,
        }
    return tallies


def _group_positions(items: object) -> tuple[OpinionPosition, ...]:
    if not isinstance(items, list):
        return ()
    return tuple(
        OpinionPosition(item['tid'], item['repful-for'])
        for item in items
        if isinstance(item, dict) and _is_count(item.get('tid'))
        and item.get('repful-for') in ('agree', 'disagree')
    )


def _groups(clusters: object, group_votes: object, repness: object,
            participant_count: int, system: _SystemAccount) -> tuple[OpinionGroup, ...]:
    if not isinstance(clusters, list) or not isinstance(group_votes, dict):
        return ()
    group_ids = []
    for cluster in clusters:
        if not isinstance(cluster, dict) or not _is_count(cluster.get('id')):
            return ()
        group_ids.append(cluster['id'])
    if len(set(group_ids)) != len(group_ids) or set(map(str, group_ids)) != group_votes.keys():
        # A partial set cannot establish that every cluster clears the size rule.
        return ()
    if system.group_id is not None and system.group_id not in group_ids:
        return ()
    repness = repness if isinstance(repness, dict) else {}
    groups = []
    for gid in sorted(group_ids):
        stats = group_votes[str(gid)]
        if not isinstance(stats, dict):
            return ()
        member_count, votes = stats.get('n-members'), stats.get('votes')
        if not _is_count(member_count) or not isinstance(votes, dict):
            return ()
        system_votes = None
        if gid == system.group_id:
            # Its group still counts it: take it out of the size and the tallies. The
            # clustering and the distinguishing statements cannot be recomputed here.
            member_count -= 1
            system_votes = system.votes
            if member_count < 0:
                return ()
        try:
            tallies = _group_votes(votes, member_count, system_votes)
        except _Unreadable:
            return ()
        groups.append(OpinionGroup(
            member_count,
            tallies,
            _group_positions(repness.get(str(gid))),
        ))
    return tuple(groups) if sum(group.member_count for group in groups) <= participant_count else ()


def _consensus_positions(consensus: object, participant_count: int,
                         system: _SystemAccount) -> tuple[ConsensusPosition, ...]:
    if not isinstance(consensus, dict):
        return ()
    positions = []
    for choice in ('agree', 'disagree'):
        items = consensus.get(choice)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            tid, count, base = (item.get(key) for key in ('tid', 'n-success', 'n-trials'))
            if not all(_is_count(value) for value in (tid, count, base)):
                continue
            system_choice = system.votes.get(tid)
            if system_choice is not None:
                try:
                    # Any answer is a trial; only an answer in this direction a success.
                    counts = _without_system_vote({choice: count, 'base': base}, system_choice)
                except _Unreadable:
                    continue
                count, base = counts[choice], counts['base']
            if count <= base <= participant_count:
                positions.append(ConsensusPosition(tid, choice, count, base))
    return tuple(positions)


def parse_round_opinion_math(participant_count: object, clusters: object, group_votes: object,
                             repness: object, consensus: object,
                             system_group_ids: object = None, system_voted: object = None,
                             system_votes: object = None) -> RoundOpinionMath | None:
    """Read the fields written by prep-main in polismath/conv_man.clj.

    The raw snapshot contains participant assignments and smoothed scores.
    Keep only group sizes, statement directions and recorded response counts.

    The last three arguments describe the Polis system account only (owner decision
    Q173): the ids of the opinion groups Polis put it in (at most one), whether it voted
    in the saved math (``user-vote-counts``), and its votes as [tid, raw vote] pairs. It is taken out of the
    participant count, its group's size and tallies, and the consensus counts. When they
    are left out nothing is adjusted. Numbers it does not fit are unreadable, as other
    inconsistent numbers are: no math, no groups, or no such consensus position.
    """
    if not _is_count(participant_count):
        return None
    system = _system_account(system_group_ids, system_voted, system_votes)
    if system is None:
        return None
    if system.voted:
        participant_count -= 1
        if participant_count < 0:
            return None
    return RoundOpinionMath(
        participant_count,
        _groups(clusters, group_votes, repness, participant_count, system),
        _consensus_positions(consensus, participant_count, system),
    )
