"""Features on trial that an organizer can switch on for one consultation (Settings > Beta).

One entry per feature says whether it is on, whether it can still change, and how to switch
it. The endpoint, the audit operation and the settings payload are shared, so another
feature needs an entry here, one in openapi.json and its texts on the page.
"""

from collections.abc import Callable
from dataclasses import dataclass

from services.arguments_version import arguments_started, set_arguments_beta, uses_beta
from services.explore_packs import (
    explore_started, set_shows_pack_results, shows_pack_results,
)


class BetaFeatureLocked(RuntimeError):
    """The feature can no longer be switched in this consultation."""


@dataclass(frozen=True)
class BetaFeature:
    is_on: Callable[..., bool]
    is_locked: Callable[..., bool]
    switch: Callable[..., None]


BETA_FEATURES = {
    # Arguments with one open list of reasons (#400).
    'arguments': BetaFeature(uses_beta, arguments_started, set_arguments_beta),
    # Explore with the results of each pack while it runs (#505).
    'explore_packs': BetaFeature(shows_pack_results, explore_started, set_shows_pack_results),
}


def beta_features(conversation) -> list[dict]:
    return [{
        'key': key, 'enabled': feature.is_on(conversation),
        'changeable': not feature.is_locked(conversation),
    } for key, feature in BETA_FEATURES.items()]


def switch_beta_feature(*, conversation, key: str, enabled: bool, session, audit) -> bool:
    """Switch one feature. The caller has checked the role, and holds the row lock that a
    phase move takes too, so the start of a phase and a change cannot pass each other."""
    feature = BETA_FEATURES[key]
    changed = feature.is_on(conversation) != enabled
    if changed:
        if feature.is_locked(conversation):
            session.rollback()
            raise BetaFeatureLocked()
        feature.switch(conversation, enabled)
    conversation_id = conversation.id
    session.commit()
    if changed:
        audit('conversation.beta_feature.set', conv_id=conversation_id, feature=key,
              enabled=enabled)
    return changed
