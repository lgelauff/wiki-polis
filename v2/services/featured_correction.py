"""Correcting a typo in a featured statement between the voting rounds (#600).

Only the app's copy (``FeaturedStatement.statement_text``) changes; the round-1 text in
the voting service is never written. A correction is possible only while no voting round
is open and before the informed-vote round exists: once that round is seeded, its
statements are matched by text, so a later edit would break the match.
"""

from collections.abc import Callable

from db import FeaturedStatement, FeaturedStatementRevision

# Flags of the rounds in which participants vote or argue on the featured statements.
VOTING_FLAGS = ('phase_submission', 'phase_argument_mapping', 'phase_informed_voting')
# Featured selection and Cleanup: the phases between the rounds.
WINDOW_FLAGS = ('phase_personal_results', 'phase_cleanup')


class CorrectionClosed(RuntimeError):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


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
    session, audit: Callable[[], None],
) -> bool:
    """Store a correction; False when the text is unchanged. `conversation` must have
    been read under a row lock, so a phase change cannot slip in between check and write."""
    reason = closed_reason(conversation)
    if reason:
        raise CorrectionClosed(reason)
    current = selection.statement_text or ''
    if text == current:
        return False
    if selection.original_text is None:
        selection.original_text = current
    session.add(FeaturedStatementRevision(
        featured_statement_id=selection.id, old_text=current, new_text=text,
        actor_participant_id=actor_participant_id,
    ))
    selection.statement_text = text
    audit()
    session.commit()
    return True
