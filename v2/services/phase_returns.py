"""Aggregate overlap with Explore, for the organizer's lifecycle page (#463)."""

from collections.abc import Callable
from datetime import datetime, timezone

from db import Argument, ArgumentVote, FeaturedStatement, Participant, Participation, db
from services import reporting_rules


def _millis(value: datetime) -> int:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return int(value.timestamp() * 1000)


def _argument_activity(conversation_id: int, subject: Callable[[str], str]):
    """First retained proposal or rating per person and Explore statement.

    Keep the statement id so the same Polis read can exclude hidden statements.
    Viewing a side and skipping a proposal are neither writing nor rating. A seed
    has no proposer, but a participant can still rate it.
    """
    visible = (
        db.session.query(Argument)
        .join(FeaturedStatement)
        .filter(FeaturedStatement.conversation_id == conversation_id,
                FeaturedStatement.confirmed_by_admin.is_(True), Argument.hidden.is_(False))
    )
    proposals = (
        visible.join(Participation, Participation.pseudonym == Argument.proposer_pseudonym)
        .filter(Participation.conversation_id == conversation_id)
        .with_entities(Participation.participant_id.label('person'),
                       FeaturedStatement.polis_statement_id.label('tid'),
                       Argument.created_at.label('at'))
    )
    ratings = (
        visible.join(ArgumentVote, ArgumentVote.argument_id == Argument.id)
        .with_entities(ArgumentVote.participant_id, FeaturedStatement.polis_statement_id,
                       ArgumentVote.created_at)
    )
    actions = proposals.union_all(ratings).subquery()
    first = (
        db.session.query(Participant.xid, actions.c.tid, db.func.min(actions.c.at))
        .join(actions, Participant.id == actions.c.person)
        .group_by(Participant.xid, actions.c.tid)
    )
    return [(subject(xid), tid, _millis(at) if at else 0) for xid, tid, at in first]


def build_phase_returns(*, conversation, phases, client, subject: Callable[[str], str] | None,
                        explore_exclusions, informed_exclusions) -> list[dict]:
    """Only phases that actually ran, and only aggregates safe to disclose.

    A missing read or binding is not evidence that no one came back. A count of
    1–4 could also be recovered by subtracting from the known Explore total, so
    suppress the whole row if either side of the split is small.
    """
    started = {phase['key']: phase for phase in phases if phase['state'] != 'not_started'}
    if 'submission' not in started:
        return []
    arguments = 'argument_mapping' in started and subject is not None
    informed = (conversation.phase6_polis_conversation_id
                if 'informed_voting' in started else None)
    if not arguments and not informed:
        return []

    def opened(key):
        value = started.get(key, {}).get('startedAt')
        return _millis(datetime.fromisoformat(value)) if value else None

    floor = reporting_rules.min_total()
    stats = client.get_phase_returns(
        conversation.polis_id, informed,
        argument_activity=_argument_activity(conversation.id, subject) if arguments else None,
        argument_opened=opened('argument_mapping'), informed_opened=opened('informed_voting'),
        explore_exclusions=sorted(explore_exclusions), informed_exclusions=sorted(informed_exclusions),
        minimum=floor,
    )
    if not stats or stats['explore'] < floor:
        return []
    base = stats['explore']
    closed = conversation.closed_at is not None
    rows = []
    for key in ('argument_mapping', 'informed_voting'):
        if key not in started or key not in stats:
            continue
        count, minutes = stats[key]
        if not 0 <= count <= base or any(
                0 < cell < reporting_rules.MIN_CELL for cell in (count, base - count)):
            continue
        rows.append({
            'phase': key, 'scheduled': started[key].get('scheduled'),
            'percentage': reporting_rules.reported_percent(count, base, banded=not closed),
            'returned': count if closed else None,
            'explore': base if closed else None,
            'medianMinutes': minutes if count >= floor and opened(key) is not None else None,
        })
    return rows
