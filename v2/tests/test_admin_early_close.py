"""Publishing happens only from the Report window (owner, 2026-12-24).

Publishing early in one step (#738) is gone: End participation takes the shorter route to
the Report phase (#770, tests in test_end_participation), and the team publishes there.
"""

from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from app import Phase6ResultsFilter
from db import AdminRole, AuditEvent, Conversation, FeaturedStatement, db
from tests.conftest import login

CONFIRMED = [
    'cleanup_reviewed_results', 'cleanup_moderated_flagged',
    'cleanup_reviewed_exclusions', 'cleanup_report_intro',
]


def _in_phase(conversation, route, flag, featured=True):
    conversation.phase_route = route
    if flag:
        setattr(conversation, flag, True)
    if featured:
        # The guided move out of Featured selection needs a confirmed featured statement,
        # and so does ending participation early from it (owner, 2026-12-21).
        db.session.add(FeaturedStatement(
            conversation_id=conversation.id, polis_statement_id=1, confirmed_by_admin=True,
        ))
    db.session.commit()


def _publish(client, conversation, route):
    with patch('app.PolisServerClient.get_statements', return_value=([], [], [])), \
            patch('app.PolisServerClient.set_vis_type', return_value=True):
        return client.post(
            f'/api/v1/admin/conversations/{conversation.id}/publication',
            json={'confirmedPreconditionIds': CONFIRMED, **({'phaseRoute': route} if route else {})},
        )


@pytest.mark.parametrize('route, flag, target, skipped', [
    ('default_7', 'phase_personal_results', 'short_results',
     ['argument_mapping', 'cleanup', 'informed_voting']),
    ('default_7', 'phase_cleanup', 'no_informed_vote', ['informed_voting']),
    ('no_informed_vote', 'phase_personal_results', 'short_results',
     ['argument_mapping', 'cleanup']),
])
def test_the_lifecycle_offers_the_shorter_route_for_ending_participation(
    admin_client, conversation, route, flag, target, skipped,
):
    _in_phase(conversation, route, flag)
    lifecycle = admin_client.get(
        f'/api/v1/admin/conversations/{conversation.id}',
    ).get_json()['data']
    early = lifecycle['publicationReadiness']['earlyClose']
    assert early['route'] == target
    assert [phase['key'] for phase in early['skippedPhases']] == skipped


def _unchanged(conversation, route, flag):
    db.session.expire_all()
    conv = db.session.get(Conversation, conversation.id)
    assert conv.phase_route == route
    if flag:
        assert getattr(conv, flag) is True
    assert conv.phase_public_results is not True
    assert conv.closed_at is None and conv.active is True
    assert conv.report_filter_snapshot is None
    assert AuditEvent.query.count() == 0


@pytest.mark.parametrize('route, flag', [
    ('default_7', None), ('default_7', 'phase_submission'),
    ('default_7', 'phase_personal_results'), ('default_7', 'phase_argument_mapping'),
    ('default_7', 'phase_cleanup'), ('default_7', 'phase_informed_voting'),
    ('no_informed_vote', 'phase_cleanup'),
])
def test_publishing_outside_the_report_window_is_refused_and_changes_nothing(
    admin_client, conversation, route, flag,
):
    """Owner, 2026-12-24: publishing happens only from Report. There is no early publish:
    End participation takes the shorter route to Report first (#770)."""
    _in_phase(conversation, route, flag)

    response = _publish(admin_client, conversation, None)

    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'publication_unavailable'
    _unchanged(conversation, route, flag)


@pytest.mark.parametrize('flag, requested', [
    ('phase_personal_results', 'short_results'),
    ('phase_cleanup', 'no_informed_vote'),
])
def test_an_early_publish_with_a_route_is_refused_and_changes_nothing(
    admin_client, conversation, flag, requested,
):
    """The request no longer takes a phaseRoute: the old one-step early publish (#738),
    towards the very route End participation offers, is refused before anything runs."""
    _in_phase(conversation, 'default_7', flag)

    response = _publish(admin_client, conversation, requested)

    assert response.status_code == 400
    assert response.get_json()['error']['code'] == 'validation_failed'
    _unchanged(conversation, 'default_7', flag)


def _grant(participant, conversation, role):
    db.session.add(AdminRole(
        participant_id=participant.id, conversation_id=conversation.id, role=role,
    ))
    db.session.commit()


def _other_conversation():
    other = Conversation(
        slug='other-conv', polis_id='other12345', title='Other', active=True,
        access_policy='public',
    )
    db.session.add(other)
    db.session.commit()
    return other


def test_an_organizer_publishes_at_the_end(client, conversation, participant):
    """Owner, 2026-12-20: organizers of the consultation may publish."""
    _in_phase(conversation, 'default_7', 'phase_public_results')
    conversation.phase6_polis_conversation_id = 'p6-private'
    db.session.commit()
    _grant(participant, conversation, 'organizer')
    login(client, 'testuser')
    lifecycle = client.get(f'/api/v1/admin/conversations/{conversation.id}').get_json()['data']
    assert lifecycle['capabilities']['publish'] is True
    assert lifecycle['capabilities']['previewReport'] is True
    assert lifecycle['capabilities']['archive'] is False

    response = _publish(client, conversation, None)

    assert response.status_code == 201, response.get_json()
    db.session.refresh(conversation)
    assert conversation.closed_at is not None
    assert conversation.phase_route == 'default_7'


def test_a_moderator_or_another_consultations_organizer_cannot_publish(
    client, conversation, participant,
):
    _in_phase(conversation, 'default_7', 'phase_personal_results')
    _grant(participant, conversation, 'moderator')
    _grant(participant, _other_conversation(), 'organizer')
    login(client, 'testuser')
    lifecycle = client.get(f'/api/v1/admin/conversations/{conversation.id}').get_json()['data']
    assert lifecycle['capabilities']['publish'] is False
    assert lifecycle['capabilities']['previewReport'] is False

    response = _publish(client, conversation, None)
    assert response.status_code == 403
    db.session.refresh(conversation)
    assert conversation.phase_route == 'default_7'
    assert conversation.closed_at is None


def test_delete_and_archive_stay_with_site_admins(client, conversation, participant):
    """Only publishing was opened to organizers; the rest of Ending the consultation was not."""
    _grant(participant, conversation, 'organizer')
    login(client, 'testuser')
    base = f'/api/v1/admin/conversations/{conversation.id}'
    assert client.get(f'{base}/termination').status_code == 403
    assert client.put(f'{base}/archive', json={'archived': True}).status_code == 403
    assert client.delete(base).status_code == 403
    db.session.refresh(conversation)
    assert conversation.active is True


def test_a_failed_publication_leaves_the_consultation_as_it_was(admin_client, conversation):
    """A failure while publishing (the report snapshot, say) is rolled back."""
    _in_phase(conversation, 'no_informed_vote', 'phase_public_results')
    with patch('app._publish_final_report', side_effect=RuntimeError('snapshot failed')):
        try:
            response = _publish(admin_client, conversation, None)
        except RuntimeError:
            response = None
    assert response is None or response.status_code == 500
    # A later write in the same session commits whatever the failure left pending; the
    # rollback in publish_final_report is what keeps it out.
    db.session.commit()
    db.session.expire_all()
    assert conversation.phase_route == 'no_informed_vote'
    assert conversation.phase_public_results is True
    assert conversation.closed_at is None and conversation.active is True
    assert AuditEvent.query.count() == 0


@pytest.mark.parametrize('closed', [True, False])
def test_publishing_is_refused_on_a_closed_or_archived_consultation(
    admin_client, conversation, closed,
):
    _in_phase(conversation, 'default_7', 'phase_public_results')
    conversation.active = False
    conversation.closed_at = datetime.now(timezone.utc) if closed else None
    db.session.commit()

    response = _publish(admin_client, conversation, None)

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


def _readiness(client, conversation):
    lifecycle = client.get(f'/api/v1/admin/conversations/{conversation.id}').get_json()['data']
    return {row['id']: row['met'] for row in lifecycle['publicationReadiness']['preconditions']}


def test_the_featured_point_shows_whether_a_featured_statement_is_confirmed(
    admin_client, conversation,
):
    """Owner, 2026-12-21 (#738): ending participation from Featured selection needs a
    confirmed featured statement, as the guided move does; the lifecycle shows the point."""
    _in_phase(conversation, 'default_7', 'phase_personal_results', featured=False)
    db.session.add(FeaturedStatement(
        conversation_id=conversation.id, polis_statement_id=2, confirmed_by_admin=False,
    ))
    db.session.commit()
    assert _readiness(admin_client, conversation)['all_featured'] is False

    FeaturedStatement.query.filter_by(conversation_id=conversation.id).update(
        {'confirmed_by_admin': True},
    )
    db.session.commit()
    assert _readiness(admin_client, conversation)['all_featured'] is True


def test_the_featured_point_is_only_on_the_early_route_from_featured_selection(
    admin_client, conversation,
):
    _in_phase(conversation, 'default_7', 'phase_cleanup', featured=False)
    assert 'all_featured' not in _readiness(admin_client, conversation)
