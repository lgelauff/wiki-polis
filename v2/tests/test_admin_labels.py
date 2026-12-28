"""Private label controls and projections (#499, #500)."""
from datetime import datetime, timezone
from unittest.mock import patch

import pytest
from flask import g

from db import (AdminRole, AuditEvent, ConsultationCounts, ConsultationLabel, Conversation,
                ConversationLabel, Participation, db)
from tests.conftest import login

ROOT = '/api/v1/admin'
LABELS = ROOT + '/labels'
PILOT = {'name': 'Pilot <2026>', 'colour': 'blue', 'kind': 'shared'}
PRIVATE = {'name': 'Check data', 'colour': 'green', 'kind': 'site_admin', 'description': 'Internal'}


def _create(client, body, conv=None):
    if conv:
        body = {**body, 'conversationId': conv.id}
    response = client.post(LABELS, json=body)
    assert response.status_code == 201
    return response.json['data']['labelId']


def _row(client, conv):
    return client.get(f'{ROOT}/conversations/{conv.id}').json['data']


@pytest.mark.parametrize('role', [None, 'moderator', 'organizer'])
def test_all_commands_check_role_before_parsing(auth_client, participant, conversation, role):
    if role:
        db.session.add(AdminRole(participant_id=participant.id, conversation_id=conversation.id, role=role))
        db.session.commit()
    assert auth_client.get(LABELS).status_code == 403
    assert auth_client.post(LABELS, json=PILOT).status_code == 403
    assert auth_client.put(LABELS + '/999', json={}).status_code == 403
    assert auth_client.delete(LABELS + '/999').status_code == 403
    assert auth_client.put(f'{ROOT}/conversations/{conversation.id}/labels', json={}).status_code == 403
    assert not AuditEvent.query.count()


def test_create_edit_and_share_need_valid_input_and_confirmation(admin_client, admin_participant):
    for changes in [{'name': ''}, {'name': '  '}, {'name': 'a' * 51}, {'name': 'a\nb'},
                    {'description': 'a\nb'}, {'kind': 'automatic'}, {'colour': '#000000'}]:
        assert admin_client.post(LABELS, json={**PILOT, **changes}).status_code == 400
    _create(admin_client, {**PILOT, 'name': 'Straße'})
    result = admin_client.post(LABELS, json={**PRIVATE, 'name': 'STRASSE'})
    assert result.status_code == 409
    label_id = _create(admin_client, PRIVATE)
    url = f'{LABELS}/{label_id}'
    assert admin_client.put(url, json=PILOT).status_code == 409
    assert admin_client.put(url, json={**PRIVATE, 'name': 'strasse'}).status_code == 409
    assert db.session.get(ConsultationLabel, label_id).kind == 'site_admin'
    assert admin_client.put(url, json={**PILOT, 'shareConfirmed': True}).status_code == 200
    labels = admin_client.get(LABELS).json['data']['labels']
    assert {'id': label_id, **PILOT, 'description': ''} in labels
    assert db.session.get(ConsultationLabel, label_id).created_by == admin_participant.id
    event = AuditEvent.query.filter_by(operation='label.update').one()
    assert event.detail == {'kind': 'shared', 'previous_kind': 'site_admin'}
    assert event.actor_participant_id == admin_participant.id


def test_stale_replacement_preserves_another_admins_labels(admin_client, conversation):
    shared = _create(admin_client, PILOT)
    private = _create(admin_client, PRIVATE, conversation)
    path = f'{ROOT}/conversations/{conversation.id}/labels'
    assert admin_client.put(path, json={'labelIds': [shared]}).status_code == 400
    response = admin_client.put(path, json={'labelIds': [shared], 'expectedLabelIds': []})
    assert response.status_code == 409
    assert ConversationLabel.query.one().label_id == private
    assert AuditEvent.query.filter_by(operation='conversation.labels').count() == 1


def test_replace_is_atomic_and_audited_and_delete_cascades(admin_client, admin_participant, conversation):
    other = Conversation(slug='other', title='Other', polis_id='other123')
    db.session.add(other)
    db.session.commit()
    private = _create(admin_client, PRIVATE)
    shared = _create(admin_client, PILOT)
    path = f'{ROOT}/conversations/{conversation.id}/labels'
    for ids in [[private, True], [private, 9999], [shared, shared], '1', None]:
        assert admin_client.put(path, json={'labelIds': ids, 'expectedLabelIds': []}).status_code == 400
    assert not ConversationLabel.query.count()
    for expected in [[], [shared, private]]:
        response = admin_client.put(path, json={'labelIds': [private, shared], 'expectedLabelIds': expected})
        assert response.status_code == 200
    event = AuditEvent.query.filter_by(operation='conversation.labels').one()
    assert event.actor_participant_id == admin_participant.id
    assert event.detail == {'added': [private, shared], 'removed': []}
    assert event.conversation_id == conversation.id
    assert admin_client.put(f'{ROOT}/conversations/{other.id}/labels', json={
        'labelIds': [shared], 'expectedLabelIds': [],
    }).status_code == 200
    catalog = admin_client.get(ROOT).json['data']
    assert [row['kind'] for row in catalog['labels']] == ['shared', 'site_admin']
    assert next(row for row in catalog['conversations'] if row['id'] == conversation.id)['labels'] == catalog['labels']
    assert admin_client.delete(f'{LABELS}/{shared}').status_code == 200
    assert ConversationLabel.query.one().label_id == private
    assert AuditEvent.query.filter_by(operation='label.delete').one().detail == {'count': 2}
    assert admin_client.put(path, json={'labelIds': [], 'expectedLabelIds': [private]}).status_code == 200
    assert not ConversationLabel.query.count()


@pytest.mark.parametrize('role', ['moderator', 'organizer'])
def test_authorized_projections_never_include_other_consultations_or_private_labels(
        app, admin_client, conversation, participant, role, monkeypatch):
    monkeypatch.setitem(app.config, 'POLIS_DATABASE_URL', 'postgres://unused')
    taken = datetime.now(timezone.utc).replace(microsecond=0)
    other = Conversation(slug='other', title='Other', polis_id='other123')
    db.session.add(other)
    conversation.phase_submission = True
    db.session.add(AdminRole(conversation_id=conversation.id, participant_id=participant.id, role=role))
    db.session.add(ConsultationCounts(conversation_id=conversation.id, participants=59, statements=7,
                                      responses=2677, taken_at=taken))
    db.session.commit()
    _create(admin_client, {**PILOT, 'name': 'Different project'}, other)
    _create(admin_client, PRIVATE, conversation)
    shared = _create(admin_client, PILOT, conversation)
    with patch('app.PolisServerClient.get_consultation_counts') as fetch, \
            patch('app.PolisServerClient._pg_query', return_value=None):
        assert len(_row(admin_client, conversation)['labels']) == 2
        # The fixture keeps one app context across requests. Drop the previous actor.
        g.pop('participant', None)
        login(admin_client, participant.mw_username)
        home = admin_client.get(ROOT + '/home')
        assert len(home.json['data']['conversations']) == 1
        for data in [home.json['data']['conversations'][0], _row(admin_client, conversation)]:
            assert data['labels'] == [{'id': shared, **PILOT, 'description': ''}]
            assert data['automaticLabels'] == {
                'phases': ['submission'], 'sizes': {'participants': 50, 'statements': None,
                                                  'responses': 2500, 'takenAt': taken.isoformat()}}
        assert all(text not in home.text for text in ['Different project', 'Check data', 'Internal'])
        assert admin_client.get(f'{ROOT}/conversations/{other.id}').status_code == 403
        fetch.assert_not_called()


def test_public_and_participant_projections_have_no_labels(app, admin_client, participant, conversation):
    conversation.phase_submission = True
    db.session.add(Participation(participant_id=participant.id, conversation_id=conversation.id,
                                 pseudonym='steady-otter'))
    db.session.commit()
    _create(admin_client, PRIVATE, conversation)
    _create(admin_client, PILOT, conversation)
    g.pop('participant', None)
    visitor = app.test_client()
    assert visitor.get(LABELS).status_code == 401
    for signed_in in (False, True):
        g.pop('participant', None)
        if signed_in:
            login(visitor, participant.mw_username)
        paths = ['', f'/{conversation.slug}/about']
        if signed_in:
            paths.append(f'/{conversation.slug}/moderation-log')
        for suffix in paths:
            response = visitor.get('/api/v1/conversations' + suffix)
            assert response.status_code == 200
            assert all(text not in response.text for text in
                       ('"labels"', 'automaticLabels', 'Check data', 'Pilot <2026>'))
