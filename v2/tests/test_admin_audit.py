"""Role and privacy boundaries of the consultation log."""
from datetime import datetime

import pytest

from db import AdminRole, AuditEvent, Conversation, Participant, db
from services.admin_audit import PAGE_SIZE
from tests.conftest import _xid


def url(conversation):
    return f'/api/v1/admin/conversations/{conversation.id}/audit'


def organize(account, conversation):
    db.session.add(AdminRole(conversation_id=conversation.id, participant_id=account.id,
                             role='organizer'))
    db.session.commit()


def event(conv, operation, actor=None, kind=None, target=None, **detail):
    db.session.add(AuditEvent(
        conversation_id=conv.id, ts=datetime(2026, 8, 11, 12, 45),
        operation=operation, actor_participant_id=actor.id if actor else None,
        target_type=kind, target_id=str(target) if target is not None else None, detail=detail,
    ))


def test_private_view_never_identifies_authors_or_reporters(auth_client, participant,
                                                           conversation, admin_participant):
    organize(participant, conversation)
    stranger = Participant(mw_user_id=7777, mw_username='UnrelatedPerson', xid=_xid(7777))
    other = Conversation(slug='other', polis_id='other', title='Other')
    db.session.add_all([stranger, other])
    db.session.flush()
    event(other, 'role.grant', stranger)
    for operation in ('statement.creation_moderation', 'content_flag.create', 'vote',
                      'explore.family_order', 'unrecognized.operation'):
        event(conversation, operation, stranger, 'statement', 4)
    event(conversation, 'phase.schedule.fire', stranger, 'phase', 'submission')
    event(conversation, 'conversation.settings.update', actor_kind='env_admin')
    event(conversation, 'role.grant', participant, 'participant', 3, role='moderator')
    event(conversation, 'statement.moderate', admin_participant, 'statement', 0,
          decision=-1, summary='private text')
    event(conversation, 'statement.moderation.baseline', participant, 'statement', 5)
    event(conversation, 'argument.moderate', participant, 'argument', 'private text', hidden=True)
    db.session.commit()

    response = auth_client.get(url(conversation))
    assert response.status_code == 200 and 'no-store' in response.headers['Cache-Control']
    assert 'UnrelatedPerson' not in response.text and 'private text' not in response.text
    data = response.get_json()['data']
    assert data['actors'] == [{'id': admin_participant.id, 'name': 'adminuser'},
                              {'id': participant.id, 'name': 'testuser'}]
    rows = data['events']
    assert [row['action'] for row in rows] == [
        'ArgumentHidden', 'statement.moderation.baseline', 'StatementRejected',
        'role.grant.moderator', 'conversation.settings.update', 'phase.schedule.fire',
    ]
    assert rows[0]['targetId'] is None
    assert rows[2] == {
        'actor': 'adminuser', 'actorKind': 'account', 'action': 'StatementRejected',
        'at': '2026-08-11T12:45:00Z', 'targetType': 'statement', 'targetId': '0',
        'category': 'moderation', 'outcome': 'ok',
    }
    assert rows[4]['actorKind'] == 'site_admin'
    assert rows[5]['actorKind'] == 'system' and rows[5]['actor'] is None

    filtered = auth_client.get(url(conversation), query_string={
        'category': 'moderation', 'actor': admin_participant.id,
    }).get_json()['data']
    assert filtered['events'] == [rows[2]]
    assert filtered['actors'] == data['actors']
    assert not auth_client.get(url(conversation), query_string={
        'actor': stranger.id,
    }).get_json()['data']['events']


def test_site_admin_needs_a_local_role_for_private_moderation(
    admin_client, conversation, participant, admin_participant,
):
    event(conversation, 'participant.ban', participant, 'participant', 33)
    event(conversation, 'statement.moderate', participant, 'statement', 3, decision=1)
    event(conversation, 'content_flag.resolve', participant, 'content_flag', 2)
    event(conversation, 'phase.advance', admin_participant, 'phase', 'submission')
    db.session.commit()
    endpoint = url(conversation)
    response = admin_client.get(endpoint)
    assert 'testuser' not in response.text
    assert response.get_json()['data']['categories'] == ['roles', 'settings', 'access', 'phases']
    assert admin_client.get(endpoint + '?category=moderation').status_code == 400
    assert admin_client.get(endpoint + '?category=communications').status_code == 400
    conversation.closed_at = datetime(2026, 8, 13)
    conversation.active = False
    db.session.commit()
    assert 'testuser' not in admin_client.get(endpoint).text
    data = admin_client.get(endpoint + '?category=moderation').get_json()['data']
    assert data['publicModeration'] is True
    assert [(row['action'], row['at'], row['targetId']) for row in data['events']] == [
        ('StatementApproved', None, '3'), ('Banned', None, None),
    ]
    organize(admin_participant, conversation)
    data = admin_client.get(endpoint + '?category=moderation').get_json()['data']
    assert data['publicModeration'] is False
    assert len(data['events']) == 3 and data['events'][-1]['targetId'] == '33'


@pytest.mark.parametrize('bad', ['actor=-1', 'actor=testuser', 'category=vote', 'page=0',
                                 'page=1.5', 'page=999999999999999999999'])
def test_invalid_filters_are_rejected(admin_client, conversation, bad):
    response = admin_client.get(url(conversation) + '?' + bad)
    assert response.status_code == 400
    assert response.get_json()['error']['code'] == 'invalid_filter'


def test_pagination_filters_before_cutting_pages(admin_client, conversation):
    for i in range(PAGE_SIZE + 1):
        event(conversation, 'invite.remove', None, 'invite', i)
        event(conversation, 'role.revoke', None, 'participant', i)
    db.session.commit()
    endpoint = url(conversation) + '?category=access'
    first = admin_client.get(endpoint).get_json()['data']
    assert first['hasNext'] and first['page'] == 1 and len(first['events']) == PAGE_SIZE
    assert first['events'][0]['targetId'] == str(PAGE_SIZE)
    last = admin_client.get(endpoint + '&page=2').get_json()['data']
    assert not last['hasNext'] and last['page'] == 2
    assert [row['targetId'] for row in last['events']] == ['0']


def test_translatable_names_cover_the_action_and_category_allowlists():
    import json
    from pathlib import Path

    from services.admin_audit import _NUMERIC_TARGETS, _ORGANIZER_CATEGORIES, _SITE_CATEGORIES

    catalogue = json.loads((Path(__file__).parents[1] / 'i18n/en.json').read_text())
    for category, operations in (_SITE_CATEGORIES | _ORGANIZER_CATEGORIES).items():
        assert f'admin-log-category-{category}' in catalogue
        for operation in operations:
            assert 'admin-log-action-' + operation.replace('.', '-').replace('_', '-') in catalogue
    for target in _NUMERIC_TARGETS:
        assert 'admin-log-target-' + target.replace('_', '-') in catalogue


def test_a_moderation_setting_row_names_only_a_marked_staff_decision(
    auth_client, conversation, participant, admin_participant,
):
    """Older rows may hold the participant whose submission set the setting up."""
    organize(admin_participant, conversation)
    organize(participant, conversation)
    author = Participant(mw_user_id=7778, mw_username='SubmittingAuthor', xid=_xid(7778))
    db.session.add(author)
    db.session.flush()
    for actor, mark in ((author, {}), (admin_participant, {'decided_by': 'staff'})):
        event(conversation, 'statement.moderation.baseline', actor, 'statement', 5, decision=1, **mark)
        event(conversation, 'statement.moderation_policy.set', actor,
              policy='auto_approve', reconciled_statements=1, **mark)
    event(conversation, 'statement.moderation_policy.set', policy='moderate',
          reconciled_statements=0, actor_kind='system')
    db.session.commit()

    response = auth_client.get(url(conversation))
    data = response.get_json()['data']
    assert 'SubmittingAuthor' not in response.text
    assert [(row['actor'], row['actorKind']) for row in data['events']] == [
        (None, 'system'), ('adminuser', 'account'), ('adminuser', 'account'),
        (None, 'unknown'), (None, 'unknown'),
    ]
    assert [person['name'] for person in data['actors']] == ['adminuser']
    assert not auth_client.get(url(conversation), query_string={
        'actor': author.id}).get_json()['data']['events']

    log = auth_client.get('/api/v1/conversations/test-conv/moderation-log')
    assert log.status_code == 200 and 'SubmittingAuthor' not in log.text
    assert [row['actor'] for row in log.get_json()['data']['events']] == ['adminuser', None]
