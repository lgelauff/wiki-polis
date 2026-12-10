"""Admin participant roster projection and conversation-access command."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy.orm import joinedload

from db import (ACCOUNT_KIND_VOUCHER, Argument, ArgumentVote, Conversation,
                ConversationBan, FeaturedStatement, Participant, Participation, db)
from services.text_rules import clean_note
from services.vouchers import withdraw_participant_code


def _utc_iso(value) -> str | None:
    if value is None:
        return None
    aware = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return aware.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')


def is_code_account(participant: Participant, conversation_id: int) -> bool:
    """Whether *participant* is the single-consultation account of an access code of
    this conversation."""
    return (participant.account_kind == ACCOUNT_KIND_VOUCHER
            and participant.conversation_id == conversation_id)


@dataclass(frozen=True)
class AdminParticipantRow:
    participation: Participation
    participant: Participant
    statement_progress: dict | None
    arguments_submitted: int
    arguments_voted: int
    active_ban: ConversationBan | None

    def to_api(self, *, include_username: bool = True,
               can_withdraw_access: bool = False) -> dict:
        progress = self.statement_progress
        return {
            'participantId': self.participant.id,
            # Null for a moderator-only viewer: moderators know people by the pseudonym
            # they take part under, never by their Wikimedia account (owner decision,
            # 2026-10-08). Organizers and site admins keep the username.
            'username': self.participant.mw_username if include_username else None,
            'pseudonym': self.participation.pseudonym,
            'statementProgress': ({
                'total': int(progress['total']),
                'voted': int(progress['voted']),
                'remaining': int(progress['remaining']),
            } if progress is not None else None),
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
            },
            'capabilities': {'setParticipantAccess': True},
            'links': {
                'self': self_link,
                'conversation': conversation_link,
            },
        }


def build_admin_participant_roster(
    *, conversation: Conversation, polis_client, polis_pg_configured: bool,
    participant_subject: Callable[[Participant], str | None],
) -> AdminParticipantRoster:
    """Build the single roster read model used by HTML and JSON adapters."""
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
    active_bans = {
        ban.participant_id: ban
        for ban in ConversationBan.query.filter_by(
            conversation_id=conversation.id, lifted_at=None,
        ).all()
    }
    rows = []
    for participation in participations:
        progress = (
            progress_by_subject.get(progress_subjects[participation.participant_id])
            if progress_by_subject is not None else None
        )
        rows.append(AdminParticipantRow(
            participation=participation,
            participant=participation.participant,
            statement_progress=progress,
            arguments_submitted=int(submitted_counts.get(participation.pseudonym, 0)),
            arguments_voted=int(voted_counts.get(participation.participant_id, 0)),
            active_ban=active_bans.get(participation.participant_id),
        ))
    return AdminParticipantRoster(
        conversation=conversation,
        rows=rows,
        statement_progress_unavailable=statement_progress_unavailable,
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
    participant_id: int
    banned: bool
    changed: bool
    changed_at: datetime | None
    summary: str | None


def set_participant_access(
    *, conversation: Conversation, participant_id: int, banned: bool,
    summary: str | None, actor: Participant | None, audit,
) -> ParticipantAccessResult:
    """Replace one participant's ban state, safely replaying identical requests."""
    participation = (
        Participation.query
        .filter_by(
            conversation_id=conversation.id,
            participant_id=participant_id,
        )
        .with_for_update()
        .first()
    )
    if participation is None:
        raise ParticipantNotInConversation()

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
        participant_id=participant_id,
        banned=banned,
        changed=changed,
        changed_at=changed_at,
        summary=(active_ban.summary if banned and active_ban else clean_summary or None),
    )
