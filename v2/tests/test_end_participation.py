"""End participation before publishing, on every route (#770).

Ending participation early takes the shorter route the lifecycle offers (``earlyClose``)
and moves to its Report phase, as the guided move would, without publishing: the team
reviews in the Report window and publishes from there (owner, 2026-12-23, N1).
"""

from unittest.mock import patch

import pytest

from db import AdminRole, AuditEvent, Conversation, FeaturedStatement, db
from tests.conftest import login

END = '/api/v1/admin/conversations/{}/participation-end'
PUBLICATION = '/api/v1/admin/conversations/{}/publication'
LIFECYCLE = '/api/v1/admin/conversations/{}'
CONFIRMED = [
    'cleanup_reviewed_results', 'cleanup_moderated_flagged',
    'cleanup_reviewed_exclusions', 'cleanup_report_intro',
]


def _in_phase(conversation, route, flag, featured=True):
    conversation.phase_route = route
    if flag:
        setattr(conversation, flag, True)
    if featured:
        db.session.add(FeaturedStatement(
            conversation_id=conversation.id, polis_statement_id=1, confirmed_by_admin=True,
        ))
    db.session.commit()


def _end(client, conversation, route, **extra):
    with patch('app.PolisServerClient.set_vis_type', return_value=True) as sync:
        response = client.post(END.format(conversation.id), json={'phaseRoute': route, **extra})
    return response, sync


def _publish(client, conversation):
    with patch('app.PolisServerClient.get_statements', return_value=([], [], [])), \
            patch('app.PolisServerClient.set_vis_type', return_value=True):
        return client.post(PUBLICATION.format(conversation.id),
                           json={'confirmedPreconditionIds': CONFIRMED})


def _operations():
    return [event.operation for event in AuditEvent.query.order_by(AuditEvent.id)]


@pytest.mark.parametrize('route, flag, source, target', [
    ('default_7', 'phase_personal_results', 'featured_selection', 'short_results'),
    ('default_7', 'phase_cleanup', 'cleanup', 'no_informed_vote'),
    ('no_informed_vote', 'phase_personal_results', 'featured_selection', 'short_results'),
])
def test_ending_early_moves_to_report_and_publish_follows_from_the_window(
    admin_client, conversation, route, flag, source, target,
):
    _in_phase(conversation, route, flag)

    response, sync = _end(admin_client, conversation, target, sourcePhase=source)

    assert response.status_code == 200, response.get_json()
    db.session.refresh(conversation)
    assert conversation.phase_route == target
    assert conversation.phase_public_results is True and getattr(conversation, flag) is False
    # Participation has ended; nothing is published yet.
    assert conversation.active is True and conversation.closed_at is None
    assert conversation.report_filter_snapshot is None
    assert _operations() == ['phase.route.shorten', 'phase.advance']
    sync.assert_called_once()
    lifecycle = response.get_json()['data']['lifecycle']
    assert lifecycle['conversation']['publication'] == 'pending'
    assert lifecycle['publicationReadiness']['windowOpen'] is True
    assert lifecycle['publicationReadiness']['earlyClose'] is None
    assert lifecycle['capabilities']['publish'] is True

    published = _publish(admin_client, conversation)

    assert published.status_code == 201, published.get_json()
    db.session.refresh(conversation)
    assert conversation.closed_at is not None and conversation.active is False
    assert conversation.phase_route == target
    assert _operations()[-1] == 'conversation.close'
    assert 'phase.route.shorten' not in _operations()[2:]


@pytest.mark.parametrize('route, flag, requested', [
    ('short_results', 'phase_personal_results', 'short_results'),   # already the shortest
    ('default_7', 'phase_submission', 'short_results'),             # not offered in Explore
    ('default_7', 'phase_informed_voting', 'no_informed_vote'),     # past Cleanup
    ('default_7', 'phase_public_results', 'no_informed_vote'),      # already in Report
    ('default_7', 'phase_cleanup', 'short_results'),                # not the offered route
])
def test_ending_early_is_refused_where_no_shorter_route_is_offered(
    admin_client, conversation, route, flag, requested,
):
    _in_phase(conversation, route, flag)

    response, sync = _end(admin_client, conversation, requested)

    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'route_not_shorter'
    db.session.refresh(conversation)
    assert conversation.phase_route == route and getattr(conversation, flag) is True
    assert _operations() == []
    sync.assert_not_called()


def test_ending_early_from_featured_selection_needs_a_confirmed_featured_statement(
    admin_client, conversation,
):
    _in_phase(conversation, 'default_7', 'phase_personal_results', featured=False)

    response, _sync = _end(admin_client, conversation, 'short_results')

    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'featured_unconfirmed'
    db.session.refresh(conversation)
    assert conversation.phase_route == 'default_7' and conversation.phase_public_results is False


def test_a_page_that_shows_another_phase_gets_a_conflict(admin_client, conversation):
    _in_phase(conversation, 'default_7', 'phase_cleanup')

    response, _sync = _end(admin_client, conversation, 'no_informed_vote',
                           sourcePhase='featured_selection')

    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'transition_conflict'
    db.session.refresh(conversation)
    assert conversation.phase_route == 'default_7' and conversation.phase_cleanup is True


def test_a_published_consultation_cannot_end_participation_again(admin_client, conversation):
    _in_phase(conversation, 'default_7', 'phase_cleanup')
    conversation.active = False
    db.session.commit()

    response, _sync = _end(admin_client, conversation, 'no_informed_vote')

    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'conversation_closed'


@pytest.mark.parametrize('body', [
    {}, {'phaseRoute': ''}, {'phaseRoute': 7}, {'phaseRoute': 'short_results', 'sourcePhase': ''},
    {'phaseRoute': 'short_results', 'other': 1},
])
def test_a_malformed_body_is_refused(admin_client, conversation, body):
    _in_phase(conversation, 'default_7', 'phase_personal_results')

    response = admin_client.post(END.format(conversation.id), json=body)

    assert response.status_code == 400
    assert response.get_json()['error']['code'] == 'validation_failed'


@pytest.mark.parametrize('role', ['moderator', None])
def test_only_organizers_and_site_admins_end_participation(
    client, conversation, participant, role,
):
    _in_phase(conversation, 'default_7', 'phase_personal_results')
    if role:
        db.session.add(AdminRole(
            participant_id=participant.id, conversation_id=conversation.id, role=role,
        ))
        db.session.commit()
    login(client, 'testuser')

    response, _sync = _end(client, conversation, 'short_results')

    assert response.status_code == 403
    db.session.refresh(conversation)
    assert conversation.phase_route == 'default_7'


def test_an_organizer_ends_participation(client, conversation, participant):
    _in_phase(conversation, 'default_7', 'phase_cleanup')
    db.session.add(AdminRole(
        participant_id=participant.id, conversation_id=conversation.id, role='organizer',
    ))
    db.session.commit()
    login(client, 'testuser')

    response, _sync = _end(client, conversation, 'no_informed_vote')

    assert response.status_code == 200
    conv = db.session.get(Conversation, conversation.id)
    assert conv.phase_route == 'no_informed_vote' and conv.phase_public_results is True


@pytest.mark.parametrize('flag, publish, end_participation', [
    (None, False, False),                          # Preparation
    ('phase_submission', False, False),            # Explore
    ('phase_personal_results', False, True),       # Featured selection
    ('phase_argument_mapping', False, False),      # Arguments
    ('phase_cleanup', False, True),                # Cleanup
    ('phase_informed_voting', False, False),       # Informed vote
    ('phase_public_results', True, False),         # Report
])
def test_publish_and_end_participation_are_each_offered_in_their_own_phases(
    admin_client, conversation, flag, publish, end_participation,
):
    """`publish` is true only where Publish can succeed, the Report window (owner,
    2026-12-24); `endParticipation` where End participation is offered (#770)."""
    _in_phase(conversation, 'default_7', flag)
    conversation.phase6_polis_conversation_id = 'p6-private'
    db.session.commit()

    capabilities = admin_client.get(LIFECYCLE.format(conversation.id)).get_json()['data']['capabilities']

    assert capabilities['publish'] is publish
    assert capabilities['endParticipation'] is end_participation


def test_end_participation_is_not_enabled_without_a_confirmed_featured_statement(
    admin_client, conversation,
):
    _in_phase(conversation, 'default_7', 'phase_personal_results', featured=False)

    data = admin_client.get(LIFECYCLE.format(conversation.id)).get_json()['data']

    assert data['publicationReadiness']['earlyClose'] is not None
    assert data['capabilities']['endParticipation'] is False
    assert data['capabilities']['publish'] is False


def test_a_moderator_gets_neither_publish_nor_end_participation(
    client, conversation, participant,
):
    _in_phase(conversation, 'default_7', 'phase_cleanup')
    db.session.add(AdminRole(
        participant_id=participant.id, conversation_id=conversation.id, role='moderator',
    ))
    db.session.commit()
    login(client, 'testuser')

    capabilities = client.get(LIFECYCLE.format(conversation.id)).get_json()['data']['capabilities']

    assert capabilities['publish'] is False
    assert capabilities['endParticipation'] is False
