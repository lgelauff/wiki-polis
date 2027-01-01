"""Shared access decisions for participant-facing conversation APIs.

The provider answers whether an authenticated account is admitted.  This module
keeps that answer separate from the viewer relationship used by API refusals so
an unknown provider result cannot be mistaken for a known refusal.

Providers: ``invite_only`` (the invitation list, by Wikimedia user id), ``voucher``
(a redeemed access code, or an invitation of someone who joined), and ``wiki_based``
(#406 part b: an invitation, or the account's stored canivote verdict for the
consultation's policy).
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Literal

from flask import current_app

from db import ACCOUNT_KIND_VOUCHER, AdminRole, ConversationInvite, VoucherBatch, VoucherCode
from services import MW_USER_AGENT
from services.eligibility import check_eligibility


AccessState = Literal['authorised', 'refused', 'unknown']
Certainty = Literal['known', 'temporary', 'inconclusive']
ViewerState = Literal['logged_out', 'refused', 'access_lost']
GatingType = Literal['invite_only', 'voucher', 'wiki_based']

GATING_TYPES = ('invite_only', 'voucher', 'wiki_based')


@dataclass(frozen=True)
class AccessAnswer:
    """The provider result for one authenticated account."""

    state: AccessState
    reason: str | None = None
    certainty: Certainty = 'known'

    def __post_init__(self) -> None:
        if self.state in {'authorised', 'refused'} and self.certainty != 'known':
            raise ValueError('known access states must have known certainty')
        if self.state == 'unknown' and self.certainty not in {
            'temporary', 'inconclusive',
        }:
            raise ValueError('unknown access must be temporary or inconclusive')
        if self.state == 'authorised' and self.reason is not None:
            raise ValueError('authorised access cannot have a refusal reason')
        if self.state in {'refused', 'unknown'} and not self.reason:
            raise ValueError('refused and unknown access require a reason key')


@dataclass(frozen=True)
class AccessDecision:
    """The shared check result, including the three refusal viewer states."""

    allowed: bool
    viewer: ViewerState | None
    answer: AccessAnswer | None
    gating_type: str | None
    certainty: Certainty = 'known'
    reason: str | None = None

    def __post_init__(self) -> None:
        if self.allowed and self.viewer is not None:
            raise ValueError('an allowed decision has no refusal viewer state')
        if self.answer is not None:
            if self.certainty != self.answer.certainty:
                raise ValueError('decision certainty must match its answer')
            if self.reason != self.answer.reason:
                raise ValueError('decision reason must match its answer')
        if not self.allowed and self.viewer is None:
            raise ValueError('a denied decision requires a viewer state')


# A provider is called as ``provider(conversation, participant, participation=...,
# live_check=...)``; providers that do not need the keywords ignore them.
AccessProvider = Callable[..., AccessAnswer]


class AccessRequired(RuntimeError):
    """Raised by the shared check when a request has no current access."""

    def __init__(self, conversation, decision: AccessDecision):
        super().__init__('access to this consultation is required')
        self.conversation = conversation
        self.decision = decision

    def details(self) -> dict:
        """Return the stable refusal payload shared by every API endpoint.

        ``loginOptions`` and ``sharedResults`` are deliberately explicit
        projections for the login prompt and results-only surface. This lane
        owns the shared gate, not those surfaces, so it returns empty lists
        until their links can be populated by the visibility/results work.
        """
        return {
            'slug': self.conversation.slug,
            'title': self.conversation.title,
            'gatingType': self.decision.gating_type,
            'viewer': self.decision.viewer,
            'certainty': self.decision.certainty,
            'reason': self.decision.reason,
            'loginOptions': [],
            'sharedResults': [],
        }


def is_demo_conversation(conversation) -> bool:
    """Demo remains a separate kind of process, outside the gating settings."""
    return conversation.access_policy == 'demo'


def is_gated_conversation(conversation) -> bool:
    """Read the new setting, with compatibility for pre-migration rows/tests."""
    return bool(
        getattr(conversation, 'gated', False)
        or getattr(conversation, 'gating_type', None)
        or conversation.access_policy == 'invite_only'
    ) and not is_demo_conversation(conversation)


def conversation_gating_type(conversation) -> str | None:
    value = getattr(conversation, 'gating_type', None)
    if value:
        return value
    if conversation.access_policy == 'invite_only':
        return 'invite_only'
    return None


def lost_access(conversation, participation) -> bool:
    """Whether someone who joined is now refused by the consultation's access rule: the
    "joined, access lost" state, in which they can only read (#405 part c).

    For the reminder batch (Q70): answered from what Proto has stored, so nobody's
    username is sent to canivote for a reminder. Only a known refusal counts, as
    everywhere: "could not confirm" is never lost access.
    """
    if not is_gated_conversation(conversation):
        return False
    decision = check_access(conversation, participation.participant,
                            participation=participation, stored_only=True)
    return decision.viewer == 'access_lost' and decision.certainty == 'known'


def _is_invited(conversation, participant) -> bool:
    if participant.mw_user_id is None:
        return False
    return ConversationInvite.query.filter(
        ConversationInvite.conversation_id == conversation.id,
        ConversationInvite.mw_user_id == participant.mw_user_id,
    ).first() is not None


def _invitation_admits(conversation, participant, *, participation,
                       participation_ended: bool) -> bool:
    """Whether an invitation admits this account (owner Q135, 2026-12-09).

    Participants respond only in Explore (submission), Arguments (argument_mapping) and
    the informed vote (informed_voting). Participation has ended once the current stage
    is past the last of those in the consultation's route (default_7: informed_voting;
    no_informed_vote: argument_mapping; short_results: submission), or once it is closed;
    the caller says which (``participation_ended``). From then on an invitation admits only
    an account that joined: someone who never joined has nothing left to take part in.
    """
    if participation_ended and participation is None:
        return False
    return _is_invited(conversation, participant)


def answer_invite_only(conversation, participant, *, participation=None,
                       participation_ended: bool = False, **_context) -> AccessAnswer:
    """Resolve invite-only access by the stable Wikimedia user id, or a role on it.

    The consultation's own moderators and organizers (an AdminRole on it; a site admin
    without one is not) are admitted at every stage without an invitation: they can always
    take part if they want to (owner, 2026-12-09).

    Once participation has ended, an invitation no longer admits someone who never
    joined (Q135): they are refused like anyone not on the list.
    """
    if _holds_role(conversation, participant):
        return AccessAnswer('authorised')
    if _invitation_admits(conversation, participant, participation=participation,
                          participation_ended=participation_ended):
        return AccessAnswer('authorised')
    return AccessAnswer(
        'refused',
        reason='access-invite-required',
    )


def _holds_role(conversation, participant) -> bool:
    """A moderator or organizer role on this consultation; no site-admin shortcut."""
    return AdminRole.query.filter(
        AdminRole.participant_id == participant.id,
        AdminRole.conversation_id == conversation.id,
    ).first() is not None


def answer_wiki_based(conversation, participant, *, participation=None,
                      live_check: bool = False,
                      participation_ended: bool = False,
                      stored_only: bool = False) -> AccessAnswer:
    """Wiki-based provider (#406 part b): an invitation, or the canivote verdict.

    In order:

    - no policy on the consultation: unknown, inconclusive;
    - an access-code (voucher) or practice account, or one with no Wikimedia username:
      refused, never sent to canivote;
    - an account invited to this consultation (by user id): admitted, never sent to
      canivote ("either one is enough"); once participation has ended, only if it joined
      (owner Q135): a never-joined invitee is then answered like anyone else, below;
    - once participation has ended (``participation_ended``: past the last participation
      phase, or closed; the same moment as Q135), its own moderators and organizers (an
      AdminRole on this consultation; a site admin without one is not): admitted without a
      verdict, like the people who joined (owner S3, moved from close to this moment by
      Q141); someone who never joined is refused from then on, whatever their stored
      verdict, and is no longer sent to canivote (owner Q131, Q141);
    - otherwise the account's verdict from ``services.eligibility``: stored and reused
      (eligible until the next UTC day, a refusal for an hour).

    Who is sent to canivote: only someone who has joined (``participation``), or who is
    on the entry page, asks for pseudonyms or joins (``live_check``, set by those
    handlers). Every other read (About, results, moderation log) answers from a fresh
    stored verdict only, and "could not confirm" when there is none, so opening a page
    never sends a non-participant's username (#406: "only participants and people
    trying to join").

    For someone who has joined, a failed or not-yet-due re-check keeps their last
    verdict (owner, 2026-12-02, answer 3) for at most 7 days after its last successful
    check (R13); with no verdict, or past that, they are not admitted ("could not
    confirm").

    A read that may not ask and finds no stored verdict answers ``access-not-checked-yet``
    (unknown, temporary), so the refusal page can point to the entry page. A server with
    no canivote address answers from the stored verdicts the same way (joined people keep
    their last one) and logs the missing address once. A closed consultation never
    asks (R11): it answers from the stored verdicts the same way. So does a caller that
    sets ``stored_only`` (the reminder batch): it never asks, for anyone.

    When no call to canivote can happen for this account at all (no canivote address, a
    closed consultation, or participation has ended and the account never joined) and the
    stored verdicts admit or refuse nobody, the answer is ``access-check-not-running``
    (unknown, temporary) on every read, the entry page included: there is nothing to wait
    for and no page where the check would run, so the refusal says so and offers neither
    the entry page nor Try again. A stored indeterminate verdict still answers
    ``access-could-not-confirm``.
    """
    policy_id = (getattr(conversation, 'eligibility_event_id', None) or '').strip()
    if not policy_id:
        return AccessAnswer(
            'unknown', reason='access-policy-not-configured', certainty='inconclusive',
        )
    if (getattr(participant, 'account_kind', None) == ACCOUNT_KIND_VOUCHER
            or getattr(participant, 'is_demo', False)
            or not getattr(participant, 'mw_username', None)):
        return AccessAnswer('refused', reason='access-wiki-ineligible')
    if _invitation_admits(conversation, participant, participation=participation,
                          participation_ended=participation_ended):
        return AccessAnswer('authorised')
    closed = getattr(conversation, 'closed_at', None) is not None
    # Q141 (owner, 2026-12-09): one moment for "only who joined, plus the staff": the end of
    # the last participation phase (which includes close), as for invitations (Q135).
    ended = participation_ended or closed
    if ended and _holds_role(conversation, participant):
        return AccessAnswer('authorised')

    base_url = (current_app.config.get('ACCOUNT_ELIGIBILITY_URL') or '').strip()
    joined = participation is not None
    may_ask = joined or live_check
    # Once participation has ended nobody new can be admitted, so a never-joined account is
    # not sent to canivote either (Q141).
    shut_out = ended and not joined
    if not base_url:
        _log_missing_checker_once()
    # R11 (owner, 2026-12-08): once the consultation is closed (``closed_at`` set, the
    # permanent close), nobody is sent to canivote any more: former participants opening
    # results or About are answered from their last stored verdict.
    decision = check_eligibility(
        participant, policy_id, base_url=base_url, user_agent=MW_USER_AGENT,
        keep_last=joined, conversation_id=getattr(conversation, 'id', None),
        ask=(may_ask and bool(base_url) and not closed and not shut_out
             and not stored_only),
        # R13's 7-day cap is for re-checks that fail; after close nothing is re-checked.
        cap_kept=not closed,
        # Q131/Q141 (owner, 2026-12-09): once participation has ended only the people who
        # joined (and the staff, above) get in; a same-day passing verdict from the entry
        # page admits nobody else.
        admit_fresh=not shut_out,
    )
    if decision.status == 'eligible':
        return AccessAnswer('authorised')
    if decision.status == 'ineligible':
        return AccessAnswer('refused', reason='access-wiki-ineligible')
    # 'unavailable' covers a failed call, an indeterminate verdict, and a read that may not
    # ask; the stored verdict tells them apart ("could not measure a rule" is not temporary).
    indeterminate = decision.detail.get('policy') is not None
    if not indeterminate and (not base_url or closed or shut_out):
        # No check can run for this account, here or on the entry page: say that, not
        # "not checked yet" or "did not answer just now" (S2, S10).
        return AccessAnswer(
            'unknown', reason='access-check-not-running', certainty='temporary',
        )
    if not indeterminate and not may_ask:
        # Nobody has asked for this account yet, and this read may not: the entry page,
        # where the check runs, is the way on (#406 part b; never a live check here).
        return AccessAnswer(
            'unknown', reason='access-not-checked-yet', certainty='temporary',
        )
    return AccessAnswer(
        'unknown', reason='access-could-not-confirm',
        certainty='inconclusive' if indeterminate else 'temporary',
    )


_MISSING_CHECKER_LOGGED = 'access_missing_checker_logged'


def _log_missing_checker_once() -> None:
    """Say once per process that wiki-based access has no canivote address."""
    if current_app.extensions.get(_MISSING_CHECKER_LOGGED):
        return
    current_app.extensions[_MISSING_CHECKER_LOGGED] = True
    current_app.logger.error(
        'ACCOUNT_ELIGIBILITY_URL is not set: wiki-based access answers from stored '
        'verdicts only',
    )


def _is_code_account(conversation, participant) -> bool:
    """Whether this is a voucher account of this very consultation."""
    return (participant is not None
            and getattr(participant, 'account_kind', None) == ACCOUNT_KIND_VOUCHER
            and participant.conversation_id == conversation.id)


def answer_voucher(conversation, participant, *, participation=None,
                   **_context) -> AccessAnswer:
    """Voucher provider (#368): admits the one account that redeemed a voucher
    for this conversation, unless the organizer has revoked it.

    Fails closed: an account is admitted only through a redeemed code row of
    this conversation that points at it, never merely for being a voucher
    account scoped here.

    A Wikimedia account is admitted only when it has joined and is on the invitation list:
    it joined before access codes were asked for (#556). An invitation of someone who
    never joined admits nobody here.
    """
    if not _is_code_account(conversation, participant):
        if (participant is not None and participation is not None
                and _is_invited(conversation, participant)):
            return AccessAnswer('authorised')
        return AccessAnswer('refused', reason='access-voucher-needed')

    voucher = (
        VoucherCode.query
        .join(VoucherBatch, VoucherCode.batch_id == VoucherBatch.id)
        .filter(
            VoucherCode.participant_id == participant.id,
            VoucherBatch.conversation_id == conversation.id,
        )
        .first()
    )
    if voucher is not None and voucher.status == 'revoked':
        return AccessAnswer('refused', reason='access-voucher-revoked')
    if voucher is None or voucher.status != 'redeemed':
        return AccessAnswer('refused', reason='access-voucher-needed')
    return AccessAnswer('authorised')


# The shared check and refusal/viewer mapping stay provider-neutral; each gating
# type has its provider here.
DEFAULT_PROVIDERS: Mapping[str, AccessProvider] = {
    'invite_only': answer_invite_only,
    'voucher': answer_voucher,
    'wiki_based': answer_wiki_based,
}


def check_access(
    conversation,
    participant,
    *,
    demo_session: bool = False,
    demo_conversation_id: int | None = None,
    participation=None,
    providers: Mapping[str, AccessProvider] | None = None,
    live_check: bool = False,
    participation_ended: bool | None = None,
    stored_only: bool = False,
) -> AccessDecision:
    """Return one shared access decision for every read and action endpoint.

    Logged-out viewers never reach a provider.  A ``Participation`` never grants
    access by itself: it classifies a known refusal as ``access_lost``, and the
    wiki-based provider uses it to decide who is sent to canivote. An answer that
    is ``unknown`` (could not confirm) is never reported as lost access.
    ``live_check`` is set by the entry page, pseudonym suggestions and the join, the
    only places someone who has not joined may be sent to canivote.
    ``participation_ended``: whether the consultation is past its last participation
    phase (Q135; app's ``_joining_open`` answers it from the route). Left out, it is taken
    as "closed", so a caller that does not know the route still ends invitations at close.
    ``stored_only``: answer from what Proto has stored and never send anyone to canivote,
    whoever they are (``lost_access``, for the reminder batch).

    An access-code account is answered by its code whatever the consultation asks of new
    people (#556): once it has joined, a redeemed code keeps admitting it, and a revoked
    code is refused, also on a consultation that is open to everyone.
    """
    if demo_session:
        if (is_demo_conversation(conversation)
                and demo_conversation_id == conversation.id):
            answer = AccessAnswer('authorised')
            return AccessDecision(
                allowed=True, viewer=None, answer=answer, gating_type=None,
                certainty=answer.certainty, reason=answer.reason,
            )
        answer = AccessAnswer('refused', reason='access-demo-scope')
        return AccessDecision(
            allowed=False, viewer='refused', answer=answer, gating_type=None,
            certainty=answer.certainty, reason=answer.reason,
        )

    # A voucher account exists for one process only (#368): it is refused on
    # every other one, gated or not, including demo processes.
    if (participant is not None
            and getattr(participant, 'account_kind', None) == ACCOUNT_KIND_VOUCHER
            and participant.conversation_id != conversation.id):
        answer = AccessAnswer('refused', reason='access-voucher-other')
        return AccessDecision(
            allowed=False, viewer='refused', answer=answer,
            gating_type=(conversation_gating_type(conversation)
                         if is_gated_conversation(conversation) else None),
            certainty=answer.certainty, reason=answer.reason,
        )

    code_answer = (answer_voucher(conversation, participant)
                   if _is_code_account(conversation, participant) else None)
    code_withdrawn = (code_answer is not None
                      and code_answer.reason == 'access-voucher-revoked')

    # The demo route binds its own session before calling the check. A demo
    # conversation reached through a normal account keeps the existing automatic
    # demo-participation behaviour and is not governed by gated settings.
    if is_demo_conversation(conversation) or not (
            is_gated_conversation(conversation) or code_withdrawn):
        answer = AccessAnswer('authorised')
        return AccessDecision(
            allowed=True, viewer=None, answer=answer,
            gating_type=None, certainty=answer.certainty, reason=answer.reason,
        )

    gating_type = conversation_gating_type(conversation)
    if participant is None:
        return AccessDecision(
            allowed=False, viewer='logged_out', answer=None,
            gating_type=gating_type, certainty='known', reason=None,
        )

    if participation is None:
        from db import Participation  # local import avoids a model-only hot path
        participation = Participation.query.filter_by(
            participant_id=participant.id,
            conversation_id=conversation.id,
        ).first()

    if participation_ended is None:
        participation_ended = getattr(conversation, 'closed_at', None) is not None
    provider_map = providers or DEFAULT_PROVIDERS
    by_code = code_withdrawn or (
        participation is not None and code_answer is not None
        and code_answer.state == 'authorised')
    provider = provider_map.get('voucher' if by_code else gating_type)
    # Passed only when set, so a provider that does not know the keyword is never handed it.
    extra = {'stored_only': True} if stored_only else {}
    answer = (
        provider(conversation, participant,
                 participation=participation, live_check=live_check,
                 participation_ended=participation_ended, **extra)
        if provider is not None
        else AccessAnswer(
            'unknown', reason='access-policy-not-configured',
            certainty='inconclusive',
        )
    )
    viewer: ViewerState = (
        'access_lost' if participation and answer.state == 'refused' else 'refused'
    )
    return AccessDecision(
        allowed=answer.state == 'authorised',
        viewer=None if answer.state == 'authorised' else viewer,
        answer=answer,
        gating_type=gating_type,
        certainty=answer.certainty,
        reason=answer.reason,
    )
