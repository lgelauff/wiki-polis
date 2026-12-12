"""An account that cannot receive wiki-mail (#579): the one note, and the pause.

Per person, across all their consultations (``reminder_mail_states``):

- First miss: the batch claims the note here, which writes and commits the person's
  row, and only then posts the note. The row is never removed and one person has one
  row, so a person gets this note once, ever: not again from another consultation, a
  rerun, an overlapping run, or after a post that failed or whose outcome nobody knows.
- A miss on a later day sets ``paused_at``. While it is set, the batch sends the person
  no wiki-mail at all. Clearing ``paused_at`` ends the pause; the row stays, so a later
  miss pauses again without a second note.
- The pause ends in one way only: the person presses "check again" on their own
  reminder settings page and a wiki answers that the account can receive wiki-mail
  (#580, services/reminder_mail_check.py, which calls ``resume``).

Nothing here posts, mails or asks a wiki; services/reminder_batch.py decides and the
sender acts. The row holds no username, no consultation and no message text, and
nothing in the application shows it to organizers or admins: only the person sees, on
their own settings page, whether their wiki-mail is paused.
"""

from datetime import datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from db import ReminderMailState, db


def state_of(participant_id: int) -> ReminderMailState | None:
    return ReminderMailState.query.filter_by(participant_id=participant_id).one_or_none()


def is_paused(participant_id: int) -> bool:
    """True while wiki-mail is paused for this person."""
    return db.session.query(
        ReminderMailState.query
        .filter(ReminderMailState.participant_id == participant_id,
                ReminderMailState.paused_at.isnot(None))
        .exists()
    ).scalar()


def claim_note(participant_id: int, wiki: str, now: datetime) -> ReminderMailState | None:
    """Take the person's one note, committed before anything is posted.

    None when the person already has a row: the note was claimed before, by any run.
    """
    state = ReminderMailState(participant_id=participant_id, note_claimed_at=now,
                              note_wiki=wiki)
    try:
        with db.session.begin_nested():
            db.session.add(state)
    except IntegrityError:
        return None
    db.session.commit()
    return state


def settle_note(state: ReminderMailState, status: str, reason: str | None) -> None:
    """How the post ended: sent, dry_run, or failed with its reason. Committed."""
    state.note_status = status
    state.note_reason = reason
    db.session.commit()


def pause(state: ReminderMailState, now: datetime) -> None:
    """Pause wiki-mail for the person from now on. Committed."""
    if state.paused_at is None:
        state.paused_at = now
    db.session.commit()


def resume(participant_id: int) -> bool:
    """End this person's pause; True when there was one. Committed.

    Only ``paused_at`` changes. The row and its note fields stay as they are, and a
    person without a row gets none: the row is what keeps the note to one, ever.
    """
    ended = (
        ReminderMailState.query
        .filter(ReminderMailState.participant_id == participant_id,
                ReminderMailState.paused_at.isnot(None))
        .update({'paused_at': None}, synchronize_session=False)
    )
    db.session.commit()
    return bool(ended)


def settle_stale_notes(now: datetime, older_than: timedelta) -> int:
    """A note claimed long ago with no outcome: the run died while posting it. It may
    be on the talk page, so it is recorded as outcome_unknown; it is never posted again
    either way, because the person's row stays."""
    settled = (
        ReminderMailState.query
        .filter(ReminderMailState.note_status.is_(None),
                ReminderMailState.note_claimed_at < now - older_than)
        .update({'note_status': 'failed', 'note_reason': 'outcome_unknown'},
                synchronize_session=False)
    )
    db.session.commit()
    return settled


def note_counts_on(participant_id: int, wiki: str, day_start: datetime) -> bool:
    """True when the person's note went, or may have gone, to this wiki's talk page on
    the UTC day that starts at ``day_start``: it is that day's talk-page message there."""
    may_be_there = sa.or_(
        ReminderMailState.note_status.is_(None),            # still being posted
        ReminderMailState.note_status.in_(('sent', 'dry_run')),
        ReminderMailState.note_reason == 'outcome_unknown',
    )
    return db.session.query(
        ReminderMailState.query
        .filter(ReminderMailState.participant_id == participant_id,
                ReminderMailState.note_wiki == wiki,
                ReminderMailState.note_claimed_at >= day_start,
                ReminderMailState.note_claimed_at < day_start + timedelta(days=1),
                may_be_there)
        .exists()
    ).scalar()
