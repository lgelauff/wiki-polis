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


def _is_count(value: object) -> bool:
    return type(value) is int and value >= 0


def _group_votes(votes: dict, member_count: int) -> dict[int, dict[str, int]]:
    tallies = {}
    for tid, tally in votes.items():
        if not (tid.isascii() and tid.isdecimal() and len(tid) <= 10 and isinstance(tally, dict)):
            continue
        agree, disagree, base = (tally.get(key) for key in ('A', 'D', 'S'))
        if not (all(_is_count(count) for count in (agree, disagree, base))
                and agree + disagree <= base <= member_count):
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
            participant_count: int) -> tuple[OpinionGroup, ...]:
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
    repness = repness if isinstance(repness, dict) else {}
    groups = []
    for gid in sorted(group_ids):
        stats = group_votes[str(gid)]
        if not isinstance(stats, dict):
            return ()
        member_count, votes = stats.get('n-members'), stats.get('votes')
        if not _is_count(member_count) or not isinstance(votes, dict):
            return ()
        groups.append(OpinionGroup(
            member_count,
            _group_votes(votes, member_count),
            _group_positions(repness.get(str(gid))),
        ))
    return tuple(groups) if sum(group.member_count for group in groups) <= participant_count else ()


def _consensus_positions(consensus: object, participant_count: int) -> tuple[ConsensusPosition, ...]:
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
            if all(_is_count(value) for value in (tid, count, base)) and count <= base <= participant_count:
                positions.append(ConsensusPosition(tid, choice, count, base))
    return tuple(positions)


def parse_round_opinion_math(participant_count: object, clusters: object, group_votes: object,
                             repness: object, consensus: object) -> RoundOpinionMath | None:
    """Read the fields written by prep-main in polismath/conv_man.clj.

    The raw snapshot contains participant assignments and smoothed scores.
    Keep only group sizes, statement directions and recorded response counts.
    """
    if not _is_count(participant_count):
        return None
    return RoundOpinionMath(
        participant_count,
        _groups(clusters, group_votes, repness, participant_count),
        _consensus_positions(consensus, participant_count),
    )
