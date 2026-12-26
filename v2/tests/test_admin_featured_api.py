"""Featured statement administration API contract tests."""

from unittest.mock import MagicMock, patch

from db import AdminRole, Argument, ArgumentVote, AuditEvent, FeaturedStatement, db
from tests.conftest import login


def _candidate(statement_id=12):
    return {
        'tid': statement_id,
        'text': 'A candidate statement',
        'is_seed': True,
        'n_agree': 3,
        'n_pass': 2,
        'n_disagree': 1,
        'n_votes': 6,
    }


def test_featured_workspace_reports_transparent_candidate_metrics(
    admin_client, conversation,
):
    selected = FeaturedStatement(
        conversation_id=conversation.id,
        polis_statement_id=11,
        statement_text='Selected statement',
        confirmed_by_admin=True,
    )
    db.session.add(selected)
    db.session.flush()
    db.session.add(Argument(
        featured_statement_id=selected.id,
        proposer_pseudonym='quiet-otter',
        body='Supporting context',
        side='pro',
    ))
    db.session.commit()
    conversation.phase_argument_mapping = True
    conversation.phase_informed_voting = True
    conversation.phase6_polis_conversation_id = 'live-featured-round'
    db.session.commit()
    server = MagicMock()
    server.get_hidden_statement_ids.return_value = {conversation.polis_id: {11}}
    server.get_featured_candidates.return_value = [_candidate()]
    with patch('app._polis_server_client', return_value=server):
        response = admin_client.get(
            f'/api/v1/admin/conversations/{conversation.id}/featured-statements',
        )

    assert response.status_code == 200
    data = response.get_json()['data']
    assert data['dataAvailability'] == {'candidates': True}
    assert data['phase'] == {
        'argumentMappingActive': True,
        'informedVotingLive': True,
    }
    assert data['guidance']['recommendedCount'] == 15
    assert data['guidance']['agreementFloor'] == 10
    assert data['guidance']['agreementMarkShare'] == 0.7
    # 3 agree + 1 disagree is below the floor: the API withholds the share and the split
    # it could be worked back from (D6); only the total stays.
    assert data['candidates'][0]['votes'] == {
        'agree': None, 'pass': None, 'disagree': None, 'total': 6,
        'agreementPercent': None, 'agreementMarked': False,
    }
    assert data['selected'][0]['hidden'] is True
    assert data['selected'][0]['arguments'][0]['proposerPseudonym'] == 'quiet-otter'
    assert 'participant_id' not in response.text
    assert 'divisiv' not in response.text.lower()


def test_candidate_unavailability_is_distinct_from_empty(
    admin_client, conversation,
):
    server = MagicMock()
    server.get_featured_candidates.return_value = None
    with patch('app._polis_server_client', return_value=server):
        response = admin_client.get(
            f'/api/v1/admin/conversations/{conversation.id}/featured-statements',
        )

    data = response.get_json()['data']
    assert data['dataAvailability']['candidates'] is False
    assert data['candidates'] == []


def test_scoped_moderator_selects_verified_statement_idempotently(
    client, conversation, participant,
):
    db.session.add(AdminRole(
        participant_id=participant.id,
        conversation_id=conversation.id,
        role='moderator',
    ))
    db.session.commit()
    login(client, 'testuser')
    endpoint = (
        f'/api/v1/admin/conversations/{conversation.id}/featured-statements/12'
    )
    with patch('app._statement_text_and_meta', return_value=({12: 'Verified text'}, set())):
        first = client.put(endpoint, json={'source': 'system'})
        replay = client.put(endpoint, json={'source': 'system'})

    assert first.status_code == replay.status_code == 200
    assert first.get_json()['data']['changed'] is True
    assert replay.get_json()['data']['changed'] is False
    row = FeaturedStatement.query.filter_by(
        conversation_id=conversation.id, polis_statement_id=12,
    ).one()
    assert row.statement_text == 'Verified text'
    assert row.suggested_by_system is True
    assert AuditEvent.query.filter_by(
        operation='featured.select', conversation_id=conversation.id,
    ).count() == 1


def test_select_rejects_unknown_statement_and_rolls_back_failed_live_sync(
    admin_client, conversation,
):
    endpoint = (
        f'/api/v1/admin/conversations/{conversation.id}/featured-statements/12'
    )
    with patch('app._statement_text_and_meta', return_value=({}, set())):
        unknown = admin_client.put(endpoint, json={'source': 'manual'})

    conversation.phase_informed_voting = True
    conversation.phase6_polis_conversation_id = 'phase6round'
    db.session.commit()
    with (
        patch('app._statement_text_and_meta', return_value=({12: 'Verified text'}, set())),
        patch('app._sync_phase6_featured', return_value=(False, 'sync offline')),
    ):
        failed = admin_client.put(endpoint, json={'source': 'manual'})

    assert unknown.status_code == 404
    assert failed.status_code == 502
    assert failed.get_json()['error']['message'] == 'sync offline'
    assert FeaturedStatement.query.filter_by(
        conversation_id=conversation.id, polis_statement_id=12,
    ).first() is None


def test_remove_selection_enforces_last_featured_invariant(
    admin_client, conversation,
):
    conversation.phase_argument_mapping = True
    selected = FeaturedStatement(
        conversation_id=conversation.id,
        polis_statement_id=11,
        statement_text='Selected statement',
        confirmed_by_admin=True,
    )
    db.session.add(selected)
    db.session.commit()
    endpoint = (
        f'/api/v1/admin/conversations/{conversation.id}/featured-selections/{selected.id}'
    )

    protected = admin_client.delete(endpoint)
    second = FeaturedStatement(
        conversation_id=conversation.id,
        polis_statement_id=12,
        statement_text='Second statement',
        confirmed_by_admin=True,
    )
    db.session.add(second)
    db.session.commit()
    removed = admin_client.delete(endpoint)

    assert protected.status_code == 409
    assert removed.status_code == 200
    assert removed.get_json()['data']['removed'] is True
    assert db.session.get(FeaturedStatement, selected.id) is None


def test_argument_visibility_is_idempotent_and_audited(
    admin_client, conversation,
):
    selected = FeaturedStatement(
        conversation_id=conversation.id,
        polis_statement_id=11,
        statement_text='Selected statement',
        confirmed_by_admin=True,
    )
    db.session.add(selected)
    db.session.flush()
    argument = Argument(
        featured_statement_id=selected.id,
        body='Supporting context', side='pro', hidden=False,
    )
    db.session.add(argument)
    db.session.commit()
    endpoint = (
        f'/api/v1/admin/conversations/{conversation.id}/featured-arguments/{argument.id}'
    )

    first = admin_client.put(endpoint, json={'hidden': True})
    replay = admin_client.put(endpoint, json={'hidden': True})

    assert first.status_code == replay.status_code == 200
    assert first.get_json()['data']['changed'] is True
    assert replay.get_json()['data']['changed'] is False
    assert db.session.get(Argument, argument.id).hidden is True
    assert AuditEvent.query.filter_by(
        operation='argument.moderate', conversation_id=conversation.id,
    ).count() == 1


def test_duplicate_decision_is_scoped_reversible_and_never_transfers_ratings(
    admin_client, conversation, participant,
):
    from app import _attach_report_arguments

    selected, other = (FeaturedStatement(conversation_id=conversation.id, polis_statement_id=tid,
                                         statement_text='Topic', confirmed_by_admin=True)
                       for tid in (11, 12))
    kept = Argument(featured_statement=selected, body='A proposal', side='pro', proposer_pseudonym='owl')
    copy = Argument(featured_statement=selected, body='A proposal!', side='pro', proposer_pseudonym='bear')
    opposite = Argument(featured_statement=selected, body='A proposal', side='con')
    elsewhere = Argument(featured_statement=other, body='A proposal', side='pro')
    hidden = Argument(featured_statement=selected, body='A proposal', side='pro', hidden=True)
    rating = ArgumentVote(argument=copy, participant_id=participant.id)
    db.session.add_all([kept, copy, opposite, elsewhere, hidden, rating])
    db.session.commit()
    base = f'/api/v1/admin/conversations/{conversation.id}/featured-arguments/'

    def combine(duplicate, survivor):
        return admin_client.put(base + str(duplicate.id), json={'hidden': True, 'duplicateOf': survivor})

    for invalid in (False, None, '1', 0, copy.id):
        assert combine(copy, invalid).status_code == 400
    for invalid in (opposite.id, elsewhere.id, hidden.id, 99999):
        assert combine(copy, invalid).status_code == 404
    assert not copy.hidden
    assert admin_client.put(base + str(copy.id), json={
        'hidden': False, 'duplicateOf': kept.id,
    }).status_code == 400

    assert combine(copy, kept.id).get_json()['data']['changed']
    assert not combine(copy, kept.id).get_json()['data']['changed']
    assert combine(kept, copy.id).status_code == 404
    event = AuditEvent.query.filter_by(operation='argument.moderate').one()
    assert event.detail['duplicate_of'] == kept.id
    assert copy.hidden and not kept.hidden
    assert copy.proposer_pseudonym == 'bear' and copy.body == 'A proposal!'
    assert copy.votes == [rating] and not kept.votes
    output = {'statements': [{'fs_id': selected.id}]}
    _attach_report_arguments(output)
    assert output['statements'][0]['arguments']['pro'] == ['A proposal']
    assert admin_client.put(base + str(copy.id), json={'hidden': False}).status_code == 200
    _attach_report_arguments(output)
    assert output['statements'][0]['arguments']['pro'] == ['A proposal!', 'A proposal']


def test_argument_deletion_is_conversation_scoped(admin_client, conversation):
    selected = FeaturedStatement(
        conversation_id=conversation.id,
        polis_statement_id=11,
        statement_text='Selected statement',
        confirmed_by_admin=True,
    )
    db.session.add(selected)
    db.session.flush()
    argument = Argument(
        featured_statement_id=selected.id,
        body='Supporting context', side='pro', hidden=False,
    )
    db.session.add(argument)
    db.session.commit()
    endpoint = (
        f'/api/v1/admin/conversations/{conversation.id}/featured-arguments/{argument.id}'
    )

    missing = admin_client.delete(endpoint.replace(
        f'conversations/{conversation.id}', 'conversations/999',
    ))
    removed = admin_client.delete(endpoint)

    assert missing.status_code == 404
    assert removed.status_code == 200
    assert removed.get_json()['data']['deleted'] is True
    assert db.session.get(Argument, argument.id) is None


def test_agreement_is_withheld_below_the_floor_and_shown_from_it():
    from services.admin_featured import agreement
    assert agreement(6, 3, floor=10, mark_share=0.7) == (None, False)
    assert agreement(0, 0, floor=10, mark_share=0.7) == (None, False)
    assert agreement(7, 3, floor=10, mark_share=0.7) == (70, True)


def test_agreement_is_rounded_once_half_up():
    from services.admin_featured import agreement
    # 49/76 = 64.47%: one rounding gives 64; rounding to 64.5 first would show 65.
    assert agreement(49, 27, floor=10, mark_share=0.7)[0] == 64
    # 5/11 = 45.45%: 45, not 46.
    assert agreement(5, 6, floor=10, mark_share=0.7)[0] == 45
    # an exact half goes up: 1/8 = 12.5% -> 13
    assert agreement(1, 7, floor=1, mark_share=0.7)[0] == 13


def test_agreement_mark_uses_the_exact_share():
    from services.admin_featured import agreement
    assert agreement(7, 3, floor=10, mark_share=0.7)[1] is True      # exactly 0.7
    assert agreement(69, 31, floor=10, mark_share=0.7)[1] is False   # 0.69
    # 20/29 = 68.97% shows as 69 and is not marked; 0.7 of 30 is 21
    assert agreement(20, 9, floor=10, mark_share=0.7) == (69, False)
    assert agreement(21, 9, floor=10, mark_share=0.7) == (70, True)


def test_agreement_floor_and_mark_share_are_settings(admin_client, conversation, app):
    app.config['REPORTING_MIN_TOTAL'] = 4
    app.config['REPORTING_LABEL_SHARE'] = 0.75
    server = MagicMock()
    server.get_featured_candidates.return_value = [_candidate()]
    try:
        with patch('app._polis_server_client', return_value=server):
            data = admin_client.get(
                f'/api/v1/admin/conversations/{conversation.id}/featured-statements',
            ).get_json()['data']
    finally:
        app.config.pop('REPORTING_MIN_TOTAL')
        app.config.pop('REPORTING_LABEL_SHARE')

    assert data['guidance']['agreementFloor'] == 4
    assert data['guidance']['agreementMarkShare'] == 0.75
    assert data['candidates'][0]['votes']['agreementPercent'] == 75
    assert data['candidates'][0]['votes']['agreementMarked'] is True
    # At the floor the split is shown again.
    assert data['candidates'][0]['votes']['agree'] == 3


def test_featured_split_is_shown_from_the_floor(admin_client, conversation):
    server = MagicMock()
    server.get_featured_candidates.return_value = [
        {**_candidate(12), 'n_agree': 7, 'n_pass': 30, 'n_disagree': 2, 'n_votes': 39},
        {**_candidate(13), 'n_agree': 7, 'n_pass': 0, 'n_disagree': 3, 'n_votes': 10},
    ]
    with patch('app._polis_server_client', return_value=server):
        votes = [row['votes'] for row in admin_client.get(
            f'/api/v1/admin/conversations/{conversation.id}/featured-statements',
        ).get_json()['data']['candidates']]

    # 9 agree or disagree among 39 responses: the base of the split is 9, so it is withheld.
    assert votes[0] == {
        'agree': None, 'pass': None, 'disagree': None, 'total': 39,
        'agreementPercent': None, 'agreementMarked': False,
    }
    assert votes[1] == {
        'agree': 7, 'pass': 0, 'disagree': 3, 'total': 10,
        'agreementPercent': 70, 'agreementMarked': True,
    }


def _featured_advice(admin_client, conversation, responses):
    server = MagicMock()
    server.get_featured_candidates.return_value = [
        {**_candidate(tid), 'n_agree': agree, 'n_pass': passed, 'n_disagree': disagree,
         'n_votes': agree + passed + disagree}
        for tid, agree, passed, disagree in responses
    ]
    with patch('app._polis_server_client', return_value=server):
        data = admin_client.get(
            f'/api/v1/admin/conversations/{conversation.id}/featured-statements',
        ).get_json()['data']
    assert data['selected'] == []
    return data['guidance']['advice']


def test_advice_ranks_both_sides_in_explore_order_and_counts_no_opinion(admin_client, conversation):
    # Rows arrive out of order. 2 and 3 tie on 70% agree (14/20 and 7/10),
    # and both edges of the 60–80% range count on either side.
    responses = [
        (7, 5, 10, 5), (6, 5, 0, 5), (5, 9, 0, 1), (4, 8, 0, 2),
        (3, 7, 0, 3), (2, 14, 2, 4), (1, 2, 0, 8), (0, 6, 0, 4),
        (8, 7, 1, 2),  # ten responses, but a withheld split: absent from every view
    ]
    advice = _featured_advice(admin_client, conversation, responses)
    assert advice == {
        'minimumResponses': 10, 'clearMajorityPercent': 70, 'marginPoints': 10,
        'clearMajority': [2, 3, 0, 1, 4],
        'strongMajority': [5, 4, 2, 3, 0, 6, 7, 1],
        'divided': [6, 7, 0, 3, 2, 1, 4, 5],
    }
    assert _featured_advice(admin_client, conversation, reversed(responses)) == advice


def test_advice_keeps_ten_response_minimum_even_with_a_lower_floor(
    admin_client, conversation, app, monkeypatch,
):
    monkeypatch.setitem(app.config, 'REPORTING_MIN_TOTAL', 1)
    advice = _featured_advice(admin_client, conversation, [(1, 6, 0, 3), (2, 7, 1, 2)])
    assert advice['clearMajority'] == advice['strongMajority'] == advice['divided'] == [2]


def test_advice_tracks_the_report_line_without_rounding(admin_client, conversation, monkeypatch):
    from fractions import Fraction

    from services import reporting_rules

    monkeypatch.setattr(reporting_rules, 'CLEAR_MAJORITY_BANDED_SHARE', Fraction(3, 4))
    advice = _featured_advice(admin_client, conversation, [
        (0, 649, 0, 351), (1, 13, 0, 7), (2, 3, 0, 9), (3, 851, 0, 149),
    ])
    assert advice['clearMajorityPercent'] == 75
    assert advice['clearMajority'] == [2, 1]
