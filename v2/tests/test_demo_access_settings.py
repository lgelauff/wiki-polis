"""Demo's fixed access answers: the backfill, the settings guard, creation.

A demo consultation has no access settings of its own. It is never gated, everyone can
see it, and usernames are never shown; these values are stored, not implied. Only a
site admin may move a consultation into or out of demo.
"""

from datetime import datetime, timezone
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from db import AdminRole, Conversation, Participation, db
from tests.conftest import login


MIGRATION_PATH = (
    Path(__file__).parents[1] / 'migrations' / 'versions'
    / 'e1f2a3b4c5d6_store_demo_access_settings.py'
)
FIXED = {
    'gated': False, 'gating_type': None, 'announce': True, 'information': True,
    'results_shared': True, 'show_usernames': False,
}


def _stored(conversation):
    db.session.refresh(conversation)
    return {field: getattr(conversation, field) for field in FIXED}


def _body(conversation, **overrides):
    body = {
        'title': conversation.title, 'introMarkdown': '', 'outroMarkdown': '',
        'accessPolicy': conversation.access_policy,
        'gated': False, 'gatingType': None,
        'announce': False, 'information': False, 'resultsShared': False,
        'showUsernames': False, 'accessRequestText': None,
        'eligibilityEventId': '', 'eligibilityLabel': '',
        'recommendationTier': 'medium',
    }
    body.update(overrides)
    return body


def _organizer(client, conversation, participant):
    db.session.add(AdminRole(
        participant_id=participant.id, conversation_id=conversation.id,
        role='organizer',
    ))
    db.session.commit()
    login(client, 'testuser')


def _endpoint(conversation):
    return f'/api/v1/admin/conversations/{conversation.id}/settings'


# ── backfill ────────────────────────────────────────────────────────────────


def _migration_module():
    spec = spec_from_file_location('demo_access_migration', MIGRATION_PATH)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_backfill_stores_the_fixed_answers_on_demo_rows_only():
    migration = _migration_module()
    engine = sa.create_engine('sqlite://')
    metadata = sa.MetaData()
    sa.Table(
        'conversations', metadata,
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('access_policy', sa.String(20), nullable=False),
        sa.Column('gated', sa.Boolean, nullable=False),
        sa.Column('gating_type', sa.String(32), nullable=True),
        sa.Column('announce', sa.Boolean, nullable=False),
        sa.Column('information', sa.Boolean, nullable=False),
        sa.Column('results_shared', sa.Boolean, nullable=False),
        sa.Column('show_usernames', sa.Boolean, nullable=False),
    )
    metadata.create_all(engine)
    columns = ('id, access_policy, gated, gating_type, announce, information,'
               ' results_shared, show_usernames')
    with engine.begin() as connection:
        connection.execute(sa.text(
            f"""
            INSERT INTO conversations ({columns}) VALUES
                (1, 'demo', 1, 'invite_only', 0, 0, 0, 1),
                (2, 'demo', 0, NULL, 0, 1, 0, 0),
                (3, 'invite_only', 1, 'voucher', 0, 0, 0, 1),
                (4, 'public', 0, NULL, 0, 0, 0, 0)
            """
        ))
        migration.op = Operations(MigrationContext.configure(connection))
        migration.upgrade()
        migration.upgrade()  # idempotent

        rows = {row['id']: dict(row) for row in connection.execute(sa.text(
            f'SELECT {columns} FROM conversations ORDER BY id'
        )).mappings()}

    fixed = {'gated': 0, 'gating_type': None, 'announce': 1, 'information': 1,
             'results_shared': 1, 'show_usernames': 0}
    for demo_id in (1, 2):
        assert {k: rows[demo_id][k] for k in fixed} == fixed
    assert rows[3] == {
        'id': 3, 'access_policy': 'invite_only', 'gated': 1, 'gating_type': 'voucher',
        'announce': 0, 'information': 0, 'results_shared': 0, 'show_usernames': 1,
    }
    assert rows[4]['announce'] == 0 and rows[4]['gated'] == 0


# ── the settings guard ──────────────────────────────────────────────────────


def test_site_admin_switch_to_demo_stores_the_fixed_answers(
    admin_client, conversation,
):
    conversation.show_usernames = True
    db.session.commit()

    response = admin_client.put(_endpoint(conversation), json=_body(
        conversation, accessPolicy='demo', showUsernames=True,
    ))

    assert response.status_code == 200
    assert conversation.access_policy == 'demo'
    assert _stored(conversation) == FIXED
    settings = response.get_json()['data']['settings']['conversation']
    assert settings['gated'] is False
    assert settings['resultsShared'] is True
    assert settings['showUsernames'] is False


def test_demo_with_a_gate_is_refused_and_nothing_is_stored(
    admin_client, conversation,
):
    conversation.access_policy = 'demo'
    for field, value in FIXED.items():
        setattr(conversation, field, value)
    db.session.commit()

    response = admin_client.put(_endpoint(conversation), json=_body(
        conversation, title='Changed', gated=True, gatingType='invite_only',
    ))

    assert response.status_code == 400
    assert response.get_json()['error'] == {
        'code': 'validation_failed',
        'message': 'A demo consultation cannot be gated.',
    }
    db.session.refresh(conversation)
    assert conversation.title != 'Changed'
    assert _stored(conversation) == FIXED


def test_organizer_cannot_switch_into_demo(client, conversation, participant):
    _organizer(client, conversation, participant)

    response = client.put(_endpoint(conversation), json=_body(
        conversation, accessPolicy='demo',
    ))

    assert response.status_code == 403
    assert response.get_json()['error']['code'] == 'forbidden'
    db.session.refresh(conversation)
    assert conversation.access_policy == 'public'


def test_organizer_cannot_switch_out_of_demo(client, conversation, participant):
    conversation.access_policy = 'demo'
    db.session.commit()
    _organizer(client, conversation, participant)

    response = client.put(_endpoint(conversation), json=_body(
        conversation, accessPolicy='public',
    ))

    assert response.status_code == 403
    db.session.refresh(conversation)
    assert conversation.access_policy == 'demo'


def test_switching_practice_to_real_is_not_blocked_by_participations_without_consent(
    app, admin_client, conversation, participant,
):
    """Visitors who only opened the practice conversation, and practice participants from
    before #518, have no consent record; neither blocks the switch (Q73). The rows are
    made by the real auto-join path: a signed-out guest and a signed-in user each open
    the practice workspace."""
    from flask import g
    conversation.access_policy = 'demo'
    db.session.commit()
    guest = app.test_client()
    assert guest.get(f'/api/v1/conversations/{conversation.slug}/workspace').status_code == 200
    g.pop('participant', None)  # the fixture's app context outlives one request
    viewer = app.test_client()
    login(viewer, 'testuser')
    assert viewer.get(f'/api/v1/conversations/{conversation.slug}/workspace').status_code == 200
    g.pop('participant', None)
    rows = Participation.query.filter_by(conversation_id=conversation.id).all()
    assert len(rows) == 2
    assert all(row.consent_at is None for row in rows)

    response = admin_client.put(_endpoint(conversation), json=_body(
        conversation, accessPolicy='public',
    ))

    assert response.status_code == 200, response.get_json()
    db.session.refresh(conversation)
    assert conversation.access_policy == 'public'


def test_organizer_saves_a_demo_consultation_and_its_answers_stay_fixed(
    client, conversation, participant,
):
    conversation.access_policy = 'demo'
    db.session.commit()
    _organizer(client, conversation, participant)

    response = client.put(_endpoint(conversation), json=_body(
        conversation, title='Renamed demo', announce=False, showUsernames=True,
    ))

    assert response.status_code == 200
    assert conversation.title == 'Renamed demo'
    assert conversation.access_policy == 'demo'
    assert _stored(conversation) == FIXED


def test_saving_without_the_legacy_alias_keeps_a_demo_item_in_demo(
    admin_client, conversation,
):
    """The field set without accessPolicy must not read as "switch to public"."""
    conversation.access_policy = 'demo'
    db.session.commit()
    body = _body(conversation)
    del body['accessPolicy']

    response = admin_client.put(_endpoint(conversation), json=body)

    assert response.status_code == 200, response.get_json()
    db.session.refresh(conversation)
    assert conversation.access_policy == 'demo'
    assert _stored(conversation) == FIXED


def test_organizer_saves_a_demo_item_without_the_legacy_alias(
    client, conversation, participant,
):
    conversation.access_policy = 'demo'
    db.session.commit()
    _organizer(client, conversation, participant)
    body = _body(conversation, title='Renamed')
    del body['accessPolicy']

    response = client.put(_endpoint(conversation), json=body)

    assert response.status_code == 200, response.get_json()
    db.session.refresh(conversation)
    assert conversation.access_policy == 'demo'


def test_a_gate_on_a_demo_item_without_the_alias_is_refused_not_a_switch(
    admin_client, conversation,
):
    """gated=true without accessPolicy is a gate on a demo item, not a move out of demo."""
    conversation.access_policy = 'demo'
    db.session.commit()
    before = _stored(conversation)
    body = _body(conversation, gated=True, gatingType='invite_only')
    del body['accessPolicy']

    response = admin_client.put(_endpoint(conversation), json=body)

    assert response.status_code == 400
    assert response.get_json()['error']['message'] == 'A demo consultation cannot be gated.'
    db.session.refresh(conversation)
    assert conversation.access_policy == 'demo'
    assert _stored(conversation) == before


def test_organizer_may_edit_but_not_switch_demo(client, conversation, participant):
    _organizer(client, conversation, participant)

    caps = client.get(_endpoint(conversation)).get_json()['data']['capabilities']

    assert caps == {'edit': True, 'switchDemo': False, 'duplicate': False}


def test_moderator_may_neither_edit_nor_switch_demo(client, conversation, participant):
    db.session.add(AdminRole(
        participant_id=participant.id, conversation_id=conversation.id,
        role='moderator',
    ))
    db.session.commit()
    login(client, 'testuser')

    caps = client.get(_endpoint(conversation)).get_json()['data']['capabilities']

    assert caps == {'edit': False, 'switchDemo': False, 'duplicate': False}


def test_site_admin_sees_the_switch_demo_capability(admin_client, conversation):
    caps = admin_client.get(_endpoint(conversation)).get_json()['data']['capabilities']
    assert caps == {'edit': True, 'switchDemo': True, 'duplicate': True}


# ── creation ────────────────────────────────────────────────────────────────


def test_new_demo_consultation_stores_the_fixed_answers(admin_client):
    response = admin_client.post('/api/v1/admin/conversations', json={
        'slug': 'new-demo', 'title': 'New demo', 'introMarkdown': '', 'outroMarkdown': '',
        'homeWiki': 'metawiki', 'homeLanguage': 'en',
        'accessPolicy': 'demo', 'phaseRoute': 'default_7',
        'eligibilityEventId': '', 'eligibilityLabel': '', 'polisId': 'dem1234567',
    })

    assert response.status_code == 201
    conversation = Conversation.query.filter_by(slug='new-demo').one()
    assert _stored(conversation) == FIXED


# ── Q117: leaving practice is refused once a round has started ──────────────

LEAVE_PRACTICE = (
    pytest.param(False, None, '', id='open-no-policy'),
    pytest.param(False, None, 'nlwiki-stemprocedure', id='open-with-policy'),
    pytest.param(True, 'invite_only', '', id='gated-no-policy'),
    pytest.param(True, 'wiki_based', 'nlwiki-stemprocedure', id='gated-with-policy'),
)


@pytest.mark.parametrize(('gated', 'gating_type', 'policy'), LEAVE_PRACTICE)
def test_leaving_practice_before_the_first_round_is_allowed(
    admin_client, conversation, canivote_policies, gated, gating_type, policy,
):
    conversation.access_policy = 'demo'
    conversation.eligibility_event_id = policy or None
    db.session.commit()

    response = admin_client.put(_endpoint(conversation), json=_body(
        conversation, accessPolicy='invite_only' if gated else 'public',
        gated=gated, gatingType=gating_type, eligibilityEventId=policy,
    ))

    assert response.status_code == 200, response.get_json()
    db.session.refresh(conversation)
    assert conversation.access_policy != 'demo'


# Every stage of the round after Preparation, and close. The current stage's flag is turned
# off when the round moves on, so from Featured selection on Explore's flag is off again.
ROUND_STARTED = [
    pytest.param({flag: True}, id=flag) for flag in (
        'phase_submission', 'phase_personal_results', 'phase_argument_mapping',
        'phase_cleanup', 'phase_informed_voting', 'phase_public_results',
    )
] + [pytest.param({'closed_at': datetime.now(timezone.utc), 'active': False}, id='closed')]


@pytest.mark.parametrize('stage', ROUND_STARTED)
@pytest.mark.parametrize(('gated', 'gating_type', 'policy'), LEAVE_PRACTICE)
def test_leaving_practice_after_a_round_has_started_is_refused(
    admin_client, conversation, canivote_policies, gated, gating_type, policy, stage,
):
    """Owner Q117/Q119 (2026-12-09): once a round has started, a practice consultation
    cannot become a real one, with or without a policy or a gate, at any later stage and
    after close. The refusal is the existing access_settings_locked."""
    conversation.access_policy = 'demo'
    conversation.eligibility_event_id = policy or None
    for field, value in stage.items():
        setattr(conversation, field, value)
    db.session.commit()

    response = admin_client.put(_endpoint(conversation), json=_body(
        conversation, accessPolicy='invite_only' if gated else 'public',
        gated=gated, gatingType=gating_type, eligibilityEventId=policy,
    ))

    assert response.status_code == 409, response.get_json()
    assert response.get_json()['error']['code'] == 'access_settings_locked'
    db.session.refresh(conversation)
    assert conversation.access_policy == 'demo'


@pytest.mark.parametrize('stage', ROUND_STARTED)
def test_moving_into_practice_after_a_round_has_started_is_refused(
    admin_client, conversation, stage,
):
    """Runner decision P9 (2026-12-09): with the Explore lock gone (Q134) a site admin's
    PUT could move a real consultation into practice once its round had started, and
    Q117 would then keep it there for good. Refused with the same access_settings_locked."""
    for field, value in stage.items():
        setattr(conversation, field, value)
    db.session.commit()

    response = admin_client.put(_endpoint(conversation), json=_body(
        conversation, accessPolicy='demo',
    ))

    assert response.status_code == 409, response.get_json()
    error = response.get_json()['error']
    assert (error['code'], error['details']) == (
        'access_settings_locked', {'field': 'access_policy'})
    db.session.refresh(conversation)
    assert conversation.access_policy == 'public'


def test_moving_into_practice_before_the_round_starts_is_allowed(admin_client, conversation):
    response = admin_client.put(_endpoint(conversation), json=_body(
        conversation, accessPolicy='demo',
    ))

    assert response.status_code == 200, response.get_json()
    db.session.refresh(conversation)
    assert conversation.access_policy == 'demo'


@pytest.mark.parametrize('target', ('demo', 'public'))
def test_an_organizer_is_told_the_switch_is_not_theirs_before_anything_about_the_round(
    client, conversation, participant, target,
):
    """DemoSwitchForbidden (403) comes first, in both directions, also once started."""
    conversation.access_policy = 'public' if target == 'demo' else 'demo'
    conversation.phase_submission = True
    db.session.commit()
    _organizer(client, conversation, participant)

    response = client.put(_endpoint(conversation), json=_body(
        conversation, accessPolicy=target,
    ))

    assert response.status_code == 403, response.get_json()
    assert response.get_json()['error']['code'] == 'forbidden'


@pytest.mark.parametrize('stage', ROUND_STARTED)
def test_the_switch_into_practice_is_not_offered_once_the_round_has_started(
    admin_client, conversation, stage,
):
    for field, value in stage.items():
        setattr(conversation, field, value)
    db.session.commit()

    caps = admin_client.get(_endpoint(conversation)).get_json()['data']['capabilities']

    assert caps == {'edit': True, 'switchDemo': False, 'duplicate': True}


def test_practice_switch_is_offered_before_the_round_starts(admin_client, conversation):
    conversation.access_policy = 'demo'
    db.session.commit()

    caps = admin_client.get(_endpoint(conversation)).get_json()['data']['capabilities']

    assert caps == {'edit': True, 'switchDemo': True, 'duplicate': True}


@pytest.mark.parametrize('stage', ROUND_STARTED)
def test_practice_switch_is_not_offered_once_the_round_has_started(
    admin_client, conversation, stage,
):
    """Leaving practice would be refused (Q117), so Basics does not offer the switch."""
    conversation.access_policy = 'demo'
    for field, value in stage.items():
        setattr(conversation, field, value)
    db.session.commit()

    caps = admin_client.get(_endpoint(conversation)).get_json()['data']['capabilities']

    assert caps == {'edit': True, 'switchDemo': False, 'duplicate': True}


def test_round_phase_flags_are_the_phase_sequence_flags_after_preparation():
    """services cannot import app, so the list is kept there; it must stay app's list."""
    import app as app_module
    from services.admin_settings import ROUND_PHASE_FLAGS

    assert list(ROUND_PHASE_FLAGS) == [
        stage['flag'] for stage in app_module.PHASE_SEQUENCE if stage['key'] != 'preparation'
    ]
