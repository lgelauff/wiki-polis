"""The final report preview (#738, owner Q60): the report exactly as Publish would publish it.

Structural only: the preview's payload is the published report's, it writes nothing but its
audit row, and only the consultation's organizers and site admins get it.
"""

from contextlib import ExitStack
from unittest.mock import patch

import pytest
from sqlalchemy import inspect as sa_inspect

from db import AdminRole, AuditEvent, Conversation, FeaturedStatement, db
from tests.conftest import login

CONFIRMED = [
    'cleanup_reviewed_results', 'cleanup_moderated_flagged',
    'cleanup_reviewed_exclusions', 'cleanup_report_intro',
]
COUNTS = {1: {'n_agree': 9, 'n_disagree': 2, 'n_pass': 1, 'n_voters': 12},
          2: {'n_agree': 3, 'n_disagree': 8, 'n_pass': 1, 'n_voters': 12}}


def _polis():
    """Polis as both the preview and the publication read it: two approved statements."""
    stack = ExitStack()
    for name, value in {
        'get_statements': ([], [{'tid': 1, 'txt': 'One'}, {'tid': 2, 'txt': 'Two'}], []),
        'get_phase6_vote_counts': COUNTS,
        'get_phase6_participant_count': 12,
        'get_round_opinion_math': None,
        'set_vis_type': True,
    }.items():
        stack.enter_context(patch(f'app.PolisServerClient.{name}', return_value=value))
    return stack


def _setup(conversation, route, flag, *, featured=True):
    conversation.phase_route = route
    setattr(conversation, flag, True)
    db.session.add_all([] if not featured else [
        FeaturedStatement(conversation_id=conversation.id, polis_statement_id=tid,
                          statement_text=text, confirmed_by_admin=True)
        for tid, text in ((1, 'One'), (2, 'Two'))
    ])
    db.session.commit()


def _url(conversation, route):
    return (f'/api/v1/admin/conversations/{conversation.id}/report-preview?mode=final'
            + (f'&route={route}' if route else ''))


def _row(conversation):
    db.session.expire_all()
    state = sa_inspect(conversation)
    columns = state.mapper.column_attrs.keys()
    return {attr.key: attr.value for attr in state.attrs if attr.key in columns}


def _comparable(payload):
    """Leave out what differs by the second or by the page that serves it, nothing else."""
    payload = {key: value for key, value in payload.items()
               if key not in ('notPublished', 'links', 'closedAt', 'frozen', 'earlierVersions')}
    payload['phases'] = [{'key': phase['key'], 'state': phase['state']}
                         for phase in payload['phases']]
    return payload


@pytest.mark.parametrize('route, flag, early, featured', [
    ('default_7', 'phase_personal_results', 'short_results', True),
    ('no_informed_vote', 'phase_public_results', None, True),
    # Nothing featured: the report still lists the approved statements (#760). Ended
    # early from Cleanup: from Featured selection that needs a confirmed featured statement
    # (owner, 2026-12-21, #738).
    ('default_7', 'phase_cleanup', 'no_informed_vote', False),
])
def test_the_final_preview_is_the_report_publish_then_publishes(
    admin_client, conversation, route, flag, early, featured,
):
    _setup(conversation, route, flag, featured=featured)
    with _polis():
        preview = admin_client.get(_url(conversation, early))
        assert preview.status_code == 200, preview.get_json()
        if early:
            # No early publish (owner, 2026-12-24): End participation takes the shorter
            # route to Report (#770), then the team publishes there.
            ended = admin_client.post(
                f'/api/v1/admin/conversations/{conversation.id}/participation-end',
                json={'phaseRoute': early},
            )
            assert ended.status_code == 200, ended.get_json()
        published = admin_client.post(
            f'/api/v1/admin/conversations/{conversation.id}/publication',
            json={'confirmedPreconditionIds': CONFIRMED},
        )
        assert published.status_code == 201, published.get_json()
        report = admin_client.get('/api/v1/conversations/test-conv/results').get_json()['data']

    data = preview.get_json()['data']
    assert data['notPublished'] is True
    assert data['publication'] == 'final' and report['publication'] == 'final'
    assert 'notPublished' not in report
    # Published: served from the copy stored at publication (#759).
    assert report['frozen'] is True
    assert data['closedAt'] is not None
    assert data['statements'], 'the comparison needs rows to compare'
    assert [row['statementId'] for row in data['statements']] == [1, 2]
    assert all((row['featuredStatementId'] is not None) == featured for row in data['statements'])
    assert _comparable(data) == _comparable(report)
    # The back link returns to the admin console, as the other preview's does.
    assert data['links']['conversation'] != report['links']['conversation']


def test_the_final_preview_changes_nothing(admin_client, conversation):
    _setup(conversation, 'default_7', 'phase_personal_results')
    before = _row(conversation)
    featured_before = [(fs.id, fs.confirmed_by_admin) for fs in FeaturedStatement.query.all()]
    with _polis():
        response = admin_client.get(_url(conversation, 'short_results'))
    assert response.status_code == 200
    assert _row(conversation) == before
    assert conversation.closed_at is None and conversation.report_filter_snapshot is None
    assert [(fs.id, fs.confirmed_by_admin) for fs in FeaturedStatement.query.all()] == featured_before
    assert [(event.operation, event.detail.get('mode'))
            for event in AuditEvent.query.all()] == [('report.preview', 'final')]


def test_the_final_preview_is_offered_only_where_publish_is(admin_client, conversation):
    """Without a route, only in the Report phase; an unknown mode is refused."""
    _setup(conversation, 'default_7', 'phase_personal_results')
    with _polis():
        assert admin_client.get(_url(conversation, None)).status_code == 409
        assert admin_client.get(_url(conversation, 'no_informed_vote')).status_code == 409
        base = f'/api/v1/admin/conversations/{conversation.id}/report-preview'
        assert admin_client.get(f'{base}?mode=draft').status_code == 400


@pytest.mark.parametrize('role, status', [('moderator', 403), ('organizer', 200)])
def test_only_organizers_and_site_admins_get_the_final_preview(
    client, conversation, participant, role, status,
):
    _setup(conversation, 'default_7', 'phase_personal_results')
    db.session.add(AdminRole(participant_id=participant.id, conversation_id=conversation.id, role=role))
    db.session.commit()
    login(client, 'testuser')
    with _polis():
        response = client.get(_url(conversation, 'short_results'))
    assert response.status_code == status
    db.session.expire_all()
    assert Conversation.query.get(conversation.id).closed_at is None
