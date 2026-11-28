"""Participant join command shared by HTML and JSON adapters."""

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy.exc import IntegrityError

import i18n
from db import ACCOUNT_KIND_VOUCHER, Conversation, Participant, Participation, db
from services.access import is_demo_conversation

PSEUDONYM_RE = re.compile(r'^[a-z]{2,20}-[a-z]{2,20}$')

# The message the join page shows next to the consent tick (#341, #517): accept-consent for a
# Wikimedia account, and for a code (voucher) account, which has no Wikimedia username, the
# variant without the username clause (#454b).
CONSENT_MESSAGE_KEY = 'accept-consent'
CONSENT_MESSAGE_KEY_VOUCHER = 'accept-consent-voucher'


def consent_message_key(participant: Participant) -> str:
    """The consent message this participant's account kind is shown on the join page.

    Chosen on the server from the account, never from the request, so the recorded version
    names the text the participant actually ticked (#454b).
    """
    if participant.account_kind == ACCOUNT_KIND_VOUCHER:
        return CONSENT_MESSAGE_KEY_VOUCHER
    return CONSENT_MESSAGE_KEY

# The same consent without the Wikimedia-username clause, for a practice participant who
# has no Wikimedia account behind them: a guest, or a code account (#518).
GUEST_CONSENT_MESSAGE_KEY = 'accept-consent-guest'


def consent_version(key: str = CONSENT_MESSAGE_KEY) -> str:
    """'<key>@<first 8 hex of sha256 of the English text>' for the consent message.

    Stored with each join so a later change of wording can be told apart from the text a
    participant agreed to (#517). The English source is hashed whatever language was
    shown: translations follow it, and it is the one text the project controls.
    """
    text = i18n.resolve(key, i18n.SOURCE_LOCALE)
    return f'{key}@{hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]}'


class InvalidPseudonym(ValueError):
    """The requested pseudonym does not match the public contract."""


class PseudonymUnavailable(RuntimeError):
    """Another participant already owns the requested pseudonym."""


class JoinClosed(RuntimeError):
    """Joining has ended: no stage is left in which a new participant could take part.

    Joining then would only turn a public reader into a participant, and participants get
    the full report (exact counts, opinion groups; #233). An existing participation still
    replays.
    """


class ConsentRequired(ValueError):
    """The participant did not tick the join consent box (#341, #517)."""


class PracticeConsentRequired(RuntimeError):
    """A practice participation has not ticked the consent yet (#518).

    Practice conversations skip the join page, so the tick is asked in the conversation,
    once, before the first contribution; every contribution write is refused until then.
    """


class EligibilityDenied(RuntimeError):
    """The configured eligibility policy denied or could not verify the join."""

    def __init__(self, status: str, detail: dict):
        super().__init__(status)
        self.status = status
        self.detail = detail


@dataclass(frozen=True)
class JoinResult:
    participation: Participation
    created: bool


def join_conversation(
    *,
    conversation: Conversation,
    participant: Participant,
    pseudonym: str,
    notify_email: bool,
    notify_talk_page: bool,
    emailable: bool,
    check_eligibility: Callable[[Conversation, Participant], tuple[bool, str, dict]],
    joining_open: bool,
    consent: bool,
) -> JoinResult:
    """Create one participation, returning the existing row on safe replay.

    The participant/conversation unique constraint is the idempotency boundary.
    Pseudonyms remain globally unique and therefore produce a distinct conflict.
    ``consent`` is the join page's tick; it is required, so no caller can create a
    participation without it, and the new row records when it was given and to which
    wording (#517). A replay returns the existing row unchanged.
    """
    if consent is not True:
        raise ConsentRequired()
    existing = Participation.query.filter_by(
        participant_id=participant.id,
        conversation_id=conversation.id,
    ).first()
    if existing is not None:
        return JoinResult(participation=existing, created=False)
    if not joining_open:
        raise JoinClosed()

    pseudonym = pseudonym.strip()
    if PSEUDONYM_RE.fullmatch(pseudonym) is None:
        raise InvalidPseudonym(pseudonym)

    allowed, eligibility_status, eligibility_detail = check_eligibility(
        conversation, participant,
    )
    if not allowed:
        raise EligibilityDenied(eligibility_status, eligibility_detail)

    participation = Participation(
        participant_id=participant.id,
        conversation_id=conversation.id,
        pseudonym=pseudonym,
        notify_email=bool(notify_email and emailable),
        notify_talk_page=bool(notify_talk_page),
        eligibility_status=eligibility_status,
        eligibility_checked_at=(
            datetime.now(timezone.utc)
            if eligibility_status != 'not_required' else None
        ),
        eligibility_detail=eligibility_detail or None,
        consent_at=datetime.now(timezone.utc),
        consent_version=consent_version(consent_message_key(participant)),
    )
    db.session.add(participation)
    try:
        db.session.commit()
    except IntegrityError as exc:
        db.session.rollback()
        existing = Participation.query.filter_by(
            participant_id=participant.id,
            conversation_id=conversation.id,
        ).first()
        if existing is not None:
            return JoinResult(participation=existing, created=False)
        raise PseudonymUnavailable(pseudonym) from exc
    return JoinResult(participation=participation, created=True)


def practice_consent_key(participant: Participant) -> str:
    """The consent message a practice participant is shown, and recorded against (#518).

    The join page's text says Proto keeps a link to the participant's Wikimedia username,
    which is untrue for a practice guest or a code account, so they see the variant without
    that clause.
    """
    if participant.is_demo or participant.account_kind == ACCOUNT_KIND_VOUCHER:
        return GUEST_CONSENT_MESSAGE_KEY
    return CONSENT_MESSAGE_KEY


def practice_consent_needed(conversation: Conversation, participation: Participation | None) -> bool:
    """Whether this practice participation still has to tick the consent (#518)."""
    return (
        is_demo_conversation(conversation)
        and participation is not None
        and participation.consent_at is None
    )


def require_practice_consent(conversation: Conversation, participation: Participation | None) -> None:
    """Refuse a contribution from a practice participation without the tick (#518).

    Fails closed: in a practice conversation a contribution without a participation is
    refused too, so no write path can skip the tick by reaching here without one.
    Real conversations already require the tick to join; their rows from before #517 stay
    NULL and are not asked again here.
    """
    if not is_demo_conversation(conversation):
        return
    if participation is None or participation.consent_at is None:
        raise PracticeConsentRequired()


def record_practice_consent(
    *, conversation: Conversation, participation: Participation, consent: bool,
) -> bool:
    """Record the practice consent tick once; return whether this call recorded it.

    The version names the key actually shown (see practice_consent_key). A repeat keeps
    the first record, so the tick is asked, and stored, once per conversation.
    """
    if consent is not True:
        raise ConsentRequired()
    if not is_demo_conversation(conversation) or participation.consent_at is not None:
        return False
    participation.consent_at = datetime.now(timezone.utc)
    participation.consent_version = consent_version(
        practice_consent_key(participation.participant),
    )
    db.session.commit()
    return True
