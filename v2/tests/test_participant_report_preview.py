"""The site-admin comparison (#734) must not advance, close or publish anything."""

from unittest.mock import patch

import pytest

from db import AdminRole, AuditEvent, db
from tests.conftest import login
from tests.test_admin_final_report_preview import _polis, _row, _setup
from tests.test_results_report_api import _results


def _url(conv):
    return f'/api/v1/admin/conversations/{conv.id}/report-preview?view=participant'


@pytest.mark.parametrize('role', ['organizer', 'moderator'])
@pytest.mark.parametrize('suffix', ['', '&mode=final'])
def test_comparison_requires_site_admin(client, participant, conversation, role, suffix):
    db.session.add(AdminRole(participant_id=participant.id, conversation_id=conversation.id, role=role))
    db.session.commit()
    assert client.get(_url(conversation) + suffix).status_code == 401
    login(client, 'testuser')
    assert client.get(_url(conversation) + suffix).status_code == 403
    assert not AuditEvent.query.filter_by(operation='report.preview').count()


@pytest.mark.parametrize('flag', ['phase_submission', 'phase_personal_results', 'phase_argument_mapping',
                                  'phase_cleanup', 'phase_public_results'])
def test_comparison_is_live_without_publication(admin_client, conversation, flag):
    _setup(conversation, 'default_7', flag)
    before = _row(conversation)
    with _polis():
        for suffix, publication in [('', 'preliminary'), ('&mode=final', 'final')]:
            response = admin_client.get(_url(conversation) + suffix)
            assert response.status_code == 200, response.get_json()
            assert 'no-store' in response.headers['Cache-Control']
            data = response.get_json()['data']
            assert data['publication'] == publication
            assert data['participantVisibility'] == (
                'publication' if publication == 'final' else 'after_informed')
            assert 'view=participant' in data['links']['self']
            assert data['viewer']['pseudonym'] is None
            assert not data.get('metaStatementsByGroup')
            if publication == 'final':
                assert data['notPublished'] is True
                assert [row['statementId'] for row in data['statements']] == [1, 2]
            assert _row(conversation) == before
    audits = AuditEvent.query.filter_by(operation='report.preview').all()
    assert [event.detail['view'] for event in audits] == ['participant', 'participant']


def test_a_skipped_round_does_not_promise_preliminary_results(admin_client, conversation):
    _setup(conversation, 'short_results', 'phase_public_results')
    with _polis():
        data = admin_client.get(_url(conversation)).get_json()['data']
    assert data['participantVisibility'] == 'skipped'


def test_participant_comparison_does_not_accept_a_route_override(admin_client, conversation):
    assert admin_client.get(_url(conversation) + '&route=short_results').status_code == 400
    assert admin_client.get(_url(conversation).replace('participant', 'unknown')).status_code == 400


def test_visible_preliminary_is_banded_and_has_no_personal_marks(admin_client, conversation):
    conversation.phase_public_results = True
    conversation.phase_informed_voting = False
    conversation.phase6_polis_conversation_id = 'private-phase6-id'
    db.session.commit()
    with patch('app._build_phase6_results', return_value=_results()):
        data = admin_client.get(_url(conversation)).get_json()['data']
    assert data['participantVisibility'] == 'visible'
    assert data['publication'] == 'preliminary'
    statement = data['statements'][0]
    assert statement['informed']['percentages']['agree'] == {'lower': 70, 'upper': 80}
    assert statement['informed']['counts'] is None
    assert statement['initial'] is None
    assert statement['clearMajority'] == {'round': 'informed', 'side': 'for'}
    assert data['viewer']['pseudonym'] is None
