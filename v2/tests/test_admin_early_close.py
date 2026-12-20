"""Publishing the report early on a shorter route (#738)."""

from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from app import Phase6ResultsFilter
from db import AdminRole, AuditEvent, db
from tests.conftest import login

CONFIRMED = [
    'cleanup_reviewed_results', 'cleanup_moderated_flagged',
    'cleanup_reviewed_exclusions', 'cleanup_report_intro',
]


def _in_phase(conversation, route, flag):
    conversation.phase_route = route
    if flag:
        setattr(conversation, flag, True)
    db.session.commit()


def _publish(client, conversation, route):
    with patch('app.PolisServerClient.get_statements', return_value=([], [], [])), \
            patch('app.PolisServerClient.set_vis_type', return_value=True):
        return client.post(
            f'/api/v1/admin/conversations/{conversation.id}/publication',
            json={'confirmedPreconditionIds': CONFIRMED, 'phaseRoute': route},
        )


@pytest.mark.parametrize('route, flag, target, skipped', [
    ('default_7', 'phase_personal_results', 'short_results',
     ['argument_mapping', 'cleanup', 'informed_voting']),
    ('default_7', 'phase_cleanup', 'no_informed_vote', ['informed_voting']),
    ('no_informed_vote', 'phase_personal_results', 'short_results',
     ['argument_mapping', 'cleanup']),
])
def test_publishing_early_takes_the_shorter_route_and_closes(
    admin_client, conversation, route, flag, target, skipped,
):
    _in_phase(conversation, route, flag)
    lifecycle = admin_client.get(
        f'/api/v1/admin/conversations/{conversation.id}',
    ).get_json()['data']
    early = lifecycle['publicationReadiness']['earlyClose']
    assert early['route'] == target
    assert [phase['key'] for phase in early['skippedPhases']] == skipped
    assert lifecycle['capabilities']['publish'] is True

    response = _publish(admin_client, conversation, target)

    assert response.status_code == 201
    db.session.refresh(conversation)
    assert conversation.phase_route == target
    assert conversation.closed_at is not None and conversation.active is False
    assert conversation.phase_public_results is True
    assert getattr(conversation, flag) is False
    assert conversation.report_filter_snapshot['round'] == 'submission'
    operations = [event.operation for event in AuditEvent.query.order_by(AuditEvent.id)]
    assert operations == ['phase.route.shorten', 'phase.advance', 'conversation.close']
    steps = response.get_json()['data']['lifecycle']['phase']['steps']
    assert not {step['key'] for step in steps} & set(skipped)
    timeline = admin_client.get('/api/v1/conversations/test-conv/results').get_json()['data']['phases']
    assert not {phase['key'] for phase in timeline} & set(skipped)


@pytest.mark.parametrize('flag', [
    None, 'phase_submission', 'phase_argument_mapping', 'phase_informed_voting',
    'phase_public_results',
])
def test_publishing_early_is_refused_outside_featured_selection_and_cleanup(
    admin_client, conversation, flag,
):
    _in_phase(conversation, 'default_7', flag)
    for route in ('short_results', 'no_informed_vote'):
        response = _publish(admin_client, conversation, route)
        assert response.status_code == 409
        assert response.get_json()['error']['code'] == 'route_not_shorter'
    db.session.refresh(conversation)
    assert conversation.phase_route == 'default_7'
    assert conversation.closed_at is None


@pytest.mark.parametrize('route, flag, requested', [
    ('short_results', 'phase_personal_results', 'no_informed_vote'),
    ('short_results', 'phase_personal_results', 'short_results'),
    ('no_informed_vote', 'phase_cleanup', 'default_7'),
    ('no_informed_vote', 'phase_cleanup', 'no_informed_vote'),
    ('default_7', 'phase_personal_results', 'no_informed_vote'),
    ('default_7', 'phase_cleanup', 'default_7'),
])
def test_publishing_early_never_takes_a_route_that_is_not_shorter(
    admin_client, conversation, route, flag, requested,
):
    _in_phase(conversation, route, flag)
    response = _publish(admin_client, conversation, requested)

    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'route_not_shorter'
    db.session.refresh(conversation)
    assert conversation.phase_route == route
    assert conversation.closed_at is None


@pytest.mark.parametrize('role', ['moderator', 'organizer'])
def test_publishing_early_is_for_site_admins_only(client, conversation, participant, role):
    _in_phase(conversation, 'default_7', 'phase_personal_results')
    db.session.add(AdminRole(
        participant_id=participant.id, conversation_id=conversation.id, role=role,
    ))
    db.session.commit()
    login(client, 'testuser')

    response = _publish(client, conversation, 'short_results')

    assert response.status_code == 403
    db.session.refresh(conversation)
    assert conversation.phase_route == 'default_7'
    assert conversation.closed_at is None


@pytest.mark.parametrize('closed', [True, False])
def test_publishing_early_is_refused_on_a_closed_or_archived_consultation(
    admin_client, conversation, closed,
):
    _in_phase(conversation, 'default_7', 'phase_personal_results')
    conversation.active = False
    conversation.closed_at = datetime.now(timezone.utc) if closed else None
    db.session.commit()

    response = _publish(admin_client, conversation, 'short_results')

    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'conversation_closed'
    db.session.refresh(conversation)
    assert conversation.phase_route == 'default_7'


def test_the_preview_shows_the_report_on_the_shorter_route_and_changes_nothing(
    admin_client, conversation,
):
    _in_phase(conversation, 'default_7', 'phase_personal_results')
    url = f'/api/v1/admin/conversations/{conversation.id}/report-preview'
    with patch('app._build_preview_results', return_value=None), \
            patch('app._hidden_statements_filter', return_value=Phase6ResultsFilter.empty()), \
            patch('app._report_opinion_groups', return_value=[]), \
            patch('app._report_meta_statements', return_value=(None, None)):
        early = admin_client.get(f'{url}?route=short_results')
        longer = admin_client.get(f'{url}?route=no_informed_vote')

    assert early.status_code == 200
    data = early.get_json()['data']
    assert [phase['key'] for phase in data['phases']] == [
        'submission', 'featured_selection', 'public_results',
    ]
    assert data['dataAvailability']['informedRound'] == 'skipped'
    assert longer.status_code == 409
    db.session.refresh(conversation)
    assert conversation.phase_route == 'default_7'
    assert conversation.closed_at is None
