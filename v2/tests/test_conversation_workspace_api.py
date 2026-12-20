"""Conversation workspace composition contract tests."""

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from db import AdminRole, ConversationInvite, Participation, db


def _join(participant, conversation, pseudonym='workspace-otter'):
    participation = Participation(
        participant_id=participant.id,
        conversation_id=conversation.id,
        pseudonym=pseudonym,
    )
    db.session.add(participation)
    db.session.commit()
    return participation


def test_workspace_contract_owns_legacy_tab_composition(
    auth_client, participant, conversation,
):
    _join(participant, conversation)
    conversation.intro_text = '<p>A <strong>shared</strong> question.</p>'
    conversation.outro_text = '<p>A closing note.</p>'
    conversation.phase_submission = True
    conversation.phase_personal_results = True
    conversation.phase_argument_mapping = True
    conversation.phase_informed_voting = True
    conversation.phase6_polis_conversation_id = 'phase6abc123'
    conversation.argument_vote_data = {
        'new_stmt_unlock_at': 7,
        'new_stmt_max': 4,
    }
    db.session.commit()

    response = auth_client.get('/api/v1/conversations/test-conv/workspace')

    assert response.status_code == 200
    assert response.headers['Cache-Control'] == 'no-store'
    data = response.get_json()['data']
    assert data['status'] == 'open'
    assert data['descriptionHtml'] == '<p>A <strong>shared</strong> question.</p>'
    assert data['outroHtml'] == '<p>A closing note.</p>'
    assert data['viewer'] == {
        'state': 'participant', 'pseudonym': 'workspace-otter',
    }
    assert data['spaceWarning'] == 'real'
    assert data['defaultTab'] == 'informed-voting'
    assert [(tab['key'], tab['label']) for tab in data['tabs']] == [
        ('informed-voting', 'Informed vote'),
        ('arguments', 'Arguments'),
        ('vote', 'Vote'),
    ]
    assert data['tabs'][2]['dataHref'] == (
        '/api/v1/conversations/test-conv/explore'
    )
    assert 'intermediateResults' not in data['links']
    assert data['statementContribution'] == {
        'unlockAfter': 7, 'quota': 4, 'used': 0,
    }
    assert data['capabilities'] == {'participate': True, 'moderate': False}
    assert data['links']['join'] == '/accept/test-conv'
    assert data['links']['informedVoting'] == (
        '/api/v1/conversations/test-conv/informed-voting'
    )
    serialized = json.dumps(data)
    assert participant.xid not in serialized
    assert conversation.polis_id not in serialized

    repeated = auth_client.get('/api/v1/conversations/test-conv/workspace')
    assert repeated.get_json()['data']['spaceWarning'] is None


def test_workspace_has_no_preliminary_results_while_informed_voting_is_open(
    auth_client, participant, conversation,
):
    """No live informed-round results (owner, 2026-10-13); the tab comes with the Report phase."""
    _join(participant, conversation)
    conversation.phase_informed_voting = True
    conversation.phase6_polis_conversation_id = 'phase6abc123'
    db.session.commit()

    with patch('app._build_phase6_results', return_value={'statements': [{'fs_id': 8}]}):
        live = auth_client.get('/api/v1/conversations/test-conv/workspace').get_json()['data']
        assert 'p6-results' not in [tab['key'] for tab in live['tabs']]
        assert 'results' not in live['links']

        # An organizer can set Results alongside informed voting; the round is still open.
        conversation.phase_public_results = True
        db.session.commit()
        overlap = auth_client.get('/api/v1/conversations/test-conv/workspace').get_json()['data']
        assert 'p6-results' not in [tab['key'] for tab in overlap['tabs']]
        assert 'results' not in overlap['links']

        conversation.phase_informed_voting = False
        conversation.phase_public_results = True
        db.session.commit()
        response = auth_client.get('/api/v1/conversations/test-conv/workspace')

    assert response.status_code == 200
    data = response.get_json()['data']
    tab = next(tab for tab in data['tabs'] if tab['key'] == 'p6-results')
    assert tab['label'] == 'Preliminary results'
    assert tab['dataHref'] == '/api/v1/conversations/test-conv/results'
    assert data['links']['results'] == '/api/v1/conversations/test-conv/results'


def test_workspace_returns_join_required_without_exposing_phase_data(
    auth_client, conversation,
):
    conversation.phase_submission = True
    db.session.commit()

    response = auth_client.get('/api/v1/conversations/test-conv/workspace')

    assert response.status_code == 200
    data = response.get_json()['data']
    assert data['viewer'] == {'state': 'join_required', 'pseudonym': None}
    assert data['spaceWarning'] is None
    assert data['capabilities']['participate'] is False


def test_workspace_closed_state_projects_reveal_timeline(
    auth_client, participant, conversation,
):
    participation = _join(participant, conversation, 'closed-otter')
    conversation.active = False
    conversation.closed_at = datetime.now(timezone.utc) - timedelta(days=45)
    db.session.commit()

    response = auth_client.get('/api/v1/conversations/test-conv/workspace')

    assert response.status_code == 200
    data = response.get_json()['data']
    assert data['status'] == 'closed'
    assert data['tabs'] == []
    assert data['defaultTab'] is None
    assert data['links']['results'] == '/api/v1/conversations/test-conv/results'
    assert data['reveal']['state'] == 'open'
    assert data['reveal']['pseudonym'] == participation.pseudonym
    assert data['reveal']['closedAt'].endswith('Z')
    assert data['reveal']['cooldownDays'] == 30
    assert data['reveal']['windowDays'] == 30
    assert data['reveal']['countdownTargetAt'] is not None
    assert data['capabilities']['participate'] is False


def test_workspace_marks_the_cleanup_pause(auth_client, participant, conversation):
    """#343: Cleanup has no participant tab, so the page needs to know why it is empty."""
    _join(participant, conversation)
    db.session.commit()
    before = auth_client.get('/api/v1/conversations/test-conv/workspace').get_json()['data']
    assert before['tabs'] == [] and before['cleanup'] is False

    conversation.phase_cleanup = True
    db.session.commit()
    data = auth_client.get('/api/v1/conversations/test-conv/workspace').get_json()['data']
    assert data['status'] == 'open'
    assert [tab['key'] for tab in data['tabs']] == ['results']
    assert data['cleanup'] is True

    # A paused or closed consultation says so instead; the marker is for an open one only.
    conversation.paused = True
    db.session.commit()
    paused = auth_client.get('/api/v1/conversations/test-conv/workspace').get_json()['data']
    assert paused['cleanup'] is False
    assert [tab['key'] for tab in paused['tabs']] == ['results']

    conversation.paused = False
    conversation.active = False
    db.session.commit()
    closed = auth_client.get('/api/v1/conversations/test-conv/workspace').get_json()['data']
    assert closed['status'] == 'closed' and closed['cleanup'] is False


def test_workspace_requires_real_authentication(client, conversation):
    response = client.get('/api/v1/conversations/test-conv/workspace')

    assert response.status_code == 401
    assert response.get_json()['error']['code'] == 'unauthorized'


def test_gated_workspace_exposes_logged_out_access_state(client, conversation):
    conversation.gated = True
    conversation.gating_type = 'invite_only'
    db.session.commit()

    response = client.get('/api/v1/conversations/test-conv/workspace')

    assert response.status_code == 403
    assert response.get_json()['error']['code'] == 'access_required'
    assert response.get_json()['error']['details']['viewer'] == 'logged_out'


def test_workspace_returns_structured_invite_only_denial(
    auth_client, participant, conversation,
):
    conversation.access_policy = 'invite_only'
    db.session.commit()

    response = auth_client.get('/api/v1/conversations/test-conv/workspace')

    assert response.status_code == 403
    error = response.get_json()['error']
    assert error['code'] == 'access_required'
    assert error['details'] == {
        'slug': 'test-conv',
        'title': conversation.title,
        'gatingType': 'invite_only',
        'viewer': 'refused',
        'certainty': 'known',
        'reason': 'access-invite-required',
        'loginOptions': [],
        'sharedResults': [],
    }


def test_workspace_invite_only_admits_its_own_moderator_without_an_invitation(
    auth_client, participant, conversation,
):
    """Owner, 2026-12-09: an invite-only consultation's own moderators and organizers can
    always take part, invited or not (this test pinned the earlier refusal)."""
    conversation.access_policy = 'invite_only'
    db.session.add(AdminRole(
        participant_id=participant.id,
        conversation_id=conversation.id,
        role='moderator',
    ))
    db.session.commit()

    response = auth_client.get('/api/v1/conversations/test-conv/workspace')

    assert response.status_code == 200, response.get_json()
    assert response.get_json()['data']['viewer']['state'] == 'join_required'


def test_workspace_invite_only_refuses_a_plain_account_that_is_not_invited(
    auth_client, participant, conversation,
):
    conversation.access_policy = 'invite_only'
    db.session.commit()

    response = auth_client.get('/api/v1/conversations/test-conv/workspace')

    assert response.status_code == 403
    assert response.get_json()['error']['details']['viewer'] == 'refused'
    assert response.get_json()['error']['details']['reason'] == 'access-invite-required'


def test_workspace_allows_invited_nonparticipant_to_join(
    auth_client, participant, conversation,
):
    conversation.access_policy = 'invite_only'
    db.session.add(ConversationInvite(
        conversation_id=conversation.id,
        mw_username=participant.mw_username,
        mw_user_id=participant.mw_user_id,
    ))
    db.session.commit()

    response = auth_client.get('/api/v1/conversations/test-conv/workspace')

    assert response.status_code == 200
    assert response.get_json()['data']['viewer']['state'] == 'join_required'


def test_openapi_describes_conversation_workspace(client):
    spec = client.get('/api/v1/openapi.json').get_json()

    operation = spec['paths']['/conversations/{slug}/workspace']['get']
    assert operation['operationId'] == 'getConversationWorkspace'
    assert (
        operation['responses']['200']['content']['application/json']['schema']['$ref']
        == '#/components/schemas/ConversationWorkspaceResponse'
    )


def test_scheduled_transition_releases_preliminary_tab(auth_client, participant, conversation):
    from app import _process_due_scheduled_transitions

    _join(participant, conversation)
    now = datetime.now(timezone.utc)
    conversation.phase_informed_voting = True
    conversation.phase6_polis_conversation_id = 'phase6abc123'
    conversation.scheduled_transition_target = 'public_results'
    conversation.scheduled_transition_at = now - timedelta(minutes=1)
    db.session.commit()

    endpoint = '/api/v1/conversations/test-conv/workspace'
    before = auth_client.get(endpoint).get_json()['data']
    assert 'p6-results' not in {tab['key'] for tab in before['tabs']}

    with patch('app._sync_vis_type', return_value=True):
        assert _process_due_scheduled_transitions(now)['fired'] == 1

    after = auth_client.get(endpoint).get_json()['data']
    assert 'p6-results' in {tab['key'] for tab in after['tabs']}
    assert after['links']['results'] == '/api/v1/conversations/test-conv/results'



# Task tabs and results tabs, each newest phase first.
_ACTION_TABS = ('informed-voting', 'arguments', 'vote')
_RESULT_TABS = ('p6-results', 'results')


def _workspace_tabs(auth_client):
    data = auth_client.get('/api/v1/conversations/test-conv/workspace').get_json()['data']
    keys = [tab['key'] for tab in data['tabs']]
    assert data['defaultTab'] == (keys[0] if keys else None)
    return keys


def _assert_task_first_newest_first(keys, context):
    tasks = [key for key in keys if key in _ACTION_TABS]
    results = [key for key in keys if key in _RESULT_TABS]
    assert keys == tasks + results, context
    assert tasks == [key for key in _ACTION_TABS if key in tasks], context
    assert results == [key for key in _RESULT_TABS if key in results], context


def test_workspace_puts_the_active_task_first_in_every_phase(
    auth_client, participant, conversation,
):
    """Owner, 2026-12-20: in an active phase you see the active part first, the most recent
    phase first; results follow, newest first. The first tab is the landing tab.
    Structure only, no wording."""
    _join(participant, conversation)
    flags = ('phase_submission', 'phase_personal_results', 'phase_argument_mapping',
             'phase_cleanup', 'phase_informed_voting', 'phase_public_results')
    conversation.phase6_polis_conversation_id = 'phase6abc123'
    phases = (
        ('phase_submission', 'vote'),
        ('phase_personal_results', 'results'),
        ('phase_argument_mapping', 'arguments'),
        ('phase_cleanup', 'results'),
        ('phase_informed_voting', 'informed-voting'),
        # After the informed vote: the newest results land first.
        ('phase_public_results', 'p6-results'),
    )
    seen_results_behind_a_task = False
    with patch('app._build_phase6_results', return_value={'statements': []}):
        for flag, landing in phases:
            for other in flags:
                setattr(conversation, other, other == flag)
            db.session.commit()
            keys = _workspace_tabs(auth_client)
            assert keys and keys[0] == landing, (flag, keys)
            _assert_task_first_newest_first(keys, (flag, keys))
            seen_results_behind_a_task |= landing in _ACTION_TABS and len(keys) > 1
        # The case the owner hit: a results tab exists next to an open task.
        assert seen_results_behind_a_task

        # Overlapping phases: the newest open task comes first.
        for on, landing in (
            (('phase_submission', 'phase_argument_mapping'), 'arguments'),
            (('phase_argument_mapping', 'phase_informed_voting'), 'informed-voting'),
            (('phase_submission', 'phase_informed_voting'), 'informed-voting'),
        ):
            for other in flags:
                setattr(conversation, other, other in on)
            db.session.commit()
            keys = _workspace_tabs(auth_client)
            assert keys[0] == landing and len(
                [key for key in keys if key in _ACTION_TABS]) == 2, (on, keys)
            _assert_task_first_newest_first(keys, (on, keys))
