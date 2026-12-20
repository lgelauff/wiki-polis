"""Duplicating a consultation (#408): what a copy takes, what it never takes, and who may."""

from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from db import (
    AdminRole, AuditEvent, Conversation, ConversationInvite, FeaturedStatement, Participant,
    Participation, db,
)
from app import _PHASE_FLAGS
from services.admin_catalog import (
    DUPLICATE_ACCESS_FIELDS, DUPLICATE_ALWAYS_FIELDS, conversation_status,
)
from tests.conftest import _xid, login

# Every column a copy takes from its source; the texts, route and access kind come from
# the form, which the console fills from the source.
_COPIED = DUPLICATE_ALWAYS_FIELDS + DUPLICATE_ACCESS_FIELDS


def _person(name, number):
    person = Participant(mw_user_id=number, mw_username=name, xid=_xid(number))
    db.session.add(person)
    db.session.commit()
    return person


@pytest.fixture
def source(app):
    """A gated consultation well into its round, with people, contributions and staff."""
    conv = Conversation(
        slug='source-conv', polis_id='source12345', title='Source consultation',
        language='nl', intro_text='<p>Intro</p>', outro_text='<p>Outro</p>',
        active=True, access_policy='invite_only', gated=True, gating_type='wiki_based',
        eligibility_event_id='event-1', eligibility_label='Event one', announce=True,
        information=True, results_shared=True, show_usernames=True,
        access_request_text='Ask the organizers.', phase_route='default_7',
        recommended_quantities={'tier': 'large'}, argument_vote_method='kApproval',
        argument_vote_data={'K': 3}, statement_moderation_policy='auto_approve',
        phase_argument_mapping=True, phase6_polis_conversation_id='p6source123',
        scheduled_transition_at=datetime(2030, 1, 1, tzinfo=timezone.utc),
        scheduled_transition_target='cleanup', report_filter_snapshot={'x': 1},
        new_statements_closed=True,
    )
    db.session.add(conv)
    db.session.commit()
    member = _person('member', 1001)
    organizer = _person('organizer', 1002)
    moderator = _person('moderator', 1003)
    db.session.add_all([
        Participation(participant_id=member.id, conversation_id=conv.id, pseudonym='member-one'),
        ConversationInvite(conversation_id=conv.id, mw_username='invitee'),
        FeaturedStatement(conversation_id=conv.id, polis_statement_id=7),
        AdminRole(participant_id=organizer.id, conversation_id=conv.id, role='organizer'),
        AdminRole(participant_id=moderator.id, conversation_id=conv.id, role='moderator'),
    ])
    db.session.commit()
    return conv


def _body(source_id, *, seeds=False, roles=False, **overrides):
    body = {
        'slug': 'the-copy', 'title': 'The copy', 'introHtml': '<p>Intro</p>',
        'outroHtml': '<p>Outro</p>', 'accessPolicy': 'invite_only', 'phaseRoute': 'default_7',
        'eligibilityEventId': '', 'eligibilityLabel': '', 'polisId': 'copy1234567',
        'duplicate': {'sourceId': source_id, 'seedStatements': seeds, 'roles': roles},
    }
    body.update(overrides)
    return body


def _copy():
    return Conversation.query.filter_by(slug='the-copy').one_or_none()


def test_copy_takes_every_always_field_and_none_of_the_never_data(
    admin_client, admin_participant, source,
):
    with patch('app._load_statement_buckets') as read_seeds, \
            patch('app.PolisServerClient.bulk_add_seeds') as add_seeds:
        response = admin_client.post('/api/v1/admin/conversations', json=_body(source.id))

    assert response.status_code == 201, response.get_json()
    copy = _copy()
    for field in _COPIED:
        assert getattr(copy, field) == getattr(source, field), field
    # Never: people, contributions, invitations, featured statements, the Phase 6
    # conversation, report filters, phase state or schedule.
    assert Participation.query.filter_by(conversation_id=copy.id).count() == 0
    assert ConversationInvite.query.filter_by(conversation_id=copy.id).count() == 0
    assert FeaturedStatement.query.filter_by(conversation_id=copy.id).count() == 0
    assert copy.phase6_polis_conversation_id is None
    assert copy.report_filter_snapshot is None
    assert copy.scheduled_transition_at is None and copy.scheduled_transition_target is None
    assert not copy.paused and copy.active
    assert not copy.new_statements_closed
    # Seeds and roles stay unticked: nothing read, nothing sent, only the duplicator's role.
    read_seeds.assert_not_called()
    add_seeds.assert_not_called()
    assert [(row.participant_id, row.role) for row in
            AdminRole.query.filter_by(conversation_id=copy.id)] == [
        (admin_participant.id, 'organizer')]
    data = response.get_json()['data']['duplicate']
    assert data == {'sourceId': source.id, 'seedStatements': None}
    # The source is unchanged and the audit log names it.
    assert source.active and Participation.query.filter_by(conversation_id=source.id).count() == 1
    create = AuditEvent.query.filter_by(operation='conversation.create', conversation_id=copy.id).one()
    assert create.detail['duplicate_of'] == source.id
    assert AuditEvent.query.filter_by(operation='conversation.duplicate').one().target_id == str(source.id)


def test_seed_statements_are_copied_only_when_ticked(admin_client, source):
    buckets = (
        [{'tid': 1, 'txt': 'Pending seed', 'is_seed': True}],
        [{'tid': 2, 'txt': 'Approved seed &amp; more', 'is_seed': True},
         {'tid': 3, 'txt': 'A participant wrote this', 'is_seed': False}],
        [{'tid': 4, 'txt': 'Hidden seed', 'is_seed': True}],
    )
    with patch('app._load_statement_buckets', return_value=buckets), \
            patch('app.PolisServerClient.bulk_add_seeds', return_value=(2, [], 0)) as add_seeds:
        response = admin_client.post(
            '/api/v1/admin/conversations', json=_body(source.id, seeds=True),
        )

    assert response.status_code == 201
    add_seeds.assert_called_once_with('copy1234567', ['Approved seed & more', 'Pending seed'])
    assert response.get_json()['data']['duplicate']['seedStatements'] == {
        'copied': 2, 'failed': 0}


def test_unreadable_seed_statements_create_nothing(admin_client, source):
    with patch('app._load_statement_buckets', return_value=None):
        response = admin_client.post(
            '/api/v1/admin/conversations', json=_body(source.id, seeds=True),
        )

    assert response.status_code == 503
    assert response.get_json()['error']['code'] == 'seed_statements_unavailable'
    assert _copy() is None


def test_roles_are_copied_only_when_ticked(admin_client, admin_participant, source):
    response = admin_client.post(
        '/api/v1/admin/conversations', json=_body(source.id, roles=True),
    )

    assert response.status_code == 201
    copied = {(row.participant.mw_username, row.role)
              for row in AdminRole.query.filter_by(conversation_id=_copy().id)}
    assert copied == {('adminuser', 'organizer'), ('organizer', 'organizer'),
                      ('moderator', 'moderator')}


def test_access_answers_are_not_copied_into_another_kind_of_access(admin_client, source):
    response = admin_client.post(
        '/api/v1/admin/conversations', json=_body(source.id, accessPolicy='public'),
    )

    assert response.status_code == 201
    copy = _copy()
    assert copy.access_policy == 'public'
    assert not copy.gated and copy.gating_type is None and copy.eligibility_event_id is None
    # The rest of the setup still comes along.
    assert copy.language == 'nl' and copy.statement_moderation_policy == 'auto_approve'


@pytest.mark.parametrize('who', ['anonymous', 'participant', 'organizer'])
def test_only_a_site_admin_may_duplicate(client, participant, source, who):
    if who == 'participant':
        login(client, 'testuser')
    elif who == 'organizer':
        login(client, 'organizer')

    response = client.post('/api/v1/admin/conversations', json=_body(source.id))

    assert response.status_code == (401 if who == 'anonymous' else 403)
    assert _copy() is None


def test_unknown_source_is_refused(admin_client):
    response = admin_client.post('/api/v1/admin/conversations', json=_body(999))

    assert response.status_code == 404
    assert _copy() is None


def _source_state(conversation):
    db.session.expire_all()
    conversation = db.session.get(Conversation, conversation.id)
    return (conversation_status(conversation), conversation.active, conversation.closed_at,
            conversation.access_policy, conversation.title,
            {flag: getattr(conversation, flag) for flag in _PHASE_FLAGS})


def test_the_source_is_unchanged_and_the_copy_starts_at_the_first_phase(admin_client, source):
    """Owner, 2026-12-20: the source stays exactly as it is and the copy sits next to it,
    at the start of the phase sequence, whatever phase the source had reached."""
    before = _source_state(source)
    assert any(before[-1].values())

    response = admin_client.post('/api/v1/admin/conversations', json=_body(source.id))

    assert response.status_code == 201
    assert _source_state(source) == before
    copy = _copy()
    assert not any(getattr(copy, flag) for flag in _PHASE_FLAGS)
    assert copy.active and copy.closed_at is None


def test_practice_duplicated_as_real_leaves_the_practice_one_as_it_is(admin_client):
    practice = Conversation(
        slug='practice', polis_id='practice123', title='Practice', active=True,
        access_policy='demo', phase_submission=True,
    )
    db.session.add(practice)
    db.session.commit()
    before = _source_state(practice)

    response = admin_client.post('/api/v1/admin/conversations', json=_body(
        practice.id, accessPolicy='public'))

    assert response.status_code == 201
    assert _source_state(practice) == before
    copy = _copy()
    assert copy.access_policy == 'public'
    assert not any(getattr(copy, flag) for flag in _PHASE_FLAGS)
    assert Conversation.query.count() == 2


def test_settings_say_a_site_admin_may_duplicate(admin_client, source):
    data = admin_client.get(f'/api/v1/admin/conversations/{source.id}/settings').get_json()
    assert data['data']['capabilities']['duplicate'] is True
