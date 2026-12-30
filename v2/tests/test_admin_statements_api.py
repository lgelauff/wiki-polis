"""Statement administration API contract tests."""

from unittest.mock import MagicMock, patch

from db import AdminRole, AuditEvent, FeaturedStatement, StatementRevision, db
from polis_admin import POLIS_NOT_CONFIGURED_MESSAGE, PolisServerError
from tests.conftest import login


def _statement_rows():
    return (
        [{
            'tid': 11, 'txt': 'Needs review', 'mod': 0, 'is_seed': False,
            'agree_count': 2, 'pass_count': 1, 'disagree_count': 3,
            'pid': 991, 'xid': 'must-not-leak',
        }],
        [{
            'tid': 12, 'txt': 'Approved seed', 'mod': 1, 'is_seed': True,
            'agree_count': 4, 'pass_count': 2, 'disagree_count': 1,
        }],
        [],
    )


def _upstream(rows=None, strict=True):
    server = MagicMock()
    server.get_statements.return_value = rows or _statement_rows()
    participant = MagicMock()
    participant.get_settings.return_value = {'strict_moderation': strict}
    participant.get_statements.return_value = rows or _statement_rows()
    return server, participant


def test_statement_workspace_is_typed_and_privacy_safe(admin_client, conversation):
    server, participant = _upstream()
    with (
        patch('app._polis_server_client', return_value=server),
        patch('app.PolisParticipantClient', return_value=participant),
    ):
        response = admin_client.get(
            f'/api/v1/admin/conversations/{conversation.id}/statements',
        )

    assert response.status_code == 200
    data = response.get_json()['data']
    assert data['moderationPolicy'] == {
        'mode': 'moderate', 'newStatements': 'pending', 'available': True,
    }
    assert data['dataAvailability'] == {'statements': True}
    assert data['seeding']['maxStatementsPerImport'] == 20
    assert data['statements']['pending'][0] == {
        'id': 11,
        'text': 'Needs review',
        'moderation': 'pending',
        'seed': False,
        'meta': False,
        'hasResponses': False,
        'featured': False,
        'votes': {'agree': 2, 'pass': 1, 'disagree': 3},  # exact below the floor: the named moderation exception (D6)
        'provenance': None,
    }
    assert 'must-not-leak' not in response.text
    assert 'pid' not in response.text


def test_legacy_policy_is_adopted_from_live_upstream_state(
    admin_client, conversation,
):
    conversation.statement_moderation_policy = None
    db.session.commit()
    server, participant = _upstream(strict=False)
    with (
        patch('app._polis_server_client', return_value=server),
        patch('app.PolisParticipantClient', return_value=participant),
    ):
        response = admin_client.get(
            f'/api/v1/admin/conversations/{conversation.id}/statements',
        )

    assert response.get_json()['data']['moderationPolicy'] == {
        'mode': 'auto_approve',
        'newStatements': 'approved',
        'available': True,
    }


def test_policy_change_explicitly_approves_visible_pending_before_strict_baseline(
    admin_client, conversation,
):
    conversation.statement_moderation_policy = None
    db.session.commit()
    server, participant = _upstream(strict=False)
    with (
        patch('app._polis_server_client', return_value=server),
        patch('app.PolisParticipantClient', return_value=participant),
    ):
        response = admin_client.put(
            f'/api/v1/admin/conversations/{conversation.id}/statement-moderation-policy',
            json={'mode': 'auto_approve'},
        )

    assert response.status_code == 200
    assert response.get_json()['data']['reconciledStatements'] == 1
    server.moderate.assert_called_once_with(conversation.polis_id, 11, 1)
    server.set_strict_moderation.assert_called_once_with(conversation.polis_id, True)
    db.session.refresh(conversation)
    assert conversation.statement_moderation_policy == 'auto_approve'
    events = AuditEvent.query.order_by(AuditEvent.id).all()
    assert [event.operation for event in events] == [
        'statement.moderation.baseline',
        'statement.moderation_policy.set',
    ]
    assert all(event.actor_participant_id and event.detail['decided_by'] == 'staff'
               for event in events)


def test_auto_approve_policy_establishes_strict_baseline_without_settings_read(
    admin_client, conversation,
):
    server, participant = _upstream()
    from polis_admin import PolisParticipantError
    participant.get_settings.side_effect = PolisParticipantError('offline')
    with (
        patch('app._polis_server_client', return_value=server),
        patch('app.PolisParticipantClient', return_value=participant),
    ):
        response = admin_client.put(
            f'/api/v1/admin/conversations/{conversation.id}/statement-moderation-policy',
            json={'mode': 'auto_approve'},
        )

    assert response.status_code == 200
    assert response.get_json()['data']['reconciledStatements'] == 1
    server.moderate.assert_called_once_with(conversation.polis_id, 11, 1)
    server.set_strict_moderation.assert_called_once_with(conversation.polis_id, True)
    db.session.refresh(conversation)
    assert conversation.statement_moderation_policy == 'auto_approve'


def test_moderate_policy_preserves_pending_rows_without_settings_read(
    admin_client, conversation,
):
    conversation.statement_moderation_policy = None
    db.session.commit()
    server, participant = _upstream()
    from polis_admin import PolisParticipantError
    participant.get_settings.side_effect = PolisParticipantError('offline')
    with (
        patch('app._polis_server_client', return_value=server),
        patch('app.PolisParticipantClient', return_value=participant),
    ):
        response = admin_client.put(
            f'/api/v1/admin/conversations/{conversation.id}/statement-moderation-policy',
            json={'mode': 'moderate'},
        )

    assert response.status_code == 200
    assert response.get_json()['data']['reconciledStatements'] == 0
    server.moderate.assert_not_called()
    server.set_strict_moderation.assert_called_once_with(conversation.polis_id, True)
    db.session.refresh(conversation)
    assert conversation.statement_moderation_policy == 'moderate'


def test_policy_change_is_refused_to_a_moderator(client, conversation, participant):
    """Strict moderation is organizer-only (owner, 2026-10-09): a moderator is refused,
    and neither the voting service nor the stored policy is touched."""
    db.session.add(AdminRole(
        participant_id=participant.id, conversation_id=conversation.id, role='moderator',
    ))
    db.session.commit()
    login(client, 'testuser')
    server, participant_client = _upstream()
    with (
        patch('app._polis_server_client', return_value=server),
        patch('app.PolisParticipantClient', return_value=participant_client),
    ):
        response = client.put(
            f'/api/v1/admin/conversations/{conversation.id}/statement-moderation-policy',
            json={'mode': 'auto_approve'},
        )

    assert response.status_code == 403
    server.moderate.assert_not_called()
    server.set_strict_moderation.assert_not_called()
    db.session.refresh(conversation)
    assert conversation.statement_moderation_policy == 'moderate'
    assert AuditEvent.query.count() == 0


def test_policy_change_is_allowed_to_an_organizer(client, conversation, participant):
    db.session.add(AdminRole(
        participant_id=participant.id, conversation_id=conversation.id, role='organizer',
    ))
    db.session.commit()
    login(client, 'testuser')
    server, participant_client = _upstream()
    with (
        patch('app._polis_server_client', return_value=server),
        patch('app.PolisParticipantClient', return_value=participant_client),
    ):
        response = client.put(
            f'/api/v1/admin/conversations/{conversation.id}/statement-moderation-policy',
            json={'mode': 'auto_approve'},
        )

    assert response.status_code == 200
    assert response.get_json()['data']['mode'] == 'auto_approve'
    db.session.refresh(conversation)
    assert conversation.statement_moderation_policy == 'auto_approve'


def test_statement_workspace_distinguishes_unavailable_from_empty(
    admin_client, conversation,
):
    server, participant = _upstream()
    server.get_statements.return_value = None
    from polis_admin import PolisParticipantError
    participant.get_statements.side_effect = PolisParticipantError('offline')
    participant.get_settings.side_effect = PolisParticipantError('offline')
    with (
        patch('app._polis_server_client', return_value=server),
        patch('app.PolisParticipantClient', return_value=participant),
    ):
        response = admin_client.get(
            f'/api/v1/admin/conversations/{conversation.id}/statements',
        )

    data = response.get_json()['data']
    assert data['dataAvailability']['statements'] is False
    assert data['capabilities']['moderate'] is False
    assert data['statements'] == {'pending': [], 'approved': [], 'hidden': []}


def test_moderator_replaces_statement_state_and_receives_refreshed_workspace(
    client, conversation, participant,
):
    db.session.add(AdminRole(
        participant_id=participant.id,
        conversation_id=conversation.id,
        role='moderator',
    ))
    db.session.commit()
    login(client, 'testuser')
    server, participant_client = _upstream()
    with (
        patch('app._polis_server_client', return_value=server),
        patch('app.PolisParticipantClient', return_value=participant_client),
    ):
        response = client.put(
            f'/api/v1/admin/conversations/{conversation.id}/statements/11/moderation',
            json={'status': 'approved'},
        )

    assert response.status_code == 200
    assert response.get_json()['data']['status'] == 'approved'
    server.moderate.assert_called_once_with(conversation.polis_id, 11, 1)
    event = AuditEvent.query.filter_by(
        operation='statement.moderate', conversation_id=conversation.id,
    ).one()
    assert event.target_id == '11'
    assert event.detail == {'decision': 1}


def test_moderation_rejects_unknown_statement_and_upstream_failure(
    admin_client, conversation,
):
    server, participant = _upstream()
    with (
        patch('app._polis_server_client', return_value=server),
        patch('app.PolisParticipantClient', return_value=participant),
    ):
        unknown = admin_client.put(
            f'/api/v1/admin/conversations/{conversation.id}/statements/999/moderation',
            json={'status': 'hidden'},
        )
    server.moderate.side_effect = PolisServerError('offline')
    with (
        patch('app._polis_server_client', return_value=server),
        patch('app.PolisParticipantClient', return_value=participant),
    ):
        unavailable = admin_client.put(
            f'/api/v1/admin/conversations/{conversation.id}/statements/11/moderation',
            json={'status': 'hidden'},
        )

    assert unknown.status_code == 404
    assert unavailable.status_code == 502
    assert unavailable.get_json()['error']['code'] == 'upstream_unavailable'


def test_last_featured_statement_can_be_hidden_during_argument_mapping(
    admin_client, conversation,
):
    conversation.phase_argument_mapping = True
    db.session.add(FeaturedStatement(
        conversation_id=conversation.id,
        polis_statement_id=11,
        statement_text='Needs review',
        confirmed_by_admin=True,
    ))
    db.session.commit()
    server, participant = _upstream()
    with (
        patch('app._polis_server_client', return_value=server),
        patch('app.PolisParticipantClient', return_value=participant),
    ):
        response = admin_client.put(
            f'/api/v1/admin/conversations/{conversation.id}/statements/11/moderation',
            json={'status': 'hidden'},
        )

    assert response.status_code == 200
    server.moderate.assert_called_once_with(conversation.polis_id, 11, -1)
    assert FeaturedStatement.query.one().confirmed_by_admin


def test_seed_import_sanitizes_deduplicates_and_reports_counts(
    admin_client, conversation,
):
    server, participant = _upstream()
    server.bulk_add_seeds.return_value = (2, [], 0)
    with (
        patch('app._polis_server_client', return_value=server),
        patch('app.PolisParticipantClient', return_value=participant),
    ):
        response = admin_client.post(
            f'/api/v1/admin/conversations/{conversation.id}/statement-imports',
            json={'statements': [
                'New seed', 'new seed', '=Formula', 'Approved seed',
            ]},
        )

    assert response.status_code == 200
    assert response.get_json()['data']['outcome'] == {
        'imported': 2,
        'skippedExisting': 1,
        'skippedDuplicateInput': 1,
        'failedUpstream': 0,
    }
    server.bulk_add_seeds.assert_called_once_with(
        conversation.polis_id, ['New seed', '=Formula'],
    )
    event = AuditEvent.query.filter_by(
        operation='statement.seed_import', conversation_id=conversation.id,
    ).one()
    assert event.detail['imported'] == 2


def test_import_and_derivation_use_the_corrected_wording(admin_client, conversation):
    server, participant = _upstream()
    server.add_seed.return_value = (42, True)
    db.session.add(StatementRevision(conversation_id=conversation.id, polis_statement_id=12,
                                     old_text='Approved seed', new_text='Latest wording'))
    db.session.commit()
    base = f'/api/v1/admin/conversations/{conversation.id}'
    with (
        patch('app._polis_server_client', return_value=server),
        patch('app.PolisParticipantClient', return_value=participant),
        patch('app.record_statement_provenance', return_value=object()) as provenance,
    ):
        response = admin_client.post(base + '/statement-imports',
                                     json={'statements': ['Approved seed', 'Latest wording']})
        assert response.get_json()['data']['outcome']['skippedExisting'] == 2
        server.bulk_add_seeds.assert_not_called()
        response = admin_client.post(base + '/statements',
                                     json={'text': 'Variant', 'derivedFromId': 12})
        assert response.status_code == 201
    provenance.assert_called_once_with(
        conversation.id, 42, 12, parent_text='Latest wording', new_text='Variant',
    )


def test_single_seed_supports_plain_and_correction_provenance(
    admin_client, conversation,
):
    server, _participant = _upstream()
    server.add_seed.side_effect = [(42, True), (43, True)]
    with (
        patch('app._polis_server_client', return_value=server),
        patch('app._statement_text_map', return_value={12: 'Approved seed'}),
        patch('app.record_statement_provenance', return_value=object()) as provenance,
    ):
        corrected = admin_client.post(
            f'/api/v1/admin/conversations/{conversation.id}/statements',
            json={'text': '  Corrected & seed\r\n', 'derivedFromId': 12},
        )
        plain = admin_client.post(
            f'/api/v1/admin/conversations/{conversation.id}/statements',
            json={'text': 'Plain seed', 'derivedFromId': None},
        )

    assert corrected.status_code == 201
    assert corrected.get_json()['data'] == {
        'statementId': 42,
        'derivedFromId': 12,
        'provenanceRecorded': True,
        'metaRecorded': None,
        'links': {'statements': f'/api/v1/admin/conversations/{conversation.id}/statements'},
    }
    assert server.add_seed.call_args_list[0].args == (
        conversation.polis_id, 'Corrected & seed',
    )
    provenance.assert_called_once_with(
        conversation.id, 42, 12,
        parent_text='Approved seed', new_text='Corrected & seed',
    )
    assert plain.status_code == 201
    assert plain.get_json()['data']['provenanceRecorded'] is None
    assert server.add_seed.call_args_list[1].args == (conversation.polis_id, 'Plain seed')
    assert AuditEvent.query.filter_by(
        operation='statement.seed', conversation_id=conversation.id,
    ).count() == 2


def test_single_seed_limit_counts_the_typed_text_not_its_escaped_form(
    admin_client, conversation,
):
    """#558: the 280-character limit applies to what the organizer typed, as the
    client counter counts it. Escaping turns "&" into "&amp;", so measuring after it
    refused a statement the counter allowed."""
    server, _participant = _upstream()
    server.add_seed.return_value = (42, True)
    accepted = ['&' * 280, '<' * 280, 'Tom & Jerry ' * 23, '\U0001F600' * 280,
                '\U0001F1F3\U0001F1F1' * 280]   # #616: 280 flags, 560 code points
    with patch('app._polis_server_client', return_value=server):
        responses = [
            admin_client.post(
                f'/api/v1/admin/conversations/{conversation.id}/statements',
                json={'text': text, 'derivedFromId': None},
            )
            for text in accepted
        ]
        too_long = admin_client.post(
            f'/api/v1/admin/conversations/{conversation.id}/statements',
            json={'text': '&' * 281, 'derivedFromId': None},
        )

    assert [response.status_code for response in responses] == [201] * len(accepted)
    assert too_long.status_code == 400
    assert server.add_seed.call_count == len(accepted)


def test_single_seed_audits_its_explicit_approval(admin_client, conversation):
    """#240: each organizer seed records its approval decision, ids and enums only."""
    server, _participant = _upstream()
    server.add_seed.side_effect = [(42, True), (43, False)]
    with (
        patch('app._polis_server_client', return_value=server),
        patch('app._statement_text_map', return_value={12: 'Approved seed'}),
        patch('app.record_statement_provenance', return_value=object()),
    ):
        plain = admin_client.post(
            f'/api/v1/admin/conversations/{conversation.id}/statements',
            json={'text': 'Plain seed', 'derivedFromId': None},
        )
        corrected = admin_client.post(
            f'/api/v1/admin/conversations/{conversation.id}/statements',
            json={'text': 'Corrected seed', 'derivedFromId': 12},
        )

    assert plain.status_code == 201
    assert corrected.status_code == 201
    events = AuditEvent.query.filter_by(
        operation='statement.creation_moderation', conversation_id=conversation.id,
    ).order_by(AuditEvent.id).all()
    assert [(e.target_type, e.target_id, e.outcome, e.detail['decision'], e.detail['source'])
            for e in events] == [
        ('statement', '42', 'ok', 1, 'seed'),
        ('statement', '43', 'failed', 1, 'seed'),
    ]


def test_single_seed_created_without_an_id_succeeds_and_audits_a_failed_approval(
    admin_client, conversation,
):
    """#240: Polis created the seed but gave no id. The request succeeds (a failure
    would invite a duplicate on retry), the approval is audited as failed with no
    target, and no provenance is linked to an unknown statement."""
    server, _participant = _upstream()
    server.add_seed.side_effect = [(None, False), (None, False)]
    with (
        patch('app._polis_server_client', return_value=server),
        patch('app._statement_text_map', return_value={12: 'Approved seed'}),
        patch('app.record_statement_provenance', return_value=object()) as provenance,
    ):
        plain = admin_client.post(
            f'/api/v1/admin/conversations/{conversation.id}/statements',
            json={'text': 'Plain seed', 'derivedFromId': None},
        )
        corrected = admin_client.post(
            f'/api/v1/admin/conversations/{conversation.id}/statements',
            json={'text': 'Corrected seed', 'derivedFromId': 12},
        )

    assert plain.status_code == 201
    # A plain seed links to nothing, so there is no link to report missing: the page
    # must show the ordinary toast, not flash-seed-added-no-link.
    assert plain.get_json()['data']['provenanceRecorded'] is None
    assert corrected.status_code == 201
    assert corrected.get_json()['data']['statementId'] is None
    assert corrected.get_json()['data']['provenanceRecorded'] is False
    provenance.assert_not_called()
    events = AuditEvent.query.filter_by(
        operation='statement.creation_moderation', conversation_id=conversation.id,
    ).all()
    assert [(e.target_type, e.target_id, e.outcome) for e in events] == [
        (None, None, 'failed'), (None, None, 'failed'),
    ]


def test_seed_import_audits_approval_failures_separately(admin_client, conversation):
    server, participant = _upstream()
    server.bulk_add_seeds.return_value = (2, [], 1)
    with (
        patch('app._polis_server_client', return_value=server),
        patch('app.PolisParticipantClient', return_value=participant),
    ):
        response = admin_client.post(
            f'/api/v1/admin/conversations/{conversation.id}/statement-imports',
            json={'statements': ['First new seed', 'Second new seed']},
        )

    assert response.status_code == 200
    event = AuditEvent.query.filter_by(
        operation='statement.seed_import', conversation_id=conversation.id,
    ).one()
    assert event.detail['imported'] == 2
    assert event.detail['failed_upstream'] == 0
    assert event.detail['failed_approval'] == 1


def test_single_seed_rejects_unknown_parent_before_upstream_write(
    admin_client, conversation,
):
    server, _participant = _upstream()
    with (
        patch('app._polis_server_client', return_value=server),
        patch('app._statement_text_map', return_value={12: 'Approved seed'}),
    ):
        response = admin_client.post(
            f'/api/v1/admin/conversations/{conversation.id}/statements',
            json={'text': 'Correction', 'derivedFromId': 999},
        )

    assert response.status_code == 404
    assert response.get_json()['error']['code'] == 'derived_statement_not_found'
    server.add_seed.assert_not_called()


def test_single_seed_surfaces_safe_upstream_failure(admin_client, conversation):
    server, _participant = _upstream()
    server.add_seed.side_effect = PolisServerError(
        'connection refused', admin_message=POLIS_NOT_CONFIGURED_MESSAGE,
    )
    with patch('app._polis_server_client', return_value=server):
        response = admin_client.post(
            f'/api/v1/admin/conversations/{conversation.id}/statements',
            json={'text': 'Seed', 'derivedFromId': None},
        )

    assert response.status_code == 502
    assert response.get_json()['error']['message'] == POLIS_NOT_CONFIGURED_MESSAGE


def test_seed_import_fails_closed_when_dedup_source_is_unavailable(
    admin_client, conversation,
):
    server, participant = _upstream()
    server.get_statements.return_value = None
    from polis_admin import PolisParticipantError
    participant.get_statements.side_effect = PolisParticipantError('offline')
    with (
        patch('app._polis_server_client', return_value=server),
        patch('app.PolisParticipantClient', return_value=participant),
    ):
        response = admin_client.post(
            f'/api/v1/admin/conversations/{conversation.id}/statement-imports',
            json={'statements': ['New seed']},
        )

    assert response.status_code == 503
    assert response.get_json()['error']['code'] == 'verification_unavailable'
    server.bulk_add_seeds.assert_not_called()


def test_seed_import_surfaces_safe_polis_configuration_error(
    admin_client, conversation,
):
    server, participant = _upstream()
    server.bulk_add_seeds.side_effect = PolisServerError(
        'internal configuration detail',
        admin_message=POLIS_NOT_CONFIGURED_MESSAGE,
    )
    with (
        patch('app._polis_server_client', return_value=server),
        patch('app.PolisParticipantClient', return_value=participant),
    ):
        response = admin_client.post(
            f'/api/v1/admin/conversations/{conversation.id}/statement-imports',
            json={'statements': ['New seed']},
        )

    assert response.status_code == 502
    assert response.get_json()['error']['message'] == POLIS_NOT_CONFIGURED_MESSAGE
    assert 'internal configuration detail' not in response.text


def test_seed_import_surfaces_safe_error_when_every_statement_post_fails(
    admin_client, conversation,
):
    server, participant = _upstream()
    server.bulk_add_seeds.return_value = (0, [(
        'New seed',
        PolisServerError(
            'connection refused', admin_message=POLIS_NOT_CONFIGURED_MESSAGE,
        ),
    )], 0)
    with (
        patch('app._polis_server_client', return_value=server),
        patch('app.PolisParticipantClient', return_value=participant),
    ):
        response = admin_client.post(
            f'/api/v1/admin/conversations/{conversation.id}/statement-imports',
            json={'statements': ['New seed']},
        )

    assert response.status_code == 502
    assert response.get_json()['error']['message'] == POLIS_NOT_CONFIGURED_MESSAGE


def test_seed_import_rejects_invalid_batch_before_upstream_write(
    admin_client, conversation,
):
    server, participant = _upstream()
    with (
        patch('app._polis_server_client', return_value=server),
        patch('app.PolisParticipantClient', return_value=participant),
    ):
        response = admin_client.post(
            f'/api/v1/admin/conversations/{conversation.id}/statement-imports',
            json={'statements': ['x' * 281]},
        )

    assert response.status_code == 400
    assert '280 characters' in response.get_json()['error']['message']
    server.bulk_add_seeds.assert_not_called()


def test_wait_starts_at_submission_or_latest_return_to_queue(admin_client, conversation):
    from datetime import datetime

    rows = _statement_rows()
    rows[0][0]['created'] = 1785312000000
    rows[0].append({'tid': 9, 'created': 1785312000000, 'txt': 'Returned'})
    rows[1][0]['created'] = 1785312000000
    for hour, decision in ((13, 0), (14, -1), (15, 0)):
        db.session.add(AuditEvent(
            conversation_id=conversation.id, operation='statement.moderate',
            target_id='9', target_type='statement', detail={'decision': decision},
            ts=datetime(2026, 8, 11, hour, 10, 59),
        ))
    db.session.commit()
    with patch('app._load_admin_statement_sources', return_value=(rows, True)):
        response = admin_client.get(f'/api/v1/admin/conversations/{conversation.id}/statements')
    statements = response.get_json()['data']['statements']
    assert statements['pending'][0]['waitingSince'] == '2026-07-29T08:00:00Z'
    assert statements['pending'][1]['waitingSince'] == '2026-08-11T15:10:00Z'
    assert 'waitingSince' not in statements['approved'][0]


def test_seed_advice_leaves_the_choice_to_the_author(admin_client, conversation, caplog):
    server, _ = _upstream()
    server.add_seed.return_value = (42, True)
    path = f'/api/v1/admin/conversations/{conversation.id}/statements'
    body = {'text': 'This proposal is obviously absurd.', 'derivedFromId': None}
    with patch('app._polis_server_client', return_value=server):
        response = admin_client.post(path, json={**body, 'review': True})
        assert response.status_code == 200 and response.cache_control.no_store
        assert response.json['data'] == {'advice': [{'row': 1, 'checks': ['neutrality']}]}
        assert body['text'] not in caplog.text
        assert not AuditEvent.query.count()
        server.add_seed.assert_not_called()
        assert admin_client.post(path, json={**body, 'review': False}).status_code == 201
        server.add_seed.assert_called_once_with(conversation.polis_id, body['text'])


def test_import_advice_keeps_input_rows_and_writes_nothing_until_confirmed(admin_client, conversation):
    server, participant = _upstream()
    server.bulk_add_seeds.return_value = (2, [], 0)
    path = f'/api/v1/admin/conversations/{conversation.id}/statement-imports'
    body = {'statements': ['Approved seed', 'Dogs bark.', 'dogs bark.', '=Should editors help?']}
    with (
        patch('app._polis_server_client', return_value=server),
        patch('app.PolisParticipantClient', return_value=participant),
    ):
        response = admin_client.post(path, json={**body, 'review': True})
        assert response.status_code == 200
        assert response.json['data'] == {'advice': [{'row': 4, 'checks': ['form']}]}
        assert not AuditEvent.query.count()
        server.bulk_add_seeds.assert_not_called()
        added = admin_client.post(path, json={**body, 'review': False})
        assert added.json['data']['outcome']['imported'] == 2
        server.bulk_add_seeds.assert_called_once_with(
            conversation.polis_id, ['Dogs bark.', '=Should editors help?'],
        )


def test_seed_advice_is_best_effort_and_language_scoped(admin_client, conversation, caplog):
    server, _ = _upstream()
    server.add_seed.return_value = (42, True)
    path = f'/api/v1/admin/conversations/{conversation.id}/statements'
    body = {'text': 'Should editors help?', 'derivedFromId': None, 'review': True}
    with (patch('app._polis_server_client', return_value=server),
          patch('services.admin_statements.advise', side_effect=ValueError(body['text'])) as advisor):
        conversation.language = 'fr'
        db.session.commit()
        assert admin_client.post(path, json=body).status_code == 201
        advisor.assert_not_called()
        conversation.language = 'en-GB'
        db.session.commit()
        assert admin_client.post(path, json=body).status_code == 201
        advisor.assert_called_once_with(body['text'])
        assert body['text'] not in caplog.text
        assert admin_client.post(path, json={**body, 'review': 1}).status_code == 400
        assert server.add_seed.call_count == 2


def test_bulk_calibration_preserves_the_three_exceptions_and_points_to_actual_problems(
    admin_client, conversation,
):
    """Authored analogues of the five first-pass flags in #314."""
    server, participant = _upstream()
    path = f'/api/v1/admin/conversations/{conversation.id}/statement-imports'
    statements = [
        'Any library the city builds should offer study rooms.',
        'The council should apply the same fees to every borrower.',
        'Students benefit even if they never visit the building.',
        'The city takes donations without returning any.',
        'Libraries should publish what visitors request and where coverage is thin.',
    ]
    with (patch('app._polis_server_client', return_value=server),
          patch('app.PolisParticipantClient', return_value=participant)):
        response = admin_client.post(path, json={'statements': statements, 'review': True})
    assert response.status_code == 200 and response.cache_control.no_store
    assert response.json['data']['advice'] == [
        {'row': 4, 'checks': ['scope']}, {'row': 5, 'checks': ['atomicity']},
    ]
    server.bulk_add_seeds.assert_not_called()
