"""Admin settings browser-contract tests."""

from datetime import datetime, timezone

import pytest

from db import (
    AdminRole, AuditEvent, Conversation, ConversationInvite, Participation, VoucherBatch,
    VoucherCode, db,
)
from services.identity import create_voucher_participant
from tests.conftest import login


def test_settings_contract_exposes_editable_eligibility_configuration(
    admin_client, conversation,
):
    conversation.eligibility_event_id = 'private-checker-event'
    conversation.eligibility_label = 'Extended-confirmed on the target wiki'
    conversation.recommended_quantities = {
        'tier': 'simple', 'featured_statements': 999,
    }
    db.session.commit()

    response = admin_client.get(
        f'/api/v1/admin/conversations/{conversation.id}/settings',
    )

    assert response.status_code == 200
    data = response.get_json()['data']
    assert data['recommendations']['tier'] == 'simple'
    assert data['conversation']['phaseRouteLabel'] == 'Default 7-step path'
    assert data['conversation']['polisId'] == conversation.polis_id
    assert data['recommendations']['tiers'][0]['quantities']['featured_statements'] == 8
    assert data['eligibility']['configured'] is True
    # An editor reads canivote's list from its own endpoint, so Settings carries no policy.
    assert data['eligibility']['policy'] is None
    assert data['eligibility']['eventId'] == 'private-checker-event'
    assert data['conversation']['gated'] is False
    assert data['conversation']['gatingType'] is None
    assert data['conversation']['announce'] is False
    assert data['conversation']['information'] is False
    assert data['conversation']['resultsShared'] is False
    assert data['conversation']['showUsernames'] is False
    assert data['conversation']['accessRequestText'] is None


def test_organizer_replaces_settings_idempotently(
    client, conversation, participant,
):
    db.session.add(AdminRole(
        participant_id=participant.id,
        conversation_id=conversation.id,
        role='organizer',
    ))
    db.session.commit()
    login(client, 'testuser')
    endpoint = f'/api/v1/admin/conversations/{conversation.id}/settings'
    body = {
        'title': '  Updated consultation  ',
        'introMarkdown': 'Hello **there**<script>alert(1)</script>',
        'outroMarkdown': '*Thank you*',
        'accessPolicy': 'invite_only',
        'eligibilityEventId': 'extended-confirmed',
        'eligibilityLabel': 'Extended-confirmed editors',
        'recommendationTier': 'complex',
    }

    first = client.put(endpoint, json=body)
    replay = client.put(endpoint, json=body)

    assert first.status_code == replay.status_code == 200
    assert first.get_json()['data']['changed'] is True
    assert replay.get_json()['data']['changed'] is False
    settings = replay.get_json()['data']['settings']
    assert settings['conversation']['title'] == 'Updated consultation'
    assert settings['conversation']['introMarkdown'] == 'Hello **there**<script>alert(1)</script>'
    assert settings['conversation']['introHtml'] == '<p>Hello <strong>there</strong>alert(1)</p>'
    assert settings['conversation']['outroHtml'] == '<p><em>Thank you</em></p>'
    assert settings['conversation']['accessPolicy'] == 'invite_only'
    assert settings['eligibility']['eventId'] == ''
    assert settings['eligibility']['label'] is None
    assert settings['recommendations']['tier'] == 'complex'
    assert AuditEvent.query.filter_by(
        operation='conversation.settings.update',
        conversation_id=conversation.id,
    ).count() == 1


def test_settings_update_returns_field_errors(admin_client, conversation):
    response = admin_client.put(
        f'/api/v1/admin/conversations/{conversation.id}/settings',
        json={
            'title': '', 'introMarkdown': '', 'outroMarkdown': '',
            'accessPolicy': 'secret', 'eligibilityEventId': 'x' * 81,
            'eligibilityLabel': 'y' * 256, 'recommendationTier': 'enormous',
        },
    )

    assert response.status_code == 400
    assert set(response.get_json()['error']['details']['fields']) == {
        'title', 'accessPolicy', 'eligibilityEventId', 'eligibilityLabel',
        'recommendationTier',
    }


def test_moderator_can_read_but_not_change_settings(
    client, conversation, participant,
):
    db.session.add(AdminRole(
        participant_id=participant.id,
        conversation_id=conversation.id,
        role='moderator',
    ))
    db.session.commit()
    login(client, 'testuser')
    endpoint = f'/api/v1/admin/conversations/{conversation.id}/settings'

    readable = client.get(endpoint)
    denied = client.put(endpoint, json={
        'title': conversation.title, 'introMarkdown': '', 'outroMarkdown': '',
        'accessPolicy': 'public', 'eligibilityEventId': '',
        'eligibilityLabel': '', 'recommendationTier': 'medium',
    })

    assert readable.status_code == 200
    assert readable.get_json()['data']['capabilities']['edit'] is False
    assert denied.status_code == 403


def test_organizer_updates_recommendation_tier_independently(
    admin_client, conversation,
):
    endpoint = (
        f'/api/v1/admin/conversations/{conversation.id}/recommendation-tier'
    )

    first = admin_client.put(endpoint, json={'tier': 'complex'})
    replay = admin_client.put(endpoint, json={'tier': 'complex'})

    assert first.status_code == replay.status_code == 200
    assert first.get_json()['data']['changed'] is True
    assert replay.get_json()['data']['changed'] is False
    assert replay.get_json()['data']['recommendations']['tier'] == 'complex'
    assert conversation.title == 'Test Conversation'
    assert AuditEvent.query.filter_by(
        operation='recommendations.set', conversation_id=conversation.id,
    ).count() == 1


def test_organizer_updates_explicit_gated_settings(
    admin_client, conversation,
):
    endpoint = f'/api/v1/admin/conversations/{conversation.id}/settings'
    response = admin_client.put(endpoint, json={
        'title': conversation.title,
        'introMarkdown': '',
        'outroMarkdown': '',
        'accessPolicy': 'invite_only',
        'gated': True,
        'gatingType': 'invite_only',
        'announce': True,
        'information': True,
        'resultsShared': True,
        'showUsernames': True,
        'accessRequestText': 'Ask the organizer for an invitation.',
        'eligibilityEventId': '',
        'eligibilityLabel': '',
        'recommendationTier': 'medium',
    })

    assert response.status_code == 200
    settings = response.get_json()['data']['settings']['conversation']
    assert settings['gated'] is True
    assert settings['gatingType'] == 'invite_only'
    assert settings['announce'] is True
    assert settings['information'] is True
    assert settings['resultsShared'] is True
    assert settings['showUsernames'] is True
    assert settings['accessRequestText'] == 'Ask the organizer for an invitation.'
    assert conversation.gated is True
    assert conversation.access_policy == 'invite_only'


def _settings_body(conversation, **overrides):
    body = {
        'title': conversation.title,
        'introMarkdown': '',
        'outroMarkdown': '',
        'accessPolicy': 'invite_only' if conversation.gated else 'public',
        'gated': bool(conversation.gated),
        'gatingType': conversation.gating_type,
        'announce': False,
        'information': False,
        'resultsShared': False,
        'showUsernames': bool(conversation.show_usernames),
        'accessRequestText': None,
        'eligibilityEventId': '',
        'eligibilityLabel': '',
        'recommendationTier': 'medium',
    }
    body.update(overrides)
    return body


@pytest.mark.parametrize(('change', 'stored'), [
    pytest.param({'gated': False, 'gatingType': None, 'accessPolicy': 'public'},
                 {'gated': False, 'gating_type': None}, id='gated'),
    pytest.param({'gatingType': 'voucher'}, {'gating_type': 'voucher'}, id='gating_type'),
    pytest.param({'showUsernames': True}, {'show_usernames': True}, id='show_usernames'),
])
def test_access_settings_may_change_after_explore_starts(
    admin_client, conversation, change, stored,
):
    """Owner Q134 (2026-12-09): no ban on changing gated, the gating type or show
    usernames once Explore is open; the console warns instead."""
    conversation.gated = True
    conversation.gating_type = 'invite_only'
    conversation.access_policy = 'invite_only'
    conversation.phase_submission = True
    db.session.commit()

    response = admin_client.put(
        f'/api/v1/admin/conversations/{conversation.id}/settings',
        json=_settings_body(conversation, **change),
    )

    assert response.status_code == 200, response.get_json()
    db.session.refresh(conversation)
    for field, value in stored.items():
        assert getattr(conversation, field) == value


@pytest.mark.parametrize(('change', 'stored'), [
    pytest.param({'gated': False, 'gatingType': None, 'accessPolicy': 'public'},
                 {'gated': False, 'gating_type': None}, id='gated'),
    pytest.param({'gatingType': 'voucher'}, {'gating_type': 'voucher'}, id='gating_type'),
])
def test_an_organizer_may_change_access_after_explore_starts(
    client, conversation, participant, change, stored,
):
    """Q134 holds for the consultation's own organizer, not only for a site admin."""
    conversation.gated = True
    conversation.gating_type = 'invite_only'
    conversation.access_policy = 'invite_only'
    conversation.phase_submission = True
    db.session.add(AdminRole(
        participant_id=participant.id, conversation_id=conversation.id, role='organizer',
    ))
    db.session.commit()
    login(client, 'testuser')

    response = client.put(
        f'/api/v1/admin/conversations/{conversation.id}/settings',
        json=_settings_body(conversation, **change),
    )

    assert response.status_code == 200, response.get_json()
    db.session.refresh(conversation)
    for field, value in stored.items():
        assert getattr(conversation, field) == value


def _voucher_code(conversation, *, status, holder):
    batch = VoucherBatch(conversation_id=conversation.id)
    db.session.add(batch)
    db.session.flush()
    account = None
    if holder:
        account = create_voucher_participant(
            conversation_id=conversation.id, xid=f'{batch.id:064d}')
        db.session.add(account)
        db.session.flush()
    db.session.add(VoucherCode(
        batch_id=batch.id, code_hmac=f'{batch.id:064d}', status=status,
        participant_id=account.id if account else None,
    ))
    db.session.commit()


def test_a_redeemed_access_code_makes_an_access_change_affect_people(
    admin_client, conversation,
):
    """The account that redeemed a code has access before it has joined."""
    _voucher_code(conversation, status='redeemed', holder=True)

    assert _access_change(admin_client, conversation)['peopleAffected'] is True


def test_an_unused_access_code_affects_nobody(admin_client, conversation):
    _voucher_code(conversation, status='unused', holder=False)

    assert _access_change(admin_client, conversation)['peopleAffected'] is False


def test_another_consultation_s_redeemed_code_does_not_count(admin_client, conversation):
    other = Conversation(
        slug='code-conv', polis_id='ccc7654321', title='Codes', active=True,
        access_policy='invite_only', gated=True, gating_type='voucher',
    )
    db.session.add(other)
    db.session.commit()
    _voucher_code(other, status='redeemed', holder=True)

    assert _access_change(admin_client, conversation)['peopleAffected'] is False


def _access_change(admin_client, conversation):
    data = admin_client.get(
        f'/api/v1/admin/conversations/{conversation.id}/settings',
    ).get_json()['data']
    assert 'locks' not in data
    return data['accessChange']


@pytest.mark.parametrize(('stage', 'started'), [
    pytest.param({}, False, id='preparation'),
    pytest.param({'phase_submission': True}, True, id='explore'),
    pytest.param({'phase_argument_mapping': True}, True, id='later-phase'),
    pytest.param({'closed_at': datetime.now(timezone.utc), 'active': False}, True,
                 id='closed'),
])
def test_settings_say_whether_the_round_has_started(
    admin_client, conversation, stage, started,
):
    for field, value in stage.items():
        setattr(conversation, field, value)
    db.session.commit()

    assert _access_change(admin_client, conversation)['roundStarted'] is started


def test_nobody_is_affected_by_an_access_change_while_nobody_joined_or_is_invited(
    admin_client, conversation,
):
    assert _access_change(admin_client, conversation)['peopleAffected'] is False


def test_a_participation_makes_an_access_change_affect_people(
    admin_client, conversation, participant,
):
    db.session.add(Participation(
        participant_id=participant.id, conversation_id=conversation.id,
        pseudonym='settings-otter',
    ))
    db.session.commit()

    assert _access_change(admin_client, conversation)['peopleAffected'] is True


def test_an_invitation_alone_makes_an_access_change_affect_people(
    admin_client, conversation,
):
    db.session.add(ConversationInvite(
        conversation_id=conversation.id, mw_username='Invited person',
    ))
    db.session.commit()

    assert _access_change(admin_client, conversation)['peopleAffected'] is True


def test_another_consultation_s_people_do_not_count(
    admin_client, conversation, participant,
):
    other = Conversation(
        slug='other-conv', polis_id='zzz7654321', title='Other', active=True,
        access_policy='public',
    )
    db.session.add(other)
    db.session.commit()
    db.session.add(Participation(
        participant_id=participant.id, conversation_id=other.id, pseudonym='other-otter',
    ))
    db.session.add(ConversationInvite(conversation_id=other.id, mw_username='Elsewhere'))
    db.session.commit()

    assert _access_change(admin_client, conversation)['peopleAffected'] is False


def test_migrated_unconfigured_gate_can_choose_provider_after_explore(
    admin_client, conversation, canivote_policies,
):
    conversation.gated = True
    conversation.gating_type = None
    conversation.phase_submission = True
    db.session.commit()

    response = admin_client.put(
        f'/api/v1/admin/conversations/{conversation.id}/settings',
        json={
            'title': conversation.title,
            'introMarkdown': '',
            'outroMarkdown': '',
            'accessPolicy': 'public',
            'gated': True,
            'gatingType': 'wiki_based',
            'announce': True,
            'information': True,
            'resultsShared': False,
            'showUsernames': False,
            'accessRequestText': None,
            'eligibilityEventId': 'nlwiki-stemprocedure',
            'eligibilityLabel': 'Legacy eligibility',
            'recommendationTier': 'medium',
        },
    )

    assert response.status_code == 200
    assert conversation.gating_type == 'wiki_based'


def test_a_new_gate_is_refused_without_a_type(admin_client, conversation):
    """The refusal the Access page is built around.

    A consultation that is not gated yet cannot become gated without saying how people
    get in, so the page offers the answer as one choice (anyone / invited / voucher)
    rather than as a switch plus a separate type.
    """
    response = admin_client.put(
        f'/api/v1/admin/conversations/{conversation.id}/settings',
        json={
            'title': conversation.title,
            'introMarkdown': '',
            'outroMarkdown': '',
            'accessPolicy': 'public',
            'gated': True,
            'gatingType': None,
            'announce': False,
            'information': False,
            'resultsShared': False,
            'showUsernames': False,
            'accessRequestText': None,
            'eligibilityEventId': '',
            'eligibilityLabel': '',
            'recommendationTier': 'medium',
        },
    )

    assert response.status_code == 400
    error = response.get_json()['error']
    assert error['code'] == 'validation_failed'
    assert error['message'] == 'a gated conversation needs a gating type'
    assert conversation.gated is not True


def test_a_legacy_gate_without_a_type_may_be_saved_unchanged(
    admin_client, conversation, canivote_policies,
):
    """The exception that keeps a migrated row editable.

    Such a row reads back as gated with no type; the page shows no admission answer
    selected and sends the pair back untouched, which the server still accepts.
    """
    conversation.gated = True
    conversation.gating_type = None
    db.session.commit()

    response = admin_client.put(
        f'/api/v1/admin/conversations/{conversation.id}/settings',
        json={
            'title': conversation.title,
            'introMarkdown': '',
            'outroMarkdown': '',
            'accessPolicy': 'public',
            'gated': True,
            'gatingType': None,
            'announce': False,
            'information': False,
            'resultsShared': False,
            'showUsernames': False,
            'accessRequestText': None,
            'eligibilityEventId': 'nlwiki-stemprocedure',
            'eligibilityLabel': 'Legacy eligibility',
            'recommendationTier': 'medium',
        },
    )

    assert response.status_code == 200
    assert conversation.gated is True
    assert conversation.gating_type is None


# ── Announce (#406 part f; owner B5-3) ────────────────────────────────────────

def _available_slugs(client):
    # The app fixture keeps one app context open for the whole test, so the viewer one
    # request resolved would otherwise still be there for the next request.
    from flask import g
    g.pop('participant', None)
    response = client.get('/api/v1/conversations?space=real')
    g.pop('participant', None)
    assert response.status_code == 200, response.get_json()
    return {card['slug'] for card in response.get_json()['data']['groups']['available']}


def test_announce_round_trip_lists_a_restricted_consultation_for_everyone(
    app, admin_client, conversation,
):
    """Saved on, read back on, and the overview lists the consultation for a visitor who
    is not logged in; saved off, it is gone from that list again."""
    conversation.phase_submission = True        # a participation phase: joining is open
    db.session.commit()
    endpoint = f'/api/v1/admin/conversations/{conversation.id}/settings'
    gate = {'accessPolicy': 'invite_only', 'gated': True, 'gatingType': 'invite_only'}

    on = admin_client.put(endpoint, json=_settings_body(conversation, **gate, announce=True))

    assert on.status_code == 200
    assert 'announce' in on.get_json()['data']['changedFields']
    assert admin_client.get(endpoint).get_json()['data']['conversation']['announce'] is True
    assert conversation.announce is True
    visitor = app.test_client()                 # not logged in
    assert conversation.slug in _available_slugs(visitor)

    off = admin_client.put(endpoint, json=_settings_body(conversation, **gate, announce=False))

    assert off.status_code == 200
    assert off.get_json()['data']['settings']['conversation']['announce'] is False
    assert conversation.slug not in _available_slugs(visitor)


def test_announce_is_not_stored_on_an_open_consultation(admin_client, conversation):
    """Announce is a setting of a restricted consultation: sent with an open one, and on
    the save that opens an announced one, nothing is stored."""
    endpoint = f'/api/v1/admin/conversations/{conversation.id}/settings'

    sent_open = admin_client.put(endpoint, json=_settings_body(conversation, announce=True))

    assert sent_open.status_code == 200
    assert sent_open.get_json()['data']['settings']['conversation']['announce'] is False
    assert conversation.announce is False

    conversation.gated = True
    conversation.gating_type = 'voucher'
    conversation.access_policy = 'invite_only'
    conversation.announce = True
    db.session.commit()
    opened = admin_client.put(endpoint, json=_settings_body(
        conversation, accessPolicy='public', gated=False, gatingType=None, announce=True,
    ))

    assert opened.status_code == 200
    assert conversation.gated is False
    assert conversation.announce is False


def test_a_moderator_cannot_set_announce(client, participant, conversation):
    conversation.gated = True
    conversation.gating_type = 'invite_only'
    conversation.access_policy = 'invite_only'
    db.session.add(AdminRole(
        conversation_id=conversation.id, participant_id=participant.id, role='moderator',
    ))
    db.session.commit()
    login(client, participant.mw_username)

    response = client.put(
        f'/api/v1/admin/conversations/{conversation.id}/settings',
        json=_settings_body(conversation, announce=True),
    )

    assert response.status_code == 403
    assert conversation.announce is False


def test_setup_preserves_omitted_fields_and_allows_clearing_goal(admin_client, conversation):
    from app import _recommendation_profile
    from db import Reminder

    url = f'/api/v1/admin/conversations/{conversation.id}/settings'
    body = _settings_body(conversation)
    response = admin_client.put(url, json=dict(
        body, homeWiki='nlwiki', homeLanguage='FR', argumentTarget=9,
    ))
    assert response.status_code == 200
    stored = response.get_json()['data']['settings']['conversation']
    assert stored['homeWiki'] == 'nlwiki'
    assert stored['homeLanguage'] == 'fr'
    assert stored['argumentTarget'] == 9
    assert {row['id'] for row in stored['wikiOptions']} >= {'nlwiki', 'metawiki'}
    assert admin_client.put(url, json=body).status_code == 200
    assert _recommendation_profile(conversation)['arguments_per_featured'] == 9
    assert admin_client.put(url, json=dict(body, argumentTarget=None)).status_code == 200
    assert conversation.recommended_quantities == {'tier': 'medium'}

    db.session.add(Reminder(conversation_id=conversation.id, reminder_type='phase_opened',
                            send_day=datetime.now(timezone.utc).date()))
    db.session.commit()
    assert admin_client.get(url).get_json()['data']['conversation']['homeWikiLocked']
    assert admin_client.put(url, json=dict(body, homeWiki='metawiki')).status_code == 409
    assert conversation.reminder_wiki == 'nlwiki'


def test_delayed_mail_and_unconfirmed_talk_claims_cannot_change_wiki(admin_client, conversation):
    from datetime import timedelta

    from db import Reminder, ReminderDelivery
    from services.reminder_batch import home_wiki_locked

    now = datetime.now(timezone.utc)
    reminder = Reminder(conversation_id=conversation.id, reminder_type='phase_opened',
                        send_day=now.date(), recorded_at=now)
    delivery = ReminderDelivery(channel='email', status='delayed_not_emailable')
    reminder.deliveries.append(delivery)
    db.session.add(reminder)
    db.session.commit()
    url = f'/api/v1/admin/conversations/{conversation.id}/settings'
    assert admin_client.get(url).get_json()['data']['conversation']['homeWikiLocked']
    assert admin_client.put(url, json=_settings_body(conversation, homeWiki='nlwiki')).status_code == 409
    delivery.channel = 'talk'
    delivery.status = 'failed'
    delivery.reason = 'outcome_unknown'
    delivery.claimed_at = now
    db.session.commit()
    assert home_wiki_locked(conversation.id, now)
    assert not home_wiki_locked(conversation.id, now + timedelta(days=1))
