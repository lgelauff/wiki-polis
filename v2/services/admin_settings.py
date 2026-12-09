"""Conversation settings projection and convergent update commands."""

from dataclasses import dataclass

from collections.abc import Callable

from db import GATING_TYPES, Participation
from services.access import conversation_gating_type, is_gated_conversation
from services.eligibility_policies import (
    EligibilityPolicyRefused, find_policy, resolve_policy_choice,
)


class AccessSettingsLocked(ValueError):
    """Raised when a preparation-only access setting changes after Explore."""

    def __init__(self, field: str):
        super().__init__(field)
        self.field = field


class InvalidAccessSettings(ValueError):
    """Raised when the explicit gated settings are internally inconsistent."""


class DemoSwitchForbidden(PermissionError):
    """Raised when someone other than a site admin moves a process into or out of demo."""


class DemoConsentMissing(ValueError):
    """Raised when a practice process with participants who never ticked the consent would
    become a real one (#518).

    A practice auto-join records the consent only at its first contribution, and a real
    conversation never asks again, so switching now would carry those participations into
    a real consultation without a consent record. They are asked at their next
    contribution in the practice conversation; the switch is possible once all have.
    """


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


def apply_demo_access_settings(conversation) -> None:
    """Store demo's fixed access answers on a new demo conversation."""
    for field, value in DEMO_ACCESS_SETTINGS.items():
        setattr(conversation, field, value)


def build_admin_settings(
    *, conversation, recommendation_tiers: dict, recommendation_profile: dict,
    phase_route_label: str, can_edit: bool, self_link: str, lifecycle_link: str,
    can_switch_demo: bool = False, eligibility_policies: list[dict] | None = None,
) -> dict:
    event_id = conversation.eligibility_event_id or ''
    return {
        'conversation': {
            'id': conversation.id,
            'slug': conversation.slug,
            'title': conversation.title,
            'introHtml': conversation.intro_text or '',
            'outroHtml': conversation.outro_text or '',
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
        'capabilities': {'edit': can_edit, 'switchDemo': can_edit and can_switch_demo},
        'locks': {
            'gated': bool(conversation.phase_submission),
            'gatingType': bool(conversation.phase_submission),
            'showUsernames': bool(conversation.phase_submission),
        },
        'links': {'self': self_link, 'lifecycle': lifecycle_link},
    }


@dataclass(frozen=True)
class SettingsUpdateResult:
    changed: bool
    changed_fields: list[str]


def update_recommendation_tier(
    *, conversation, tier: str, session, audit,
) -> bool:
    desired = {'tier': tier}
    changed = conversation.recommended_quantities != desired
    if changed:
        conversation.recommended_quantities = desired
    session.commit()
    if changed:
        audit('recommendations.set', conv_id=conversation.id, tier=tier)
    return changed


def update_conversation_settings(
    *, conversation, title: str, intro_html: str, outro_html: str,
    access_policy: str, eligibility_event_id: str, eligibility_label: str,
    tier: str, sanitise, session, audit,
    gated: bool | None = None, gating_type: str | None = None,
    announce: bool = False, information: bool = False,
    results_shared: bool = False, show_usernames: bool = False,
    access_request_text: str | None = None,
    may_switch_demo: bool = False,
    eligibility_policies: Callable[[], list[dict] | None] = lambda: None,
    eligibility_configured: bool = True,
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
    if conversation.access_policy == 'demo' and not demo and Participation.query.filter_by(
            conversation_id=conversation.id, consent_at=None).first() is not None:
        raise DemoConsentMissing()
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

    locked_fields = {
        'gated': gated,
        'gating_type': gating_type,
        'show_usernames': bool(show_usernames),
    }
    if conversation.phase_submission:
        for field, desired in locked_fields.items():
            current = getattr(conversation, field, None)
            # A public+event migration is deliberately gated but has no
            # provider selected. It may choose its first provider after
            # Explore starts; subsequent provider changes remain locked.
            if (field == 'gating_type' and current is None
                    and getattr(conversation, 'gated', False)):
                continue
            if current != desired:
                raise AccessSettingsLocked(field)
    # Wiki-based access with no policy would admit nobody: refused (owner, 2026-12-09,
    # Q126), after the Explore lock, which is the more basic answer.
    if gating_type == 'wiki_based' and not choice.event_id:
        raise EligibilityPolicyRefused('eligibility_policy_unlisted')

    legacy_policy = (
        'demo' if access_policy == 'demo'
        else 'invite_only' if gated else 'public'
    )
    desired = {
        'title': title.strip(),
        'intro_text': sanitise(intro_html),
        'outro_text': sanitise(outro_html),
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
        'recommended_quantities': {'tier': tier},
    }
    changed_fields = sorted(
        field for field, value in desired.items()
        if getattr(conversation, field) != value
    )
    for field in changed_fields:
        setattr(conversation, field, desired[field])
    session.commit()
    if changed_fields:
        audit(
            'conversation.settings.update', conv_id=conversation.id,
            fields=changed_fields,
        )
    return SettingsUpdateResult(bool(changed_fields), changed_fields)
