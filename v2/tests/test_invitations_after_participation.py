"""Q135 (owner, 2026-12-09): invitations only while a participation round is expected.

Participants respond only in Explore (submission), Arguments (argument_mapping) and the
informed vote (informed_voting). Participation has ended once the current stage is past
the last of those in the route, or once the consultation is closed. From then on:

- an invitation no longer admits an account that never joined (people who joined and the
  consultation's own staff are unchanged);
- no invitation can be added (the API refuses with ``join_closed``; the roster says
  ``addInvitations: false``), while removing one stays possible.
"""

from datetime import datetime, timezone

import pytest

from db import AdminRole, ConversationInvite, Participation, db
from services.access import check_access
from tests.conftest import login


# (route, flag of the current stage) -> whether participation has ended.
BEFORE_THE_END = [
    pytest.param('default_7', 'phase_submission', id='default_7-explore'),
    pytest.param('default_7', 'phase_personal_results', id='default_7-featured'),
    pytest.param('default_7', 'phase_cleanup', id='default_7-cleanup'),
    pytest.param('default_7', 'phase_informed_voting', id='default_7-informed-vote'),
    pytest.param('no_informed_vote', 'phase_argument_mapping', id='no_informed_vote-arguments'),
    pytest.param('short_results', 'phase_submission', id='short_results-explore'),
]
AFTER_THE_END = [
    pytest.param('default_7', 'phase_public_results', id='default_7-report'),
    pytest.param('no_informed_vote', 'phase_cleanup', id='no_informed_vote-cleanup'),
    pytest.param('no_informed_vote', 'phase_public_results', id='no_informed_vote-report'),
    pytest.param('short_results', 'phase_personal_results', id='short_results-featured'),
    pytest.param('default_7', None, id='closed'),
]

ABOUT = '/api/v1/conversations/test-conv/about'
INTRO = '<p>What this consultation is about.</p>'


def _admitted(client):
    """Whether About admits the viewer: before close a refusal is a 403; after close About
    is open to everyone, and only an admitted viewer gets the description."""
    response = client.get(ABOUT)
    if response.status_code == 403:
        return False, response
    assert response.status_code == 200, response.get_json()
    return response.get_json()['data']['descriptionHtml'] == INTRO, response


def _at(conversation, route, flag):
    """Put the consultation at one stage of its route; ``flag`` None means closed."""
    conversation.phase_route = route
    if flag is None:
        conversation.phase_public_results = True
        conversation.closed_at = datetime.now(timezone.utc)
        conversation.active = False
    else:
        setattr(conversation, flag, True)
    db.session.commit()


def _invite_only(conversation, participant, *, invited=True):
    conversation.access_policy = 'invite_only'
    conversation.intro_text = 'What this consultation is about.'
    conversation.gated = True
    conversation.gating_type = 'invite_only'
    if invited:
        db.session.add(ConversationInvite(
            conversation_id=conversation.id, mw_username=participant.mw_username,
            mw_user_id=participant.mw_user_id,
        ))
    db.session.commit()


def _join(participant, conversation):
    db.session.add(Participation(participant_id=participant.id,
                                 conversation_id=conversation.id, pseudonym='calm-otter'))
    db.session.commit()


# ── An invitation admits a never-joined account only until participation ends ──


@pytest.mark.parametrize(('route', 'flag'), BEFORE_THE_END)
def test_an_invitee_who_never_joined_gets_in_before_the_end(
    auth_client, conversation, participant, route, flag,
):
    _invite_only(conversation, participant)
    _at(conversation, route, flag)

    assert _admitted(auth_client)[0] is True


@pytest.mark.parametrize(('route', 'flag'), AFTER_THE_END)
def test_an_invitee_who_never_joined_is_refused_after_the_end(
    auth_client, conversation, participant, route, flag,
):
    _invite_only(conversation, participant)
    _at(conversation, route, flag)

    admitted, response = _admitted(auth_client)

    assert admitted is False
    if flag is not None:
        error = response.get_json()['error']
        assert error['code'] == 'access_required'
        # The existing refusal of someone not on the list.
        assert error['details']['reason'] == 'access-invite-required'
        assert error['details']['viewer'] == 'refused'


@pytest.mark.parametrize(('route', 'flag'), AFTER_THE_END)
def test_an_invitee_who_joined_stays_in_after_the_end(
    auth_client, conversation, participant, route, flag,
):
    _invite_only(conversation, participant)
    _join(participant, conversation)
    _at(conversation, route, flag)

    assert _admitted(auth_client)[0] is True


def test_the_shared_check_ends_invitations_at_close_when_the_caller_does_not_say(
    app, conversation, participant,
):
    """A caller that does not pass the route's answer still ends invitations at close."""
    _invite_only(conversation, participant)
    assert check_access(conversation, participant).allowed is True
    _at(conversation, 'default_7', None)

    decision = check_access(conversation, participant)

    assert decision.allowed is False
    assert decision.reason == 'access-invite-required'


# ── Adding invitations: only while a participation round is expected ─────────


def _organizer(client, conversation, participant):
    db.session.add(AdminRole(participant_id=participant.id,
                             conversation_id=conversation.id, role='organizer'))
    db.session.commit()
    login(client, participant.mw_username)


def _endpoint(conversation):
    return f'/api/v1/admin/conversations/{conversation.id}/invitations'


@pytest.mark.parametrize(('route', 'flag'), BEFORE_THE_END)
def test_an_organizer_adds_invitations_before_the_end(
    client, conversation, participant, route, flag,
):
    _organizer(client, conversation, participant)
    _invite_only(conversation, participant, invited=False)
    _at(conversation, route, flag)

    roster = client.get(_endpoint(conversation))
    added = client.put(_endpoint(conversation), json={'usernames': ['Bob']})

    assert roster.get_json()['data']['capabilities'] == {
        'manageInvitations': True, 'addInvitations': True,
    }
    assert added.status_code == 200, added.get_json()
    assert [row.mw_username for row in ConversationInvite.query.all()] == ['Bob']


@pytest.mark.parametrize(('route', 'flag'), AFTER_THE_END)
def test_adding_invitations_is_refused_after_the_end_and_removing_still_works(
    client, conversation, participant, route, flag,
):
    _organizer(client, conversation, participant)
    _invite_only(conversation, participant, invited=False)
    keep = ConversationInvite(conversation_id=conversation.id, mw_username='Keep')
    db.session.add(keep)
    db.session.commit()
    _at(conversation, route, flag)

    roster = client.get(_endpoint(conversation))
    added = client.put(_endpoint(conversation), json={'usernames': ['Bob']})

    assert roster.get_json()['data']['capabilities'] == {
        'manageInvitations': True, 'addInvitations': False,
    }
    assert added.status_code == 409
    assert added.get_json()['error']['code'] == 'join_closed'
    assert [row.mw_username for row in ConversationInvite.query.all()] == ['Keep']

    removed = client.delete(f'{_endpoint(conversation)}/{keep.id}')

    assert removed.status_code == 200
    assert ConversationInvite.query.count() == 0


def test_a_site_admin_cannot_add_after_the_end_either(
    admin_client, conversation, admin_participant,
):
    _invite_only(conversation, admin_participant, invited=False)
    _at(conversation, 'default_7', 'phase_public_results')

    roster = admin_client.get(_endpoint(conversation))
    added = admin_client.put(_endpoint(conversation), json={'usernames': ['Bob']})

    assert roster.get_json()['data']['capabilities']['addInvitations'] is False
    assert added.status_code == 409
    assert added.get_json()['error']['code'] == 'join_closed'
    assert ConversationInvite.query.count() == 0


# ── Own moderators and organizers: always in, invited or not (owner, 2026-12-09) ──


def _own_role(conversation, participant, role):
    db.session.add(AdminRole(participant_id=participant.id,
                             conversation_id=conversation.id, role=role))
    db.session.commit()


@pytest.mark.parametrize('role', ['moderator', 'organizer'])
@pytest.mark.parametrize(('route', 'flag'), BEFORE_THE_END + AFTER_THE_END)
def test_own_staff_get_in_at_every_stage_without_an_invitation(
    auth_client, conversation, participant, route, flag, role,
):
    _invite_only(conversation, participant, invited=False)
    _own_role(conversation, participant, role)
    _at(conversation, route, flag)

    assert _admitted(auth_client)[0] is True
    assert check_access(conversation, participant).allowed is True


@pytest.mark.parametrize(('route', 'flag'), BEFORE_THE_END + AFTER_THE_END)
def test_a_site_admin_without_a_role_is_not_let_in_by_being_admin(
    admin_client, conversation, admin_participant, route, flag,
):
    _invite_only(conversation, admin_participant, invited=False)
    _at(conversation, route, flag)

    assert _admitted(admin_client)[0] is False
    assert check_access(conversation, admin_participant).allowed is False


def test_a_role_on_another_consultation_does_not_count(app, conversation, participant):
    from db import Conversation
    other = Conversation(slug='other-conv', polis_id='zzz9876543', title='Other',
                         active=True, access_policy='public')
    db.session.add(other)
    db.session.commit()
    _invite_only(conversation, participant, invited=False)
    _own_role(other, participant, 'organizer')

    assert check_access(conversation, participant).allowed is False
