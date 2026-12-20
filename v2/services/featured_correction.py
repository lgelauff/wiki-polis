"""Correcting a typo in a featured statement between the voting rounds (#600).

A correction belongs to the statement, not to its featured selection: it is stored in
``statement_revisions`` by conversation and statement id (owner, 2026-12-20), so removing
and re-selecting a featured statement keeps it, and any statement can be looked up as
corrected (``corrections``). The featured selection's cached text follows the latest
correction; the round-1 text in the voting service is never written. A correction is possible only while no voting round
is open and before the informed-vote round exists: once that round is seeded, its
statements are matched by text, so a later edit would break the match.
"""

import html
from collections.abc import Callable
from typing import NamedTuple

from db import FeaturedStatement, StatementRevision
from services.text_rules import clean_text

# Flags of the rounds in which participants vote or argue on the featured statements.
VOTING_FLAGS = ('phase_submission', 'phase_argument_mapping', 'phase_informed_voting')
# Featured selection and Cleanup: the phases between the rounds.
WINDOW_FLAGS = ('phase_personal_results', 'phase_cleanup')


class CorrectionClosed(RuntimeError):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class CorrectionNoOriginal(RuntimeError):
    """The statement's round-1 text could not be read, so the first correction would have
    nothing to keep as the original."""


class CorrectionDuplicate(RuntimeError):
    """The corrected text would equal another featured statement's: round 6 matches
    statements by text, so two equal texts would share one statement there."""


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


def closed_reason(conversation) -> str | None:
    """Why a correction is not possible now, or None while it is."""
    if conversation.closed_at is not None:
        return 'consultation_closed'
    if conversation.phase6_polis_conversation_id:
        return 'informed_round_started'
    if any(getattr(conversation, flag, False) for flag in VOTING_FLAGS):
        return 'voting_round_open'
    if not any(getattr(conversation, flag, False) for flag in WINDOW_FLAGS):
        return 'not_between_rounds'
    return None


def correct_featured_text(
    *, conversation, selection: FeaturedStatement, text: str, actor_participant_id,
    session, audit: Callable[[], None], live_text: Callable[[], str | None],
) -> bool:
    """Store a correction; False when the text is unchanged. `conversation` must have
    been read under a row lock, so a phase change cannot slip in between check and write.
    ``live_text`` reads the round-1 text from the voting service (None when it cannot);
    it is read for the first correction only, as the original to keep."""
    reason = closed_reason(conversation)
    if reason:
        raise CorrectionClosed(reason)
    tid = selection.polis_statement_id
    known = corrections(session, conversation.id).get(tid)
    current = known.latest if known else clean_text(selection.statement_text)
    # The cached text may carry what the form strips (trailing space, CRLF, NFD): a Save
    # without an edit is no correction.
    if text == current:
        return False
    others = session.query(FeaturedStatement.statement_text).filter(
        FeaturedStatement.conversation_id == selection.conversation_id,
        FeaturedStatement.id != selection.id,
    ).all()
    if any(match_key(other) == match_key(text) for (other,) in others):
        raise CorrectionDuplicate()
    if known is None:
        # The first correction keeps the round-1 text: the voting service's, as the cache
        # may be empty or HTML-escaped; the cache only when the service cannot be read.
        current = readable_original(live_text() or selection.statement_text)
        if not current:
            raise CorrectionNoOriginal()
        if text == current:
            return False
    session.add(StatementRevision(
        conversation_id=conversation.id, polis_statement_id=tid,
        old_text=current, new_text=text, actor_participant_id=actor_participant_id,
    ))
    selection.statement_text = text
    # The audit is written after the correction commits: it commits on its own and rolls
    # the session back when it fails, which must not take the correction with it.
    session.commit()
    audit()
    return True
