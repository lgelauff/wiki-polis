"""The overview lists a gated consultation only for the people it admits, or when it is
announced and can still be joined (#405 part a; owner B5-2, B5-4, B5-5).

One world of consultations (each gating type, Announce off and on, before and after the
last participation phase) and one viewer per row of the matrix. Every case also checks
that the overview sent nothing to canivote.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from flask import g
from sqlalchemy import event

from db import (AdminRole, Conversation, ConversationInvite, EligibilityVerdict,
                Participant, Participation, VoucherBatch, VoucherCode, db)
from services.identity import create_voucher_participant
from tests.conftest import CONSENTED, _xid

POLICY = 'nlwiki-stemprocedure'
NOW = datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc)

# What Announce lists for anyone, logged in or not: the open consultation and every
# announced gated one that can still be joined.
ANNOUNCED = {'open', 'invite-ann', 'wiki-ann', 'code-ann', 'migrated-ann'}
GATED_UNANNOUNCED = {'invite', 'wiki', 'code', 'wiki-ended', 'migrated', 'migrated-ended'}
MIGRATED = {'migrated-ann', 'migrated', 'migrated-ended-ann', 'migrated-ended'}


@pytest.fixture
def canivote(app):
    """canivote configured, with every call recorded; the overview must make none."""
    app.config['ACCOUNT_ELIGIBILITY_URL'] = 'https://canivote.example'
    calls = []

    def record(url, params=None, headers=None, timeout=None):
        calls.append(params)
        raise AssertionError('the overview asked canivote')

    with (patch('services.eligibility.requests.get', side_effect=record),
          patch('services.eligibility._now', return_value=NOW)):
        yield calls


def _conv(slug, *, gating_type=None, announce=False, ended=False, migrated=False,
          preparation=False, policy=True):
    """``migrated``: the row migration b0c1d2e3f4a5 made of an open consultation that held
    a policy: gated, no gating type, the old 'public' policy kept, the policy id kept."""
    is_gated = gating_type is not None or migrated
    conv = Conversation(
        slug=slug, polis_id=f'polis-{slug}', title=f'Title {slug}', active=True,
        access_policy='invite_only' if gating_type is not None else 'public',
        gated=is_gated, gating_type=gating_type, announce=announce,
        eligibility_event_id=(POLICY if policy and (gating_type == 'wiki_based' or migrated)
                              else None),
        # Explore is a participation phase; the report is past the last one (default_7).
        phase_submission=not ended and not preparation, phase_public_results=ended,
    )
    db.session.add(conv)
    return conv


@pytest.fixture
def world(app):
    convs = [
        _conv('open'),
        _conv('invite', gating_type='invite_only'),
        _conv('invite-ann', gating_type='invite_only', announce=True),
        _conv('wiki', gating_type='wiki_based'),
        _conv('wiki-ann', gating_type='wiki_based', announce=True),
        _conv('code', gating_type='voucher'),
        _conv('code-ann', gating_type='voucher', announce=True),
        _conv('migrated-ann', migrated=True, announce=True),
        _conv('migrated', migrated=True),
        _conv('migrated-ended-ann', migrated=True, announce=True, ended=True),
        _conv('migrated-ended', migrated=True, ended=True),
        # Past the last participation phase: joining is closed.
        _conv('invite-ended-ann', gating_type='invite_only', announce=True, ended=True),
        _conv('wiki-ended', gating_type='wiki_based', ended=True),
    ]
    db.session.commit()
    return {conv.slug: conv for conv in convs}


LINKED = ('invite', 'wiki', 'code', 'invite-ended-ann', 'wiki-ended')


def _invites(world, *, mw_username, mw_user_id):
    for slug in LINKED:
        db.session.add(ConversationInvite(conversation_id=world[slug].id,
                                          mw_username=mw_username, mw_user_id=mw_user_id))
    db.session.commit()


def _verdict(participant, verdict, *, checked_at=NOW):
    db.session.add(EligibilityVerdict(
        participant_id=participant.id, policy_id=POLICY, verdict=verdict,
        failed_rules=[], unmeasured_rules=[],
        checked_at=checked_at.replace(tzinfo=None), attempted_at=checked_at.replace(tzinfo=None),
    ))
    db.session.commit()


def _roles(participant, world):
    for slug in LINKED:
        db.session.add(AdminRole(participant_id=participant.id,
                                 conversation_id=world[slug].id, role='moderator'))
    db.session.commit()


def _code_account(conv, *, status='redeemed', joined=False):
    batch = VoucherBatch(conversation_id=conv.id)
    account = create_voucher_participant(conversation_id=conv.id, xid='v' * 64)
    db.session.add_all([batch, account])
    db.session.flush()
    db.session.add(VoucherCode(batch_id=batch.id, code_hmac='x' * 64,
                               participant_id=account.id, status=status))
    if joined:
        db.session.add(Participation(**CONSENTED, participant_id=account.id,
                                     conversation_id=conv.id, pseudonym='quiet-otter'))
    db.session.commit()
    return account


def _login_code_account(client, account):
    with client.session_transaction() as sess:
        sess['xid'] = account.xid


def _overview(client, space='real'):
    # The app fixture keeps one app context open for the whole test, so the participant a
    # request resolved would otherwise still be there for the next viewer's request.
    g.pop('participant', None)
    response = client.get(f'/api/v1/conversations?space={space}')
    assert response.status_code == 200, response.get_json()
    return response.get_json()['data']


def _available(client):
    return {card['slug'] for card in _overview(client)['groups']['available']}


def _joined(data):
    return {card['slug'] for lane in ('needsAttention', 'caughtUp', 'inactive', 'archived')
            for card in data['groups'][lane]}


# ── Logged out, and logged in with nothing stored ─────────────────────────────

def test_logged_out_sees_open_and_announced_joinable_consultations(client, canivote, world):
    data = _overview(client)

    assert data['authenticated'] is False
    assert {card['slug'] for card in data['groups']['available']} == ANNOUNCED
    assert canivote == []


def test_an_account_with_nothing_stored_sees_what_a_logged_out_visitor_sees(
    auth_client, canivote, world,
):
    assert _available(auth_client) == ANNOUNCED
    assert canivote == []


def test_an_announced_consultation_is_not_listed_once_joining_is_closed(
    app, auth_client, canivote, world,
):
    logged_out = app.test_client()
    ended = world['invite-ended-ann']
    assert 'invite-ended-ann' not in _available(auth_client)
    assert 'invite-ended-ann' not in _available(logged_out)

    # The control: the same consultation is listed while its participation phase runs.
    ended.phase_public_results, ended.phase_submission = False, True
    db.session.commit()

    assert 'invite-ended-ann' in _available(auth_client)
    assert 'invite-ended-ann' in _available(logged_out)
    assert canivote == []


# ── Invitations: by user id only ──────────────────────────────────────────────

def test_an_invitation_by_user_id_lists_invite_only_and_wiki_based(
    auth_client, canivote, world, participant,
):
    _invites(world, mw_username=participant.mw_username, mw_user_id=participant.mw_user_id)

    # Not 'code': an invitation row does not admit to an access-code consultation.
    assert _available(auth_client) == ANNOUNCED | {'invite', 'wiki'}
    assert canivote == []


def test_an_invitation_under_the_same_name_with_another_user_id_lists_nothing(
    auth_client, canivote, world, participant,
):
    """The rename case: the name on the row is this account's, the user id is not."""
    _invites(world, mw_username=participant.mw_username, mw_user_id=4242)

    assert _available(auth_client) == ANNOUNCED
    assert canivote == []


def test_an_invitation_by_user_id_lists_after_a_rename(
    auth_client, canivote, world, participant,
):
    _invites(world, mw_username='Name before the rename', mw_user_id=participant.mw_user_id)

    assert _available(auth_client) == ANNOUNCED | {'invite', 'wiki'}
    assert canivote == []


def test_an_invitation_by_name_not_yet_bound_to_a_user_id_lists_nothing(
    auth_client, canivote, world, participant,
):
    # A login binds such rows to the user id first (claim_username_invites); the listing
    # itself never matches on the name.
    _invites(world, mw_username=participant.mw_username, mw_user_id=None)

    assert _available(auth_client) == ANNOUNCED
    assert canivote == []


def test_q135_an_invitee_who_never_joined_is_not_listed_after_the_last_participation_phase(
    auth_client, canivote, world, participant,
):
    _invites(world, mw_username=participant.mw_username, mw_user_id=participant.mw_user_id)
    listed = _available(auth_client)
    assert 'invite' in listed
    assert not {'invite-ended-ann', 'wiki-ended'} & listed

    # The same invitation, once Explore is over and the report is out.
    world['invite'].phase_submission, world['invite'].phase_public_results = False, True
    db.session.commit()

    assert 'invite' not in _available(auth_client)
    assert canivote == []


def test_someone_who_joined_keeps_seeing_a_consultation_after_its_participation_ended(
    auth_client, canivote, world, participant,
):
    for slug in ('invite-ended-ann', 'wiki-ended'):
        db.session.add(Participation(**CONSENTED, participant_id=participant.id,
                                     conversation_id=world[slug].id, pseudonym=f'fox-{slug}'))
    db.session.commit()

    data = _overview(auth_client)

    assert {'invite-ended-ann', 'wiki-ended'} <= _joined(data)
    assert canivote == []


# ── Wiki-based: the stored verdict only ───────────────────────────────────────

@pytest.mark.parametrize(('verdict', 'checked_at', 'listed'), [
    pytest.param('eligible', NOW, True, id='eligible'),
    pytest.param('not_eligible', NOW, False, id='not-eligible'),
    pytest.param('indeterminate', NOW, False, id='could-not-measure'),
    pytest.param(None, NOW, False, id='no-verdict'),
    # Yesterday's pass would need a new call, which the overview never makes.
    pytest.param('eligible', NOW - timedelta(days=1), False, id='eligible-yesterday'),
])
def test_a_wiki_based_consultation_is_listed_from_the_stored_verdict_only(
    auth_client, canivote, world, participant, verdict, checked_at, listed,
):
    if verdict is not None:
        _verdict(participant, verdict, checked_at=checked_at)

    # 'wiki-ended' never: after the last participation phase a verdict admits nobody new.
    assert _available(auth_client) == ANNOUNCED | ({'wiki'} if listed else set())
    assert canivote == []


# ── The consultation's own staff, and a site admin without a role ─────────────

def test_own_staff_are_listed_what_the_shared_check_admits_them_to(
    auth_client, canivote, world, participant,
):
    _roles(participant, world)

    # Invite-only: at every stage (Q144). Wiki-based: without a verdict only once
    # participation has ended (Q141). Access code: never.
    assert _available(auth_client) == ANNOUNCED | {'invite', 'invite-ended-ann', 'wiki-ended'}
    assert canivote == []


def test_a_site_admin_without_a_role_is_not_offered_gated_consultations(
    admin_client, canivote, world,
):
    data = _overview(admin_client)

    assert {card['slug'] for card in data['groups']['available']} == ANNOUNCED
    # Moderating is a site admin's own list of everything, as before.
    assert GATED_UNANNOUNCED <= {card['slug'] for card in data['groups']['moderating']}
    assert canivote == []


# ── Access-code accounts: their own consultation only ─────────────────────────

def test_an_access_code_account_sees_only_its_own_consultation(client, canivote, world):
    _login_code_account(client, _code_account(world['code']))

    data = _overview(client)

    assert data['authenticated'] is True
    # Not the open consultation, and nothing Announce lists for everyone else.
    assert [card['slug'] for card in data['groups']['available']] == ['code']
    assert data['groups']['available'][0]['capabilities']['join'] is True
    assert _joined(data) == set()
    assert data['groups']['moderating'] == []
    assert canivote == []


def test_an_access_code_account_that_joined_sees_its_consultation_as_joined(
    client, canivote, world,
):
    _login_code_account(client, _code_account(world['code'], joined=True))

    data = _overview(client)

    assert data['groups']['available'] == []
    assert _joined(data) == {'code'}
    assert canivote == []


def test_an_access_code_account_with_a_withdrawn_code_is_listed_nothing(
    client, canivote, world,
):
    _login_code_account(client, _code_account(world['code'], status='revoked'))

    data = _overview(client)

    assert data['groups']['available'] == []
    assert _joined(data) == set()
    assert canivote == []


def test_a_practice_consultation_is_not_listed_for_an_access_code_account(
    app, client, canivote, world,
):
    db.session.add(Conversation(slug='practice', polis_id='polis-practice', title='Practice',
                                active=True, access_policy='demo'))
    db.session.commit()
    # The control: a logged-out visitor is listed it in the practice space, as before.
    logged_out = _overview(app.test_client(), 'demo')
    assert [card['slug'] for card in logged_out['groups']['available']] == ['practice']

    _login_code_account(client, _code_account(world['code']))
    # Entering practice would create a different account. The caller must
    # explicitly sign out before even the practice list is returned (#514).
    g.pop('participant', None)
    response = client.get('/api/v1/conversations?space=demo')
    assert response.status_code == 403
    assert response.get_json()['error']['code'] == 'logout_required'
    assert 'data' not in response.get_json()
    assert 'polis-practice' not in response.get_data(as_text=True)
    assert canivote == []


# ── Migrated rows: gated, no gating type, the old 'public' policy ─────────────

def test_a_migrated_gated_row_is_listed_by_announce_only_and_to_who_joined(
    app, auth_client, canivote, world, participant,
):
    logged_out = app.test_client()
    # Logged out, and logged in with nothing stored: only the announced, joinable one.
    assert _available(logged_out) & MIGRATED == {'migrated-ann'}
    assert _available(auth_client) & MIGRATED == {'migrated-ann'}

    for slug in MIGRATED:
        db.session.add(Participation(**CONSENTED, participant_id=participant.id,
                                     conversation_id=world[slug].id, pseudonym=f'owl-{slug}'))
    db.session.commit()
    data = _overview(auth_client)

    assert MIGRATED <= _joined(data)
    assert not MIGRATED & {card['slug'] for card in data['groups']['available']}
    assert canivote == []


# ── Preparation, practice guests, wiki-based without a policy ─────────────────

def test_an_announced_consultation_in_preparation_is_listed_like_an_open_one(
    app, auth_client, canivote, world,
):
    _conv('open-prep', preparation=True)
    _conv('invite-prep-ann', gating_type='invite_only', announce=True, preparation=True)
    _conv('invite-prep', gating_type='invite_only', preparation=True)
    db.session.commit()
    expected = ANNOUNCED | {'open-prep', 'invite-prep-ann'}

    assert _available(app.test_client()) == expected
    assert _available(auth_client) == expected
    assert canivote == []


def test_a_practice_guest_sees_the_real_space_as_a_logged_out_visitor(
    client, canivote, world,
):
    practice = Conversation(slug='practice', polis_id='polis-practice', title='Practice',
                            active=True, access_policy='demo')
    guest = Participant(mw_user_id=-900001, mw_username='Demo-guest-test', xid='d' * 64,
                        is_demo=True)
    db.session.add_all([practice, guest])
    db.session.commit()
    with client.session_transaction() as sess:
        sess['xid'] = guest.xid
        sess['demo_conversation_id'] = practice.id

    data = _overview(client)

    assert data['authenticated'] is False
    assert {card['slug'] for card in data['groups']['available']} == ANNOUNCED
    assert canivote == []


@pytest.mark.parametrize('link', ['role', 'invitation'])
def test_a_wiki_based_consultation_without_a_policy_is_listed_to_nobody_new(
    auth_client, canivote, world, participant, link,
):
    conv = _conv('wiki-no-policy', gating_type='wiki_based', policy=False)
    db.session.flush()
    if link == 'role':
        db.session.add(AdminRole(participant_id=participant.id, conversation_id=conv.id,
                                 role='organizer'))
    else:
        db.session.add(ConversationInvite(conversation_id=conv.id,
                                          mw_username=participant.mw_username,
                                          mw_user_id=participant.mw_user_id))
    db.session.commit()

    # The shared check answers "no policy" before it looks at invitations or roles.
    assert _available(auth_client) == ANNOUNCED
    assert canivote == []


# ── Joined, access lost since: still under the viewer's own consultations ─────

def test_someone_who_joined_and_lost_access_keeps_the_consultation_in_their_joined_lanes(
    auth_client, canivote, world, participant,
):
    # Invite-only with no invitation (it was removed); wiki-based with a refusal stored.
    for slug in ('invite', 'wiki'):
        db.session.add(Participation(**CONSENTED, participant_id=participant.id,
                                     conversation_id=world[slug].id, pseudonym=f'elk-{slug}'))
    _verdict(participant, 'not_eligible')

    data = _overview(auth_client)

    assert {'invite', 'wiki'} <= _joined(data)
    assert canivote == []


def test_an_access_code_account_that_joined_keeps_its_card_after_the_code_is_withdrawn(
    client, canivote, world,
):
    _login_code_account(client, _code_account(world['code'], status='revoked', joined=True))

    data = _overview(client)

    assert _joined(data) == {'code'}
    assert data['groups']['available'] == []
    assert canivote == []


def test_an_access_code_account_that_never_joined_is_still_listed_after_joining_closed(
    client, canivote, world,
):
    """What the shared check answers today: a redeemed code admits at every stage."""
    world['code'].phase_submission, world['code'].phase_public_results = False, True
    db.session.commit()
    _login_code_account(client, _code_account(world['code']))

    data = _overview(client)

    assert [card['slug'] for card in data['groups']['available']] == ['code']
    assert canivote == []


# ── Cost: no query per gated consultation ─────────────────────────────────────

def _queries(client):
    statements = []

    def count(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(db.engine, 'before_cursor_execute', count)
    try:
        _overview(client)
    finally:
        event.remove(db.engine, 'before_cursor_execute', count)
    return statements


def test_gated_consultations_the_viewer_has_no_stored_link_to_cost_no_query(
    auth_client, canivote, world, participant,
):
    _overview(auth_client)  # the first request after a commit reloads what it expired
    before = _queries(auth_client)

    other = Participant(mw_user_id=4242, mw_username='someone else', xid=_xid(4242))
    db.session.add(other)
    for index in range(30):
        gating_type = ('invite_only', 'wiki_based', 'voucher')[index % 3]
        conv = _conv(f'bulk-{index}', gating_type=gating_type)
        db.session.flush()
        db.session.add(ConversationInvite(conversation_id=conv.id, mw_username='someone else',
                                          mw_user_id=4242))
    # Announced, past the last participation phase: Announce lists them no longer, and with
    # no stored link the shared check is not asked about them either.
    for index in range(12):
        gating_type = ('invite_only', 'wiki_based', 'voucher', None)[index % 4]
        conv = _conv(f'bulk-ended-{index}', gating_type=gating_type, announce=True,
                     ended=True, migrated=gating_type is None)
        db.session.flush()
        db.session.add(ConversationInvite(conversation_id=conv.id, mw_username='someone else',
                                          mw_user_id=4242))
    db.session.commit()
    _overview(auth_client)

    assert _queries(auth_client) == before
    assert _available(auth_client) == ANNOUNCED
    assert canivote == []


def test_a_gated_consultation_the_viewer_is_linked_to_costs_at_most_four_queries(
    auth_client, canivote, world, participant,
):
    """The shared check runs only on consultations the account has a stored link to; it
    reads the participation, the role, the invitation and the verdict: four at most."""
    linked = 6
    convs = [_conv(f'linked-{index}') for index in range(linked)]
    db.session.commit()
    _overview(auth_client)
    as_open = _queries(auth_client)  # the same six cards, listed without a check

    for index, conv in enumerate(convs):
        conv.gated, conv.access_policy = True, 'invite_only'
        conv.gating_type = 'invite_only' if index % 2 else 'wiki_based'
        conv.eligibility_event_id = None if index % 2 else POLICY
        db.session.add(ConversationInvite(
            conversation_id=conv.id, mw_username=participant.mw_username,
            mw_user_id=participant.mw_user_id,
        ))
    # A stored verdict as well, so the wiki-based ones are named by both links.
    _verdict(participant, 'eligible')

    listed = _available(auth_client)  # also the first request after the commit
    assert {conv.slug for conv in convs} <= listed
    with_checks = _queries(auth_client)
    assert len(with_checks) - len(as_open) <= 4 * linked, with_checks
    assert canivote == []
