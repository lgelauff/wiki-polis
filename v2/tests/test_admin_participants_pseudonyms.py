"""Who sees whose username on the admin participant roster (owner decision, 2026-10-08).

Moderators know people only by the pseudonym they take part under: the roster sends a
moderator-only viewer no username at all, and does not order the rows by one either.
Organizers and site admins keep the username, as they had on main.
"""

import json
from datetime import datetime, timezone

from db import (AdminRole, AuditEvent, Conversation, ConversationBan, Participant,
                Participation, db)
from tests.conftest import _xid, login


def _person(user_id, username, conversation, pseudonym):
    person = Participant(mw_user_id=user_id, mw_username=username, xid=_xid(user_id))
    db.session.add(person)
    db.session.flush()
    db.session.add(Participation(
        conversation_id=conversation.id, participant_id=person.id, pseudonym=pseudonym,
        last_engagement=datetime(2026, 8, 13, 9, 30, tzinfo=timezone.utc),
    ))
    db.session.commit()
    return person


def _roster_as(client, conversation, role):
    viewer = _person(70001, 'Viewer account', conversation, 'zz-viewer')
    db.session.add(AdminRole(
        participant_id=viewer.id, conversation_id=conversation.id, role=role,
    ))
    db.session.commit()
    login(client, 'Viewer account')
    response = client.get(f'/api/v1/admin/conversations/{conversation.id}/participants')
    assert response.status_code == 200
    return response.get_json()['data']['participants']


def _two_people(conversation):
    # Username order and pseudonym order disagree, so the row order can be told apart.
    _person(70002, 'Aaron Example', conversation, 'quiet-otter')
    _person(70003, 'Zelda Example', conversation, 'amber-fox')


def test_a_moderator_only_viewer_gets_pseudonyms_and_no_username(client, conversation):
    _two_people(conversation)

    rows = _roster_as(client, conversation, 'moderator')

    assert [row['username'] for row in rows] == [None, None, None]
    assert [row['pseudonym'] for row in rows] == ['amber-fox', 'quiet-otter', 'zz-viewer']
    assert all('roles' not in row for row in rows)
    assert all(len(row['joinedOn']) == 10 for row in rows)
    serialized = json.dumps(rows)
    for username in ('Aaron Example', 'Zelda Example', 'Viewer account'):
        assert username not in serialized


def test_an_organizer_keeps_the_usernames(client, conversation):
    _two_people(conversation)

    rows = _roster_as(client, conversation, 'organizer')

    assert [row['username'] for row in rows] == [
        'Aaron Example', 'Viewer account', 'Zelda Example',
    ]
    assert [row.get('roles') for row in rows] == [None, ['organizer'], None]


def test_a_site_admin_keeps_the_usernames(admin_client, conversation):
    _two_people(conversation)

    response = admin_client.get(f'/api/v1/admin/conversations/{conversation.id}/participants')

    assert response.status_code == 200
    assert [row['username'] for row in response.get_json()['data']['participants']] == [
        'Aaron Example', 'Zelda Example',
    ]


def test_openapi_says_the_username_may_be_withheld(client):
    spec = client.get('/api/v1/openapi.json').get_json()
    username = spec['components']['schemas']['AdminParticipant']['properties']['username']

    assert username['type'] == ['string', 'null']


def test_moderator_actions_use_membership_keys_not_account_ids(client, conversation):
    """The role list also exposes account ids. They cannot join names to this roster."""
    other = Conversation(slug='elsewhere', title='Elsewhere', polis_id='other12345')
    db.session.add(other)
    target = _person(70004, 'Role holder', conversation, 'juniper-moth')
    viewer = _person(70005, 'Moderator', conversation, 'blue-heron')
    db.session.add(Participation(conversation_id=other.id, participant_id=target.id,
                                 pseudonym='maple-bee'))
    for conv in (conversation, other):
        for person in (target, viewer):
            db.session.add(AdminRole(conversation_id=conv.id, participant_id=person.id,
                                     role='moderator'))
    db.session.commit()
    login(client, viewer.mw_username)

    def roster_key(conv, pseudonym):
        url = f'/api/v1/admin/conversations/{conv.id}/participants'
        rows = client.get(url).get_json()['data']['participants']
        return next(row['participantId'] for row in rows if row['pseudonym'] == pseudonym)

    base = f'/api/v1/admin/conversations/{conversation.id}'
    roles = client.get(f'{base}/roles').get_json()['data']['assignments']
    assert any(row['username'] == target.mw_username and row['participantId'] == target.id
               for row in roles)
    key = roster_key(conversation, 'juniper-moth')
    other_key = roster_key(other, 'maple-bee')
    assert key != other_key
    assert key not in {row['participantId'] for row in roles}

    def change(handle, banned):
        return client.put(f'{base}/participants/{handle}/access', json={'banned': banned})

    for wrong in (target.id, other_key):
        assert change(wrong, True).status_code == 404
    assert ConversationBan.query.count() == 0
    for banned, changed in ((True, True), (True, False), (False, True)):
        receipt = change(key, banned).get_json()['data']
        assert receipt['participantId'] == key
        assert receipt['changed'] is changed
    assert ConversationBan.query.one().participant_id == target.id
    assert [row.target_id for row in AuditEvent.query.all()] == [str(target.id)] * 2

    # A cached moderator key must not target an account after promotion.
    db.session.add(AdminRole(conversation_id=conversation.id, participant_id=viewer.id,
                             role='organizer'))
    db.session.commit()
    assert roster_key(conversation, 'juniper-moth') == target.id
    assert change(key, True).status_code == 404
