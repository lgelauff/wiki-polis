"""Identity-reveal timeline and irreversible participant command."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from db import Conversation, Participation, db

REVEAL_COOLDOWN_DAYS = 30
REVEAL_WINDOW_DAYS = 30


class RevealUnavailable(RuntimeError):
    """The requested reveal cannot be performed in the current timeline state."""

    def __init__(self, state: str):
        super().__init__(state)
        self.state = state


@dataclass(frozen=True)
class RevealResult:
    participation: Participation
    created: bool


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def mark_participation_ended(conversation: Conversation, *, now: datetime | None = None) -> None:
    """Record the moment participation ended: username linking opens then (#770, owner D1).

    Set once, the first time a consultation reaches its Report phase (or is published
    without one). Never set on a consultation published before this rule: it keeps its
    old timeline.
    """
    if conversation.linking_opens_at is None and conversation.closed_at is None:
        conversation.linking_opens_at = now or datetime.now(timezone.utc)


def _days_until(target: datetime, current: datetime) -> int:
    delta = target - current
    return max(0, delta.days + (1 if (delta.seconds or delta.microseconds) else 0))


def build_reveal_context(
    conversation: Conversation,
    participation: Participation | None,
    *,
    now: datetime | None = None,
) -> dict | None:
    """Return the canonical reveal timeline, or None while participation runs.

    Two kinds (owner D1, 2026-12-22):

    - ``fromParticipationEnd``: linking opens when participation ends and closes
      ``REVEAL_WINDOW_DAYS`` after publication. Before publication there is no closing date.
    - ``waitAfterPublication``: consultations published before that rule. Linking opens
      ``REVEAL_COOLDOWN_DAYS`` after publication and stays open ``REVEAL_WINDOW_DAYS``.
    """
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    closed = _aware(conversation.closed_at) if conversation.closed_at else None
    revealed = bool(participation and participation.public_username)

    if conversation.linking_opens_at is not None:
        kind = 'fromParticipationEnd'
        opens_at = _aware(conversation.linking_opens_at)
        closes_at = closed + timedelta(days=REVEAL_WINDOW_DAYS) if closed else None
        cooldown_days = 0
    elif closed is not None:
        kind = 'waitAfterPublication'
        opens_at = closed + timedelta(days=REVEAL_COOLDOWN_DAYS)
        closes_at = opens_at + timedelta(days=REVEAL_WINDOW_DAYS)
        cooldown_days = REVEAL_COOLDOWN_DAYS
    else:
        return None

    if revealed:
        state = 'revealed'
    elif closes_at is not None and current >= closes_at:
        state = 'expired'
    elif current >= opens_at:
        state = 'open'
    else:
        state = 'pending'

    target = opens_at if state == 'pending' else closes_at if state == 'open' else None
    return {
        'kind': kind,
        'closed_at': closed,
        'opens_at': opens_at,
        'closes_at': closes_at,
        'state': state,
        # None: open with no closing date yet (not published).
        'days_left': (
            _days_until(target, current) if target is not None
            else None if state == 'open' else 0
        ),
        'countdown_target_iso': target.isoformat() if target else None,
        'cooldown_days': cooldown_days,
        'window_days': REVEAL_WINDOW_DAYS,
    }


def reveal_identity(
    *,
    conversation: Conversation,
    participation: Participation,
    wikimedia_username: str,
    now: datetime | None = None,
) -> RevealResult:
    """Permanently publish the participant's identity, safely replaying success."""
    locked = (
        Participation.query
        .filter_by(id=participation.id)
        .with_for_update()
        .one()
    )
    if locked.public_username is not None:
        return RevealResult(participation=locked, created=False)

    timeline = build_reveal_context(conversation, locked, now=now)
    state = timeline['state'] if timeline else 'not_closed'
    if state != 'open':
        raise RevealUnavailable(state)

    locked.public_username = wikimedia_username
    locked.revealed_at = now or datetime.now(timezone.utc)
    db.session.commit()
    return RevealResult(participation=locked, created=True)
