"""Explore-phase read and vote API contract tests."""

import json
import logging
import re
import time
from unittest.mock import MagicMock, patch

import pytest
import requests

from db import (AuditEvent, CommandReceipt, ConversationBan, Participation,
                StatementPassSignal, StatementProvenance,
                StatementSimilarityScore, db)
from polis_admin import PolisParticipantError, PolisServerError
from services.explore import (ExploreGateway, ExploreUpstreamError,
                              ParticiapiSessionState, StatementAlreadyExists,
                              build_explore_state)
from tests.conftest import CONSENTED, particiapi_state


def _response(payload=None, *, status=200, cookies=None):
    response = MagicMock()
    response.status_code = status
    response.ok = status < 400
    response.content = b'{}' if payload is not None else b''
    response.json.return_value = payload or {}
    response.cookies = cookies or {}
    return response


def _join(participant, conversation):
    participation = Participation(**CONSENTED,
        participant_id=participant.id,
        conversation_id=conversation.id,
        pseudonym='explore-otter',
    )
    db.session.add(participation)
    conversation.phase_submission = True
    db.session.commit()
    return participation


def test_explore_projection_prioritises_seed_and_hides_completed_statements():
    state = build_explore_state(
        statements_payload={
            '3': {'id': 3, 'text': 'Community statement'},
            '2': {'id': 2, 'text': 'Seed statement', 'is_seed': True},
            '1': {'id': 1, 'text': 'Meta statement', 'is_meta': True},
        },
        participant_payload={'votes': [1], 'statements': []},
        ordering_key='stable-participant',
        new_statement_unlock_at=10,
        new_statement_max=3,
        new_statements_used=1,
    )

    assert state['currentStatement']['id'] == 2
    assert state['progress'] == {
        'completed': 1, 'total': 3, 'remaining': 2, 'allDone': False,
    }
    assert state['newStatement'] == {
        'unlocked': False,
        'closed': False,
        'unlockAfter': 3,
        'quota': 3,
        'used': 1,
        'remaining': 2,
    }


def test_explore_api_owns_upstream_session_and_returns_privacy_safe_state(
    auth_client, participant, conversation, app,
):
    _join(participant, conversation)
    conversation.phase_argument_mapping = True
    db.session.commit()
    app.config['PARTICIAPI_SUB_SECRET'] = 'shared-upstream-secret'
    session_response = _response(
        {'csrf_token': 'upstream-csrf'}, cookies={'session': 'upstream-cookie'},
    )
    statement_response = _response({
        '10': {'id': 10, 'text': 'A seed question', 'is_seed': True},
        '11': {'id': 11, 'text': 'Another question'},
    })
    participant_response = _response({'votes': [10], 'statements': []})

    with (
        patch('app.polis_http.post', return_value=session_response) as post,
        patch('app.polis_http.get', side_effect=[
            statement_response, participant_response,
        ]),
    ):
        response = auth_client.get('/api/v1/conversations/test-conv/explore')

    assert response.status_code == 200
    data = response.get_json()['data']
    assert data['currentStatement'] == {
        'id': 11,
        'text': 'Another question',
        'isMeta': False,
        'isSeed': False,
    }
    assert data['progress'] == {
        'completed': 1, 'total': 2, 'remaining': 1, 'allDone': False,
    }
    assert data['capabilities']['vote'] is True
    assert data['links']['arguments'] == '/c/test-conv#tab-arguments'
    serialized = json.dumps(data)
    assert participant.xid not in serialized
    assert conversation.polis_id not in serialized
    assert 'upstream-cookie' not in serialized
    assert 'upstream-csrf' not in serialized

    assert post.call_args.kwargs['headers']['X-Particiapi-Sub-Secret'] == 'shared-upstream-secret'
    assert post.call_args.kwargs['headers']['X-Particiapi-Sub'] != participant.xid
    with auth_client.session_transaction() as browser_session:
        stored = browser_session['particiapi_api_sessions'][str(conversation.id)]
    assert (stored['cookie'], stored['csrfToken']) == ('upstream-cookie', 'upstream-csrf')
    assert isinstance(stored['boundAt'], float)


def test_banned_participant_can_read_explore_but_cannot_vote(
    auth_client, participant, conversation,
):
    _join(participant, conversation)
    db.session.add(ConversationBan(
        conversation_id=conversation.id,
        participant_id=participant.id,
        summary='Participation suspended',
    ))
    db.session.commit()
    session_response = _response(
        {'csrf_token': 'upstream-csrf'}, cookies={'session': 'upstream-cookie'},
    )

    with (
        patch('app.polis_http.post', return_value=session_response),
        patch('app.polis_http.get', side_effect=[
            _response({'7': {'id': 7, 'text': 'Visible statement'}}),
            _response({'votes': [], 'statements': []}),
        ]),
        patch('app.polis_http.put') as put,
    ):
        read = auth_client.get('/api/v1/conversations/test-conv/explore')
        vote = auth_client.put(
            '/api/v1/conversations/test-conv/statements/7/vote',
            json={'choice': 'agree'},
        )

    assert read.status_code == 200
    assert read.get_json()['data']['currentStatement']['text'] == 'Visible statement'
    assert vote.status_code == 403
    assert vote.get_json()['error']['code'] == 'forbidden'
    put.assert_not_called()


def test_explore_vote_is_idempotent_put_and_translates_agree_sign(
    auth_client, participant, conversation,
):
    participation = _join(participant, conversation)
    with auth_client.session_transaction() as browser_session:
        browser_session['particiapi_api_sessions'] = {
            str(conversation.id): particiapi_state('existing-cookie', 'existing-csrf'),
        }
    statements = _response({'7': {'id': 7, 'text': 'Vote on this'}})
    # Not all-empty: an empty participant on a cached session triggers one re-bind.
    upstream_participant = _response({'votes': [3], 'statements': []})

    with (
        patch('app.polis_http.post') as bootstrap,
        patch('app.polis_http.get', side_effect=[
            statements, upstream_participant,
        ]),
        patch('app.polis_http.put', return_value=_response({})) as put,
    ):
        response = auth_client.put(
            '/api/v1/conversations/test-conv/statements/7/vote',
            json={'choice': 'agree'},
        )

    assert response.status_code == 200
    assert response.get_json()['data'] == {
        'statementId': 7,
        'pack': {'number': 1, 'size': 2, 'next': 0, 'reviewable': False},
        'choice': 'agree',
        'passReason': None,
        'links': {'explore': '/api/v1/conversations/test-conv/explore'},
    }
    bootstrap.assert_not_called()
    assert put.call_args.kwargs['json'] == {'value': -1}
    assert put.call_args.kwargs['cookies'] == {'session': 'existing-cookie'}
    assert put.call_args.kwargs['headers']['X-CSRF-Token'] == 'existing-csrf'
    db.session.refresh(participation)
    assert participation.last_engagement is not None


def test_explore_pass_reason_is_created_updated_preserved_and_cleared(
    auth_client, participant, conversation,
):
    _join(participant, conversation)
    _store_upstream_session(auth_client, conversation)
    statements = {'7': {'id': 7, 'text': 'Vote on this'}}

    with (
        # Not all-empty: an empty participant on a cached session triggers one re-bind.
        patch('app.polis_http.get', side_effect=[
            _response(statements), _response({'votes': [3], 'statements': []}),
            _response(statements), _response({'votes': [3], 'statements': []}),
            _response(statements), _response({'votes': [3], 'statements': []}),
            _response(statements), _response({'votes': [3], 'statements': []}),
        ]),
        patch('app.polis_http.put', return_value=_response({})) as put,
    ):
        created = auth_client.put(
            '/api/v1/conversations/test-conv/statements/7/vote',
            json={'choice': 'pass', 'passReason': 'unsure'},
        )
        updated = auth_client.put(
            '/api/v1/conversations/test-conv/statements/7/vote',
            json={'choice': 'pass', 'passReason': 'confusing'},
        )
        replayed = auth_client.put(
            '/api/v1/conversations/test-conv/statements/7/vote',
            json={'choice': 'pass'},
        )
        cleared = auth_client.put(
            '/api/v1/conversations/test-conv/statements/7/vote',
            json={'choice': 'disagree'},
        )

    assert created.get_json()['data']['passReason'] == 'unsure'
    assert updated.get_json()['data']['passReason'] == 'confusing'
    assert replayed.get_json()['data']['passReason'] == 'confusing'
    assert cleared.get_json()['data']['passReason'] is None
    assert StatementPassSignal.query.count() == 0
    assert [call.kwargs['json'] for call in put.call_args_list] == [
        {'value': 0}, {'value': 0}, {'value': 0}, {'value': 1},
    ]


def test_explore_vote_rejects_pass_reason_for_non_pass_choice(
    auth_client, participant, conversation,
):
    _join(participant, conversation)

    with patch('app.polis_http.put') as put:
        response = auth_client.put(
            '/api/v1/conversations/test-conv/statements/7/vote',
            json={'choice': 'agree', 'passReason': 'confusing'},
        )

    assert response.status_code == 400
    assert response.get_json()['error']['code'] == 'validation_failed'
    put.assert_not_called()


def test_explore_vote_rejects_statement_from_another_conversation(
    auth_client, participant, conversation,
):
    _join(participant, conversation)
    session_response = _response(
        {'csrf_token': 'csrf'}, cookies={'session': 'cookie'},
    )
    with (
        patch('app.polis_http.post', return_value=session_response),
        patch('app.polis_http.get', side_effect=[
            _response({'7': {'id': 7, 'text': 'Known'}}),
            _response({'votes': [], 'statements': []}),
        ]),
        patch('app.polis_http.put') as put,
    ):
        response = auth_client.put(
            '/api/v1/conversations/test-conv/statements/99/vote',
            json={'choice': 'pass'},
        )

    assert response.status_code == 404
    assert response.get_json()['error']['code'] == 'not_found'
    put.assert_not_called()


def test_explore_api_returns_typed_upstream_failure(
    auth_client, participant, conversation,
):
    _join(participant, conversation)
    with patch(
        'app.polis_http.post', return_value=_response({}, status=503),
    ):
        response = auth_client.get('/api/v1/conversations/test-conv/explore')

    assert response.status_code == 502
    assert response.get_json()['error']['code'] == 'upstream_unavailable'


def test_explore_gateway_refreshes_stale_session_for_reads_and_votes():
    transport = MagicMock()
    transport.post.side_effect = [
        _response({'csrf_token': 'fresh-csrf-1'}, cookies={'session': 'fresh-cookie-1'}),
        _response({'csrf_token': 'fresh-csrf-2'}, cookies={'session': 'fresh-cookie-2'}),
    ]
    transport.get.side_effect = [
        _response({}, status=403),
        _response({'votes': [7], 'statements': []}),
    ]
    transport.put.side_effect = [_response({}, status=401), _response({})]
    gateway = ExploreGateway(
        base_url='https://particiapi.example',
        transport=transport,
        state=ParticiapiSessionState('stale-cookie', 'stale-csrf', bound_at=time.time(),
                                     owner='owner-xid'),
        subject='scoped-subject',
        subject_secret='binding-secret',
        owner='owner-xid',
    )

    participant = gateway.read_participant('conversation-id')
    gateway.vote('conversation-id', 7, -1)

    assert participant == {'votes': [7], 'statements': []}
    assert transport.get.call_args_list[0].kwargs['cookies'] == {
        'session': 'stale-cookie',
    }
    assert transport.get.call_args_list[1].kwargs['cookies'] == {
        'session': 'fresh-cookie-1',
    }
    assert transport.put.call_args_list[0].kwargs['headers']['X-CSRF-Token'] == (
        'fresh-csrf-1'
    )
    assert transport.put.call_args_list[1].kwargs['headers']['X-CSRF-Token'] == (
        'fresh-csrf-2'
    )
    assert (gateway.state.cookie, gateway.state.csrf_token) == (
        'fresh-cookie-2', 'fresh-csrf-2',
    )


def test_explore_api_rejects_malformed_upstream_payload(
    auth_client, participant, conversation,
):
    _join(participant, conversation)
    with (
        patch('app.polis_http.post', return_value=_response(
            {'csrf_token': 'csrf'}, cookies={'session': 'cookie'},
        )),
        patch('app.polis_http.get', side_effect=[
            _response(['not', 'a', 'statement-map']),
            _response({'votes': [], 'statements': []}),
        ]),
    ):
        response = auth_client.get('/api/v1/conversations/test-conv/explore')

    assert response.status_code == 502
    assert response.get_json()['error']['code'] == 'upstream_unavailable'


def test_explore_api_rejects_closed_phase_before_upstream_call(
    auth_client, participant, conversation,
):
    _join(participant, conversation)
    conversation.phase_submission = False
    db.session.commit()

    with patch('app.polis_http.post') as post:
        response = auth_client.get('/api/v1/conversations/test-conv/explore')

    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'conflict'
    post.assert_not_called()


def test_openapi_documents_idempotent_explore_vote(client):
    spec = client.get('/api/v1/openapi.json').get_json()
    operation = spec['paths'][
        '/conversations/{slug}/statements/{statementId}/vote'
    ]['put']

    assert operation['operationId'] == 'putExploreVote'
    assert 'Idempotent' in operation['description']
    request_schema = spec['components']['schemas']['ExploreVoteRequest']
    receipt_schema = spec['components']['schemas']['ExploreVoteReceipt']
    assert request_schema['properties']['passReason']['enum'] == [
        'unsure', 'confusing',
    ]
    assert 'passReason' in receipt_schema['required']
    assert spec['paths']['/conversations/{slug}/explore']['get'][
        'operationId'
    ] == 'getExploreState'


def _store_upstream_session(client, conversation):
    with client.session_transaction() as browser_session:
        browser_session['particiapi_api_sessions'] = {
            str(conversation.id): particiapi_state('existing-cookie', 'existing-csrf'),
        }


def test_statement_command_creates_once_and_replays_completed_receipt(
    auth_client, participant, conversation,
):
    participation = _join(participant, conversation)
    _store_upstream_session(auth_client, conversation)

    with patch(
        'app.polis_http.post', return_value=_response({'id': 41}, status=201),
    ) as post:
        first = auth_client.post(
            '/api/v1/conversations/test-conv/statements',
            json={'text': '  A clearer shared claim.  '},
            headers={'Idempotency-Key': 'statement-key-41'},
        )
        replay = auth_client.post(
            '/api/v1/conversations/test-conv/statements',
            json={'text': 'A clearer shared claim.'},
            headers={'Idempotency-Key': 'statement-key-41'},
        )

    assert first.status_code == 201
    assert replay.status_code == 200
    assert first.get_json() == replay.get_json()
    assert first.get_json()['data'] == {
        'statementId': 41,
        'kind': 'new',
        'derivedFromStatementId': None,
        'newStatementQuotaRemaining': 2,
        'links': {'explore': '/api/v1/conversations/test-conv/explore'},
    }
    post.assert_called_once()
    assert post.call_args.kwargs['json'] == {'text': 'A clearer shared claim.'}
    db.session.refresh(participation)
    assert participation.new_stmt_ids == [41]
    receipt = CommandReceipt.query.one()
    assert receipt.state == 'completed'
    assert receipt.response['statementId'] == 41
    decision = AuditEvent.query.filter_by(
        operation='statement.creation_moderation',
    ).one()
    assert decision.target_id == '41'
    assert decision.detail == {'decision': 0, 'policy': 'moderate'}


def test_a_submitted_statement_logs_the_paused_checks_by_name_only(
    auth_client, participant, conversation, caplog,
):
    """The paused word-rule checks run on a submitted statement and are logged by name,
    never with the text (owner, 2026-12-17)."""
    conversation.language = 'en'
    db.session.commit()
    _join(participant, conversation)
    _store_upstream_session(auth_client, conversation)
    caplog.set_level(logging.INFO)
    with patch('app.polis_http.post', return_value=_response({'id': 42}, status=201)):
        response = auth_client.post(
            '/api/v1/conversations/test-conv/statements',
            json={'text': 'Wikipedia should be better.'},
            headers={'Idempotency-Key': 'statement-key-42'},
        )
    assert response.status_code == 201
    lines = [r.getMessage() for r in caplog.records
             if r.getMessage().startswith('paused statement checks:')]
    assert lines == [f'paused statement checks: conversation_id={conversation.id} '
                     'statement_id=42 would_notice=specific']
    assert 'Wikipedia should be better' not in caplog.text


def test_statement_text_is_cleaned_and_counted_as_displayed(
    auth_client, participant, conversation,
):
    """#616: 280 flags (560 code points) fit; the text goes to Polis as typed, with only
    the invisible direction override removed; 281 characters do not fit."""
    _join(participant, conversation)
    _store_upstream_session(auth_client, conversation)
    flags = '\U0001F1F3\U0001F1F1' * 279
    with patch(
        'app.polis_http.post', return_value=_response({'id': 42}, status=201),
    ) as post:
        fits = auth_client.post(
            '/api/v1/conversations/test-conv/statements',
            json={'text': flags + '&\u202e'},
            headers={'Idempotency-Key': 'statement-key-42'},
        )
        too_long = auth_client.post(
            '/api/v1/conversations/test-conv/statements',
            json={'text': flags + '&<'},
            headers={'Idempotency-Key': 'statement-key-43'},
        )
    assert fits.status_code == 201
    assert post.call_args.kwargs['json'] == {'text': flags + '&'}
    assert too_long.status_code == 400


def test_statement_command_bootstraps_safe_policy_when_settings_are_unavailable(
    auth_client, participant, conversation,
):
    conversation.statement_moderation_policy = None
    db.session.commit()
    _join(participant, conversation)
    _store_upstream_session(auth_client, conversation)
    server = MagicMock()
    server.get_statements.return_value = ([{'tid': 11}], [], [])
    participant_client = MagicMock()
    participant_client.get_settings.return_value = {}

    with (
        patch('app.polis_http.post', return_value=_response({'id': 48}, status=201)),
        patch('app._polis_server_client', return_value=server),
        patch('app.PolisParticipantClient', return_value=participant_client),
    ):
        response = auth_client.post(
            '/api/v1/conversations/test-conv/statements',
            json={'text': 'A safely moderated legacy claim.'},
            headers={'Idempotency-Key': 'statement-key-48'},
        )

    assert response.status_code == 201
    server.set_strict_moderation.assert_called_once_with(conversation.polis_id, True)
    server.moderate.assert_not_called()
    db.session.refresh(conversation)
    assert conversation.statement_moderation_policy == 'moderate'
    # The app set this up; the participant who submitted is not named for it.
    event = AuditEvent.query.filter_by(operation='statement.moderation_policy.set').one()
    assert event.actor_participant_id is None
    assert event.detail['actor_kind'] == 'system'


def test_waiting_statements_approved_by_the_setup_do_not_name_the_participant(
    auth_client, participant, conversation,
):
    conversation.statement_moderation_policy = None
    db.session.commit()
    _join(participant, conversation)
    _store_upstream_session(auth_client, conversation)
    server = MagicMock()
    server.get_statements.return_value = ([{'tid': 11}], [], [])
    participant_client = MagicMock()
    participant_client.get_settings.return_value = {'strict_moderation': False}
    with (
        patch('app.polis_http.post', return_value=_response({'id': 48}, status=201)),
        patch('app._polis_server_client', return_value=server),
        patch('app.PolisParticipantClient', return_value=participant_client),
    ):
        response = auth_client.post(
            '/api/v1/conversations/test-conv/statements',
            json={'text': 'A claim on a legacy consultation.'},
            headers={'Idempotency-Key': 'statement-key-49'},
        )

    assert response.status_code == 201
    events = AuditEvent.query.filter(AuditEvent.operation.in_(
        ('statement.moderation.baseline', 'statement.moderation_policy.set'))).all()
    assert len(events) == 2
    assert all(event.actor_participant_id is None for event in events)


def test_auto_approve_policy_explicitly_moderates_new_statement(
    auth_client, participant, conversation,
):
    conversation.statement_moderation_policy = 'auto_approve'
    db.session.commit()
    _join(participant, conversation)
    _store_upstream_session(auth_client, conversation)
    server = MagicMock()

    with (
        patch('app.polis_http.post', return_value=_response({'id': 46}, status=201)),
        patch('app._polis_server_client', return_value=server),
    ):
        response = auth_client.post(
            '/api/v1/conversations/test-conv/statements',
            json={'text': 'An explicitly approved claim.'},
            headers={'Idempotency-Key': 'statement-key-46'},
        )

    assert response.status_code == 201
    server.moderate.assert_called_once_with(conversation.polis_id, 46, 1)
    decision = AuditEvent.query.filter_by(
        operation='statement.creation_moderation',
    ).one()
    assert decision.detail == {'decision': 1, 'policy': 'auto_approve'}


def test_auto_approve_failure_blocks_retry_after_statement_creation(
    auth_client, participant, conversation,
):
    conversation.statement_moderation_policy = 'auto_approve'
    db.session.commit()
    _join(participant, conversation)
    _store_upstream_session(auth_client, conversation)
    server = MagicMock()
    server.moderate.side_effect = PolisServerError('offline')

    with (
        patch('app.polis_http.post', return_value=_response({'id': 47}, status=201)),
        patch('app._polis_server_client', return_value=server),
    ):
        response = auth_client.post(
            '/api/v1/conversations/test-conv/statements',
            json={'text': 'A partially completed claim.'},
            headers={'Idempotency-Key': 'statement-key-47'},
        )

    assert response.status_code == 502
    assert response.get_json()['error']['code'] == 'command_outcome_unknown'
    assert CommandReceipt.query.one().state == 'pending'
    assert AuditEvent.query.count() == 0


def test_statement_command_rejects_key_reuse_with_changed_body(
    auth_client, participant, conversation,
):
    _join(participant, conversation)
    _store_upstream_session(auth_client, conversation)
    with patch(
        'app.polis_http.post', return_value=_response({'id': 42}, status=201),
    ) as post:
        auth_client.post(
            '/api/v1/conversations/test-conv/statements',
            json={'text': 'First claim'},
            headers={'Idempotency-Key': 'statement-key-42'},
        )
        conflict = auth_client.post(
            '/api/v1/conversations/test-conv/statements',
            json={'text': 'Changed claim'},
            headers={'Idempotency-Key': 'statement-key-42'},
        )

    assert conflict.status_code == 409
    assert conflict.get_json()['error']['code'] == 'idempotency_conflict'
    post.assert_called_once()


def test_statement_command_blocks_retry_after_ambiguous_upstream_failure(
    auth_client, participant, conversation,
):
    _join(participant, conversation)
    _store_upstream_session(auth_client, conversation)
    with patch('app.polis_http.post', side_effect=requests.Timeout) as post:
        failed = auth_client.post(
            '/api/v1/conversations/test-conv/statements',
            json={'text': 'Possibly accepted claim'},
            headers={'Idempotency-Key': 'statement-key-43'},
        )
        retry = auth_client.post(
            '/api/v1/conversations/test-conv/statements',
            json={'text': 'Possibly accepted claim'},
            headers={'Idempotency-Key': 'statement-key-43'},
        )

    assert failed.status_code == 502
    assert retry.status_code == 409
    assert failed.get_json()['error']['code'] == 'command_outcome_unknown'
    assert retry.get_json()['error']['code'] == 'command_outcome_unknown'
    post.assert_called_once()
    assert CommandReceipt.query.one().state == 'pending'


def test_statement_command_refreshes_stale_session_before_creating(
    auth_client, participant, conversation,
):
    _join(participant, conversation)
    _store_upstream_session(auth_client, conversation)
    with patch('app.polis_http.post', side_effect=[
        _response({}, status=403),
        _response(
            {'csrf_token': 'fresh-csrf'}, cookies={'session': 'fresh-cookie'},
        ),
        _response({'id': 49}, status=201),
    ]) as post:
        response = auth_client.post(
            '/api/v1/conversations/test-conv/statements',
            json={'text': 'A claim after session refresh.'},
            headers={'Idempotency-Key': 'statement-key-49'},
        )

    assert response.status_code == 201
    assert response.get_json()['data']['statementId'] == 49
    assert [call.args[0].split('/api/', 1)[1] for call in post.call_args_list] == [
        'conversations/abc1234567/statements/',
        'session',
        'conversations/abc1234567/statements/',
    ]
    assert post.call_args_list[-1].kwargs['cookies'] == {'session': 'fresh-cookie'}
    assert CommandReceipt.query.one().state == 'completed'


def test_statement_command_releases_receipt_after_definite_rejection(
    auth_client, participant, conversation,
):
    _join(participant, conversation)
    _store_upstream_session(auth_client, conversation)
    with patch('app.polis_http.post', side_effect=[
        _response({}, status=403),
        _response(
            {'csrf_token': 'fresh-csrf'}, cookies={'session': 'fresh-cookie'},
        ),
        _response({}, status=400),
        _response({'id': 50}, status=201),
    ]):
        failed = auth_client.post(
            '/api/v1/conversations/test-conv/statements',
            json={'text': 'A safely retryable claim.'},
            headers={'Idempotency-Key': 'statement-key-50'},
        )
        retried = auth_client.post(
            '/api/v1/conversations/test-conv/statements',
            json={'text': 'A safely retryable claim.'},
            headers={'Idempotency-Key': 'statement-key-50'},
        )

    assert failed.status_code == 502
    assert failed.get_json()['error']['code'] == 'upstream_unavailable'
    assert retried.status_code == 201
    assert retried.get_json()['data']['statementId'] == 50
    assert CommandReceipt.query.one().state == 'completed'


def test_statement_command_releases_receipt_when_session_bootstrap_fails(
    auth_client, participant, conversation,
):
    _join(participant, conversation)
    with patch(
        'app.polis_http.post', return_value=_response({}, status=503),
    ):
        response = auth_client.post(
            '/api/v1/conversations/test-conv/statements',
            json={'text': 'Safe to retry claim'},
            headers={'Idempotency-Key': 'statement-key-44'},
        )

    assert response.status_code == 502
    assert response.get_json()['error']['code'] == 'upstream_unavailable'
    assert CommandReceipt.query.count() == 0


def test_statement_command_parent_lookup_failure_is_safe_to_retry(
    auth_client, participant, conversation,
):
    """The original statement is read before anything is sent upstream, so a failed read is
    a plain retryable outage. Reported as an unknown outcome, it told the participant a
    statement might have been created when none could have been."""
    _join(participant, conversation)
    _store_upstream_session(auth_client, conversation)
    with (
        patch('app._statement_text_and_meta', side_effect=PolisParticipantError('down')),
        patch('app.polis_http.post') as upstream_post,
    ):
        response = auth_client.post(
            '/api/v1/conversations/test-conv/statements',
            json={'text': 'Clearer original claim', 'derivedFromStatementId': 7},
            headers={'Idempotency-Key': 'statement-key-46'},
        )

    assert response.status_code == 502
    assert response.get_json()['error']['code'] == 'upstream_unavailable'
    upstream_post.assert_not_called()
    assert CommandReceipt.query.filter_by(state='pending').count() == 0


def test_derivative_statement_records_provenance_without_consuming_quota(
    auth_client, participant, conversation,
):
    participation = _join(participant, conversation)
    participation.new_stmt_ids = [5]
    conversation.statement_moderation_policy = 'auto_approve'
    db.session.commit()
    _store_upstream_session(auth_client, conversation)
    server = MagicMock()

    with (
        patch('app._statement_text_and_meta', return_value=({7: 'Original claim'}, set())),
        patch('app._statement_similarity_scores', return_value={
            'char': 0.88, 'semantic-v1': 0.91,
        }),
        patch(
            'app.polis_http.post', return_value=_response({'id': 45}, status=201),
        ),
        patch('app._polis_server_client', return_value=server),
    ):
        response = auth_client.post(
            '/api/v1/conversations/test-conv/statements',
            json={
                'text': 'Clearer original claim',
                'derivedFromStatementId': 7,
            },
            headers={'Idempotency-Key': 'statement-key-45'},
        )

    assert response.status_code == 201
    assert response.get_json()['data']['kind'] == 'derivative'
    provenance = StatementProvenance.query.one()
    assert (provenance.polis_statement_id, provenance.derived_from_tid) == (45, 7)
    assert {
        score.model: score.value
        for score in StatementSimilarityScore.query.all()
    } == {'char': 0.88, 'semantic-v1': 0.91}
    db.session.refresh(participation)
    assert participation.new_stmt_ids == [5]
    server.moderate.assert_called_once_with(conversation.polis_id, 45, 1)


def test_openapi_documents_idempotent_statement_command(client):
    spec = client.get('/api/v1/openapi.json').get_json()
    operation = spec['paths']['/conversations/{slug}/statements']['post']

    assert operation['operationId'] == 'createStatement'
    idempotency = next(
        parameter for parameter in operation['parameters']
        if parameter['name'] == 'Idempotency-Key'
    )
    assert idempotency['required'] is True
    assert {'200', '201', '409', '502'} <= set(operation['responses'])


_STATEMENT_EXISTS_PROBLEM = {
    # The body Particiapi's problem_details_response() builds for STATEMENT_EXISTS
    # (particiapi/problemdetails.py, api.py), raised on the conversation's unique-text index.
    'title': 'statement already exists',
    'type': 'tag:partici.app,2024:api:errors:statement_exists',
    'status': 409,
    'detail': '',
}


def test_identical_statement_is_reported_as_existing_and_frees_the_key(
    auth_client, participant, conversation, caplog,
):
    """Particiapi refuses identical text with 409 STATEMENT_EXISTS. Reported as a generic
    outage, it told the participant to try again, which can never succeed."""
    participation = _join(participant, conversation)
    participation.new_stmt_ids = [5]
    db.session.commit()
    _store_upstream_session(auth_client, conversation)
    duplicate_text = 'An exact duplicate of a statement already in the pool.'

    with (
        caplog.at_level('WARNING'),
        patch('app.polis_http.post', side_effect=[
            _response(_STATEMENT_EXISTS_PROBLEM, status=409),
            _response({'id': 52}, status=201),
        ]),
    ):
        refused = auth_client.post(
            '/api/v1/conversations/test-conv/statements',
            json={'text': duplicate_text},
            headers={'Idempotency-Key': 'statement-key-51'},
        )
        assert CommandReceipt.query.count() == 0
        db.session.refresh(participation)
        assert participation.new_stmt_ids == [5]
        reused = auth_client.post(
            '/api/v1/conversations/test-conv/statements',
            json={'text': 'Different wording, same key.'},
            headers={'Idempotency-Key': 'statement-key-51'},
        )

    assert refused.status_code == 409
    assert refused.get_json()['error']['code'] == 'statement_exists'
    assert reused.status_code == 201
    assert reused.get_json()['data']['statementId'] == 52
    db.session.refresh(participation)
    assert participation.new_stmt_ids == [5, 52]
    records = [r for r in caplog.records if 'statement submission to Particiapi failed' in r.getMessage()]
    assert len(records) == 1
    line = records[0].getMessage()
    assert records[0].levelname == 'WARNING'
    assert f'conversation_id={conversation.id}' in line
    assert 'upstream_status=409' in line
    assert "problem_type='tag:partici.app,2024:api:errors:statement_exists'" in line
    assert 'derivative=False' in line
    assert duplicate_text not in caplog.text
    assert participant.mw_username not in line
    assert participant.xid not in line


def test_identical_derivative_records_no_provenance(
    auth_client, participant, conversation, caplog,
):
    participation = _join(participant, conversation)
    _store_upstream_session(auth_client, conversation)
    rewording = 'Original claim, word for word.'

    with (
        caplog.at_level('WARNING'),
        patch('app._statement_text_and_meta', return_value=({7: 'Original claim'}, set())),
        patch('app._statement_similarity_scores', return_value={'char': 0.9}),
        patch('app.polis_http.post', return_value=_response(
            _STATEMENT_EXISTS_PROBLEM, status=409,
        )),
    ):
        response = auth_client.post(
            '/api/v1/conversations/test-conv/statements',
            json={'text': rewording, 'derivedFromStatementId': 7},
            headers={'Idempotency-Key': 'statement-key-53'},
        )

    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'statement_exists'
    assert StatementProvenance.query.count() == 0
    assert StatementSimilarityScore.query.count() == 0
    assert CommandReceipt.query.count() == 0
    db.session.refresh(participation)
    assert not participation.new_stmt_ids
    assert 'derivative=True' in caplog.text
    assert rewording not in caplog.text


def test_upstream_problem_type_cannot_forge_log_lines_or_fields(
    auth_client, participant, conversation, caplog,
):
    _join(participant, conversation)
    _store_upstream_session(auth_client, conversation)
    hostile = 'x\r\nstatement submission to Particiapi failed: forged=1 \u202e outcome_unknown=False'

    with (
        caplog.at_level('WARNING'),
        patch('app.polis_http.post', return_value=_response(
            {'title': 'x', 'status': 400, 'type': hostile}, status=400,
        )),
    ):
        auth_client.post(
            '/api/v1/conversations/test-conv/statements',
            json={'text': 'Some new statement'},
            headers={'Idempotency-Key': 'statement-key-hostile'},
        )

    records = [r for r in caplog.records if 'statement submission to Particiapi failed' in r.getMessage()]
    assert len(records) == 1
    message = records[0].getMessage()
    assert '\n' not in message and '\r' not in message
    # The hostile text sits inside one quoted value; the real fields follow it, in order.
    assert re.search(
        r"problem_type=('(?:[^'\\]|\\.)*') derivative=False outcome_unknown=False$", message,
    )
    assert "problem_type='x" in message


@pytest.mark.parametrize('status, payload', [
    (409, {'title': 'conversation inactive', 'status': 409,
           'type': 'tag:partici.app,2024:api:errors:conversation_inactive'}),
    (409, None),
    (400, {'title': 'malformed request', 'status': 400,
           'type': 'tag:partici.app,2024:api:errors:malformed_request'}),
])
def test_other_definite_statement_refusals_stay_retryable_upstream_failures(
    auth_client, participant, conversation, caplog, status, payload,
):
    _join(participant, conversation)
    _store_upstream_session(auth_client, conversation)
    with (
        caplog.at_level('WARNING'),
        patch('app.polis_http.post', return_value=_response(payload, status=status)),
    ):
        response = auth_client.post(
            '/api/v1/conversations/test-conv/statements',
            json={'text': 'A claim refused for another reason.'},
            headers={'Idempotency-Key': 'statement-key-54'},
        )

    assert response.status_code == 502
    assert response.get_json()['error']['code'] == 'upstream_unavailable'
    assert CommandReceipt.query.count() == 0
    assert f'upstream_status={status}' in caplog.text
    assert 'A claim refused for another reason.' not in caplog.text


def test_statement_server_error_keeps_outcome_unknown_and_is_logged(
    auth_client, participant, conversation, caplog,
):
    _join(participant, conversation)
    _store_upstream_session(auth_client, conversation)
    with (
        caplog.at_level('WARNING'),
        patch('app.polis_http.post', return_value=_response(
            _STATEMENT_EXISTS_PROBLEM | {'status': 500}, status=500,
        )),
    ):
        response = auth_client.post(
            '/api/v1/conversations/test-conv/statements',
            json={'text': 'A claim that may have landed.'},
            headers={'Idempotency-Key': 'statement-key-55'},
        )

    assert response.status_code == 502
    assert response.get_json()['error']['code'] == 'command_outcome_unknown'
    assert CommandReceipt.query.one().state == 'pending'
    assert 'upstream_status=500' in caplog.text
    assert 'outcome_unknown=True' in caplog.text


def test_gateway_reads_problem_body_defensively():
    """A body that is not JSON, or JSON that is not an object, is an ordinary failure."""
    state = ParticiapiSessionState(cookie='c', csrf_token='t')
    for body_error in (ValueError('not json'), None):
        response = _response({}, status=409)
        if body_error is not None:
            response.json.side_effect = body_error
        else:
            response.json.return_value = ['statement_exists']
        transport = MagicMock()
        transport.post.return_value = response
        gateway = ExploreGateway(
            base_url='http://particiapi', transport=transport, state=state,
            subject=None, subject_secret=None, owner='owner-xid',
        )
        with pytest.raises(ExploreUpstreamError) as raised:
            gateway.submit_statement('conv', 'text')
        assert not isinstance(raised.value, StatementAlreadyExists)
        assert raised.value.outcome_unknown is False
        assert raised.value.problem_type is None


def test_explore_review_only_reads_own_visible_answers_on_request(
    auth_client, participant, conversation, app,
):
    _join(participant, conversation)
    app.config['PARTICIAPI_SUB_SECRET'] = 'shared-upstream-secret'
    upstream = (
        {str(i): {'text': f'Statement {i}'} for i in range(5)},
        {'votes': [0, 1, 2, 3, 99], 'statements': [3]},
    )
    path = '/api/v1/conversations/test-conv/explore'
    with (
        patch('app.ExploreGateway.read', return_value=upstream),
        patch('app._polis_server_client') as client,
    ):
        own_votes = client.return_value.get_own_votes
        own_votes.return_value = {0: -1, 1: 0, 2: 1, 3: -1, 99: 1}
        state = auth_client.get(path).get_json()['data']
        assert 'answers' not in state
        own_votes.assert_not_called()
        response = auth_client.get(path + '?includeAnswers=true')
    assert response.status_code == 200
    assert response.cache_control.no_store
    data = response.get_json()['data']
    assert data['currentStatement'] == state['currentStatement']
    assert data['progress'] == state['progress']
    answers = {a['statement']['id']: a for a in data['answers']}
    assert {k: a['choice'] for k, a in answers.items()} == {
        0: 'agree', 1: 'pass', 2: 'disagree', 3: None,
    }
    assert {k for k, a in answers.items() if a['voted']} == {0, 1, 2}
    own_votes.assert_called_once()
    polis_id, subject, tids = own_votes.call_args.args
    from app import _conversation_subject
    assert polis_id == conversation.polis_id
    assert subject == _conversation_subject(participant.xid, conversation)
    assert sorted(tids) == [0, 1, 2]
    assert subject not in response.text
    with auth_client.session_transaction() as browser_session:
        assert 'agree' not in json.dumps(dict(browser_session), default=str)


def test_explore_review_keeps_answered_state_when_choices_unavailable(
    auth_client, participant, conversation, app,
):
    _join(participant, conversation)
    app.config['PARTICIAPI_SUB_SECRET'] = 'shared-upstream-secret'
    upstream = ({'1': {'text': 'A statement'}}, {'votes': [1]})
    with (
        patch('app.ExploreGateway.read', return_value=upstream),
        patch('app._polis_server_client', side_effect=TimeoutError),
    ):
        response = auth_client.get('/api/v1/conversations/test-conv/explore?includeAnswers=true')
    assert response.status_code == 200
    data = response.get_json()['data']
    assert data['progress']['allDone']
    assert data['answers'][0]['voted'] is True
    assert data['answers'][0]['choice'] is None


def test_progress_leaves_out_the_participants_own_statements():
    def state(votes):
        return build_explore_state(
            statements_payload={
                str(tid): {'id': tid, 'text': f'Statement {tid}'} for tid in range(1, 6)
            },
            participant_payload={'votes': votes, 'statements': [4, 5]},
            ordering_key='stable-participant',
            new_statement_unlock_at=3,
            new_statement_max=3,
            new_statements_used=2,
        )

    part = state([1, 2])
    assert part['progress'] == {'completed': 2, 'total': 3, 'remaining': 1, 'allDone': False}
    # Own statements do not stand in for the responses that unlock another one.
    assert part['newStatement']['unlocked'] is False
    # Polis may list the author's automatic vote; it is still not a response.
    done = state([1, 2, 3, 4])
    assert done['progress'] == {'completed': 3, 'total': 3, 'remaining': 0, 'allDone': True}
    assert done['newStatement']['unlocked'] is True
