"""Participant join command shared by HTML and JSON adapters."""

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy.exc import IntegrityError

import i18n
from db import ACCOUNT_KIND_VOUCHER, Conversation, Participant, Participation, db
from services import reminder_settings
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


class PseudonymSuggestionsUnavailable(RuntimeError):
    """The generator did not find enough free names within its try limit (#560).

    Carries counts only: no name, used or free, belongs in a log line or an answer.
    """

    def __init__(self, *, wanted: int, found: int, tried: int):
        super().__init__(f'{found} of {wanted} free pseudonyms after {tried} tries')
        self.wanted = wanted
        self.found = found
        self.tried = tried


class JoinClosed(RuntimeError):
    """Joining has ended: no stage is left in which a new participant could take part.

    Joining then would only turn a public reader into a participant, and participants get
    the full report (exact counts, opinion groups; #233). An existing participation still
    replays.
    """


class ConsentRequired(ValueError):
    """The participant did not tick the join consent box (#341, #517)."""


class PracticeConsentRequired(RuntimeError):
    """A participation has no consent record yet (#518, Q73).

    Practice conversations skip the join page, and rows from before #517 were made
    without the tick, so the tick is asked in the conversation, once, before the next
    contribution; every contribution write is refused until then.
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
    wording (#517). A replay returns the existing row unchanged, except that a row with
    no consent record yet (joined before #517) records this tick, as the in-conversation
    tick would (record_practice_consent); a recorded consent is never overwritten.
    """
    if consent is not True:
        raise ConsentRequired()
    existing = Participation.query.filter_by(
        participant_id=participant.id,
        conversation_id=conversation.id,
    ).first()
    if existing is not None:
        if existing.consent_at is None:
            existing.consent_at = datetime.now(timezone.utc)
            existing.consent_version = consent_version(consent_message_key(participant))
            db.session.commit()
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
        consent_at=datetime.now(timezone.utc),
        consent_version=consent_version(consent_message_key(participant)),
    )
    db.session.add(participation)
    # The two ticks become the person's reminder choices (#576 part b): a ticked channel
    # is on for the message types the join screen covers (not "unanswered items", #602),
    # and they change it later on their reminder settings page. Wiki-mail only when the account can receive it; an access-code or practice
    # account has no ticks at all.
    channels = []
    if reminder_settings.can_get_reminders(participant):
        if notify_email and emailable:
            channels.append('email')
        if notify_talk_page:
            channels.append('talk')
    try:
        db.session.flush()
        reminder_settings.opt_in(participation, channels)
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

    The join page's choice by account kind (consent_message_key): accept-consent for a
    Wikimedia account, accept-consent-voucher for a code account. A practice guest has no
    Wikimedia username either, so it gets the code-account text, without that clause.
    """
    if participant.is_demo:
        return CONSENT_MESSAGE_KEY_VOUCHER
    return consent_message_key(participant)


def practice_consent_needed(conversation: Conversation, participation: Participation | None) -> bool:
    """Whether this participation still has to tick the consent (#518).

    True for any participation without a consent record: a practice auto-join, and a row
    from before #517 in a real conversation, including one carried over when a practice
    conversation became real. Those people consented under the earlier flow and what they
    contributed stands; they are asked anew once, before their next contribution (Q73).
    """
    return participation is not None and participation.consent_at is None


def require_practice_consent(conversation: Conversation, participation: Participation | None) -> None:
    """Refuse a contribution from a participation without a consent record (#518, Q73).

    In a real conversation the join page records the tick, so only rows from before #517
    (or carried over from practice) reach the refusal; they are asked anew once.
    Fails closed in practice: there a contribution without a participation is refused
    too, so no write path can skip the tick by reaching here without one.
    """
    if participation is None:
        if is_demo_conversation(conversation):
            raise PracticeConsentRequired()
        return
    if participation.consent_at is None:
        raise PracticeConsentRequired()


def record_practice_consent(
    *, conversation: Conversation, participation: Participation, consent: bool,
) -> bool:
    """Record the in-conversation consent tick once; return whether this call recorded it.

    The version names the key actually shown (see practice_consent_key). A repeat keeps
    the first record, so the tick is asked, and stored, once per conversation.
    """
    if consent is not True:
        raise ConsentRequired()
    if participation.consent_at is not None:
        return False
    participation.consent_at = datetime.now(timezone.utc)
    participation.consent_version = consent_version(
        practice_consent_key(participation.participant),
    )
    db.session.commit()
    return True
