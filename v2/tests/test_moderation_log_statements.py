"""Statement decisions in the public moderation log (#549 part a).

Who wrote a statement is never shown. A moderator's decision is listed with the moderator
and the statement's number; its text is shown to the consultation's staff for every
statement and to everyone else only while the statement is approved (owner, B10-3).
"""

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest

from db import AdminRole, AuditEvent, Participant, Participation, db
from tests.conftest import _xid, login

LOG = '/api/v1/conversations/test-conv/moderation-log'
ABOUT = '/api/v1/conversations/test-conv/about'

# (pending, approved, hidden) as the voting service returns them.
BUCKETS = (
    [{'tid': 3, 'txt': 'Still waiting.'}],
    [{'tid': 1, 'txt': 'An approved claim.'}],
    [{'tid': 2, 'txt': 'A rejected claim.'}],
)


@pytest.fixture
def author(app):
    p = Participant(mw_user_id=77777, mw_username='StatementAuthor', xid=_xid(77777))
    db.session.add(p)
    db.session.commit()
    return p


@pytest.fixture
def moderator(app, conversation):
    p = Participant(mw_user_id=66666, mw_username='ModeratorMia', xid=_xid(66666))
    db.session.add(p)
    db.session.flush()
    db.session.add(AdminRole(participant_id=p.id, conversation_id=conversation.id,
                             role='moderator'))
    db.session.commit()
    return p


def _event(conversation, operation, *, actor=None, target=None, **detail):
    db.session.add(AuditEvent(
        conversation_id=conversation.id, operation=operation,
        actor_participant_id=actor.id if actor else None,
        target_type='statement' if target is not None else None,
        target_id=None if target is None else str(target), detail=detail,
    ))
    db.session.commit()


def _join(participant, conversation):
    db.session.add(Participation(conversation_id=conversation.id,
                                 participant_id=participant.id, pseudonym='steady-otter'))
    db.session.commit()


def _stats_db(buckets):
    # Readers' texts come from the stats database only (see the fallback test below).
    server = MagicMock()
    server.get_statements.return_value = buckets
    return server


def _read(client, buckets=BUCKETS):
    with patch('app._load_statement_buckets', return_value=buckets) as read, \
            patch('app._polis_server_client', return_value=_stats_db(buckets)):
        response = client.get(LOG)
    assert response.status_code == 200
    return response.get_json()['data']['events'], read


def test_a_statement_s_author_is_never_named_by_the_log(
    client, conversation, participant, author,
):
    # The decision taken at creation is stored with the author as the acting account.
    _event(conversation, 'statement.creation_moderation', actor=author, target=1,
           decision=1, policy='auto_approve')
    _join(participant, conversation)
    login(client, participant.mw_username)

    events, _ = _read(client)

    assert events == []
    assert 'StatementAuthor' not in client.get(LOG).get_data(as_text=True)


def test_a_moderator_s_decision_is_listed_with_the_moderator_and_the_number(
    client, conversation, participant, moderator,
):
    _event(conversation, 'statement.moderate', actor=moderator, target=2, decision=-1)
    _join(participant, conversation)
    login(client, participant.mw_username)

    events, _ = _read(client)

    assert len(events) == 1
    row = events[0]
    assert row['action'] == 'StatementRejected'
    assert row['statementId'] == 2
    assert row['actor'] == 'ModeratorMia'
    # No participant on a statement row.
    assert row['pseudonym'] is None
    assert row['statementCount'] is None


def test_a_setting_change_that_approved_waiting_statements_is_one_line(
    client, conversation, participant, moderator,
):
    for tid in (4, 5, 6):
        _event(conversation, 'statement.moderation.baseline', actor=moderator, target=tid,
               decision=1)
    _event(conversation, 'statement.moderation_policy.set', actor=moderator,
           policy='auto_approve', reconciled_statements=3)
    # A change that approved nothing is not a decision on any statement.
    _event(conversation, 'statement.moderation_policy.set', actor=moderator,
           policy='moderate', reconciled_statements=0)
    _join(participant, conversation)
    login(client, participant.mw_username)

    events, read = _read(client)

    assert [(row['action'], row['statementCount']) for row in events] == [
        ('StatementsApprovedBySetting', 3),
    ]
    # No statement decision listed, so the voting service is not asked for texts.
    read.assert_not_called()


def test_a_reader_who_is_not_staff_sees_text_only_for_an_approved_statement(
    client, conversation, participant, moderator,
):
    for tid, decision in ((1, 1), (2, -1), (3, 0)):
        _event(conversation, 'statement.moderate', actor=moderator, target=tid,
               decision=decision)
    _join(participant, conversation)
    login(client, participant.mw_username)

    events, _ = _read(client)

    texts = {row['statementId']: row['statementText'] for row in events}
    assert texts == {1: 'An approved claim.', 2: None, 3: None}
    assert 'A rejected claim.' not in client.get(LOG).get_data(as_text=True)


def test_conflicting_moderation_hides_text_including_corrections(
    auth_client, conversation, participant, moderator,
):
    _join(participant, conversation)
    _event(conversation, 'statement.moderate', actor=moderator, target=1, decision=1)
    _event(conversation, 'featured.correct', actor=moderator, target=1, statement_id=1)
    for buckets in ((BUCKETS[1], BUCKETS[1], []), ([], BUCKETS[1], BUCKETS[1])):
        events, _ = _read(auth_client, buckets)
        assert [row['statementId'] for row in events] == [1, 1]
        assert all(row['statementText'] is None for row in events)


def test_a_reader_gets_no_text_from_the_fallback_that_lists_everything_as_approved(
    client, conversation, participant, moderator,
):
    # Without the stats database, Particiapi answers with every statement as approved,
    # waiting and rejected ones included; a reader must not see those texts.
    for tid, decision in ((1, 1), (2, -1), (3, 0)):
        _event(conversation, 'statement.moderate', actor=moderator, target=tid,
               decision=decision)
    _join(participant, conversation)
    login(client, participant.mw_username)
    everything = ([], [statement for bucket in BUCKETS for statement in bucket], [])

    with patch('app._polis_server_client', return_value=_stats_db(None)), \
            patch('app.PolisParticipantClient.get_statements', return_value=everything):
        response = client.get(LOG)

    assert response.status_code == 200
    events = response.get_json()['data']['events']
    assert {row['statementId']: row['statementText'] for row in events} == {
        1: None, 2: None, 3: None,
    }


def test_staff_see_the_text_of_every_statement(client, conversation, moderator):
    for tid, decision in ((1, 1), (2, -1), (3, 0)):
        _event(conversation, 'statement.moderate', actor=moderator, target=tid,
               decision=decision)
    login(client, moderator.mw_username)

    events, _ = _read(client)

    assert {row['statementId']: row['statementText'] for row in events} == {
        1: 'An approved claim.', 2: 'A rejected claim.', 3: 'Still waiting.',
    }


def test_a_statement_with_an_empty_text_has_no_text_rather_than_an_empty_one(
    client, conversation, moderator,
):
    # The page explains a missing text but would show '' as a blank cell, so an empty text
    # from the voting service must reach the client as null, whichever field it came in.
    for tid in (1, 2):
        _event(conversation, 'statement.moderate', actor=moderator, target=tid, decision=1)
    login(client, moderator.mw_username)

    events, _ = _read(client, buckets=([], [{'tid': 1, 'txt': ''}, {'tid': 2, 'text': ''}], []))

    assert {row['statementId']: row['statementText'] for row in events} == {1: None, 2: None}


def test_a_site_admin_without_a_role_here_gets_the_reader_view(
    app, conversation, participant, admin_participant, moderator,
):
    # Staff means a role on THIS consultation (owner Q110).
    _event(conversation, 'statement.moderate', actor=moderator, target=2, decision=-1)
    _join(admin_participant, conversation)
    browser = app.test_client()
    login(browser, admin_participant.mw_username)

    events, _ = _read(browser)

    assert events[0]['statementText'] is None


def test_the_log_still_opens_when_the_voting_service_cannot_be_read(
    client, conversation, participant, moderator,
):
    _event(conversation, 'statement.moderate', actor=moderator, target=1, decision=1)
    _join(participant, conversation)
    login(client, participant.mw_username)

    events, _ = _read(client, buckets=None)

    assert [(row['statementId'], row['statementText']) for row in events] == [(1, None)]


def test_after_close_statement_rows_carry_no_time_and_the_order_stays(
    client, conversation, moderator,
):
    _event(conversation, 'statement.moderate', actor=moderator, target=1, decision=1)
    _event(conversation, 'statement.moderate', actor=moderator, target=2, decision=-1)
    conversation.closed_at = datetime.now(timezone.utc)
    conversation.active = False
    db.session.commit()

    events, _ = _read(client)

    assert [row['statementId'] for row in events] == [2, 1]
    assert all(row['occurredAt'] is None for row in events)
    assert [row['statementText'] for row in events] == [None, 'An approved claim.']


def test_the_count_on_about_is_the_number_of_listed_rows(
    client, conversation, participant, moderator, author,
):
    _event(conversation, 'participant.ban', actor=moderator, target=None)
    _event(conversation, 'statement.moderate', actor=moderator, target=1, decision=1)
    _event(conversation, 'statement.creation_moderation', actor=author, target=1, decision=1)
    _event(conversation, 'statement.moderation.baseline', actor=moderator, target=7, decision=1)
    _event(conversation, 'statement.moderation_policy.set', actor=moderator,
           policy='auto_approve', reconciled_statements=1)
    _event(conversation, 'statement.moderation_policy.set', actor=moderator,
           policy='moderate', reconciled_statements=0)
    _join(participant, conversation)
    login(client, participant.mw_username)

    events, _ = _read(client)
    with (
        patch('app._load_statement_buckets', return_value=BUCKETS),
        patch('app.PolisServerClient.get_polis_stats', return_value={'n_participants': 2}),
    ):
        about = client.get(ABOUT).get_json()['data']

    assert len(events) == 3
    assert about['moderation']['eventCount'] == 3


def test_argument_decisions_show_only_current_visible_text(client, conversation, moderator):
    from db import Argument, FeaturedStatement

    def add_argument(tid, hidden=False):
        selection = FeaturedStatement(
            conversation_id=conversation.id, polis_statement_id=tid, confirmed_by_admin=True,
        )
        argument = Argument(featured_statement=selection, hidden=hidden, side='pro',
                            body=f'Argument body {tid}', proposer_pseudonym='private-author')
        db.session.add(argument)
        db.session.flush()
        db.session.add(AuditEvent(
            operation='argument.moderate', conversation_id=conversation.id,
            actor_participant_id=moderator.id, target_type='argument', target_id=str(argument.id),
            detail={'hidden': hidden, 'summary': 'private note'},
        ))
        return argument

    shown = add_argument(1)
    add_argument(2)  # Its parent was rejected.
    add_argument(3, hidden=True)
    db.session.add(AuditEvent(
        operation='argument.delete', conversation_id=conversation.id,
        actor_participant_id=moderator.id, target_type='argument', target_id='999',
    ))
    conversation.active = False
    conversation.closed_at = datetime.now(timezone.utc)
    db.session.commit()

    events, _ = _read(client)
    assert [(row['action'], row['argumentText']) for row in events] == [
        ('ArgumentDeleted', None), ('ArgumentHidden', None),
        ('ArgumentRestored', None), ('ArgumentRestored', 'Argument body 1'),
    ]
    assert events[-1]['argumentId'] == shown.id
    assert all(row['actor'] == 'ModeratorMia' and row['occurredAt'] is None for row in events)
    assert 'private' not in str(events)

    # A later hide also suppresses the wording in every earlier row.
    shown.hidden = True
    db.session.commit()
    assert all(row['argumentText'] is None for row in _read(client)[0])
    shown.hidden = False
    conversation.phase6_polis_conversation_id = 'second'
    shown.featured_statement.phase6_polis_statement_id = 2
    db.session.commit()
    assert all(row['argumentText'] is None for row in _read(client)[0])
    assert all(row['argumentText'] is None for row in _read(client, buckets=None)[0])
