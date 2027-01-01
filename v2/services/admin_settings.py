"""Conversation settings projection and convergent update commands."""

from dataclasses import dataclass

from collections.abc import Callable

from db import GATING_TYPES
from services.access import (
    conversation_gating_type, is_demo_conversation, is_gated_conversation,
)
from services import consultation_setup
from services.beta_features import beta_features
from services.invites import invite_joined_people, joined_people_to_invite
from services.markdown_text import render_markdown
from services.eligibility_policies import (
    EligibilityPolicyRefused, find_policy, resolve_policy_choice,
)
from services.reminders import DEFAULT_REMINDER_CHANNELS, REMINDER_CHANNEL_CHOICES


class AccessSettingsLocked(ValueError):
    """Raised when a setting can no longer change because the round has started.

    Today only ``access_policy``: a consultation cannot move into or out of practice.
    """

    def __init__(self, field: str):
        super().__init__(field)
        self.field = field


class InvalidAccessSettings(ValueError):
    """Raised when the explicit gated settings are internally inconsistent."""


class DemoSwitchForbidden(PermissionError):
    """Raised when someone other than a site admin moves a process into or out of demo."""


# A demo process has no access settings of its own: anyone may enter (logged out
# too), nothing gates it, everyone can see it, and usernames are never shown. These
# are the values stored for every demo row, by migration e1f2a3b4c5d6 for existing
# rows and by every write since, so the stored settings say what demo means instead
# of leaving it implied by ``access_policy``.
DEMO_ACCESS_SETTINGS = {
    'gated': False,
    'gating_type': None,
    'announce': True,
    'information': True,
    'results_shared': True,
    'show_usernames': False,
}


# The flags of the round's stages, every stage after Preparation in app.PHASE_SEQUENCE (a
# structural test keeps the two equal; services cannot import app). The current one is
# turned off when the round moves on, so no single flag says the round has started.
ROUND_PHASE_FLAGS = (
    'phase_submission', 'phase_personal_results', 'phase_argument_mapping',
    'phase_cleanup', 'phase_informed_voting', 'phase_public_results',
)


def round_has_started(conversation) -> bool:
    """Whether the round has ever started: closed, or any stage after Preparation is on.

    Owner Q117: once it has, practice contributions are in it, so a practice consultation
    can no longer become a real one, also from Featured selection on and after close.
    """
    return (getattr(conversation, 'closed_at', None) is not None
            or any(getattr(conversation, flag, False) for flag in ROUND_PHASE_FLAGS))


def apply_demo_access_settings(conversation) -> None:
    """Store demo's fixed access answers on a new demo conversation."""
    for field, value in DEMO_ACCESS_SETTINGS.items():
        setattr(conversation, field, value)


def build_admin_settings(
    *, conversation, recommendation_tiers: dict, recommendation_profile: dict,
    phase_route_label: str, can_edit: bool, self_link: str, lifecycle_link: str,
    can_switch_demo: bool = False, eligibility_policies: list[dict] | None = None,
    people_affected: bool = False, can_duplicate: bool = False, home_wiki_locked: bool = False,
) -> dict:
    event_id = conversation.eligibility_event_id or ''
    return {
        'conversation': {
            'id': conversation.id,
            'slug': conversation.slug,
            'title': conversation.title,
            # Optional (#688): mails and reminders use the full title when it is empty.
            'shortTitle': conversation.short_title or '',
            'homeWiki': conversation.reminder_wiki,
            'homeWikiLocked': home_wiki_locked,
            'homeLanguage': conversation.language,
            'argumentTarget': (conversation.recommended_quantities or {}).get('argument_target'),
            'wikiOptions': consultation_setup.wiki_options(),
            'introHtml': render_markdown(conversation.intro_text),
            'outroHtml': render_markdown(conversation.outro_text),
            'introMarkdown': conversation.intro_text or '',
            'outroMarkdown': conversation.outro_text or '',
            'accessPolicy': conversation.access_policy,
            'gated': is_gated_conversation(conversation),
            'gatingType': conversation_gating_type(conversation),
            'announce': bool(getattr(conversation, 'announce', False)),
            'information': bool(getattr(conversation, 'information', False)),
            'resultsShared': bool(getattr(conversation, 'results_shared', False)),
            'showUsernames': bool(getattr(conversation, 'show_usernames', False)),
            'accessRequestText': getattr(conversation, 'access_request_text', None),
            'phaseRoute': conversation.phase_route,
            'phaseRouteLabel': phase_route_label,
            'polisId': conversation.polis_id,
            # New statements closed by hand (#304 part a); rewordings stay open.
            'newStatementsClosed': bool(conversation.new_statements_closed),
            # Which channels reminders may use (owner Q161, Q162).
            'reminderChannels': (conversation.reminder_channels
                                 if conversation.reminder_channels in REMINDER_CHANNEL_CHOICES
                                 else DEFAULT_REMINDER_CHANNELS),
        },
        'recommendations': {
            'tier': recommendation_profile['tier'],
            'tiers': [{
                'key': key,
                'label': values['label'],
                'quantities': {
                    quantity: value for quantity, value in values.items()
                    if quantity != 'label'
                },
            } for key, values in recommendation_tiers.items()],
        },
        'eligibility': {
            'configured': bool(event_id),
            'eventId': event_id,
            'label': conversation.eligibility_label,
            # The stored policy when it is on canivote's list (#530), so a viewer who may not
            # change it still reads its rules. Only filled for such a viewer: an editor reads
            # the list from GET /admin/eligibility-policies instead.
            'policy': find_policy(eligibility_policies, event_id),
        },
        # Once the round has started a consultation moves neither out of practice (Q117)
        # nor into it (the move could not be undone), so the switch is not offered.
        # ``duplicate``: this viewer may duplicate the consultation (site admins, #408); a
        # practice one whose round has started is offered "duplicate as a real one" instead.
        'capabilities': {'edit': can_edit, 'switchDemo': (
            can_edit and can_switch_demo and not round_has_started(conversation)),
            'duplicate': bool(can_duplicate)},
        # Settings > Beta: ``changeable`` is about time only; who may change is ``edit``.
        'betaFeatures': beta_features(conversation),
        # What a change of the admission answer can touch (owner Q134: a question, not a
        # ban). ``peopleAffected``: someone has joined or an invitation is stored, so the
        # organizer is told who keeps access (#556); only the yes or no leaves the server.
        'accessChange': {
            'roundStarted': round_has_started(conversation),
            'peopleAffected': bool(people_affected),
        },
        'links': {'self': self_link, 'lifecycle': lifecycle_link},
    }


@dataclass(frozen=True)
class SettingsUpdateResult:
    changed: bool
    changed_fields: list[str]


def update_reminder_channels(*, conversation, channels: str, session, audit) -> bool:
    """Store which channels this consultation's reminders may use (owner Q161, Q162).
    The caller has checked that ``channels`` is one of ``REMINDER_CHANNEL_CHOICES``."""
    if channels not in REMINDER_CHANNEL_CHOICES:
        raise ValueError(channels)
    changed = conversation.reminder_channels != channels
    if changed:
        conversation.reminder_channels = channels
    session.commit()
    if changed:
        audit('conversation.reminder_channels.set', conv_id=conversation.id, channels=channels)
    return changed


def update_new_statements_closed(*, conversation, closed: bool, session, audit) -> bool:
    """Close or reopen new participant statements by hand (#304 part a). Rewordings,
    votes and staff seeding are not affected. The audit row carries ids and the value only."""
    if not isinstance(closed, bool):
        raise ValueError(closed)
    changed = bool(conversation.new_statements_closed) != closed
    if changed:
        conversation.new_statements_closed = closed
    session.commit()
    if changed:
        audit('conversation.new_statements_closed.set', conv_id=conversation.id, closed=closed)
    return changed


def update_recommendation_tier(
    *, conversation, tier: str, session, audit,
) -> bool:
    desired = consultation_setup.quantities(tier, conversation.recommended_quantities, {})
    changed = conversation.recommended_quantities != desired
    if changed:
        conversation.recommended_quantities = desired
    session.commit()
    if changed:
        audit('recommendations.set', conv_id=conversation.id, tier=tier)
    return changed


# A change to one of these changes who gets in (``access_policy`` for practice and for rows
# from before the explicit settings).
ACCESS_FIELDS = frozenset({'access_policy', 'gated', 'gating_type', 'eligibility_event_id'})


def update_conversation_settings(
    *, conversation, title: str, intro_markdown: str, outro_markdown: str,
    access_policy: str, eligibility_event_id: str, eligibility_label: str,
    tier: str, session, audit,
    gated: bool | None = None, gating_type: str | None = None,
    announce: bool = False, information: bool = False,
    results_shared: bool = False, show_usernames: bool = False,
    access_request_text: str | None = None,
    may_switch_demo: bool = False,
    eligibility_policies: Callable[[], list[dict] | None] = lambda: None,
    eligibility_configured: bool = True,
    short_title: str | None = None,
    setup: dict | None = None,
    participation_ended: bool | None = None,
) -> SettingsUpdateResult:
    # The legacy access-policy representation remains accepted for old clients,
    # but every new write is normalised to the explicit gated settings.
    legacy_access_input = gated is None
    if gated is None:
        gated = access_policy == 'invite_only'
        if gated and gating_type is None:
            gating_type = 'invite_only'
    if not isinstance(gated, bool):
        raise InvalidAccessSettings('gated must be boolean')

    demo = access_policy == 'demo'
    if (demo != (conversation.access_policy == 'demo')) and not may_switch_demo:
        # Switching is for correcting a mistake, so it stays with site admins.
        raise DemoSwitchForbidden()
    if (demo != (conversation.access_policy == 'demo')) and round_has_started(conversation):
        # Once a round has started, practice contributions are in it; a real consultation
        # cannot start from them, with or without a policy or a gate (owner Q117, Q119).
        # Also later in the round and after close, when Explore's own flag is off again.
        # The other way is refused from the same moment: a real consultation that moved
        # into practice could never come back.
        raise AccessSettingsLocked('access_policy')
    if demo:
        if gated:
            raise InvalidAccessSettings('A demo consultation cannot be gated.')
        gated = DEMO_ACCESS_SETTINGS['gated']
        gating_type = DEMO_ACCESS_SETTINGS['gating_type']
        announce = DEMO_ACCESS_SETTINGS['announce']
        information = DEMO_ACCESS_SETTINGS['information']
        results_shared = DEMO_ACCESS_SETTINGS['results_shared']
        show_usernames = DEMO_ACCESS_SETTINGS['show_usernames']
    if gating_type is not None and gating_type not in GATING_TYPES:
        raise InvalidAccessSettings('unsupported gating type')
    if gated and gating_type is None:
        # A migrated event-id conversation is allowed to remain unconfigured, but
        # a new gated process must choose a provider before it can admit anyone.
        gating_type = conversation_gating_type(conversation)
    if (gated and gating_type is None and not legacy_access_input
            and not getattr(conversation, 'gated', False)):
        raise InvalidAccessSettings('a gated conversation needs a gating type')
    if not gated:
        gating_type = None
        if not demo:
            # Announce is a setting of a restricted consultation (owner B5-3): an open one
            # is listed anyway, so nothing is stored for it, and a later gate starts
            # unannounced instead of with an answer nobody saw being given.
            announce = False

    # A policy is checked only under wiki-based access (owner, 2026-12-02, answer 2b):
    # an open, invite-only, access-code or practice consultation never asks canivote, so
    # its save clears the pair rather than keep a policy nothing reads. A legacy row that
    # is gated with no provider yet keeps its stored pair until a provider is chosen.
    keeps_policy = gating_type == 'wiki_based' or (gated and gating_type is None)
    if not keeps_policy:
        eligibility_event_id = ''
        eligibility_label = ''
    # Only a policy on canivote's list is stored (#530); raises EligibilityPolicyRefused.
    choice = resolve_policy_choice(
        requested_id=eligibility_event_id, requested_label=eligibility_label,
        stored_id=conversation.eligibility_event_id, policies=eligibility_policies,
        configured=eligibility_configured,
    )

    # ``gated``, ``gating_type`` and ``show_usernames`` may change at any stage (owner
    # Q134, 2026-12-09): the server does not refuse a narrower answer, and everyone who
    # joined and has access keeps it (#556, below).
    # Wiki-based access with no policy would admit nobody: refused (owner, 2026-12-09,
    # Q126).
    if gating_type == 'wiki_based' and not choice.event_id:
        raise EligibilityPolicyRefused('eligibility_policy_unlisted')

    legacy_policy = (
        'demo' if access_policy == 'demo'
        else 'invite_only' if gated else 'public'
    )
    desired = {
        'title': title.strip(),
        # ``None`` from an older client that does not send it: left as it is (#688).
        **({'short_title': short_title.strip() or None} if short_title is not None else {}),
        'intro_text': intro_markdown.strip(),
        'outro_text': outro_markdown.strip(),
        'access_policy': legacy_policy,
        'gated': gated,
        'gating_type': gating_type,
        'announce': bool(announce),
        'information': bool(information),
        'results_shared': bool(results_shared),
        'show_usernames': bool(show_usernames),
        'access_request_text': (access_request_text or '').strip() or None,
        'eligibility_event_id': choice.event_id or None,
        'eligibility_label': choice.label or None,
        'recommended_quantities': consultation_setup.quantities(
            tier, conversation.recommended_quantities, setup or {},
        ),
        **consultation_setup.setup_changes(setup or {}),
    }
    changed_fields = sorted(
        field for field, value in desired.items()
        if getattr(conversation, field) != value
    )
    # People who joined keep access when the answer changes (#556): those who have it under
    # the old one are invited, in this same transaction. Practice has no people who joined
    # a consultation, so nobody is carried out of it.
    access_changes = (bool(ACCESS_FIELDS.intersection(changed_fields))
                      and not is_demo_conversation(conversation))
    keep = (joined_people_to_invite(conversation, participation_ended=participation_ended)
            if access_changes else [])
    for field in changed_fields:
        setattr(conversation, field, desired[field])
    audited = {'fields': changed_fields}
    if access_changes:
        session.flush()
        audited['invited'] = invite_joined_people(session, conversation, keep)
    session.commit()
    if changed_fields:
        audit(
            'conversation.settings.update', conv_id=conversation.id, **audited,
        )
    return SettingsUpdateResult(bool(changed_fields), changed_fields)
