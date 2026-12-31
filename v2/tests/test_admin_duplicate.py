"""Duplicating a consultation (#408): what a copy takes, what it never takes, and who may."""

from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from db import (
    AdminRole, AuditEvent, Conversation, ConversationInvite, CopiedStatement, FeaturedStatement,
    Participant, Participation, db,
)
from app import _PHASE_FLAGS
from polis_admin import PolisServerError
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


def _body(source_id, *, seeds='none', roles=False, **overrides):
    body = {
        'slug': 'the-copy', 'title': 'The copy', 'introMarkdown': 'Intro',
        'homeWiki': 'metawiki', 'homeLanguage': 'nl',
        'outroMarkdown': 'Outro', 'accessPolicy': 'invite_only', 'phaseRoute': 'default_7',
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
    with patch('app.PolisServerClient.get_statements') as read_seeds, \
            patch('app.PolisServerClient.add_seeds_each') as add_seeds:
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
    # No statements chosen and Roles unticked: nothing read, nothing sent, only the
    # duplicator's role, no provenance.
    read_seeds.assert_not_called()
    add_seeds.assert_not_called()
    assert [(row.participant_id, row.role) for row in
            AdminRole.query.filter_by(conversation_id=copy.id)] == [
        (admin_participant.id, 'organizer')]
    assert CopiedStatement.query.count() == 0
    data = response.get_json()['data']['duplicate']
    assert data == {'sourceId': source.id, 'seedStatements': None}
    # The source is unchanged and the audit log names it.
    assert source.active and Participation.query.filter_by(conversation_id=source.id).count() == 1
    create = AuditEvent.query.filter_by(operation='conversation.create', conversation_id=copy.id).one()
    assert create.detail['duplicate_of'] == source.id
    assert AuditEvent.query.filter_by(operation='conversation.duplicate').one().target_id == str(source.id)


# The source's statements as Polis lists them: (pending, approved, hidden). Seeds are the
# organizers'; the others participants wrote. 8 and 9 are meta statements.
_BUCKETS = (
    [{'tid': 1, 'txt': 'Pending seed', 'is_seed': True},
     {'tid': 5, 'txt': 'Pending participant', 'is_seed': False},
     {'tid': 8, 'txt': 'Pending meta', 'is_seed': True, 'is_meta': True}],
    [{'tid': 2, 'txt': 'Approved seed &amp; more', 'is_seed': True},
     {'tid': 3, 'txt': 'A participant wrote this', 'is_seed': False},
     {'tid': 7, 'txt': 'Featured participant', 'is_seed': False},
     {'tid': 9, 'txt': 'Approved meta', 'is_seed': True, 'is_meta': True}],
    [{'tid': 4, 'txt': 'Hidden seed', 'is_seed': True},
     {'tid': 6, 'txt': 'Hidden participant', 'is_seed': False}],
)
_TEXT = {row['tid']: row['txt'].replace('&amp;', '&') for bucket in _BUCKETS for row in bucket}
_HIDDEN = {row['tid'] for row in _BUCKETS[2]}
_BY_PARTICIPANT = {row['tid'] for bucket in _BUCKETS for row in bucket if not row['is_seed']}

# What each choice copies, by source tid, in the order sent. Featured: the source has 7
# (approved), 5 (pending) and 4 and 6 (hidden) featured; only approved ones are copied.
# Meta statements only when approved.
_EXPECTED = {
    'seeds': [2, 9, 1],
    'approved': [2, 3, 7, 9],
    'featured': [7],
}


def _created(_polis_id, texts, metas=None):
    return [(True, 100 + index, None, True) for index, _text in enumerate(texts)]


@pytest.mark.parametrize('choice', sorted(_EXPECTED))
def test_each_choice_copies_its_statements_with_their_provenance(
    admin_client, source, choice, caplog,
):
    db.session.add_all([
        FeaturedStatement(conversation_id=source.id, polis_statement_id=4),
        FeaturedStatement(conversation_id=source.id, polis_statement_id=6),
        FeaturedStatement(conversation_id=source.id, polis_statement_id=5),
    ])
    db.session.commit()
    before = _source_state(source)
    source_featured = sorted(row.polis_statement_id for row in
                             FeaturedStatement.query.filter_by(conversation_id=source.id))
    expected = _EXPECTED[choice]

    caplog.set_level('DEBUG')
    with patch('app.PolisServerClient.get_statements', return_value=_BUCKETS), \
            patch('app.PolisServerClient.add_seeds_each', side_effect=_created) as add_seeds:
        response = admin_client.post(
            '/api/v1/admin/conversations', json=_body(source.id, seeds=choice),
        )

    assert response.status_code == 201, response.get_json()
    copy = _copy()
    # What is copied: exactly the chosen statements, each once, posted on the copy.
    add_seeds.assert_called_once_with(
        'copy1234567', [_TEXT[tid] for tid in expected],
        metas=[tid in {8, 9} for tid in expected])
    assert not _HIDDEN & set(expected)
    assert response.get_json()['data']['duplicate']['seedStatements'] == {
        'copied': len(expected), 'failed': 0}
    # Provenance: one row per copied statement, ids only.
    rows = CopiedStatement.query.filter_by(conversation_id=copy.id).order_by(
        CopiedStatement.polis_statement_id).all()
    assert [(row.source_conversation_id, row.source_statement_id, row.polis_statement_id,
             row.by_participant) for row in rows] == [
        (source.id, tid, 100 + index, tid in _BY_PARTICIPANT)
        for index, tid in enumerate(expected)]
    # The audit row counts per kind.
    detail = AuditEvent.query.filter_by(operation='conversation.duplicate').one().detail
    assert detail['statements'] == choice
    assert detail['statements_copied'] == len(expected)
    assert detail['statements_copied_participant'] == len(_BY_PARTICIPANT & set(expected))
    assert detail['statements_copied_seed'] == len(set(expected) - _BY_PARTICIPANT)
    assert detail['statements_copied_meta'] == len({8, 9} & set(expected))
    assert detail['statements_failed'] == 0 and detail['statements_unapproved'] == 0
    # Statement text is in no log line and no audit row.
    audit_details = repr([row.detail for row in AuditEvent.query.all()])
    for text in _TEXT.values():
        assert text not in caplog.text and text not in audit_details
    # The source is unchanged and holds no provenance of its own.
    assert _source_state(source) == before
    assert sorted(row.polis_statement_id for row in FeaturedStatement.query.filter_by(
        conversation_id=source.id)) == source_featured
    assert FeaturedStatement.query.filter_by(conversation_id=copy.id).count() == 0
    assert CopiedStatement.query.filter_by(conversation_id=source.id).count() == 0


def test_a_statement_polis_refuses_is_counted_and_has_no_provenance(admin_client, source):
    def first_refused(_polis_id, texts, metas=None):
        return [(False, None, None, False)] + [
            (True, 200 + index, None, True) for index in range(len(texts) - 1)]

    with patch('app.PolisServerClient.get_statements', return_value=_BUCKETS), \
            patch('app.PolisServerClient.add_seeds_each', side_effect=first_refused):
        response = admin_client.post(
            '/api/v1/admin/conversations', json=_body(source.id, seeds='approved'),
        )

    assert response.status_code == 201
    assert response.get_json()['data']['duplicate']['seedStatements'] == {
        'copied': 3, 'failed': 1}
    assert sorted(row.source_statement_id for row in CopiedStatement.query) == [3, 7, 9]


def test_statements_are_read_only_from_the_voting_database(admin_client, source):
    """Without the voting service's database, the Particiapi list (no moderation: a
    rejected statement shows as approved) is not used: nothing is created (503)."""
    particiapi = ([], [{'tid': 4, 'txt': 'Rejected by moderators'},
                       {'tid': 3, 'txt': 'Fine statement'}], [])
    with patch('app.PolisServerClient.get_statements', return_value=None), \
            patch('app.PolisParticipantClient.get_statements', return_value=particiapi), \
            patch('app.PolisServerClient.add_seeds_each') as add_seeds:
        response = admin_client.post(
            '/api/v1/admin/conversations', json=_body(source.id, seeds='approved'),
        )

    assert response.status_code == 503
    assert response.get_json()['error']['code'] == 'seed_statements_unavailable'
    add_seeds.assert_not_called()
    assert _copy() is None


def test_a_meta_statement_stays_meta_in_the_copy(admin_client, source):
    """The approval write of each copied statement carries its meta mark."""
    tid_of = {text: tid for tid, text in _TEXT.items()}
    approvals = {}

    def put(_sess, _headers, _conversation, tid, **flags):
        approvals[tid - 1000] = flags['is_meta']

    with patch('app.PolisServerClient.get_statements', return_value=_BUCKETS), \
            patch('polis_admin.PolisServerClient._login', return_value=(None, {})), \
            patch('polis_admin.PolisServerClient._post_seed',
                  side_effect=lambda _sess, _headers, _conv, text: 1000 + tid_of[text]), \
            patch('polis_admin.PolisServerClient._put_statement_with', side_effect=put):
        response = admin_client.post(
            '/api/v1/admin/conversations', json=_body(source.id, seeds='approved'),
        )

    assert response.status_code == 201
    assert approvals == {2: False, 3: False, 7: False, 9: True}
    detail = AuditEvent.query.filter_by(operation='conversation.duplicate').one().detail
    assert detail['statements_copied_meta'] == 1


def test_a_statement_created_but_not_approved_counts_as_failed(admin_client, source):
    def second_unapproved(_polis_id, texts, metas=None):
        return [(True, 300 + index, None, index != 1) for index in range(len(texts))]

    with patch('app.PolisServerClient.get_statements', return_value=_BUCKETS), \
            patch('app.PolisServerClient.add_seeds_each', side_effect=second_unapproved):
        response = admin_client.post(
            '/api/v1/admin/conversations', json=_body(source.id, seeds='approved'),
        )

    assert response.get_json()['data']['duplicate']['seedStatements'] == {
        'copied': 3, 'failed': 1}
    # It exists in the copy (pending), so its provenance is kept.
    assert sorted(row.source_statement_id for row in CopiedStatement.query) == [2, 3, 7, 9]
    detail = AuditEvent.query.filter_by(operation='conversation.duplicate').one().detail
    assert detail['statements_copied'] == 3 and detail['statements_unapproved'] == 1


@pytest.mark.parametrize('error', [RuntimeError('boom'), PolisServerError('login down')])
def test_copying_stopped_halfway_keeps_what_was_made_and_the_audit_row(
    admin_client, source, error,
):
    def one_then_error(_polis_id, texts, metas=None):
        if isinstance(error, PolisServerError):
            raise error  # a login failure: nothing was made
        yield (True, 400, None, True)
        raise error

    with patch('app.PolisServerClient.get_statements', return_value=_BUCKETS), \
            patch('app.PolisServerClient.add_seeds_each', side_effect=one_then_error):
        response = admin_client.post(
            '/api/v1/admin/conversations', json=_body(source.id, seeds='approved'),
        )

    assert response.status_code == 201
    made = 0 if isinstance(error, PolisServerError) else 1
    assert response.get_json()['data']['duplicate']['seedStatements'] == {
        'copied': made, 'failed': 4 - made}
    assert CopiedStatement.query.count() == made
    detail = AuditEvent.query.filter_by(operation='conversation.duplicate').one().detail
    assert detail['statements_copied'] == made and detail['statements_failed'] == 4 - made


@pytest.mark.parametrize('value', [True, False, 'all', None])
def test_an_unknown_statement_choice_is_refused(admin_client, source, value):
    response = admin_client.post(
        '/api/v1/admin/conversations', json=_body(source.id, seeds=value),
    )

    assert response.status_code == 400
    assert _copy() is None


def test_unreadable_seed_statements_create_nothing(admin_client, source):
    with patch('app.PolisServerClient.get_statements', return_value=None):
        response = admin_client.post(
            '/api/v1/admin/conversations', json=_body(source.id, seeds='seeds'),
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


def test_a_copy_of_an_auto_approving_consultation_hides_waiting_statements(
    app, admin_client, source,
):
    """Proto approves each statement itself, so Polis must hide the waiting ones (strict)."""
    app.config.update({
        'POLIS_SERVER_URL': 'http://polis.test', 'POLIS_ADMIN_EMAIL': 'admin@example.org',
        'POLIS_ADMIN_PASSWORD': 'test-password',
    })
    with patch('app.PolisServerClient.create_conversation', return_value='copy1234567') as create:
        response = admin_client.post(
            '/api/v1/admin/conversations', json=_body(source.id, polisId=None))

    assert response.status_code == 201
    create.assert_called_once_with('The copy', strict_moderation=True)
    assert _copy().statement_moderation_policy == 'auto_approve'
