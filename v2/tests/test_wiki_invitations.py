"""Invitations on wiki-based consultations (#406 part c).

- Under wiki-based access the invitation list is in effect: an organizer adds to it, and
  an invited account gets in whether or not it meets the policy, without being sent to
  canivote.
- Adding is refused where the list admits nobody (open access, access codes, practice);
  removing stays possible. The role is checked before the access setting, and the refusal
  says nothing about the list (owner B5-6).
- The audit record of an addition holds invitation ids, never usernames; ``invited_by``
  on the invitation itself stays the inviter's username (owner B5-7).
- Withdrawing an invitation leaves the person to the policy: an eligible one stays in, a
  not eligible one who joined has lost access.

canivote is the fake of ``test_wiki_based_access``: it records every username it is asked
about. Nothing reaches the network. All names are made up.
"""

from unittest.mock import patch

import pytest

from db import (AdminRole, AuditEvent, Conversation, ConversationInvite, Participant,
                Participation, db)
from services.access import check_access
from services.invites import add_conversation_invites
from tests.conftest import _xid, login
from tests.test_wiki_based_access import BASE, POLICY, UPSTREAM, FakeCanivote


@pytest.fixture
def canivote(app):
    app.config['ACCOUNT_ELIGIBILITY_URL'] = BASE
    fake = FakeCanivote(default='not_eligible')
    with patch(UPSTREAM, side_effect=fake):
        yield fake


@pytest.fixture
def wiki_conv(app):
    conv = Conversation(slug='wiki-conv', polis_id='wiki123456', title='Wiki', active=True,
                        access_policy='invite_only', gated=True, gating_type='wiki_based',
                        eligibility_event_id=POLICY)
    db.session.add(conv)
    db.session.commit()
    return conv


def _person(user_id, username):
    person = Participant(mw_user_id=user_id, mw_username=username, xid=_xid(user_id))
    db.session.add(person)
    db.session.commit()
    return person


def _role(conversation, participant, role):
    db.session.add(AdminRole(participant_id=participant.id,
                             conversation_id=conversation.id, role=role))
    db.session.commit()


def _join(participant, conversation):
    db.session.add(Participation(participant_id=participant.id,
                                 conversation_id=conversation.id,
                                 pseudonym=f'p-{participant.id}'))
    db.session.commit()


def _endpoint(conversation):
    return f'/api/v1/admin/conversations/{conversation.id}/invitations'


# Access under which the invitation list admits nobody: (access_policy, gated, gating_type).
NOT_IN_EFFECT = {
    'open': ('public', False, None),
    'access-codes': ('invite_only', True, 'voucher'),
    'practice': ('demo', False, None),
}


def _set_access(conversation, kind):
    conversation.access_policy, conversation.gated, conversation.gating_type = (
        NOT_IN_EFFECT[kind])
    db.session.commit()


# ── Wiki-based: the list is in effect ─────────────────────────────────────────


def test_an_organizer_invites_on_wiki_based_and_the_invitee_gets_in_without_a_call(
    client, canivote, wiki_conv, participant,
):
    """The invitee does not meet the policy (the fake answers not eligible for everyone):
    the invitation alone admits them, and their username is never sent to canivote."""
    invitee = _person(4101, 'Invited editor')
    _role(wiki_conv, participant, 'organizer')
    login(client, participant.mw_username)

    before = check_access(wiki_conv, invitee)
    roster = client.get(_endpoint(wiki_conv))
    added = client.put(_endpoint(wiki_conv), json={'usernames': ['Invited editor']})
    canivote.calls.clear()  # nothing so far concerns the invitee's own visit
    entry = check_access(wiki_conv, invitee, live_check=True)
    read = check_access(wiki_conv, invitee)

    assert before.allowed is False
    assert roster.get_json()['data']['capabilities'] == {
        'manageInvitations': True, 'addInvitations': True,
    }
    assert added.status_code == 200, added.get_json()
    assert entry.allowed is True
    assert read.allowed is True
    assert canivote.calls == []


def test_adding_and_reading_the_list_sends_nobody_to_canivote(
    client, canivote, wiki_conv, participant,
):
    _person(4101, 'Invited editor')
    _role(wiki_conv, participant, 'organizer')
    login(client, participant.mw_username)

    client.put(_endpoint(wiki_conv), json={'usernames': ['Invited editor', 'Never seen']})
    client.get(_endpoint(wiki_conv))

    assert ConversationInvite.query.count() == 2
    assert canivote.calls == []


def test_a_site_admin_adds_on_wiki_based(admin_client, wiki_conv):
    added = admin_client.put(_endpoint(wiki_conv), json={'usernames': ['Invited editor']})

    assert added.status_code == 200, added.get_json()
    assert ConversationInvite.query.count() == 1


def test_a_moderator_cannot_add_or_remove_on_wiki_based(client, wiki_conv, participant):
    keep = ConversationInvite(conversation_id=wiki_conv.id, mw_username='Kept editor')
    db.session.add(keep)
    db.session.commit()
    _role(wiki_conv, participant, 'moderator')
    login(client, participant.mw_username)

    roster = client.get(_endpoint(wiki_conv))
    added = client.put(_endpoint(wiki_conv), json={'usernames': ['Invited editor']})
    removed = client.delete(f'{_endpoint(wiki_conv)}/{keep.id}')

    assert roster.get_json()['data']['capabilities'] == {
        'manageInvitations': False, 'addInvitations': False,
    }
    assert added.status_code == 403
    assert removed.status_code == 403
    assert [row.mw_username for row in ConversationInvite.query.all()] == ['Kept editor']
    assert AuditEvent.query.count() == 0


# ── Where the list admits nobody: no adding, removing stays ───────────────────


@pytest.mark.parametrize('kind', NOT_IN_EFFECT)
def test_adding_is_refused_where_invitations_have_no_effect_and_removing_stays(
    client, conversation, participant, kind,
):
    _set_access(conversation, kind)
    keep = ConversationInvite(conversation_id=conversation.id, mw_username='Kept editor')
    db.session.add(keep)
    db.session.commit()
    _role(conversation, participant, 'organizer')
    login(client, participant.mw_username)

    roster = client.get(_endpoint(conversation))
    added = client.put(_endpoint(conversation), json={'usernames': ['Invited editor']})

    assert roster.get_json()['data']['capabilities'] == {
        'manageInvitations': True, 'addInvitations': False,
    }
    assert added.status_code == 409
    assert added.get_json()['error']['code'] == 'invitations_not_in_effect'
    assert [row.mw_username for row in ConversationInvite.query.all()] == ['Kept editor']
    assert AuditEvent.query.count() == 0

    removed = client.delete(f'{_endpoint(conversation)}/{keep.id}')

    assert removed.status_code == 200
    assert ConversationInvite.query.count() == 0


@pytest.mark.parametrize('kind', NOT_IN_EFFECT)
def test_a_site_admin_cannot_add_there_either(admin_client, conversation, kind):
    _set_access(conversation, kind)

    added = admin_client.put(_endpoint(conversation), json={'usernames': ['Invited editor']})

    assert added.status_code == 409
    assert added.get_json()['error']['code'] == 'invitations_not_in_effect'
    assert ConversationInvite.query.count() == 0


@pytest.mark.parametrize('kind', NOT_IN_EFFECT)
def test_the_refusal_is_the_same_whoever_is_named_and_names_nobody(
    client, conversation, participant, kind,
):
    """The refusal is decided before the list is read: naming someone already on it gets
    the same answer as naming a stranger, and the answer carries no name."""
    _set_access(conversation, kind)
    db.session.add(ConversationInvite(conversation_id=conversation.id,
                                      mw_username='Kept editor'))
    db.session.commit()
    _role(conversation, participant, 'organizer')
    login(client, participant.mw_username)

    on_the_list = client.put(_endpoint(conversation), json={'usernames': ['Kept editor']})
    stranger = client.put(_endpoint(conversation), json={'usernames': ['Invited editor']})

    assert on_the_list.status_code == stranger.status_code == 409
    assert on_the_list.get_json() == stranger.get_json()
    assert 'Kept editor' not in on_the_list.get_data(as_text=True)
    assert 'Invited editor' not in stranger.get_data(as_text=True)


@pytest.mark.parametrize('caller', ('moderator', 'no-role', 'organizer-elsewhere'))
@pytest.mark.parametrize('kind', NOT_IN_EFFECT)
def test_the_role_is_checked_before_the_access_setting(
    client, conversation, participant, kind, caller,
):
    """Someone who may not manage invitations gets the plain 403 on every access setting,
    never the 409 that would tell them what the consultation's access is."""
    _set_access(conversation, kind)
    db.session.add(ConversationInvite(conversation_id=conversation.id,
                                      mw_username='Kept editor'))
    db.session.commit()
    if caller == 'moderator':
        _role(conversation, participant, 'moderator')
    elif caller == 'organizer-elsewhere':
        other = Conversation(slug='other-conv', polis_id='zzz9876543', title='Other',
                             active=True, access_policy='invite_only')
        db.session.add(other)
        db.session.commit()
        _role(other, participant, 'organizer')
    login(client, participant.mw_username)

    added = client.put(_endpoint(conversation), json={'usernames': ['Invited editor']})

    assert added.status_code == 403
    assert 'invitations_not_in_effect' not in added.get_data(as_text=True)
    assert 'Kept editor' not in added.get_data(as_text=True)
    assert ConversationInvite.query.count() == 1


def test_signed_out_gets_the_sign_in_refusal_not_the_access_one(client, conversation):
    added = client.put(_endpoint(conversation), json={'usernames': ['Invited editor']})

    assert added.status_code == 401
    assert 'invitations_not_in_effect' not in added.get_data(as_text=True)


# ── Withdrawing an invitation: the policy decides from then on ────────────────


def test_after_a_withdrawal_an_eligible_person_stays_and_a_not_eligible_one_loses_access(
    client, canivote, wiki_conv, participant,
):
    eligible = _person(4201, 'Eligible editor')
    not_eligible = _person(4202, 'Other editor')
    canivote.answers = {'Eligible editor': 'eligible', 'Other editor': 'not_eligible'}
    invites = {}
    for person in (eligible, not_eligible):
        invites[person.id] = ConversationInvite(
            conversation_id=wiki_conv.id, mw_username=person.mw_username,
            mw_user_id=person.mw_user_id)
        db.session.add(invites[person.id])
        _join(person, wiki_conv)
    db.session.commit()
    _role(wiki_conv, participant, 'organizer')
    login(client, participant.mw_username)

    invited = [check_access(wiki_conv, person).allowed for person in (eligible, not_eligible)]
    calls_while_invited = list(canivote.calls)
    for invite in list(invites.values()):
        response = client.delete(f'{_endpoint(wiki_conv)}/{invite.id}')
        assert response.status_code == 200
    stays = check_access(wiki_conv, eligible)
    lost = check_access(wiki_conv, not_eligible)

    assert invited == [True, True]
    assert calls_while_invited == []
    assert stays.allowed is True
    assert lost.allowed is False
    assert lost.viewer == 'access_lost'
    assert lost.reason == 'access-wiki-ineligible'
    # Only now are they checked, each under their own name.
    assert sorted(canivote.calls) == ['Eligible editor', 'Other editor']


# ── The audit record: invitation ids, no usernames ────────────────────────────


def test_the_audit_row_of_an_addition_holds_invitation_ids_and_no_usernames(
    client, wiki_conv, participant,
):
    _person(4301, 'Zebra Quagga')
    db.session.add(ConversationInvite(conversation_id=wiki_conv.id,
                                      mw_username='Already Listed'))
    db.session.commit()
    _role(wiki_conv, participant, 'organizer')
    login(client, participant.mw_username)

    added = client.put(_endpoint(wiki_conv), json={
        'usernames': ['Zebra Quagga', 'Okapi Never Seen', 'Already Listed'],
    })
    assert added.status_code == 200, added.get_json()
    new = ConversationInvite.query.filter(
        ConversationInvite.mw_username.in_(['Zebra Quagga', 'Okapi Never Seen'])).all()
    removed = client.delete(f'{_endpoint(wiki_conv)}/{new[0].id}')
    assert removed.status_code == 200

    rows = AuditEvent.query.order_by(AuditEvent.id).all()
    assert [row.operation for row in rows] == ['invite.add', 'invite.remove']
    add = rows[0]
    assert add.target_type == 'invite'
    assert add.detail['count'] == 2
    # The rows this command added, by id; the one already on the list is not among them.
    assert sorted(add.detail['invite_ids']) == sorted(row.id for row in new)
    assert all(type(value) is int for value in add.detail['invite_ids'])
    assert set(add.detail) == {'count', 'invite_ids'}
    assert add.actor_participant_id == participant.id
    for row in rows:
        blob = f'{row.target_type} {row.target_id} {row.detail}'
        for name in ('Zebra', 'Quagga', 'Okapi', 'Never Seen', 'Already Listed',
                     participant.mw_username):
            assert name not in blob
    # The invitation itself still says who invited: staff, not a participant (B5-7).
    assert {row.invited_by for row in new} == {participant.mw_username}


def test_the_add_command_reports_the_ids_of_the_rows_it_added(app, wiki_conv):
    db.session.add(ConversationInvite(conversation_id=wiki_conv.id,
                                      mw_username='Already Listed'))
    db.session.commit()

    result = add_conversation_invites(
        db.session, conversation_id=wiki_conv.id,
        usernames=['Already Listed', 'Zebra Quagga', 'zebra_Quagga', 'Okapi'],
    )

    added = ConversationInvite.query.filter(
        ConversationInvite.mw_username != 'Already Listed').all()
    assert result.added == 2
    assert sorted(result.added_ids) == sorted(row.id for row in added)
