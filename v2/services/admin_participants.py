"""Admin participant roster projection and conversation-access command."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy.orm import joinedload

from db import (ACCOUNT_KIND_VOUCHER, AdminRole, Argument, ArgumentVote, Conversation, ConversationBan,
                ConversationInvite, EligibilityVerdict, FeaturedStatement, Participant,
                Participation, db)
from services.access import conversation_gating_type, is_gated_conversation
from services.eligibility import kept_decision, recheck_failed_since, stored_verdicts
from services.informed_voting import votable_statement_ids
from services.text_rules import clean_note
from services.vouchers import withdraw_participant_code


def _utc_iso(value) -> str | None:
    if value is None:
        return None
    aware = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return aware.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')


# Keep the roster API's integer contract. A moderator-only row names a Participation,
# never a Participant: account ids also appear next to names in the roles API. Tag
# membership keys outside the 32-bit account id range so a stale tab after a role
# change cannot inadvertently ban a different person. Both fit exactly in JS numbers.
_MEMBERSHIP_TAG = 1 << 32


def is_code_account(participant: Participant, conversation_id: int) -> bool:
    """Whether *participant* is the single-consultation account of an access code of
    this conversation."""
    return (participant.account_kind == ACCOUNT_KIND_VOUCHER
            and participant.conversation_id == conversation_id)


# The participant-list labels on a wiki-based consultation (#406 part e), in display order.
LABEL_INVITED = 'invited'
LABEL_ELIGIBLE = 'eligible'
LABEL_NO_LONGER_ELIGIBLE = 'no_longer_eligible'


@dataclass(frozen=True)
class RosterEligibility:
    """One joined person's labels on a wiki-based consultation, and what explains them.

    ``rule_refs`` are the stored ``{index, metric}`` entries of the rules not met;
    ``checked_at`` is when the stored check was answered. Both stay empty where no label
    rests on the check (no label, or Invited alone). Never an observed value: the stored
    row holds none.
    """
    labels: tuple[str, ...]
    rule_refs: tuple[dict, ...] = ()
    checked_at: datetime | None = None


def _check_state(verdict: EligibilityVerdict | None, *, closed: bool,
                 now: datetime | None) -> str | None:
    """What a stored check says for the labels: 'eligible', 'lost', or None (nothing).

    - nothing stored, or no answer yet: None;
    - a check that could not measure a rule: None. The access check answers "could not
      confirm" for it, not "access lost", so the list says nothing either;
    - not eligible: 'lost' (also for someone who never met the policy);
    - eligible: 'eligible' while the access check keeps it for someone who joined
      (``kept_decision``: 7 days after its last successful check, R13; for good once the
      consultation is closed, R11). Past the 7 days it is 'lost' only when a re-check was
      tried and failed since that check (canivote unreachable, or it could not measure a
      rule). With no failed try since, the person has simply not been back: their next
      visit re-checks, and until then the stored check stands.
    """
    if verdict is None or verdict.verdict is None or verdict.verdict == 'indeterminate':
        return None
    if verdict.verdict == 'not_eligible':
        return 'lost'
    if kept_decision(verdict, now=now, cap_kept=not closed).status == 'eligible':
        return 'eligible'
    return 'lost' if recheck_failed_since(verdict) else 'eligible'


def roster_eligibility(
    *, invited: bool, verdict: EligibilityVerdict | None, closed: bool,
    now: datetime | None = None,
) -> RosterEligibility:
    """The labels for one joined person (owner, 2026-12-09, B5-11), from stored facts only.

    - invited and the stored check says eligible: Invited, Eligible;
    - invited otherwise (check not eligible, or none): Invited;
    - not invited, eligible: Eligible;
    - not invited, the stored check says access is lost: No longer eligible;
    - not invited, no check that says either: no label.

    ``_check_state`` reads the stored check. The check's day and the rules not met are
    told only where a label rests on the check (Eligible, No longer eligible).
    """
    state = _check_state(verdict, closed=closed, now=now)
    labels = []
    if invited:
        labels.append(LABEL_INVITED)
    if state == 'eligible':
        labels.append(LABEL_ELIGIBLE)
    elif state == 'lost' and not invited:
        labels.append(LABEL_NO_LONGER_ELIGIBLE)
    if LABEL_ELIGIBLE not in labels and LABEL_NO_LONGER_ELIGIBLE not in labels:
        # No label rests on the check: nothing about it is told.
        return RosterEligibility(tuple(labels))
    # An eligible verdict that no longer counts (R13) has no rules not met to name.
    rule_refs = () if verdict.verdict == 'eligible' else tuple(verdict.failed_rules or ())
    return RosterEligibility(tuple(labels), rule_refs, verdict.checked_at)


def _utc_day(value) -> str | None:
    """The UTC calendar day, ``YYYY-MM-DD``, with no time of day."""
    if value is None:
        return None
    aware = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return aware.astimezone(timezone.utc).date().isoformat()


def _progress_api(progress: dict | None) -> dict | None:
    if progress is None:
        return None
    return {
        'total': int(progress['total']),
        'voted': int(progress['voted']),
        'remaining': int(progress['remaining']),
    }


def informed_phase_started(conversation: Conversation) -> bool:
    """Whether the informed opinion phase has opened (#690): its Polis conversation exists
    and the phase is on, or the round went on past it to the results or the close."""
    return bool(conversation.phase6_polis_conversation_id) and bool(
        conversation.phase_informed_voting or conversation.phase_public_results
        or conversation.closed_at is not None)


@dataclass(frozen=True)
class AdminParticipantRow:
    participation: Participation
    participant: Participant
    statement_progress: dict | None
    arguments_submitted: int
    arguments_voted: int
    active_ban: ConversationBan | None
    # None unless the roster was built with labels (a wiki-based consultation, for a viewer
    # who organizes it or is a site admin).
    eligibility: RosterEligibility | None = None
    # The policy's rules at ``eligibility.rule_refs``; None when there are none to name or
    # they cannot be paired with the policy (``eligibility_policies.rules_at``).
    rules_not_met: list[dict] | None = None
    # Progress on the featured statements in the informed opinion phase (#690), counted as
    # the person's own screen counts it; None before that phase or when it cannot be read.
    informed_progress: dict | None = None
    roles: tuple[str, ...] = ()

    def to_api(self, *, include_username: bool = True,
               can_withdraw_access: bool = False) -> dict:
        data = self._base_api(include_username=include_username,
                              can_withdraw_access=can_withdraw_access)
        # A code batch and a redemption day can single out a pseudonym (#544).
        if self.participant.account_kind != ACCOUNT_KIND_VOUCHER:
            data['joinedOn'] = _utc_day(self.participation.accepted_at)
        # Even the role name can identify the only organizer on a consultation.
        if include_username and self.roles:
            data['roles'] = sorted(self.roles)
        # Labels go to organizers and site admins only (owner, 2026-12-09, B5-10): the same
        # viewers who get the username. A moderator's row has no such key at all, so a
        # pseudonym is never tied to an eligibility fact.
        if include_username and self.eligibility is not None:
            data['eligibility'] = {
                'labels': list(self.eligibility.labels),
                'rulesNotMet': self.rules_not_met,
                # The day only: a check runs on the person's own page view, so its time
                # of day would tell an organizer when that username was here.
                'checkedOn': _utc_day(self.eligibility.checked_at),
            }
        return data

    def _base_api(self, *, include_username: bool, can_withdraw_access: bool) -> dict:
        progress = self.statement_progress
        return {
            'participantId': (self.participant.id if include_username
                              else _MEMBERSHIP_TAG + self.participation.id),
            # Null for a moderator-only viewer: moderators know people by the pseudonym
            # they take part under, never by their Wikimedia account (owner decision,
            # 2026-10-08). Organizers and site admins keep the username.
            'username': self.participant.mw_username if include_username else None,
            'pseudonym': self.participation.pseudonym,
            'statementProgress': _progress_api(progress),
            'informedProgress': _progress_api(self.informed_progress),
            'arguments': {
                'submitted': self.arguments_submitted,
                'prioritized': self.arguments_voted,
            },
            'lastEngagementAt': _utc_iso(self.participation.last_engagement),
            # Whether this viewer may withdraw the access code the account joined with
            # (#544): an organizer or site admin, for an access-code account. It says what
            # kind of account this is and nothing about the code: not whether it is still
            # valid, not its batch. A withdrawn code must not be told apart here, or the
            # code screen and this one together would link a code to a pseudonym.
            'canWithdrawAccess': can_withdraw_access and is_code_account(
                self.participant, self.participation.conversation_id),
            'access': {
                'banned': self.active_ban is not None,
                'changedAt': _utc_iso(
                    self.active_ban.created_at if self.active_ban else None,
                ),
                'summary': self.active_ban.summary if self.active_ban else None,
            },
        }


@dataclass(frozen=True)
class AdminParticipantRoster:
    conversation: Conversation
    rows: list[AdminParticipantRow]
    statement_progress_unavailable: bool
    informed_started: bool = False
    informed_progress_unavailable: bool = False

    def to_api(
        self, *, self_link: str, conversation_link: str, include_usernames: bool = True,
        can_withdraw_access: bool = False,
    ) -> dict:
        # Read in username order; without usernames the order would still betray them, so
        # it follows the pseudonym instead.
        rows = self.rows if include_usernames else sorted(
            self.rows, key=lambda row: row.participation.pseudonym or '',
        )
        return {
            'conversation': {
                'id': self.conversation.id,
                'slug': self.conversation.slug,
                'title': self.conversation.title,
            },
            'participants': [
                row.to_api(include_username=include_usernames,
                           can_withdraw_access=can_withdraw_access) for row in rows
            ],
            'dataAvailability': {
                'statementProgress': not self.statement_progress_unavailable,
                'informedProgress': not self.informed_progress_unavailable,
            },
            # Once the informed opinion phase has opened, each row has two counts, and the
            # list says which phase each belongs to (#690, BC-3).
            'informedStarted': self.informed_started,
            'capabilities': {'setParticipantAccess': True},
            'links': {
                'self': self_link,
                'conversation': conversation_link,
            },
        }


def build_admin_participant_roster(
    *, conversation: Conversation, polis_client, polis_pg_configured: bool,
    participant_subject: Callable[[Participant], str | None],
    rules_at: Callable[[list[dict]], list[dict] | None] | None = None,
    now: datetime | None = None,
) -> AdminParticipantRoster:
    """Build the single roster read model used by HTML and JSON adapters.

    ``rules_at``: given only for a viewer who may see the eligibility labels (#406 part e;
    an organizer or a site admin). On a wiki-based consultation each row then gets its
    labels, from the invitation list and the stored checks: this never asks canivote
    anything. ``rules_at`` turns a stored check's rule positions into the policy's
    rules (the caller's must not start a request either), and is called only for a row
    that has some to name.
    """
    participations = (
        Participation.query
        .join(Participant)
        .filter(Participation.conversation_id == conversation.id)
        .options(joinedload(Participation.participant))
        .order_by(Participant.mw_username)
        .all()
    )
    submitted_counts = dict(
        db.session.query(Argument.proposer_pseudonym, db.func.count(Argument.id))
        .join(FeaturedStatement, Argument.featured_statement_id == FeaturedStatement.id)
        .filter(
            FeaturedStatement.conversation_id == conversation.id,
            Argument.proposer_pseudonym.isnot(None),
        )
        .group_by(Argument.proposer_pseudonym)
        .all()
    )
    voted_counts = dict(
        db.session.query(ArgumentVote.participant_id, db.func.count(ArgumentVote.id))
        .join(Argument, ArgumentVote.argument_id == Argument.id)
        .join(FeaturedStatement, Argument.featured_statement_id == FeaturedStatement.id)
        .filter(FeaturedStatement.conversation_id == conversation.id)
        .group_by(ArgumentVote.participant_id)
        .all()
    )

    progress_by_subject = None
    progress_subjects = {
        participation.participant_id: participant_subject(participation.participant)
        for participation in participations
    }
    if polis_pg_configured:
        progress_by_subject = polis_client.get_statement_progress_for_participants(
            conversation.polis_id, list(progress_subjects.values()),
        )
    statement_progress_unavailable = (
        polis_pg_configured and progress_by_subject is None
    )
    # The informed opinion phase (#690): one read for everyone, of the statements each
    # person answered in that phase's own Polis conversation (the subject is the same in
    # both rounds), counted over the featured statements their screen shows.
    informed_started = informed_phase_started(conversation)
    answered_by_subject = None
    votable: set[int] = set()
    if informed_started and polis_pg_configured:
        hidden = polis_client.get_hidden_statement_ids([conversation.polis_id])
        if hidden is not None:
            votable = votable_statement_ids(
                conversation.id, hidden_tids=hidden.get(conversation.polis_id, set()))
            answered_by_subject = polis_client.get_voted_statements_for_participants(
                conversation.phase6_polis_conversation_id, list(progress_subjects.values()),
            )
    informed_progress_unavailable = (
        informed_started and polis_pg_configured and answered_by_subject is None
    )
    roles = {}
    for account, role in db.session.query(AdminRole.participant_id, AdminRole.role).filter_by(
        conversation_id=conversation.id,
    ):
        roles.setdefault(account, []).append(role)
    active_bans = {
        ban.participant_id: ban
        for ban in ConversationBan.query.filter_by(
            conversation_id=conversation.id, lifted_at=None,
        ).all()
    }
    labelled = (
        rules_at is not None
        and is_gated_conversation(conversation)
        and conversation_gating_type(conversation) == 'wiki_based'
    )
    invited_user_ids: set[int] = set()
    verdicts: dict[int, EligibilityVerdict] = {}
    if labelled:
        invited_user_ids = {
            user_id for (user_id,) in db.session.query(ConversationInvite.mw_user_id).filter(
                ConversationInvite.conversation_id == conversation.id,
                ConversationInvite.mw_user_id.isnot(None),
            )
        }
        verdicts = stored_verdicts(
            [participation.participant_id for participation in participations],
            (conversation.eligibility_event_id or '').strip(),
        )
    rows = []
    for participation in participations:
        progress = (
            progress_by_subject.get(progress_subjects[participation.participant_id])
            if progress_by_subject is not None else None
        )
        eligibility = None
        rules_not_met = None
        if labelled:
            eligibility = roster_eligibility(
                invited=participation.participant.mw_user_id in invited_user_ids,
                verdict=verdicts.get(participation.participant_id),
                closed=conversation.closed_at is not None,
                now=now,
            )
            if eligibility.rule_refs:
                rules_not_met = rules_at(list(eligibility.rule_refs))
        subject = progress_subjects[participation.participant_id]
        informed = None
        if answered_by_subject is not None and subject in answered_by_subject:
            voted = len(votable & answered_by_subject[subject])
            informed = {'total': len(votable), 'voted': voted,
                        'remaining': len(votable) - voted}
        rows.append(AdminParticipantRow(
            participation=participation,
            participant=participation.participant,
            statement_progress=progress,
            arguments_submitted=int(submitted_counts.get(participation.pseudonym, 0)),
            arguments_voted=int(voted_counts.get(participation.participant_id, 0)),
            active_ban=active_bans.get(participation.participant_id),
            eligibility=eligibility,
            rules_not_met=rules_not_met,
            informed_progress=informed,
            roles=tuple(roles.get(participation.participant_id, ())),
        ))
    return AdminParticipantRoster(
        conversation=conversation,
        rows=rows,
        statement_progress_unavailable=statement_progress_unavailable,
        informed_started=informed_started,
        informed_progress_unavailable=informed_progress_unavailable,
    )


class ParticipantNotInConversation(LookupError):
    pass


class NotACodeAccount(Exception):
    """Access can be withdrawn here only from an account that joined with a code."""


def withdraw_participant_access(
    *, conversation: Conversation, participant_id: int, audit,
) -> None:
    """Withdraw the access code one participant joined with (#544).

    Returns nothing on purpose: the answer is the same whether the code was valid until
    now or had been withdrawn before, so it cannot be matched to a code that was
    withdrawn by typing it. The audit row names the participant and never the code or
    its batch.
    """
    participation = (
        Participation.query
        .filter_by(conversation_id=conversation.id, participant_id=participant_id)
        .options(joinedload(Participation.participant))
        .first()
    )
    if participation is None:
        raise ParticipantNotInConversation()
    if not is_code_account(participation.participant, conversation.id):
        raise NotACodeAccount()
    changed = withdraw_participant_code(participant_id, conversation.id)
    db.session.commit()
    if changed:
        audit('access_code.withdraw_participant', conv_id=conversation.id,
              target_type='participant', target_id=participant_id)


@dataclass(frozen=True)
class ParticipantAccessResult:
    roster_key: int
    banned: bool
    changed: bool
    changed_at: datetime | None
    summary: str | None


def set_participant_access(
    *, conversation: Conversation, roster_key: int, banned: bool,
    summary: str | None, actor: Participant | None, audit, by_account: bool,
) -> ParticipantAccessResult:
    """Resolve the same roster key the caller can see, then replace the ban state."""
    target = roster_key if by_account else roster_key - _MEMBERSHIP_TAG
    if not 0 < target < _MEMBERSHIP_TAG:
        raise ParticipantNotInConversation()
    key = Participation.participant_id if by_account else Participation.id
    participation = (
        Participation.query
        .filter(Participation.conversation_id == conversation.id, key == target)
        .with_for_update()
        .first()
    )
    if participation is None:
        raise ParticipantNotInConversation()

    participant_id = participation.participant_id
    active_ban = ConversationBan.query.filter_by(
        conversation_id=conversation.id,
        participant_id=participant_id,
        lifted_at=None,
    ).first()
    clean_summary = clean_note(summary)
    changed = False
    operation = None
    changed_at = None
    if banned and active_ban is None:
        active_ban = ConversationBan(
            conversation_id=conversation.id,
            participant_id=participant_id,
            banned_by_id=actor.id if actor else None,
            summary=clean_summary or None,
        )
        db.session.add(active_ban)
        db.session.commit()
        changed = True
        operation = 'participant.ban'
        changed_at = active_ban.created_at
    elif not banned and active_ban is not None:
        active_ban.lifted_at = datetime.now(timezone.utc)
        active_ban.lifted_by_id = actor.id if actor else None
        active_ban.lift_summary = clean_summary or None
        db.session.commit()
        changed = True
        operation = 'participant.unban'
        changed_at = active_ban.lifted_at

    if not changed:
        # Release the membership row lock before serializing the replay receipt.
        db.session.commit()

    if operation:
        audit(
            operation,
            conv_id=conversation.id,
            target_type='participant',
            target_id=participant_id,
            scope='conversation',
            summary_present=bool(clean_summary),
        )
    if not changed and active_ban is not None:
        changed_at = active_ban.created_at
    return ParticipantAccessResult(
        roster_key=roster_key,
        banned=banned,
        changed=changed,
        changed_at=changed_at,
        summary=(active_ban.summary if banned and active_ban else clean_summary or None),
    )
