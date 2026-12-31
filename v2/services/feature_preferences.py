"""Optional interface features (#677). Only an explicit choice follows an account.

Wikimedia accounts carry their choices between consultations. An access-code account
belongs to one consultation and a practice guest keeps its own choices for that session.
"""

from db import AuditEvent, FeaturePreference, Participant, db

GROUP_REWORDINGS = 'groupRewordings'
DEFAULTS = {
    'writingTips': True,
    GROUP_REWORDINGS: False,
    'statementChecks': True,
    'nextStatementTip': True,
    'rewordTip': True,
    'proposeTip': True,
    'argumentsTip': True,
    'reportTip': True,
}


def is_enabled(account: Participant, feature: str) -> bool:
    row = db.session.get(FeaturePreference, (account.id, feature))
    return row.enabled if row else DEFAULTS[feature]


def read(account: Participant) -> dict:
    stored = {row.feature: row.enabled for row in
              FeaturePreference.query.filter_by(participant_id=account.id)}
    return {key: {'default': default, 'choice': stored.get(key)}
            for key, default in DEFAULTS.items()}


def set_preference(account: Participant, feature: str, enabled: bool) -> dict:
    """Replace just one preference, even when two devices change different settings."""
    if feature not in DEFAULTS or not isinstance(enabled, bool):
        raise ValueError('Unknown feature or invalid preference')
    # Serialize first writes on the account, even when no preference row exists yet.
    Participant.query.filter_by(id=account.id).with_for_update().one()
    row = FeaturePreference.query.filter_by(
        participant_id=account.id, feature=feature,
    ).with_for_update().one_or_none()
    previous = row.enabled if row else DEFAULTS[feature]
    if feature == GROUP_REWORDINGS and previous != enabled:
        # Keep the transition atomic with the setting. No consultation, statement,
        # pseudonym or answer belongs in the participant's order history (#506).
        db.session.add(AuditEvent(
            actor_participant_id=account.id, operation='explore.family_order',
            detail={'mode': 'family' if enabled else 'mixed'},
        ))
    if row is None:
        row = FeaturePreference(participant_id=account.id, feature=feature)
        db.session.add(row)
    row.enabled = enabled
    db.session.commit()
    return read(account)
