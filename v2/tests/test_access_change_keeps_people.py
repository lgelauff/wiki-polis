"""#556: when who can take part changes, people who joined keep access.

Everyone who joined with a Wikimedia account and has access at that moment is put on the
invitation list, in the same transaction; an access-code account keeps access by its code.
canivote is never asked: a call fails the test.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from flask import g

from db import (AdminRole, AuditEvent, Conversation, ConversationInvite, EligibilityVerdict,
                Participant, Participation, VoucherBatch, VoucherCode, db)
from services.access import check_access
from services.admin_settings import update_conversation_settings
from services.identity import create_voucher_participant
from services.vouchers import revoke_voucher, voucher_code_hmac
from tests.conftest import _xid, login

POLICY = 'nlwiki-stemprocedure'
OTHER_POLICY = 'meta-global'
CODE = 'X7F3K9M2ABCD'
OPEN = {'gated': False}
INVITED = {'gated': True, 'gatingType': 'invite_only'}
VOUCHER = {'gated': True, 'gatingType': 'voucher'}
WIKI = {'gated': True, 'gatingType': 'wiki_based', 'eligibilityEventId': POLICY}


@pytest.fixture(autouse=True)
def no_canivote(app, monkeypatch):
    """Two listed policies, and a canivote that may not be asked about anyone."""
    from services import eligibility_policies
    app.config['ACCOUNT_ELIGIBILITY_URL'] = 'https://canivote.example'
    monkeypatch.setattr(eligibility_policies, 'fetch_policies', lambda *a, **kw: [
        {'id': policy, 'title': policy, 'wiki': 'meta.wikimedia.org', 'rules': [],
         'raw_rules': [], 'sources': []} for policy in (POLICY, OTHER_POLICY)])
    with patch('services.eligibility.requests.get') as get:
        yield get
    assert get.call_count == 0


@pytest.fixture
def change(admin_client, conversation):
    """Save another answer to who can take part, as the Access page does."""
    def put(answer, **more):
        response = admin_client.put(
            f'/api/v1/admin/conversations/{conversation.id}/settings', json={
                'title': conversation.title, 'introMarkdown': '', 'outroMarkdown': '',
                'accessPolicy': None, 'gated': False, 'gatingType': None, 'announce': False,
                'information': False, 'resultsShared': False, 'showUsernames': False,
                'accessRequestText': None, 'eligibilityEventId': '', 'eligibilityLabel': '',
                'recommendationTier': 'medium', **answer, **more,
            })
        assert response.status_code == 200, response.get_json()
        # The next people join clearly after this change, whatever the clock's resolution.
        for event in AuditEvent.query.filter_by(operation='conversation.settings.update'):
            event.ts -= timedelta(minutes=10)
        for row in Participation.query:
            row.accepted_at -= timedelta(minutes=10)
        db.session.commit()
        return response
    return put


def _person(number, name=None):
    person = Participant(mw_user_id=number, mw_username=name or f'Person {number}',
                         xid=_xid(number))
    db.session.add(person)
    db.session.commit()
    return person


def _join(conversation, person):
    db.session.add(Participation(participant_id=person.id, conversation_id=conversation.id,
                                 pseudonym=f'otter-{person.id}'))
    db.session.commit()
    return person


def _invite(conversation, person):
    db.session.add(ConversationInvite(conversation_id=conversation.id,
                                      mw_username=person.mw_username,
                                      mw_user_id=person.mw_user_id))
    db.session.commit()
    return person


def _withdraw(client, conversation, person):
    row = ConversationInvite.query.filter_by(mw_user_id=person.mw_user_id).one()
    assert client.delete(f'/api/v1/admin/conversations/{conversation.id}/invitations/{row.id}'
                         ).status_code == 200


def _set(conversation, *, gating_type, policy=None):
    conversation.gated = gating_type is not None
    conversation.gating_type = gating_type
    conversation.access_policy = 'invite_only' if gating_type else 'public'
    conversation.eligibility_event_id = policy
    db.session.commit()


def _verdict(person, verdict, policy=POLICY):
    now = datetime.now(timezone.utc)
    db.session.add(EligibilityVerdict(participant_id=person.id, policy_id=policy,
                                      verdict=verdict, checked_at=now, attempted_at=now))
    db.session.commit()


def _code_account(conversation, *, joined=True):
    batch = VoucherBatch(conversation_id=conversation.id)
    person = create_voucher_participant(conversation_id=conversation.id, xid='v' * 64)
    db.session.add_all([batch, person])
    db.session.flush()
    code = VoucherCode(batch_id=batch.id, code_hmac=voucher_code_hmac(CODE, conversation.id),
                       status='redeemed', participant_id=person.id,
                       redeemed_at=datetime.now(timezone.utc))
    db.session.add(code)
    db.session.commit()
    if joined:
        _join(conversation, person)
    return person, code


def _allowed(conversation, person):
    return check_access(conversation, person, stored_only=True).allowed


def _invited_ids():
    return sorted(row.mw_user_id for row in ConversationInvite.query if row.mw_user_id)


# ── Who is invited ───────────────────────────────────────────────────────────


@pytest.mark.parametrize('answer', [INVITED, VOUCHER, WIKI], ids=['list', 'code', 'wiki'])
def test_restricting_an_open_consultation_keeps_who_joined_and_nobody_else(
    change, conversation, answer,
):
    conversation.phase_submission = True
    joined, visitor = _join(conversation, _person(1)), _person(2)

    change(answer)

    assert _invited_ids() == [1]
    assert _allowed(conversation, joined) is True
    assert _allowed(conversation, visitor) is False


def test_saving_again_or_changing_twice_adds_no_second_invitation(change, conversation):
    _join(conversation, _person(1))

    for answer in (INVITED, INVITED, VOUCHER, INVITED):
        change(answer)

    assert _invited_ids() == [1]


def test_an_unclaimed_invitation_by_name_is_bound_not_doubled(change, conversation):
    joined = _join(conversation, _person(1, 'Foo bar'))
    db.session.add(ConversationInvite(conversation_id=conversation.id, mw_username='Foo bar'))
    db.session.commit()

    change(INVITED)

    assert ConversationInvite.query.one().mw_user_id == 1
    assert _allowed(conversation, joined) is True


def test_a_name_listed_for_another_account_does_not_break_the_save(change, conversation):
    _join(conversation, _person(1, 'Reused'))
    other = _join(conversation, _person(2))
    db.session.add(ConversationInvite(conversation_id=conversation.id, mw_username='Reused',
                                      mw_user_id=99))
    db.session.commit()

    change(INVITED)

    assert conversation.gating_type == 'invite_only'
    assert _invited_ids() == [2, 99]
    assert _allowed(conversation, other) is True


@pytest.mark.parametrize(('verdict', 'kept'), [
    ('eligible', True), ('indeterminate', True), (None, True), ('not_eligible', False),
])
def test_only_a_known_refusal_is_no_access(change, conversation, verdict, kept):
    _set(conversation, gating_type='wiki_based', policy=POLICY)
    person = _join(conversation, _person(1))
    if verdict:
        _verdict(person, verdict)

    change(INVITED)

    assert _allowed(conversation, person) is kept
    assert _invited_ids() == ([1] if kept else [])


def test_another_wiki_policy_keeps_who_joined_under_the_old_one(change, conversation):
    _set(conversation, gating_type='wiki_based', policy=POLICY)
    person = _join(conversation, _person(1))
    _verdict(person, 'eligible')
    _verdict(person, 'not_eligible', OTHER_POLICY)

    change(WIKI, eligibilityEventId=OTHER_POLICY)

    assert conversation.eligibility_event_id == OTHER_POLICY
    assert _allowed(conversation, person) is True


def test_a_change_of_something_else_invites_nobody(change, conversation):
    _join(conversation, _person(1))

    change(OPEN, title='Another title')

    assert _invited_ids() == []
    assert 'invited' not in AuditEvent.query.filter_by(
        operation='conversation.settings.update').one().detail


def test_own_staff_who_joined_stay_in_under_access_codes(change, conversation):
    _set(conversation, gating_type='invite_only')
    moderator = _join(conversation, _person(1))
    db.session.add(AdminRole(participant_id=moderator.id, conversation_id=conversation.id,
                             role='moderator'))
    db.session.commit()

    change(VOUCHER)

    assert _allowed(conversation, moderator) is True


def test_another_consultation_s_people_are_not_invited(change, conversation):
    other = Conversation(slug='other', polis_id='other12345', title='Other', active=True,
                         access_policy='public')
    db.session.add(other)
    db.session.commit()
    _join(other, _person(1))

    change(INVITED)

    assert ConversationInvite.query.count() == 0


def test_the_invitations_and_the_change_are_one_transaction(app, conversation):
    _join(conversation, _person(1))

    with patch.object(db.session, 'commit', side_effect=RuntimeError('no commit')):
        with pytest.raises(RuntimeError):
            update_conversation_settings(
                conversation=conversation, title='T', intro_markdown='', outro_markdown='',
                access_policy='invite_only', eligibility_event_id='', eligibility_label='',
                tier='medium', session=db.session, audit=lambda *a, **kw: None)
    db.session.rollback()

    assert ConversationInvite.query.count() == 0
    assert not conversation.gated


def test_the_audit_event_carries_a_count_and_no_name(change, conversation):
    _join(conversation, _person(1, 'Very Recognisable'))

    change(INVITED)

    detail = AuditEvent.query.filter_by(operation='conversation.settings.update').one().detail
    assert detail['invited'] == 1
    assert set(detail) <= {'fields', 'invited', 'actor_kind'}
    assert 'Recognisable' not in str(detail)


# ── Who reads the names ──────────────────────────────────────────────────────


def _roster(app, conversation, viewer):
    client = app.test_client()
    login(client, viewer.mw_username)
    g.pop('participant', None)  # as in _enter
    response = client.get(f'/api/v1/admin/conversations/{conversation.id}/invitations')
    assert response.status_code == 200
    return response


def _staff(conversation, number, role):
    person = _person(number, f'Staff {number}')
    db.session.add(AdminRole(participant_id=person.id, conversation_id=conversation.id,
                             role=role))
    db.session.commit()
    return person


def test_a_moderator_gets_the_number_of_automatic_invitations_and_no_name(
    change, app, conversation,
):
    moderator = _staff(conversation, 50, 'moderator')
    organizer = _staff(conversation, 51, 'organizer')
    # Joined in the order Zoe, Adam; Typed was invited by name, then logged in and joined.
    _join(conversation, _person(1, 'Zoe joined'))
    _join(conversation, _person(2, 'Adam joined'))
    _join(conversation, _person(3, 'Typed name'))
    db.session.add_all([
        ConversationInvite(conversation_id=conversation.id, mw_username='Typed name',
                           invited_by='Staff 51'),
        # Before the column existed, and the migration that added it.
        ConversationInvite(conversation_id=conversation.id, mw_username='Old typed'),
        ConversationInvite(conversation_id=conversation.id, mw_username='Migrated joined',
                           mw_user_id=9, invited_by='migration'),
    ])
    db.session.commit()
    change(INVITED)

    response = _roster(app, conversation, moderator)
    data = response.get_json()['data']
    assert data['withheld'] == 3
    assert [row['username'] for row in data['invitations']] == ['Old typed', 'Typed name']
    assert 'joined' not in response.get_data(as_text=True)

    full = _roster(app, conversation, organizer).get_json()['data']
    assert full['withheld'] == 0
    assert {row['username']: row['addedAutomatically'] for row in full['invitations']} == {
        'Adam joined': True, 'Migrated joined': True, 'Old typed': False,
        'Typed name': False, 'Zoe joined': True,
    }
    ids = {row['username']: row['id'] for row in full['invitations']}
    assert ids['Adam joined'] < ids['Zoe joined']


def test_the_logs_name_nobody_who_was_invited_automatically(
    change, app, admin_client, conversation, caplog,
):
    moderator = _staff(conversation, 50, 'moderator')
    organizer = _staff(conversation, 51, 'organizer')
    _join(conversation, _person(1, 'Zoe joined'))
    withdrawn = _join(conversation, _person(2, 'Adam joined'))
    # Cannot be invited: the name is another account's. That is logged, by id.
    _join(conversation, _person(3, 'Reused joined'))
    db.session.add(ConversationInvite(conversation_id=conversation.id, mw_user_id=99,
                                      mw_username='Reused joined'))
    db.session.commit()
    change(INVITED)
    _withdraw(admin_client, conversation, withdrawn)

    def read(viewer, path):
        client = app.test_client()
        login(client, viewer.mw_username)
        g.pop('participant', None)  # as in _enter
        return client.get(path)

    audit_path = f'/api/v1/admin/conversations/{conversation.id}/audit'
    assert read(moderator, audit_path).status_code == 403
    audit = read(organizer, audit_path)
    log = read(moderator, f'/api/v1/conversations/{conversation.slug}/moderation-log')

    assert audit.status_code == log.status_code == 200
    assert 'conversation.settings.update' in audit.get_data(as_text=True)
    for text in (audit.get_data(as_text=True), log.get_data(as_text=True),
                 ' '.join(record.getMessage() for record in caplog.records),
                 str([event.detail for event in AuditEvent.query])):
        assert ' joined' not in text


# ── Withdrawn access stays withdrawn ─────────────────────────────────────────


@pytest.mark.parametrize('start', [INVITED, VOUCHER], ids=['list', 'code'])
@pytest.mark.parametrize('then', [
    [OPEN, INVITED], [OPEN, VOUCHER], [OPEN, INVITED, OPEN, VOUCHER], [WIKI, INVITED],
    [WIKI, OPEN, INVITED],
], ids=['open-list', 'open-code', 'open-twice', 'wiki-list', 'wiki-open-list'])
def test_a_withdrawn_person_does_not_come_back(
    change, admin_client, conversation, start, then,
):
    withdrawn, kept = (_join(conversation, _person(n)) for n in (1, 2))
    change(start)
    _withdraw(admin_client, conversation, withdrawn)
    assert _allowed(conversation, withdrawn) is False
    assert _allowed(conversation, kept) is True

    for answer in then:
        change(answer)

    assert _allowed(conversation, withdrawn) is False
    assert _allowed(conversation, kept) is True


def test_who_joined_while_it_was_open_keeps_access(change, admin_client, conversation):
    withdrawn = _join(conversation, _person(1))
    change(INVITED)
    _withdraw(admin_client, conversation, withdrawn)
    change(OPEN)
    assert _allowed(conversation, withdrawn) is True
    newcomer = _join(conversation, _person(2))

    change(INVITED)

    assert _allowed(conversation, newcomer) is True
    assert _allowed(conversation, withdrawn) is False


def test_an_invitation_removed_while_open_is_not_added_again(
    change, admin_client, conversation,
):
    person = _invite(conversation, _join(conversation, _person(1)))
    _set(conversation, gating_type='invite_only')
    change(OPEN)
    _withdraw(admin_client, conversation, person)

    change(INVITED)

    assert _allowed(conversation, person) is False


def test_a_person_the_new_policy_admits_counts_as_having_access(
    change, admin_client, conversation,
):
    """Refused under the first policy, admitted by the second: access at the third change."""
    _set(conversation, gating_type='wiki_based', policy=POLICY)
    person = _join(conversation, _person(1))
    _verdict(person, 'not_eligible')
    _verdict(person, 'eligible', OTHER_POLICY)
    change(WIKI, eligibilityEventId=OTHER_POLICY)

    change(INVITED)

    assert _allowed(conversation, person) is True


# ── An invitation under access codes ─────────────────────────────────────────


def test_an_invitation_counts_under_access_codes_only_for_who_joined(
    change, conversation,
):
    _set(conversation, gating_type='invite_only')
    joined = _invite(conversation, _join(conversation, _person(1)))
    not_joined = _invite(conversation, _person(2))
    assert _allowed(conversation, not_joined) is True

    change(VOUCHER)

    assert _allowed(conversation, joined) is True
    decision = check_access(conversation, not_joined)
    assert (decision.allowed, decision.reason) == (False, 'access-voucher-needed')


def test_an_invitee_who_has_not_joined_cannot_join_under_access_codes(
    change, app, conversation,
):
    _set(conversation, gating_type='invite_only')
    person = _invite(conversation, _person(2))
    change(VOUCHER)
    client = app.test_client()
    login(client, person.mw_username)
    g.pop('participant', None)  # as in _enter

    response = client.get('/api/v1/conversations/test-conv/about')

    assert response.status_code == 403


# ── Access-code accounts ─────────────────────────────────────────────────────


@pytest.mark.parametrize('answer', [OPEN, INVITED, WIKI], ids=['open', 'list', 'wiki'])
def test_who_joined_with_a_code_keeps_access_until_it_is_withdrawn(
    change, conversation, answer,
):
    _set(conversation, gating_type='voucher')
    person, code = _code_account(conversation)

    change(answer)

    assert ConversationInvite.query.count() == 0
    assert _allowed(conversation, person) is True

    revoke_voucher(code)
    db.session.commit()

    decision = check_access(conversation, person)
    assert (decision.allowed, decision.viewer, decision.reason) == (
        False, 'access_lost', 'access-voucher-revoked')


@pytest.mark.parametrize('answer', [INVITED, WIKI], ids=['list', 'wiki'])
def test_a_code_account_that_never_joined_is_new(change, conversation, answer):
    _set(conversation, gating_type='voucher')
    person, _code = _code_account(conversation, joined=False)

    change(answer)

    assert _allowed(conversation, person) is False


def _enter(app, code=CODE):
    g.pop('participant', None)  # the test's app context outlives the admin's request
    return app.test_client().post('/api/v1/conversations/test-conv/access-code',
                                  json={'code': code})


@pytest.mark.parametrize('answer', [OPEN, INVITED, WIKI], ids=['open', 'list', 'wiki'])
def test_a_code_signs_its_holder_back_in_after_the_change(
    change, app, conversation, answer,
):
    _set(conversation, gating_type='voucher')
    _person_, code = _code_account(conversation)
    unused = VoucherCode(batch_id=code.batch_id,
                         code_hmac=voucher_code_hmac('UNVSED234567', conversation.id))
    db.session.add(unused)
    db.session.commit()
    change(answer)

    assert app.test_client().get(f'/c/test-conv?v={CODE}').headers['Location'].startswith(
        '/c/test-conv/v')
    assert _enter(app).status_code == 200
    # A code nobody joined with no longer lets anyone in.
    assert _enter(app, 'UNVSED234567').get_json()['error']['code'] == 'access_code_invalid'
    assert unused.status == 'unused'


def test_a_withdrawn_code_does_not_sign_in_after_the_change(change, app, conversation):
    _set(conversation, gating_type='voucher')
    _person_, code = _code_account(conversation)
    revoke_voucher(code)
    change(OPEN)

    assert _enter(app).status_code == 404


# ── Practice stays outside ───────────────────────────────────────────────────


def test_leaving_practice_invites_nobody(change, conversation):
    conversation.access_policy = 'demo'
    db.session.commit()
    guest = _join(conversation, _person(1))

    change(INVITED, accessPolicy='invite_only')

    assert ConversationInvite.query.count() == 0
    assert _allowed(conversation, guest) is False
