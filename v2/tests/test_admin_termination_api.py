"""Admin termination inspection and deletion contract tests."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy.exc import SQLAlchemyError

from db import AdminRole, AuditEvent, Conversation, db
from services.admin_termination import DeletionOutcomeUnknown, delete_empty_conversation
from tests.conftest import login


def test_termination_contract_recommends_archive_when_votes_exist(
    admin_client, conversation,
):
    server = MagicMock()
    server.get_valid_vote_count.return_value = 3
    with patch('app._polis_server_client', return_value=server):
        response = admin_client.get(
            f'/api/v1/admin/conversations/{conversation.id}/termination',
        )

    assert response.status_code == 200
    assert response.get_json()['data']['deletion'] == {
        'state': 'blocked_by_votes',
        'validVoteCount': 3,
        'reason': 'Conversations with votes are retained; archive it instead.',
    }
    assert conversation.polis_id not in response.text


def test_delete_api_rechecks_then_hides_and_deletes_empty_conversation(
    admin_client, conversation,
):
    conversation_id = conversation.id
    polis_id = conversation.polis_id
    server = MagicMock()
    server.get_valid_vote_count.return_value = 0
    with patch('app._polis_server_client', return_value=server):
        response = admin_client.delete(
            f'/api/v1/admin/conversations/{conversation_id}',
        )

    assert response.status_code == 200
    assert response.get_json()['data'] == {
        'conversationId': conversation_id,
        'deleted': True,
        'links': {'admin': '/site-admin'},
    }
    assert db.session.get(Conversation, conversation_id) is None
    # Pin the argument, not just the call: hiding *a* conversation upstream is not
    # the contract, hiding *this* one is. An unpinned assert_called_once() passes
    # just as happily when the wrong Polis conversation is taken down.
    server.close_and_hide_conversation.assert_called_once_with(polis_id)
    event = AuditEvent.query.filter_by(operation='conversation.delete').one()
    assert event.conversation_id is None
    assert event.target_id == str(conversation_id)
    assert event.detail['valid_vote_count'] == 0


def test_delete_api_blocks_votes_and_verification_failure(
    admin_client, conversation,
):
    endpoint = f'/api/v1/admin/conversations/{conversation.id}'
    server = MagicMock()
    server.get_valid_vote_count.return_value = 2
    with patch('app._polis_server_client', return_value=server):
        blocked = admin_client.delete(endpoint)
    server.get_valid_vote_count.return_value = None
    with patch('app._polis_server_client', return_value=server):
        unavailable = admin_client.delete(endpoint)

    assert blocked.status_code == 409
    assert blocked.get_json()['error']['details'] == {'validVoteCount': 2}
    assert unavailable.status_code == 503
    assert db.session.get(Conversation, conversation.id) is not None
    server.close_and_hide_conversation.assert_not_called()


def test_delete_api_preserves_local_record_when_upstream_hide_fails(
    admin_client, conversation,
):
    endpoint = f'/api/v1/admin/conversations/{conversation.id}'
    server = MagicMock()
    server.get_valid_vote_count.return_value = 0
    from polis_admin import PolisServerError
    server.close_and_hide_conversation.side_effect = PolisServerError('offline')

    with patch('app._polis_server_client', return_value=server):
        response = admin_client.delete(endpoint)

    assert response.status_code == 502
    assert response.get_json()['error']['code'] == 'upstream_unavailable'
    assert db.session.get(Conversation, conversation.id) is not None


def test_scoped_organizer_cannot_inspect_or_delete_conversation(
    client, conversation, participant,
):
    db.session.add(AdminRole(
        participant_id=participant.id,
        conversation_id=conversation.id,
        role='organizer',
    ))
    db.session.commit()
    login(client, 'testuser')
    termination = (
        f'/api/v1/admin/conversations/{conversation.id}/termination'
    )

    assert client.get(termination).status_code == 403
    assert client.delete(
        f'/api/v1/admin/conversations/{conversation.id}',
    ).status_code == 403


def test_deletion_reports_unknown_outcome_after_upstream_hide_and_commit_failure():
    conversation = SimpleNamespace(id=17, slug='empty', polis_id='polis-17')
    session = MagicMock()
    session.commit.side_effect = SQLAlchemyError('database offline')
    hide_upstream = MagicMock()
    delete_local = MagicMock()
    audit_deleted = MagicMock()

    with pytest.raises(DeletionOutcomeUnknown):
        delete_empty_conversation(
            conversation=conversation,
            valid_vote_count=0,
            hide_upstream=hide_upstream,
            delete_local=delete_local,
            session=session,
            audit_deleted=audit_deleted,
            upstream_errors=(RuntimeError,),
        )

    hide_upstream.assert_called_once_with('polis-17')
    delete_local.assert_called_once_with(conversation)
    session.rollback.assert_called_once_with()
    audit_deleted.assert_not_called()


def test_deletion_reports_unknown_outcome_when_local_delete_cannot_be_staged():
    conversation = SimpleNamespace(id=18, slug='empty', polis_id='polis-18')
    session = MagicMock()
    delete_local = MagicMock(side_effect=SQLAlchemyError('constraint failure'))

    with pytest.raises(DeletionOutcomeUnknown):
        delete_empty_conversation(
            conversation=conversation,
            valid_vote_count=0,
            hide_upstream=MagicMock(),
            delete_local=delete_local,
            session=session,
            audit_deleted=MagicMock(),
            upstream_errors=(RuntimeError,),
        )

    session.commit.assert_not_called()
    session.rollback.assert_called_once_with()


def test_deletion_clears_grants_and_pdf_bytes_before_ids_can_be_reused(
        admin_client, conversation, participant):
    from db import (FeaturedStatement, Participation, PublishedReport, PublishedReportPDF,
                    RecognitionLink, StatementPassSignal)

    other = Conversation(slug='other', polis_id='second', title='Other')
    for conv in (conversation, other):
        part = Participation(conversation=conv, participant=participant, pseudonym='alias-' + conv.slug)
        selection = FeaturedStatement(conversation=conv, polis_statement_id=0)
        db.session.add_all([part, selection])
        db.session.flush()
        report = PublishedReport(conversation_id=conv.id, full_payload={}, public_payload={})
        db.session.add(report)
        db.session.flush()
        db.session.add_all([
            RecognitionLink(participation_id=part.id, selection_id=selection.id,
                            token=conv.slug, preview='test'),
            PublishedReportPDF(report_id=report.id, content=conv.slug.encode()),
            StatementPassSignal(conversation_id=conv.id, participant_id=participant.id,
                                statement_id=0, reason='unsure'),
        ])
    db.session.commit()
    server = MagicMock()
    server.get_valid_vote_count.return_value = 0
    with patch('app._polis_server_client', return_value=server):
        response = admin_client.delete(f'/api/v1/admin/conversations/{conversation.id}')
    assert response.status_code == 200
    assert RecognitionLink.query.one().token == 'other'
    assert PublishedReportPDF.query.one().content == b'other'
    assert StatementPassSignal.query.one().conversation_id == other.id


def _informed_consultation(conversation, participant=None, informed='informed-round'):
    """An empty Explore round (only the seeds' automatic passes) and an informed round."""
    from db import Argument, ArgumentVote, FeaturedStatement

    conversation.phase6_polis_conversation_id = informed
    if participant is not None:
        selection = FeaturedStatement(conversation_id=conversation.id, polis_statement_id=0)
        argument = Argument(featured_statement=selection, side='pro', body='A reason')
        db.session.add(argument)
        db.session.flush()
        db.session.add(ArgumentVote(argument_id=argument.id, participant_id=participant.id))
    db.session.commit()


@pytest.mark.parametrize('counts, with_arguments, state, total', [
    ({'informed-round': 25}, False, 'blocked_by_votes', 25),
    ({}, True, 'blocked_by_votes', 2),
    ({'informed-round': None}, True, 'unavailable', None),
    ({}, False, 'eligible', 0),
])
def test_page_and_deletion_count_both_rounds_and_the_arguments(
    admin_client, conversation, participant, counts, with_arguments, state, total,
):
    from db import ArgumentVote

    _informed_consultation(conversation, participant if with_arguments else None)
    # A second consultation's arguments never count here.
    other = Conversation(slug='other', polis_id='second', title='Other')
    db.session.add(other)
    db.session.flush()
    _informed_consultation(other, participant, informed='other-informed')
    endpoint = f'/api/v1/admin/conversations/{conversation.id}'
    server = MagicMock()
    server.get_valid_vote_count.side_effect = lambda zinvite: counts.get(zinvite, 0)
    with patch('app._polis_server_client', return_value=server):
        shown = admin_client.get(f'{endpoint}/termination').get_json()['data']['deletion']
        deleted = admin_client.delete(endpoint)

    assert (shown['state'], shown['validVoteCount']) == (state, total)
    assert deleted.status_code == {'blocked_by_votes': 409, 'unavailable': 503, 'eligible': 200}[state]
    assert ArgumentVote.query.count() == 1 + with_arguments
    if state != 'eligible':
        server.close_and_hide_conversation.assert_not_called()
