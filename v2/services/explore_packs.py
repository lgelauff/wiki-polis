"""Explore checkpoints (#505). The answers and their order stay in Polis."""

from db import AuditEvent, CommandReceipt, Participation, db
from services import reporting_rules
from services.featured_correction import readable_original, with_latest
from services.vote_choices import POLIS_CHOICES

EXPLORE_PACK_SIZE = 10
EXPLORE_PACK_MIN_VOTERS = reporting_rules.MIN_TOTAL
_COMPLETED = 'explore.pack_completed'


def _events(participation: Participation, operation: str):
    return AuditEvent.query.filter_by(
        actor_participant_id=participation.participant_id,
        conversation_id=participation.conversation_id,
        operation=operation,
    )


def _record(participation: Participation, operation: str, number: int, **counts):
    db.session.add(AuditEvent(
        actor_participant_id=participation.participant_id,
        conversation_id=participation.conversation_id,
        operation=operation, target_type='explore_pack', target_id=str(number),
        detail=counts,
    ))


def complete(participation: Participation, *, previous: int, remaining: int) -> dict | None:
    """Called only for a new answer, in the vote transaction.

    A short final pack stays closed if more statements arrive. Count from its end
    rather than the next multiple of ten. Start mid-pack for pre-upgrade voters.
    Serialize on the participation so simultaneous retries cannot log it twice.
    """
    Participation.query.filter_by(id=participation.id).with_for_update().one()
    last = _events(participation, _COMPLETED).order_by(AuditEvent.id.desc()).with_for_update().first()
    start = last.detail['offset'] + last.detail['size'] if last else 0
    if previous < start:
        return None
    # Votes from before checkpoints were introduced have no completion events.
    offset = previous - (previous - start) % EXPLORE_PACK_SIZE
    size = previous + 1 - offset
    if remaining and size < EXPLORE_PACK_SIZE:
        return None
    number = int(last.target_id) + 1 if last else 1
    _record(participation, _COMPLETED, number, offset=offset, size=size)
    return {'number': number, 'size': size, 'next': min(remaining, EXPLORE_PACK_SIZE)}


def own_statement_ids(participation: Participation) -> set[int]:
    """Statements and rewordings this participant submitted, whatever their moderation state.

    Upstream lists only the visible ones, but keeps the automatic agree on all of them, so
    its list alone counts a waiting or rejected statement as a response. Do not count
    visible statements instead: the stored offsets include answers to statements that were
    hidden later.
    """
    receipts = CommandReceipt.query.filter_by(
        participant_id=participation.participant_id,
        conversation_id=participation.conversation_id,
        command='statement.create', state='completed',
    )
    return ({int(receipt.response['statementId']) for receipt in receipts}
            | {int(tid) for tid in participation.new_stmt_ids or []})


def completed_numbers(participation: Participation) -> list[int]:
    return [int(event.target_id) for event in
            _events(participation, _COMPLETED).order_by(AuditEvent.id)]


def completed_pack(participation: Participation, number: int) -> dict | None:
    event = _events(participation, _COMPLETED).filter_by(target_id=str(number)).first()
    return event.detail if event else None


def opened(participation: Participation, number: int, *, compare: bool) -> None:
    """Only the first successful opening of each view is needed for research."""
    operation = 'explore.pack_results' if compare else 'explore.pack_review'
    Participation.query.filter_by(id=participation.id).with_for_update().one()
    if not _events(participation, operation).filter_by(target_id=str(number)).with_for_update().first():
        _record(participation, operation, number)
    db.session.commit()


def review(rows: list[dict], corrected: dict, *, counts: dict | None) -> dict:
    """Personal only while voting. Comparisons use pre-publication reporting rules."""
    texts = with_latest({row['tid']: readable_original(row['txt']) for row in rows}, corrected)
    floor = max(EXPLORE_PACK_MIN_VOTERS, reporting_rules.min_total())
    answers = []
    for row in rows:
        tid = row['tid']
        answer = {'text': texts[tid], 'choice': POLIS_CHOICES[row['vote']]}
        if counts is not None and not row['is_meta']:
            answer['tally'] = reporting_rules.tally(
                counts.get(tid, {}), exact_counts=True, banded=True, floor=floor,
            )
        answers.append(answer)
    result = {'answers': answers}
    if counts is not None:
        result['floor'] = floor
    return result
