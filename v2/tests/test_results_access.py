"""Results access uses actual membership, round completion and permanent close."""

from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from db import AdminRole, AuditEvent, Participation, db
from tests.conftest import login
from tests.test_results_report_api import _results


@pytest.mark.parametrize('phase', [2, 3, 6, 7, 'closed'])
@pytest.mark.parametrize('viewer', ['visitor', 'outsider', 'joined', 'admin'])
def test_results_access_by_phase_and_viewer(app, conversation, participant, admin_participant,
                                            phase, viewer):
    browser = app.test_client()
    if viewer == 'admin':
        login(browser, admin_participant.mw_username)
    elif viewer != 'visitor':
        login(browser, participant.mw_username)
    if viewer == 'joined':
        db.session.add(Participation(conversation_id=conversation.id, participant_id=participant.id,
                                     pseudonym='steady-otter'))
    conversation.phase6_polis_conversation_id = 'phase6test'
    conversation.phase_submission = phase == 2
    conversation.phase_personal_results = phase == 3
    conversation.phase_informed_voting = phase == 6
    conversation.phase_public_results = phase in (7, 'closed')
    closed = phase == 'closed'
    if closed:
        conversation.closed_at = datetime.now(timezone.utc)
        conversation.active = False
    db.session.commit()

    base = '/api/v1/conversations/test-conv/'
    with (
        patch('app._build_phase6_results', return_value=_results()) as report_builder,
        patch('app._load_intermediate_results', return_value=(None, None)) as intermediate,
        patch('app.PolisServerClient.get_polis_stats', return_value={'n_participants': 22}) as stats,
    ):
        report_response = browser.get(base + 'results')
        intermediate_response = browser.get(base + 'intermediate-results')
        about_response = browser.get(base + 'about')
        log_response = browser.get(base + 'moderation-log')

    if viewer != 'visitor':
        workspace = browser.get(base + 'workspace').get_json()['data']
        tabs = {tab['key'] for tab in workspace['tabs']}
        assert ('results' in tabs) == (viewer == 'joined' and phase in (3, 6, 7))
        assert ('p6-results' in tabs) == (viewer == 'joined' and phase == 7)
        assert ('results' in workspace['links']) == (closed or viewer == 'joined' and phase == 7)

    joined = viewer == 'joined'
    denied = 401 if viewer == 'visitor' else 403
    assert report_response.status_code == (200 if closed or joined and phase == 7 else
                                           409 if joined else denied)
    assert intermediate_response.status_code == (200 if joined and phase in (3, 6, 7) else
                                                  409 if joined else denied)
    # A site admin without a role on this consultation is not its staff (owner Q110).
    assert log_response.status_code == (200 if closed or joined else denied)
    assert about_response.status_code == 200
    assert report_builder.called == (closed or joined and phase == 7)
    assert intermediate.called == (joined and phase in (3, 6, 7))
    assert stats.called == (joined or closed)
    about = about_response.get_json()['data']
    if joined:
        assert 'statementVotes' in about['statistics']
        assert about['moderation']['eventCount'] == 0
    elif closed:
        assert about['statistics'] == {'participants': 22, 'informedParticipants': 22}
        assert about['moderation']['eventCount'] is None
    else:
        assert about['statistics'] is None
        assert about['moderation'] is None
    if closed:
        report = report_response.get_json()['data']
        assert (report['statements'][0]['informed']['counts'] is not None) == (
            viewer in ('joined', 'admin')
        )


@pytest.mark.parametrize('closed', [False, True])
@pytest.mark.parametrize('role', ['moderator', 'organizer', None])
def test_about_moderation_count_for_own_staff_without_joining(app, conversation, participant,
                                                              admin_participant, role, closed):
    """Owner Q121: the consultation's own moderators and organizers see the moderation-log
    count on About without joining; a site admin without a role does not (owner Q110)."""
    viewer = participant if role else admin_participant
    if role:
        db.session.add(AdminRole(participant_id=participant.id, conversation_id=conversation.id,
                                 role=role))
    db.session.add(AuditEvent(conversation_id=conversation.id, operation='participant.ban',
                              target_type='participant', target_id='1'))
    if closed:
        conversation.closed_at = datetime.now(timezone.utc)
        conversation.active = False
    db.session.commit()

    browser = app.test_client()
    login(browser, viewer.mw_username)
    with patch('app.PolisServerClient.get_polis_stats', return_value={'n_participants': 22}):
        response = browser.get('/api/v1/conversations/test-conv/about')

    assert response.status_code == 200
    moderation = response.get_json()['data']['moderation']
    if role:
        assert moderation['eventCount'] == 1
        assert response.get_json()['data']['pseudonym'] is None
    elif closed:
        assert moderation['eventCount'] is None
    else:
        assert moderation is None


@pytest.mark.parametrize('gate', ['invite_only', 'wiki_based'])
@pytest.mark.parametrize('viewer', ['moderator', 'organizer', 'site_admin', 'plain'])
def test_about_before_close_is_open_to_own_staff_the_gate_refuses(app, conversation, participant,
                                                                  admin_participant, gate,
                                                                  viewer):
    """Owner Q130: before close, About on a gated consultation is open to its own moderators
    and organizers whom the entry rule would not admit, with the moderation-log count, and
    (Q140) with the description and closing text. A site admin without a role there (Q110)
    and a plain account the gate refuses stay refused."""
    app.config['ACCOUNT_ELIGIBILITY_URL'] = ''
    conversation.intro_text = '<p>Gated description</p>'
    conversation.outro_text = '<p>Gated closing text</p>'
    conversation.gated = True
    conversation.gating_type = gate
    if gate == 'invite_only':
        conversation.access_policy = 'invite_only'
    else:
        # No stored verdict and no checker: the wiki-based rule cannot admit anyone here.
        conversation.eligibility_event_id = 'nlwiki-stemprocedure'
    account = admin_participant if viewer == 'site_admin' else participant
    if viewer in ('moderator', 'organizer'):
        db.session.add(AdminRole(participant_id=participant.id, conversation_id=conversation.id,
                                 role=viewer))
    db.session.add(AuditEvent(conversation_id=conversation.id, operation='participant.ban',
                              target_type='participant', target_id='1'))
    db.session.commit()

    browser = app.test_client()
    login(browser, account.mw_username)
    with patch('app.PolisServerClient.get_polis_stats', return_value={'n_participants': 22}):
        response = browser.get('/api/v1/conversations/test-conv/about')

    if viewer in ('moderator', 'organizer'):
        assert response.status_code == 200
        about = response.get_json()['data']
        assert about['moderation']['eventCount'] == 1
        assert about['descriptionHtml'] == '<p>Gated description</p>'
        assert about['outroHtml'] == '<p>Gated closing text</p>'
    else:
        assert response.status_code == 403
        assert response.get_json()['error']['code'] == 'access_required'


@pytest.mark.parametrize('viewer', ['moderator', 'organizer', 'site_admin', 'plain'])
def test_about_after_close_description_for_own_staff_only(app, conversation, participant,
                                                          admin_participant, viewer):
    """Owner Q140: after close a gated consultation's About is open to everyone, but its
    description and closing text go only to people the rule admits and to its own
    moderators and organizers; not to a site admin without a role there, nor a plain account."""
    conversation.access_policy = 'invite_only'
    conversation.gated = True
    conversation.gating_type = 'invite_only'
    conversation.intro_text = '<p>Gated description</p>'
    conversation.outro_text = '<p>Gated closing text</p>'
    conversation.closed_at = datetime.now(timezone.utc)
    conversation.active = False
    account = admin_participant if viewer == 'site_admin' else participant
    if viewer in ('moderator', 'organizer'):
        db.session.add(AdminRole(participant_id=participant.id, conversation_id=conversation.id,
                                 role=viewer))
    db.session.commit()

    browser = app.test_client()
    login(browser, account.mw_username)
    with patch('app.PolisServerClient.get_polis_stats', return_value={'n_participants': 22}):
        response = browser.get('/api/v1/conversations/test-conv/about')

    assert response.status_code == 200
    about = response.get_json()['data']
    staff = viewer in ('moderator', 'organizer')
    assert about['descriptionHtml'] == ('<p>Gated description</p>' if staff else None)
    assert about['outroHtml'] == ('<p>Gated closing text</p>' if staff else None)


def test_closed_gated_conversation_only_shares_public_projection(client, conversation, participant):
    conversation.access_policy = 'invite_only'
    conversation.active = False
    conversation.closed_at = datetime.now(timezone.utc)
    conversation.intro_text = '<p>Private description</p>'
    db.session.add_all([
        Participation(conversation_id=conversation.id, participant_id=participant.id,
                      pseudonym='steady-otter'),
        AuditEvent(ts=datetime(2026, 8, 14, 9, 30, tzinfo=timezone.utc),
                   conversation_id=conversation.id, operation='participant.ban',
                   target_type='participant', target_id=str(participant.id)),
    ])
    db.session.commit()

    base = '/api/v1/conversations/test-conv/'
    assert client.get(base + 'results').status_code == 200
    assert client.get(base + 'about').get_json()['data']['descriptionHtml'] is None
    log = client.get(base + 'moderation-log').get_json()['data']
    assert log['anonymized'] is True
    assert log['events'][0]['occurredAt'] is None
    assert log['events'][0]['pseudonym'] is None


def test_results_flags_cannot_publish_an_unfinished_round(auth_client, conversation, participant):
    db.session.add(Participation(conversation_id=conversation.id, participant_id=participant.id,
                                 pseudonym='steady-otter'))
    conversation.phase_submission = True
    conversation.phase_public_results = True
    conversation.phase6_polis_conversation_id = 'phase6test'
    db.session.add(AuditEvent(
        conversation_id=conversation.id, operation='phase.set', outcome='ok',
        detail={'active_keys': ['submission', 'public_results']},
    ))
    db.session.commit()

    base = '/api/v1/conversations/test-conv/'
    assert auth_client.get(base + 'results').status_code == 409
    assert auth_client.get(base + 'intermediate-results').status_code == 409
