"""Participant-safe read contracts for moderation history and output pages."""

import json
from datetime import datetime, timezone

import pytest

from db import AdminRole, AuditEvent, Participant, Participation, db
from tests.conftest import _xid, login


def _join(conversation, participant, pseudonym='quiet-otter'):
    participation = Participation(
        conversation_id=conversation.id,
        participant_id=participant.id,
        pseudonym=pseudonym,
    )
    db.session.add(participation)
    db.session.commit()
    return participation


def test_public_moderation_log_is_empty_without_events(client, conversation):
    conversation.active = False
    conversation.closed_at = datetime.now(timezone.utc)
    db.session.commit()
    response = client.get('/api/v1/conversations/test-conv/moderation-log')

    assert response.status_code == 200
    assert response.headers['Cache-Control'] == 'no-store'
    assert response.get_json()['data'] == {
        'slug': 'test-conv',
        'title': 'Test Conversation',
        'anonymized': True,
        'events': [],
        'links': {
            'self': '/api/v1/conversations/test-conv/moderation-log',
            'conversation': '/c/test-conv',
            'about': '/c/test-conv/about',
        },
    }


def test_public_moderation_log_excludes_ids_and_private_notes(
    auth_client, conversation, participant, admin_participant,
):
    _join(conversation, participant)
    db.session.add(AuditEvent(
        ts=datetime(2026, 8, 14, 9, 30, tzinfo=timezone.utc),
        actor_participant_id=admin_participant.id,
        conversation_id=conversation.id,
        operation='participant.ban',
        target_type='participant',
        target_id=str(participant.id),
        detail={'summary': 'private moderator note'},
    ))
    db.session.commit()

    data = auth_client.get(
        '/api/v1/conversations/test-conv/moderation-log',
    ).get_json()['data']

    assert data['events'] == [{
        'occurredAt': '2026-08-14T09:30:00Z',
        'action': 'Banned',
        'pseudonym': 'quiet-otter',
        'scope': 'conversation',
        'actor': 'adminuser',
        'actorKind': None,
    }]
    serialized = json.dumps(data)
    assert 'private moderator note' not in serialized
    assert participant.xid not in serialized


def test_public_moderation_log_sends_null_for_unknown_names(
    auth_client, conversation, participant,
):
    """Unresolved names are null, and a site administrator's ban says whose it was.

    Catches the server filling either gap with English ('participant', 'administrator'),
    which the page would then show untranslated, and actorKind being dropped, which would
    show a site administrator's ban as an unknown moderator.
    """
    _join(conversation, participant, pseudonym='')
    db.session.add_all([
        AuditEvent(
            ts=datetime(2026, 8, 14, 9, 30, tzinfo=timezone.utc),
            actor_participant_id=None,
            conversation_id=conversation.id,
            operation='participant.unban',
            target_type='participant',
            target_id='424242',
        ),
        AuditEvent(
            ts=datetime(2026, 8, 14, 9, 31, tzinfo=timezone.utc),
            actor_participant_id=None,
            conversation_id=conversation.id,
            operation='participant.ban',
            target_type='participant',
            target_id=str(participant.id),
            detail={'actor_kind': 'env_admin', 'scope': 'conversation'},
        ),
    ])
    db.session.commit()

    events = auth_client.get(
        '/api/v1/conversations/test-conv/moderation-log',
    ).get_json()['data']['events']

    # The target of the second event has an empty pseudonym, which is null here too.
    assert [(e['pseudonym'], e['actor'], e['actorKind']) for e in events] == [
        (None, None, 'site_admin'),
        (None, None, None),
    ]


def test_output_contract_requires_authentication(client, conversation):
    response = client.get(
        '/api/v1/conversations/test-conv/outputs/initial-clustering',
    )

    assert response.status_code == 401
    assert response.get_json()['error']['code'] == 'unauthorized'


def test_output_contract_requires_participation(
    auth_client, participant, conversation,
):
    response = auth_client.get(
        '/api/v1/conversations/test-conv/outputs/initial-clustering',
    )

    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'conflict'


def test_output_contract_projects_ready_context(
    auth_client, participant, conversation,
):
    _join(conversation, participant)
    conversation.phase_argument_mapping = True
    db.session.commit()

    response = auth_client.get(
        '/api/v1/conversations/test-conv/outputs/initial-clustering',
    )

    assert response.status_code == 200
    data = response.get_json()['data']
    assert data['slug'] == 'test-conv'
    assert data['title'] == 'Test Conversation'
    assert data['output']['key'] == 'initial-clustering'
    assert data['output']['label'] == 'Initial clustering'
    assert data['output']['phase'] == 'Explore'
    assert data['output']['status'] == 'provisional'
    assert data['output']['ready'] is True
    assert 'Polis clustering' in data['output']['method']
    assert data['links'] == {
        'self': '/api/v1/conversations/test-conv/outputs/initial-clustering',
        'conversation': '/c/test-conv',
        'about': '/c/test-conv/about',
    }


def test_output_contract_rejects_unknown_output(
    auth_client, participant, conversation,
):
    """404 for an unknown output key — and 200 for a known one on the same route.

    The negative half alone is vacuous: it would pass just as well if the endpoint
    had been deleted, which is how a whole-suite mutation of the /api/v1/ prefix
    left this test green. The positive probe is what distinguishes 'rejects this
    output key' from 'route absent'.
    """
    _join(conversation, participant)
    conversation.phase_argument_mapping = True
    db.session.commit()

    response = auth_client.get(
        '/api/v1/conversations/test-conv/outputs/not-real',
    )

    assert response.status_code == 404

    known = auth_client.get(
        '/api/v1/conversations/test-conv/outputs/initial-clustering',
    )

    assert known.status_code == 200
    assert known.get_json()['data']['output']['key'] == 'initial-clustering'


def test_openapi_describes_public_read_operations(client):
    paths = client.get('/api/v1/openapi.json').get_json()['paths']

    assert paths['/conversations/{slug}/moderation-log']['get']['operationId'] == (
        'getModerationLog'
    )
    assert paths['/conversations/{slug}/outputs/{outputKey}']['get']['operationId'] == (
        'getConversationOutput'
    )


# ── Moderation log: who sees pseudonyms and times (owner Q82, Q83, Q98) ──────

_REDACTED_VIEWERS = ('visitor', 'outsider', 'joined')
_STAFF_VIEWERS = ('moderator', 'organizer', 'site_admin')


def _person(username, mw_user_id, **extra):
    person = Participant(mw_user_id=mw_user_id, mw_username=username,
                         xid=_xid(mw_user_id), **extra)
    db.session.add(person)
    db.session.commit()
    return person


def _seed_ban_history(conversation, participant):
    """A ban then an unban of a joined participant by a moderator of the consultation."""
    actor = _person('logmoderator', 70001)
    db.session.add(AdminRole(participant_id=actor.id, conversation_id=conversation.id,
                             role='moderator'))
    _join(conversation, participant, pseudonym='quiet-otter')
    db.session.add_all([
        AuditEvent(ts=datetime(2026, 8, 14, 9, 30, tzinfo=timezone.utc),
                   actor_participant_id=actor.id, conversation_id=conversation.id,
                   operation='participant.ban', target_type='participant',
                   target_id=str(participant.id)),
        AuditEvent(ts=datetime(2026, 8, 15, 10, 0, tzinfo=timezone.utc),
                   actor_participant_id=actor.id, conversation_id=conversation.id,
                   operation='participant.unban', target_type='participant',
                   target_id=str(participant.id)),
    ])
    db.session.commit()


def _log_viewer(app, conversation, viewer):
    """A test client for one kind of viewer; none of the staff viewers has joined."""
    browser = app.test_client()
    if viewer == 'visitor':
        return browser
    if viewer == 'site_admin':
        person = _person('logsiteadmin', 70002, is_global_admin=True)
    else:
        person = _person(f'log{viewer}', {'outsider': 70003, 'joined': 70004,
                                          'moderator': 70005, 'organizer': 70006}[viewer])
    if viewer == 'joined':
        _join(conversation, person, pseudonym='calm-heron')
    if viewer in ('moderator', 'organizer'):
        db.session.add(AdminRole(participant_id=person.id, conversation_id=conversation.id,
                                 role=viewer))
        db.session.commit()
    login(browser, person.mw_username)
    return browser


def _close(conversation):
    conversation.active = False
    conversation.closed_at = datetime.now(timezone.utc)
    db.session.commit()


@pytest.mark.parametrize('viewer', _REDACTED_VIEWERS + _STAFF_VIEWERS)
def test_closed_moderation_log_is_redacted_except_for_staff(
    app, conversation, participant, viewer,
):
    """After close the public log drops pseudonyms and times; staff keep the full log.

    Catches the closed log leaking who was banned and when (owner Q82: the public log
    keeps the moderator's username and the event order), and staff losing the full log
    they had before close (owner Q98).
    """
    _seed_ban_history(conversation, participant)
    _close(conversation)

    response = _log_viewer(app, conversation, viewer).get(
        '/api/v1/conversations/test-conv/moderation-log',
    )

    assert response.status_code == 200
    data = response.get_json()['data']
    staff = viewer in _STAFF_VIEWERS
    assert [(e['action'], e['actor']) for e in data['events']] == [
        ('Unbanned', 'logmoderator'), ('Banned', 'logmoderator'),
    ]
    if staff:
        assert [(e['pseudonym'], e['occurredAt']) for e in data['events']] == [
            ('quiet-otter', '2026-08-15T10:00:00Z'),
            ('quiet-otter', '2026-08-14T09:30:00Z'),
        ]
    else:
        assert all(e['pseudonym'] is None for e in data['events'])
        assert all(e['occurredAt'] is None for e in data['events'])
        assert 'quiet-otter' not in json.dumps(data)
    assert data['anonymized'] is (not staff)


@pytest.mark.parametrize(('viewer', 'access_policy'), [
    *((viewer, 'public') for viewer in _REDACTED_VIEWERS + _STAFF_VIEWERS),
    *((viewer, 'invite_only') for viewer in ('visitor', 'outsider') + _STAFF_VIEWERS),
])
def test_open_moderation_log_reaches_staff_without_joining(
    app, conversation, participant, viewer, access_policy,
):
    """Before close, staff of the consultation read the full log without joining (Q83).

    Catches a moderator, organizer or site admin being told to join first, and the
    staff exception opening the log to signed-out or not-joined viewers.
    """
    _seed_ban_history(conversation, participant)
    conversation.access_policy = access_policy
    db.session.commit()
    browser = _log_viewer(app, conversation, viewer)

    response = browser.get('/api/v1/conversations/test-conv/moderation-log')

    if viewer in _STAFF_VIEWERS or viewer == 'joined':
        assert response.status_code == 200
        data = response.get_json()['data']
        assert data['anonymized'] is False
        assert [e['pseudonym'] for e in data['events']] == ['quiet-otter', 'quiet-otter']
    else:
        # A gated consultation turns away a signed-out reader on access before sign-in.
        assert response.status_code == (
            401 if viewer == 'visitor' and access_policy == 'public' else 403
        )


@pytest.mark.parametrize('closed', [False, True])
def test_env_listed_site_admin_reads_full_moderation_log(
    app, conversation, participant, monkeypatch, closed,
):
    """A site admin listed in ADMIN_USERS with no Participant row is staff for the log.

    Catches the staff check requiring a Participant row, which turned an env-listed
    site admin away before close and gave them the redacted log after close.
    """
    import app as app_module

    monkeypatch.setattr(app_module, 'ADMIN_USERS', ['EnvLogAdmin'])
    _seed_ban_history(conversation, participant)
    if closed:
        _close(conversation)
    browser = app.test_client()
    login(browser, 'EnvLogAdmin')
    assert Participant.query.filter_by(mw_username='EnvLogAdmin').first() is None

    response = browser.get('/api/v1/conversations/test-conv/moderation-log')

    assert response.status_code == 200
    data = response.get_json()['data']
    assert data['anonymized'] is False
    assert [(e['pseudonym'], e['occurredAt']) for e in data['events']] == [
        ('quiet-otter', '2026-08-15T10:00:00Z'),
        ('quiet-otter', '2026-08-14T09:30:00Z'),
    ]


@pytest.mark.parametrize('closed', [False, True])
def test_staff_of_another_consultation_is_not_staff_for_this_log(
    app, conversation, participant, closed,
):
    """An AdminRole on a different consultation gives no staff access to this log.

    Catches the staff check matching any AdminRole instead of one on this consultation:
    before close such a viewer (not joined) gets 403, after close the redacted log.
    """
    from db import Conversation

    _seed_ban_history(conversation, participant)
    other = Conversation(slug='other-conv', polis_id='other12345',
                         title='Other consultation', active=True, access_policy='public')
    db.session.add(other)
    db.session.commit()
    person = _person('logothermoderator', 70007)
    db.session.add(AdminRole(participant_id=person.id, conversation_id=other.id,
                             role='organizer'))
    db.session.commit()
    if closed:
        _close(conversation)
    browser = app.test_client()
    login(browser, person.mw_username)

    response = browser.get('/api/v1/conversations/test-conv/moderation-log')

    if not closed:
        assert response.status_code == 403
        return
    assert response.status_code == 200
    data = response.get_json()['data']
    assert data['anonymized'] is True
    assert all(e['pseudonym'] is None for e in data['events'])
    assert all(e['occurredAt'] is None for e in data['events'])
