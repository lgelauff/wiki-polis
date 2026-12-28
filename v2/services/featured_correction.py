"""Spelling and grammar corrections for approved statements (#600, #757).

The app's wording follows the latest revision. Neither voting round is edited.
The informed vote keeps its own statement ids even if its seed text is now older.
"""
import html
import logging
from collections import Counter, defaultdict
from collections.abc import Callable
from typing import NamedTuple

from db import FeaturedStatement, StatementRevision
from services.featured_visibility import verified_approved
from services.text_rules import clean_text


class CorrectionClosed(RuntimeError):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class CorrectionNoOriginal(RuntimeError):
    """The statement's round-1 text could not be read, so the first correction would have
    nothing to keep as the original."""


class CorrectionDuplicate(RuntimeError):
    """The wording would collide with another statement in this consultation."""


def match_key(text: str | None) -> str:
    """Case- and space-insensitive key by which statements are matched across the
    rounds (round 6 is seeded and re-synced by it)."""
    return (text or '').strip().casefold()


class Correction(NamedTuple):
    original: str   # the round-1 text, before the first correction
    latest: str     # the text after the latest correction


def corrections(session, conversation_id: int) -> dict[int, Correction]:
    """Every corrected statement of a consultation, featured or not, by statement id."""
    rows = session.query(StatementRevision).filter_by(
        conversation_id=conversation_id,
    ).order_by(StatementRevision.id).all()
    found: dict[int, Correction] = {}
    for row in rows:
        first = found.get(row.polis_statement_id)
        found[row.polis_statement_id] = Correction(
            first.original if first else row.old_text, row.new_text,
        )
    return {tid: found_ for tid, found_ in found.items() if found_.original != found_.latest}


def readable_original(text: str | None) -> str:
    """Round-1 text as participants read it: seeds stored HTML-escaped before #616 are
    unescaped, so an entity is not kept as the original wording."""
    text = clean_text(text)
    return clean_text(html.unescape(text)) if html.unescape(text) != text else text


def with_latest(texts: dict[int, str], corrected: dict[int, Correction]) -> dict[int, str]:
    """Replace only texts the reader may already see. Never add a hidden statement."""
    return {tid: corrected[tid].latest if tid in corrected else text
            for tid, text in texts.items()}


def approved_texts(rows) -> dict[int, str]:
    """Only the stats service knows the moderation status. Never trust a fallback."""
    if not isinstance(rows, tuple) or len(rows) != 3:
        raise CorrectionNoOriginal()
    return {int(row['tid']): readable_original(row.get('txt') or row.get('text'))
            for row in verified_approved(rows)}


def correct_statement(
    *, conversation, statement_id: int, selection: FeaturedStatement | None, text: str,
    actor_participant_id, session, audit: Callable[[], None], approved: dict[int, str],
) -> bool:
    """Append one revision under the conversation lock. False means no change."""
    if statement_id not in approved:
        raise CorrectionClosed('not_approved')
    original = approved[statement_id]
    if not original:
        raise CorrectionNoOriginal()
    # A locking read sees the latest committed wording even when the session took
    # a repeatable-read snapshot before acquiring the conversation lock.
    revisions = session.query(StatementRevision).filter_by(
        conversation_id=conversation.id,
    ).order_by(StatementRevision.id).with_for_update().all()
    current = next((row.new_text for row in reversed(revisions)
                    if row.polis_statement_id == statement_id), original)
    if text == current:
        return False

    # A subsequent selection must not give two statements the same informed seed.
    others = session.query(FeaturedStatement).filter(
        FeaturedStatement.conversation_id == conversation.id,
        FeaturedStatement.polis_statement_id != statement_id,
    ).all()
    taken = {match_key(other) for tid, other in approved.items() if tid != statement_id}
    taken.update(match_key(row.statement_text) for row in others)
    # An earlier wording may still identify a live or previously hidden seed.
    for tid, wordings in _wording_history(revisions).items():
        if tid != statement_id:
            taken.update(wordings)
    if match_key(text) in taken:
        raise CorrectionDuplicate()
    session.add(StatementRevision(
        conversation_id=conversation.id, polis_statement_id=statement_id,
        old_text=current, new_text=text, actor_participant_id=actor_participant_id,
    ))
    if selection is not None:
        selection.statement_text = text
    # Audit writes have their own transaction and can roll it back.
    session.commit()
    audit()
    return True


def _wording_history(revisions) -> dict[int, set[str]]:
    history = defaultdict(set)
    for row in revisions:
        history[row.polis_statement_id].update((match_key(row.old_text), match_key(row.new_text)))
    return history


def informed_seed_keys(session, conversation_id: int, featured, rows) -> dict[str, FeaturedStatement]:
    """Find each selection's existing seed across edits, including after re-selection.

    A known round-6 id wins. When a selection was removed, its local id mapping is
    gone but all its wordings survive. Match a unique old wording or stop if the
    match is ambiguous. Never silently move responses between statements.
    """
    seed_keys = {row['tid']: match_key(row['txt']) for bucket in rows for row in bucket}
    seed_counts = Counter(seed_keys.values())
    history = _wording_history(
        session.query(StatementRevision).filter_by(conversation_id=conversation_id),
    )
    reserved = defaultdict(set)
    for tid, wordings in history.items():
        for text in wordings:
            reserved[text].add(tid)
    matched = {}
    for item in featured:
        key = match_key(item.statement_text)
        if not key:
            continue
        if item.phase6_polis_statement_id in seed_keys:
            key = seed_keys[item.phase6_polis_statement_id]
        elif item.polis_statement_id in history:
            candidates = history[item.polis_statement_id] & seed_counts.keys()
            if len(candidates) > 1:
                raise CorrectionDuplicate()
            if candidates:
                key = candidates.pop()
        # A text-keyed lookup would otherwise assign the last seed's id to the
        # corrected row, even when a different seed carries the existing votes.
        if key in reserved and (reserved[key] != {item.polis_statement_id} or seed_counts[key] > 1):
            raise CorrectionDuplicate()
        if key in matched:
            if item.polis_statement_id in history or matched[key].polis_statement_id in history:
                raise CorrectionDuplicate()
            # Preserve the existing handling of duplicate, uncorrected seeds.
            logging.getLogger(__name__).warning(
                'Round 6 re-sync: duplicates in featured statements for conversation %s',
                conversation_id,
            )
        matched[key] = item
    return matched
