"""Move on from a page that is out of date (#346): a conflict, not a readiness problem."""

from unittest.mock import patch

import pytest

from db import AuditEvent, db

PHASE = '/api/v1/admin/conversations/{}/phase'
LIFECYCLE = '/api/v1/admin/conversations/{}'


def _shown(client, conversation):
    """What the page showed: the transition's source and its readiness ids."""
    transition = client.get(LIFECYCLE.format(conversation.id)).get_json()['data']['phase'][
        'transition']
    return transition['source']['key'], [row['id'] for row in transition['preconditions']]


def test_a_page_from_before_a_scheduled_move_gets_a_conflict_and_nothing_moves(
    admin_client, conversation,
):
    source, ids = _shown(admin_client, conversation)        # Preparation → Explore
    # Meanwhile the schedule fires: the consultation is in Explore now.
    conversation.phase_submission = True
    db.session.commit()

    with patch('app.PolisServerClient.set_vis_type', return_value=True) as sync:
        response = admin_client.put(PHASE.format(conversation.id),
                                    json={'confirmedPreconditionIds': ids, 'sourcePhase': source})

    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'transition_conflict'
    db.session.refresh(conversation)
    assert conversation.phase_submission and not conversation.phase_personal_results
    sync.assert_not_called()
    assert AuditEvent.query.filter_by(operation='phase.advance').count() == 0


def test_a_page_that_shows_the_current_phase_moves_on(admin_client, conversation):
    source, ids = _shown(admin_client, conversation)

    with patch('app.PolisServerClient.set_vis_type', return_value=True):
        response = admin_client.put(PHASE.format(conversation.id),
                                    json={'confirmedPreconditionIds': ids, 'sourcePhase': source})

    assert response.status_code == 200
    assert response.get_json()['data']['transition']['sourceKey'] == source


def test_a_page_from_before_the_last_move_gets_a_conflict_too(admin_client, conversation):
    """No guided next phase left (the round went on to the end): still the page's age."""
    source, ids = _shown(admin_client, conversation)
    conversation.phase_public_results = True
    db.session.commit()

    response = admin_client.put(PHASE.format(conversation.id),
                                json={'confirmedPreconditionIds': ids, 'sourcePhase': source})

    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'transition_conflict'


def test_a_client_from_before_the_field_is_answered_as_before(admin_client, conversation):
    """BC-1: the field is optional during the deploy window; without it nothing is checked."""
    _source, ids = _shown(admin_client, conversation)
    conversation.phase_submission = True
    db.session.commit()

    response = admin_client.put(PHASE.format(conversation.id),
                                json={'confirmedPreconditionIds': ids})

    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'readiness_unconfirmed'


@pytest.mark.parametrize('value', ['', 7, None])
def test_a_source_phase_that_is_no_key_is_refused(admin_client, conversation, value):
    response = admin_client.put(PHASE.format(conversation.id),
                                json={'confirmedPreconditionIds': [], 'sourcePhase': value})

    assert response.status_code == 400
    assert response.get_json()['error']['code'] == 'validation_failed'


def test_an_advanced_save_from_older_phases_gets_a_conflict_and_changes_nothing(
    admin_client, conversation,
):
    # The page showed Explore; the round has moved to Featured selection since.
    conversation.phase_personal_results = True
    db.session.commit()

    response = admin_client.put(PHASE.format(conversation.id) + 's', json={
        'activeKeys': ['submission', 'argument_mapping'], 'sourceActiveKeys': ['submission'],
    })

    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'transition_conflict'
    db.session.refresh(conversation)
    assert conversation.phase_personal_results and not conversation.phase_submission
    assert AuditEvent.query.filter_by(operation='phase.set').count() == 0


def test_an_advanced_save_from_the_current_phases_is_saved(admin_client, conversation):
    conversation.phase_submission = True
    db.session.commit()

    with patch('app.PolisServerClient.set_vis_type', return_value=True):
        response = admin_client.put(PHASE.format(conversation.id) + 's', json={
            'activeKeys': ['submission', 'argument_mapping'], 'sourceActiveKeys': ['submission'],
        })

    assert response.status_code == 200
    db.session.refresh(conversation)
    assert conversation.phase_submission and conversation.phase_argument_mapping


@pytest.mark.parametrize('value', ['submission', [7], ['submission', 'submission'], None])
def test_source_phases_that_are_no_key_set_are_refused(admin_client, conversation, value):
    response = admin_client.put(PHASE.format(conversation.id) + 's',
                                json={'activeKeys': [], 'sourceActiveKeys': value})

    assert response.status_code == 400
    assert response.get_json()['error']['code'] == 'validation_failed'
