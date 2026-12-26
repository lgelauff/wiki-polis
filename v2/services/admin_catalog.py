"""Site-wide administration projection and local membership commands."""

import copy
import html
from dataclasses import dataclass

from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from services.consultation_setup import wiki_options
from services.access import conversation_gating_type, is_gated_conversation
from services.text_rules import clean_text


def conversation_status(conversation) -> str:
    """One word for where a consultation stands, shared by the dashboard and Admin home."""
    if conversation.closed_at:
        return 'closed'
    if not conversation.active:
        return 'archived'
    if conversation.paused:
        return 'paused'
    return 'active'


def build_admin_catalog(
    *, conversations, global_admins, phase_routes: dict,
    managed_creation: bool, self_link: str, conversation_link, configured_admins=(),
    actor_id: int | None = None, labels: list, labels_by_id: dict, details: dict,
) -> dict:
    """The site admin dashboard's data.

    There are two kinds of site admin. ``configured_admins`` are the usernames set in the
    server configuration (the ``admin-users`` secret); the app cannot remove them, so they
    are listed apart, without a participant id. ``global_admins`` are the participants
    granted site admin in the app.

    A username in both (an app grant that predates the name being added to the secret) is
    shown once, as configured, and the app refuses to remove it
    (``configured_site_admin_protected``); it cannot be created through the app either
    (``already_configured_site_admin``). Once the name is taken out of the secret, the app
    grant shows again as an app-granted row that can be removed: nothing stays hidden after
    the configuration stops covering it.

    ``self`` marks the caller's own row (matched by participant id, as the server's
    self-revoke guard is), so the client offers no Remove on it.
    """
    status = conversation_status
    configured = list(dict.fromkeys(name for name in configured_admins if name))

    return {
        'labels': labels,
        'conversations': [{
            **labels_by_id[row.id],
            'dashboard': details[row.id],
            'id': row.id,
            'slug': row.slug,
            'title': row.title,
            'accessPolicy': row.access_policy,
            # The kind of restriction, so the Access column can name it: ``accessPolicy``
            # says ``invite_only`` for every gated consultation whatever its gating type.
            # None when it is not gated, and for a migrated row gated with no type yet.
            'gatingType': conversation_gating_type(row) if is_gated_conversation(row) else None,
            'status': status(row),
            'createdAt': row.created_at.isoformat() if row.created_at else None,
            'links': {
                'participant': f'/c/{row.slug}',
                'manage': conversation_link(row.id),
            },
        } for row in conversations],
        'configuredAdmins': configured,
        'globalAdmins': [{
            'participantId': row.id,
            'username': row.mw_username,
            'self': actor_id is not None and row.id == actor_id,
        } for row in global_admins if row.mw_username not in configured],
        'wikiOptions': wiki_options(),
        'phaseRoutes': [{
            'key': key,
            'label': route['label'],
            'description': route['description'],
        } for key, route in phase_routes.items()],
        'creation': {
            'mode': 'managed' if managed_creation else 'manual_polis_id',
            'defaultModerationPolicy': 'moderate',
        },
        'links': {'self': self_link},
    }


# The server's role identifiers, as `_conversation_role_label` (app.py) sends them, so the
# console's `roleLabel` maps them to its own words. Organizer outranks Moderator: someone
# who holds both rows for one consultation is shown as its organizer.
_HOME_ROLE_LABELS = {'organizer': 'Organizer', 'moderator': 'Moderator'}


def home_conversations_to_count(roles) -> list:
    """The consultations whose pending statements are worth asking Polis about: the live
    ones (active or paused). A closed or archived one has nothing left to moderate, so it
    is not queried and shows no count."""
    seen = {}
    for role in roles:
        conversation = role.conversation
        if conversation_status(conversation) in ('active', 'paused'):
            seen[conversation.id] = conversation
    return list(seen.values())


def build_admin_home(
    *, roles, open_flags: dict, pending_statements: dict, site_admin: bool, self_link: str,
    conversation_link, site_admin_link: str, labels_by_id: dict,
) -> dict:
    """The Admin home (#538): the consultations the caller holds a role in, and nothing else.

    ``roles`` are the caller's own ``AdminRole`` rows; a site admin's are listed like
    anyone's (site-wide access is not a role in a consultation, so it adds no rows).
    ``open_flags`` maps a conversation id to its open flag count, ``pending_statements``
    to its count of statements awaiting moderation, absent when unknown (Polis not
    reachable, or a closed or archived consultation that was not asked). No participant data:
    titles, the caller's own role, a status word and a count.
    """
    by_conversation: dict[int, tuple] = {}
    for role in roles:
        conversation = role.conversation
        held = by_conversation.get(conversation.id)
        if held is None or role.role == 'organizer':
            by_conversation[conversation.id] = (conversation, role.role)
    rows = sorted(
        by_conversation.values(),
        # Newest first, as the dashboard lists them; a row without a date goes last.
        key=lambda item: (item[0].created_at is not None, item[0].created_at or 0, item[0].id),
        reverse=True,
    )
    return {
        'conversations': [{
            **labels_by_id[conversation.id],
            'id': conversation.id,
            'title': conversation.title,
            'role': _HOME_ROLE_LABELS[role],
            'status': conversation_status(conversation),
            'openFlags': int(open_flags.get(conversation.id, 0)),
            'pendingStatements': pending_statements.get(conversation.id),
            'links': {'overview': conversation_link(conversation.id)},
        } for conversation, role in rows],
        'links': {
            'self': self_link,
            'siteAdminDashboard': site_admin_link if site_admin else None,
        },
    }


class ConversationSlugConflict(RuntimeError):
    pass


class ConversationCreationUpstreamFailed(RuntimeError):
    pass


class ConversationCreationSaveFailed(RuntimeError):
    def __init__(self, *, outcome_unknown: bool):
        self.outcome_unknown = outcome_unknown


class GlobalAdminParticipantNotFound(RuntimeError):
    pass


class GlobalAdminSelfRevoke(RuntimeError):
    """A site admin may not remove their own site admin access (owner, 2026-10-09)."""


class GlobalAdminConfiguredProtected(RuntimeError):
    """A site admin set in the server configuration cannot be removed in the app
    (owner, 2026-10-11)."""


class GlobalAdminAlreadyConfigured(RuntimeError):
    """A username set in the server configuration is already a site admin; granting it in
    the app as well would leave a grant the dashboard does not show (owner, 2026-10-11)."""


class DuplicateSeedStatementsUnavailable(RuntimeError):
    """The source's statements could not be read, so nothing was created (#408)."""


# What a duplicate always takes from its source (#408), besides the texts and the route the
# form sends. The access answers are copied only when the copy keeps the source's kind of
# access: a practice item made real, or an open one made invite-only, starts from that kind's
# own defaults, as New consultation does.
DUPLICATE_ALWAYS_FIELDS = (
    'language', 'recommended_quantities', 'argument_vote_method', 'argument_vote_data',
    'statement_moderation_policy',
)
DUPLICATE_ACCESS_FIELDS = (
    'gated', 'gating_type', 'eligibility_event_id', 'eligibility_label', 'announce',
    'information', 'results_shared', 'show_usernames', 'access_request_text',
)


def duplicate_fields(source, *, access_policy: str) -> dict:
    """The column values a duplicate of ``source`` takes over (#408).

    Never participants, contributions, invitations, codes, featured statements, results,
    report filters, the Phase 6 conversation, phase state or schedule: none of those is
    named here, so the copy gets a new consultation's defaults for them.
    """
    fields = {name: copy.deepcopy(getattr(source, name)) for name in DUPLICATE_ALWAYS_FIELDS}
    # A legacy row has no stored policy yet; a new consultation starts moderated.
    fields['statement_moderation_policy'] = fields['statement_moderation_policy'] or 'moderate'
    if access_policy == source.access_policy:
        fields.update({name: getattr(source, name) for name in DUPLICATE_ACCESS_FIELDS})
    return fields


# Which of the source's statements a duplicate re-creates (#408, owner 2026-12-20).
DUPLICATE_STATEMENT_CHOICES = ('none', 'seeds', 'approved', 'featured')


@dataclass(frozen=True)
class DuplicateStatement:
    """One statement to re-create on the copy, with where it came from."""
    source_tid: int
    text: str
    by_participant: bool
    meta: bool


def duplicate_statements(buckets, choice: str, *, featured_tids=frozenset()):
    """The source's statements to re-create on the copy (#408), or ``None`` when the
    source's statements could not be read.

    ``choice``: ``seeds``, the organizers' seed statements, pending and approved;
    ``approved``, every approved statement, seeds and participants' alike; ``featured``,
    the approved featured statements, in their current Polis wording (the copy gets the
    text, not the featured mark). Hidden statements (moderated out) are never taken, and a
    meta statement only when it is approved; it stays meta in the copy. Repeated wording
    is taken once. Seeds sent before #616 sit in Polis HTML-escaped; they are unescaped
    once, as the seed import's duplicate check reads them.
    """
    if buckets is None:
        return None
    pending, approved, _hidden = buckets

    def tid(row):
        try:
            return int(row.get('tid'))
        except (TypeError, ValueError):
            return None

    if choice == 'seeds':
        candidates = [(row, True) for row in approved if row.get('is_seed')]
        candidates += [(row, False) for row in pending if row.get('is_seed')]
    elif choice == 'approved':
        candidates = [(row, True) for row in approved]
    elif choice == 'featured':
        # Approved only: a pending statement nobody has moderated is not copied, as the
        # copy would approve it.
        candidates = [(row, True) for row in approved if tid(row) in featured_tids]
    else:
        return []
    statements, seen = [], set()
    for row, is_approved in candidates:
        if row.get('is_meta') and not is_approved:
            continue
        text = clean_text(html.unescape(str(row.get('txt') or '')))
        if not text or text.casefold() in seen or tid(row) is None:
            continue
        seen.add(text.casefold())
        statements.append(DuplicateStatement(
            source_tid=tid(row), text=text, by_participant=not row.get('is_seed'),
            meta=bool(row.get('is_meta')),
        ))
    return statements


@dataclass(frozen=True)
class ConversationCreationResult:
    conversation: object


def create_conversation(
    *, fields: dict, existing_slug: bool, managed_creation: bool,
    create_upstream, conversation_factory, session, audit,
    upstream_errors: tuple[type[Exception], ...],
) -> ConversationCreationResult:
    if existing_slug:
        raise ConversationSlugConflict()
    upstream_created = False
    if managed_creation:
        try:
            polis_id = create_upstream(fields['title'])
            upstream_created = True
        except upstream_errors as exc:
            raise ConversationCreationUpstreamFailed() from exc
    else:
        polis_id = fields['polis_id']

    conversation = conversation_factory(polis_id)
    session.add(conversation)
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        if not upstream_created:
            raise ConversationSlugConflict() from exc
        raise ConversationCreationSaveFailed(outcome_unknown=True) from exc
    except SQLAlchemyError as exc:
        session.rollback()
        raise ConversationCreationSaveFailed(
            outcome_unknown=upstream_created,
        ) from exc
    audit(conversation.id, conversation.slug)
    return ConversationCreationResult(conversation=conversation)


def set_global_admin(
    *, participant, granted: bool, session, audit, actor_id: int | None = None,
    configured_usernames=(),
) -> bool:
    if participant is None:
        raise GlobalAdminParticipantNotFound()
    # Each refusal comes before anything is written: no change, no audit row. A configured
    # site admin is refused first, so removing one's own configured access says why (the
    # configuration) rather than the self-revoke rule.
    if participant.mw_username and participant.mw_username in configured_usernames:
        raise GlobalAdminAlreadyConfigured() if granted else GlobalAdminConfiguredProtected()
    if not granted and actor_id is not None and participant.id == actor_id:
        raise GlobalAdminSelfRevoke()
    changed = bool(participant.is_global_admin) != granted
    if changed:
        participant.is_global_admin = granted
        session.commit()
        audit(participant.id, granted)
    else:
        session.commit()
    return changed
