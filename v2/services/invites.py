"""Transactional invitation commands shared by HTML and API adapters."""

import re

from dataclasses import dataclass
from collections.abc import Iterable
from datetime import timezone

from flask import current_app
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import joinedload

from db import (ACCOUNT_KIND_VOUCHER, AuditEvent, Conversation, ConversationInvite, Participant,
                Participation)
from services.access import (
    check_access, conversation_gating_type, is_gated_conversation,
)


@dataclass(frozen=True)
class InviteBatchResult:
    added: int
    already_present: int
    concurrent_conflicts: int
    duplicate_inputs: int
    # Ids of the rows this command added, for the audit record (ids, never usernames).
    added_ids: tuple[int, ...] = ()


class InviteBatchSaveError(RuntimeError):
    """The batch transaction failed and no new invitation was persisted."""


class InvitationsClosed(RuntimeError):
    """No invitation may be added: the last participation phase has ended (owner Q135).

    Invitations are possible only while at least one participation round is still
    expected; an invitee added later could never join. Removing one stays allowed.
    """


class InvitationsNotInEffect(RuntimeError):
    """No invitation may be added: this consultation's access does not read the list.

    Invitations admit someone new only under invite-only and wiki-based access (owner B5-6,
    2026-12-09). Under open access, access codes or practice an added invitation would do
    nothing (under access codes one counts only for someone who joined, #556). Removing one
    stays allowed.
    """


# ``invited_by`` on a row nobody typed: added because that person had joined, by a change of
# access (#556) or by the migration that introduced the explicit access settings. No
# Wikimedia username starts with a lower-case letter, so neither can be a person's name.
# NULL is not one of them: it is a row an organizer added before the column existed.
INVITED_BY_ACCESS_CHANGE = 'access-change'
AUTOMATIC_INVITERS = frozenset({INVITED_BY_ACCESS_CHANGE, 'migration'})


# The gating types under which the invitation list admits someone new.
INVITATION_GATING_TYPES = ('invite_only', 'wiki_based')


def invitations_in_effect(conversation: Conversation) -> bool:
    """Whether an invitation admits someone new to this consultation."""
    return (is_gated_conversation(conversation)
            and conversation_gating_type(conversation) in INVITATION_GATING_TYPES)


def _utc_iso(value) -> str:
    aware = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return aware.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')


def build_invitation_roster(
    *, conversation: Conversation, self_link: str, conversation_link: str,
    can_manage: bool, joining_open: bool = True,
) -> dict:
    rows = (
        ConversationInvite.query
        .filter_by(conversation_id=conversation.id)
        .order_by(ConversationInvite.mw_username)
        .all()
    )
    # A row added because someone joined names a participant, and a moderator who is not an
    # organizer sees participants by pseudonym only: such a viewer gets their number.
    shown = [row for row in rows if can_manage or row.invited_by not in AUTOMATIC_INVITERS]
    return {
        'conversation': {
            'id': conversation.id,
            'slug': conversation.slug,
            'title': conversation.title,
            'accessPolicy': conversation.access_policy,
        },
        'invitations': [{
            'id': row.id,
            'username': row.mw_username,
            'createdAt': _utc_iso(row.created_at),
            # Bound to an account id: the name already belonged to an account that
            # had logged in (add_conversation_invites), or that account has logged
            # in since (claim_username_invites). Rows from the migration backfill
            # carry an id too. It says nothing about this consultation.
            'signedIn': row.mw_user_id is not None,
            'addedAutomatically': row.invited_by in AUTOMATIC_INVITERS,
        } for row in shown],
        'withheld': len(rows) - len(shown),
        # Organizers (and site admins) manage the list; a moderator only reads it. Adding
        # is possible only while a participation round is still expected (Q135) and only
        # under access that reads the list (invite-only, wiki-based; B5-6); removing stays
        # possible.
        'capabilities': {
            'manageInvitations': can_manage,
            'addInvitations': (can_manage and joining_open
                               and invitations_in_effect(conversation)),
        },
        'links': {'self': self_link, 'conversation': conversation_link},
    }


class InvitationNotInConversation(LookupError):
    pass


def canonical_mw_username(name: str) -> str:
    """A Wikimedia user name as MediaWiki stores it.

    Underscores are spaces, runs of spaces collapse, and the first letter is
    upper-case (Wikimedia wikis capitalise it). Everything else is compared
    exactly: "Alice" and "ALICE" are different accounts. Comparing in Python
    also sidesteps the database collation, which on MariaDB ignores case and
    accents.
    """
    name = re.sub(r'[\s_]+', ' ', name or '').strip()
    return name[:1].upper() + name[1:]


def _exact_wikimedia_participant(username: str) -> Participant | None:
    """The one account whose stored name equals *username* exactly."""
    for candidate in Participant.query.filter_by(mw_username=username).all():
        if candidate.mw_username == username and candidate.mw_user_id is not None:
            return candidate
    return None


def claim_username_invites(session, *, mw_user_id: int, mw_username: str) -> int:
    """Bind invitations made by user name to the account now logging in.

    The invite-only check matches the stable Wikimedia user id, so an invitation
    added for someone who had not logged in yet (``mw_user_id`` NULL) would never
    match. On every login the id is known: an unbound invitation whose name is
    exactly this account's canonical name is bound to it. An invitation that
    already carries an id is never re-bound, so a renamed or reused user name
    cannot take it over. The caller commits.

    Unbound invitations are few (only people who have never logged in), so they
    are matched in Python, exactly, rather than trusting the column collation.
    """
    name = canonical_mw_username(mw_username)
    unbound = session.execute(
        select(ConversationInvite.id, ConversationInvite.mw_username)
        .where(ConversationInvite.mw_user_id.is_(None))
    ).all()
    ids = [row.id for row in unbound if canonical_mw_username(row.mw_username) == name]
    if not ids:
        return 0
    result = session.execute(
        update(ConversationInvite)
        .where(ConversationInvite.id.in_(ids), ConversationInvite.mw_user_id.is_(None))
        .values(mw_user_id=mw_user_id)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount


def remove_conversation_invite(session, *, conversation_id: int, invite_id: int):
    invite = ConversationInvite.query.filter_by(
        id=invite_id, conversation_id=conversation_id,
    ).first()
    if invite is None:
        raise InvitationNotInConversation()
    username = invite.mw_username
    session.delete(invite)
    session.commit()
    return username


def add_conversation_invites(session, *, conversation_id: int,
                             usernames: Iterable[str],
                             invited_by: str | None = None) -> InviteBatchResult:
    """Add each missing username without losing unrelated rows to a race.

    Names are stored in MediaWiki's canonical form, so "foo_bar" and "Foo bar"
    are one invitation and match the name the login returns. An invitation is
    bound to an existing account only on an exact name match; otherwise it is
    claimed at that person's login (claim_username_invites).

    Each insert gets a savepoint. A concurrent unique-key winner rolls back only
    that username; an unrelated database failure rolls back the whole command.
    """
    submitted = [canonical_mw_username(name) for name in usernames]
    submitted = [name for name in submitted if name]
    candidates = list(dict.fromkeys(submitted))
    duplicate_inputs = len(submitted) - len(candidates)

    try:
        existing = {canonical_mw_username(name) for name in session.scalars(
            select(ConversationInvite.mw_username).where(
                ConversationInvite.conversation_id == conversation_id)
        )}
        pending = [username for username in candidates if username not in existing]
        added_ids: list[int] = []
        concurrent_conflicts = 0

        for username in pending:
            try:
                with session.begin_nested():
                    target = _exact_wikimedia_participant(username)
                    invite = ConversationInvite(
                        conversation_id=conversation_id,
                        mw_username=username,
                        mw_user_id=target.mw_user_id if target else None,
                        invited_by=invited_by,
                    )
                    session.add(invite)
                    session.flush()
                    invite_id = invite.id
            except IntegrityError:
                concurrent_conflicts += 1
            else:
                added_ids.append(invite_id)

        session.commit()
    except SQLAlchemyError as exc:
        session.rollback()
        raise InviteBatchSaveError('invite batch transaction failed') from exc

    return InviteBatchResult(
        added=len(added_ids),
        already_present=len(candidates) - len(pending),
        concurrent_conflicts=concurrent_conflicts,
        duplicate_inputs=duplicate_inputs,
        added_ids=tuple(added_ids),
    )


def _last_access_change(conversation_id: int):
    """When access last changed here with everyone who kept access invited; None if never.

    Read from the audit trail: only a change that ran ``invite_joined_people`` has an
    ``invited`` count on its settings update, so a change from before #556 does not count.
    """
    events = (
        AuditEvent.query
        .filter_by(conversation_id=conversation_id, operation='conversation.settings.update')
        .order_by(AuditEvent.ts.desc(), AuditEvent.id.desc())
    )
    return next((event.ts for event in events if 'invited' in (event.detail or {})), None)


def _keeps_access(conversation, participation, *, last_change,
                  participation_ended: bool | None) -> bool:
    """Whether this person, who joined and is not invited, has access now.

    From stored data only: nobody is sent to canivote. Only a known refusal is no access;
    "could not confirm" keeps it.

    Everyone with access at ``last_change`` was invited then. So someone who joined before
    it and has no invitation was refused at that moment or had the invitation removed
    since. They are not let back in by the consultation being open to everyone, nor by a
    check that could not confirm; only by a restricted rule that admits them.
    """
    decision = check_access(
        conversation, participation.participant, participation=participation,
        participation_ended=participation_ended, stored_only=True,
    )
    if not decision.allowed and decision.certainty == 'known':
        return False
    if last_change is None or participation.accepted_at >= last_change:
        return True
    return decision.allowed and is_gated_conversation(conversation)


def joined_people_to_invite(conversation, *,
                            participation_ended: bool | None = None) -> list[Participant]:
    """Everyone who joined, has access now and is not invited yet (#556).

    Asked before a change of access, while ``conversation`` still holds the old answer.
    Wikimedia accounts only: an access-code account keeps access by its code.
    """
    last_change = _last_access_change(conversation.id)
    invited_ids = {row.mw_user_id for row in ConversationInvite.query.filter_by(
        conversation_id=conversation.id)}
    joined = (
        Participation.query
        .filter_by(conversation_id=conversation.id)
        .join(Participation.participant)
        .filter(Participant.mw_user_id.isnot(None),
                Participant.account_kind != ACCOUNT_KIND_VOUCHER,
                Participant.is_demo.is_(False))
        .options(joinedload(Participation.participant))
        .order_by(Participation.id)
        .all()
    )
    return [
        row.participant for row in joined
        if row.participant.mw_user_id not in invited_ids
        and _keeps_access(conversation, row, last_change=last_change,
                          participation_ended=participation_ended)
    ]


def invite_joined_people(session, conversation, people: Iterable[Participant]) -> int:
    """Put ``people`` on the invitation list; return how many were added (#556).

    The caller commits, so the invitations and the change of access are saved together.
    """
    rows = ConversationInvite.query.filter_by(conversation_id=conversation.id).all()
    by_name = {canonical_mw_username(row.mw_username): row for row in rows}
    added = 0
    # By name, so the ids of the new rows do not follow the order in which people joined.
    for person in sorted(people, key=lambda person: canonical_mw_username(person.mw_username)):
        name = canonical_mw_username(person.mw_username)
        row = by_name.get(name)
        if row is not None and row.mw_user_id is None:
            # Invited by name and not claimed yet, as at a login (claim_username_invites).
            # It stays the row the organizer typed.
            row.mw_user_id = person.mw_user_id
            added += 1
            continue
        try:
            with session.begin_nested():
                session.add(ConversationInvite(
                    conversation_id=conversation.id, mw_username=name,
                    mw_user_id=person.mw_user_id, invited_by=INVITED_BY_ACCESS_CHANGE,
                ))
                session.flush()
        except IntegrityError:
            # The name is on the list for another account, or a concurrent request added it.
            current_app.logger.warning(
                'no invitation added on access change conversation_id=%s participant_id=%s',
                conversation.id, person.id)
        else:
            added += 1
    return added
