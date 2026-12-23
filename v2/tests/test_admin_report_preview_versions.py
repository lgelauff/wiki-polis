"""The report preview's two versions (#734): who may switch between them, and when
participants see each.

Structural only. The figures of each version are pinned elsewhere: the preliminary
version is banded (test_preliminary_percentage_bands), the final version is the report
Publish would publish (test_admin_final_report_preview). Here the builders are stubbed,
so only what #734 adds is checked: ``previewStatus`` on the preliminary version for
everyone who may preview (the final version says it with ``notPublished``), and
the switch links (``links.previewPreliminary``, ``links.previewFinal``) for site admins
only (#734: organizers stay out of the switch for now).
"""

from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pytest

from db import AdminRole, db
from tests.conftest import login


def _url(conversation, query=''):
    return f'/api/v1/admin/conversations/{conversation.id}/report-preview{query}'


def _stubbed():
    """Builders that return an empty payload, so nothing reads Polis."""
    def build(*_args, **_kwargs):
        return {'links': {}}, False
    return (patch('app._build_admin_report_preview', side_effect=build),
            patch('app._final_report_preview', side_effect=build))


def _get(client, url):
    preliminary, final = _stubbed()
    with preliminary, final:
        response = client.get(url)
    assert response.status_code == 200, response.get_json()
    return response.get_json()['data']


def _query(link):
    parts = urlsplit(link)
    return parts.path, {key: values[0] for key, values in parse_qs(parts.query).items()}


def _in_phase(conversation, route, flag, phase6=False):
    conversation.phase_route = route
    setattr(conversation, flag, True)
    if phase6:
        conversation.phase6_polis_conversation_id = 'private-phase6-id'
    db.session.commit()


def _as(client, participant, conversation, role):
    db.session.add(AdminRole(participant_id=participant.id, conversation_id=conversation.id,
                             role=role))
    db.session.commit()
    login(client, 'testuser')
    return client


# ── Who gets the switch ──────────────────────────────────────────────────────

@pytest.mark.parametrize('query', ['', '?mode=final'])
def test_a_site_admin_can_switch_between_the_versions_in_the_report_phase(
    admin_client, conversation, query,
):
    _in_phase(conversation, 'default_7', 'phase_public_results', phase6=True)
    links = _get(admin_client, _url(conversation, query))['links']

    page = f'/admin/conversations/{conversation.id}/report-preview'
    assert _query(links['previewPreliminary']) == (page, {})
    assert _query(links['previewFinal']) == (page, {'mode': 'final'})


@pytest.mark.parametrize('query', ['', '?route=short_results', '?mode=final&route=short_results'])
def test_where_publishing_early_is_offered_the_final_version_takes_that_route(
    admin_client, conversation, query,
):
    """In Featured selection the consultation can close now only on the short route."""
    _in_phase(conversation, 'default_7', 'phase_personal_results')
    links = _get(admin_client, _url(conversation, query))['links']

    _path, final = _query(links['previewFinal'])
    assert final == {'mode': 'final', 'route': 'short_results'}
    _path, preliminary = _query(links['previewPreliminary'])
    assert 'mode' not in preliminary
    # The preliminary version keeps the route it was opened on.
    assert preliminary.get('route') == ('short_results' if 'route' in query else None)


def test_no_switch_where_the_consultation_cannot_close_now(admin_client, conversation):
    """In Explore no final version can be built, so there is nothing to switch to."""
    _in_phase(conversation, 'default_7', 'phase_submission')
    links = _get(admin_client, _url(conversation))['links']

    assert 'previewFinal' not in links and 'previewPreliminary' not in links


@pytest.mark.parametrize('query', ['', '?mode=final'])
def test_an_organizer_gets_no_switch(client, conversation, participant, query):
    _in_phase(conversation, 'default_7', 'phase_public_results', phase6=True)
    data = _get(_as(client, participant, conversation, 'organizer'), _url(conversation, query))

    assert 'previewFinal' not in data['links'] and 'previewPreliminary' not in data['links']
    # The status line is not part of the switch: an organizer gets it too.
    assert ('previewStatus' in data) == (query == '')


def test_a_moderator_gets_no_preview_at_all(client, conversation, participant):
    _in_phase(conversation, 'default_7', 'phase_public_results', phase6=True)
    response = _as(client, participant, conversation, 'moderator').get(_url(conversation))
    assert response.status_code == 403


# ── When participants see each version ───────────────────────────────────────

def test_the_final_version_carries_no_status_of_its_own(admin_client, conversation):
    """It is seen once published, which ``notPublished`` already says; any other field
    would set it apart from the report Publish then publishes."""
    _in_phase(conversation, 'default_7', 'phase_public_results', phase6=True)
    assert 'previewStatus' not in _get(admin_client, _url(conversation, '?mode=final'))


def test_the_preliminary_version_is_seen_now_in_the_report_phase(admin_client, conversation):
    _in_phase(conversation, 'default_7', 'phase_public_results', phase6=True)
    status = _get(admin_client, _url(conversation))['previewStatus']
    assert status == {'participantsSee': 'now', 'phase': None}


@pytest.mark.parametrize('flag', ['phase_submission', 'phase_informed_voting'])
def test_before_the_report_phase_the_preliminary_version_is_seen_from_it(
    admin_client, conversation, flag,
):
    _in_phase(conversation, 'default_7', flag, phase6=flag == 'phase_informed_voting')
    status = _get(admin_client, _url(conversation))['previewStatus']
    assert status == {'participantsSee': 'fromPhase',
                      'phase': 'public_results'}


@pytest.mark.parametrize('route, flag, query', [
    # A route without the informed opinion round has no preliminary report for participants.
    ('no_informed_vote', 'phase_argument_mapping', ''),
    ('short_results', 'phase_public_results', ''),
    # Previewing the shorter route that publishing early would set.
    ('default_7', 'phase_personal_results', '?route=short_results'),
])
def test_without_an_informed_round_participants_never_see_the_preliminary_version(
    admin_client, conversation, route, flag, query,
):
    _in_phase(conversation, route, flag)
    status = _get(admin_client, _url(conversation, query))['previewStatus']
    assert status == {'participantsSee': 'never', 'phase': None}
