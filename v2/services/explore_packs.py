"""Explore checkpoints (#505). The answers and their order stay in Polis.

A pack is a range (offset, size) in the order of a person's first answers. That order never
changes: publishing or hiding a statement, or changing an answer, moves nothing in it.

Settings > Beta (services.beta_features) can show the results of each pack while Explore
runs. Opening them fixes the answers in that pack. The lock is the record of the opening,
so it holds on every device and needs no list of the statements someone answered.
"""

from db import AuditEvent, CommandReceipt, Participation, db
from services import reporting_rules
from services.arguments_version import phase_in_log
from services.featured_correction import readable_original, with_latest
from services.vote_choices import POLIS_CHOICES

EXPLORE_PACK_SIZE = 10
_COMPLETED = 'explore.pack_completed'
_RESULTS = 'explore.pack_results'
# In the consultation's JSON settings, next to Explore's other ones (new_stmt_*).
_BETA_KEY = 'explore_pack_results'


class AnswerLocked(RuntimeError):
    """The participant opened the results of the pack this answer is in."""


def shows_pack_results(conversation) -> bool:
    return (conversation.argument_vote_data or {}).get(_BETA_KEY) is True


def without_pack_results(settings: dict | None) -> dict:
    return {key: value for key, value in (settings or {}).items() if key != _BETA_KEY}


def set_shows_pack_results(conversation, enabled: bool) -> None:
    settings = without_pack_results(conversation.argument_vote_data)
    conversation.argument_vote_data = {**settings, _BETA_KEY: True} if enabled else settings


def explore_started(conversation) -> bool:
    """Whether Explore is running or ever ran in this round."""
    return bool(
        conversation.closed_at is not None or conversation.phase_submission
        or conversation.phase_personal_results or conversation.phase_argument_mapping
        or conversation.phase_cleanup or conversation.phase_informed_voting
        or conversation.phase_public_results
    ) or phase_in_log(conversation, 'submission')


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
    The caller locks the participation before reading the upstream votes.
    """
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


def pause(participation: Participation, *, answered: int, remaining: int) -> dict | None:
    """The pack this person has just finished, until their next answer.

    Worked out from the stored pack, so a reload or another device pauses at the same point.
    """
    last = _events(participation, _COMPLETED).order_by(AuditEvent.id.desc()).first()
    if last is None or last.detail['offset'] + last.detail['size'] != answered:
        return None
    return {
        'number': int(last.target_id), 'size': last.detail['size'],
        'next': min(remaining, EXPLORE_PACK_SIZE),
        'locked': int(last.target_id) in _locked_numbers(participation),
    }


def _current(events, for_update: bool):
    # A locking read sees past the snapshot this transaction took before it waited for the
    # participation row; a plain one would miss what the other request has just recorded.
    return events.with_for_update() if for_update else events


def _locked_numbers(participation: Participation, *, for_update: bool = False) -> set[int]:
    return {int(event.target_id) for event in
            _current(_events(participation, _RESULTS), for_update) if event.detail.get('locked')}


def locked_statement_ids(
    participation: Participation, read_order, *, for_update: bool = False,
) -> set[int] | None:
    """The statements whose answer is fixed. ``read_order`` reads the person's statements in
    the order of their first answers; None when it is needed and cannot be read."""
    numbers = _locked_numbers(participation, for_update=for_update)
    if not numbers:
        return set()
    ranges = [event.detail for event in _current(_events(participation, _COMPLETED), for_update)
              if int(event.target_id) in numbers]
    order = read_order()
    if order is None or len(order) < max(pack['offset'] + pack['size'] for pack in ranges):
        return None
    return {tid for pack in ranges
            for tid in order[pack['offset']:pack['offset'] + pack['size']]}


def lock(participation: Participation, number: int) -> None:
    """Record that the results were opened during Explore. The caller holds the row lock."""
    if number not in _locked_numbers(participation, for_update=True):
        _record(participation, _RESULTS, number, locked=True)
    db.session.commit()


def opened(participation: Participation, number: int, *, compare: bool) -> None:
    """Only the first successful opening of each view is needed for research."""
    operation = _RESULTS if compare else 'explore.pack_review'
    Participation.query.filter_by(id=participation.id).with_for_update().one()
    if not _events(participation, operation).filter_by(target_id=str(number)).with_for_update().first():
        _record(participation, operation, number)
    db.session.commit()


def review(rows: list[dict], corrected: dict, *, counts: dict | None) -> dict:
    """Personal only, unless ``counts`` is given. Comparisons use pre-publication reporting rules."""
    texts = with_latest({row['tid']: readable_original(row['txt']) for row in rows}, corrected)
    floor = reporting_rules.min_total()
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
