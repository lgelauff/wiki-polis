"""The site-admin report preview before the informed opinion round (#598).

Before Phase 6 has results, the preview shows the Explore round's tallies for the featured
statements once Explore is over, and their arguments once the Arguments phase is over; the
informed-round sections know that round is missing. The final report for routes without
informed voting also uses the Explore round.
"""

import json
from datetime import datetime, timezone
from unittest.mock import MagicMock, call, patch

import pytest

from app import _current_phase6_results_filter
from tests.test_results_report_api import _results
from db import (
    Argument, ArgumentVote, FeaturedStatement, Participant, Participation, StatementProvenance,
    StatementRevision, db,
)


def _url(conversation):
    return f'/api/v1/admin/conversations/{conversation.id}/report-preview'


def _server(*, counts, hidden=(), approved=(), participants=30):
    """A Polis stats client: Explore counts per tid, and the approved and hidden Explore
    statements."""
    server = MagicMock()
    server.get_round_vote_counts.side_effect = (
        lambda _zinvite, tids, _pids: {tid: counts[tid] for tid in tids if tid in counts}
    )
    server.get_round_participant_count.return_value = participants
    server.get_polis_stats.return_value = None
    server.get_valid_vote_count.return_value = 120
    server.get_statements.return_value = (
        [], [{'tid': tid, 'txt': f'Statement {tid}'} for tid in approved],
        [{'tid': tid, 'txt': f'Statement {tid}'} for tid in hidden],
    )
    return server


def _counts(agree, disagree, pass_):
    return {'n_agree': agree, 'n_disagree': disagree, 'n_pass': pass_,
            'n_voters': agree + disagree + pass_}


def _featured(conversation):
    """Three confirmed featured statements (Explore tids 1-3), one unconfirmed (tid 4)."""
    rows = [
        FeaturedStatement(conversation_id=conversation.id, polis_statement_id=tid,
                          statement_text=f'Statement {tid}', confirmed_by_admin=tid != 4)
        for tid in (1, 2, 3, 4)
    ]
    db.session.add_all(rows)
    db.session.commit()
    return rows


def _voters(count):
    people = [Participant(mw_user_id=1000 + i, mw_username=f'voter{i}', xid=f'xid-{i}')
              for i in range(count)]
    db.session.add_all(people)
    db.session.commit()
    return people


def _after_arguments(conversation):
    """Explore and Arguments are over: the process is in the cleanup pause."""
    conversation.phase_submission = False
    conversation.phase_argument_mapping = False
    conversation.phase_cleanup = True
    db.session.commit()


def _with_arguments(featured):
    voters = _voters(2)
    strong = Argument(featured_statement_id=featured.id, proposer_pseudonym='calm-heron',
                      side='pro', body='Strong reason for')
    db.session.add(strong)
    db.session.flush()
    db.session.add_all([ArgumentVote(argument_id=strong.id, participant_id=p.id)
                        for p in voters])
    db.session.commit()


def test_preview_before_the_informed_round_shows_the_explore_round(
    admin_client, conversation,
):
    _after_arguments(conversation)
    one, two, three, _ = _featured(conversation)
    voters = _voters(2)
    strong = Argument(featured_statement_id=one.id, proposer_pseudonym='calm-heron',
                      side='pro', body='Strong reason for')
    weak = Argument(featured_statement_id=one.id, proposer_pseudonym='brave-lynx',
                    side='pro', body='Weak reason for')
    hidden = Argument(featured_statement_id=one.id, proposer_pseudonym='odd-newt',
                      side='con', body='Hidden reason against', hidden=True)
    against = Argument(featured_statement_id=one.id, proposer_pseudonym=None,
                       side='con', body='Reason against')
    db.session.add_all([weak, strong, hidden, against])
    db.session.flush()
    db.session.add_all([ArgumentVote(argument_id=strong.id, participant_id=p.id)
                        for p in voters])
    db.session.commit()
    server = _server(
        counts={1: _counts(12, 5, 3), 2: _counts(4, 2, 1)},  # tid 2 is below the floor
        hidden={3},
    )

    with patch('app._polis_server_client', return_value=server):
        data = admin_client.get(_url(conversation)).get_json()['data']

    assert data['resultsAvailable'] is True
    assert data['dataAvailability']['informedRound'] == 'pending'
    assert data['context']['sources'] == ['submission', 'argument_mapping']
    assert data['participation'] == {'initialRound': 30, 'informedRound': None}
    # The hidden Explore statement (tid 3) and the unconfirmed one (tid 4) are not reported.
    assert data['moderation']['excludedStatements'] == 1
    rows = {row['featuredStatementId']: row for row in data['statements']}
    assert set(rows) == {one.id, two.id}
    # A preview comes before the final report: 60%, 15% and 25% are served as bands.
    assert rows[one.id]['initial']['percentages'] == {
        'agree': {'lower': 60, 'upper': 70},
        'pass': {'lower': 10, 'upper': 20},
        'disagree': {'lower': 20, 'upper': 30},
    }
    assert rows[one.id]['initial']['counts']['voters'] == {'lower': 20, 'upper': 24}
    # Below the floor nothing is shown, not even a count.
    assert rows[two.id]['initial'] == {'counts': None, 'percentages': None, 'belowFloor': True}
    for row in rows.values():
        assert row['informed'] is None
        assert row['agreementShift'] is None
        # Per-statement totals only: nothing about how any one person voted.
        assert row['viewerChoice'] is None
        assert row['viewerGroupChoice'] is None
        assert row['personalDelta'] is None
    assert data['viewer'] == {'participating': False, 'pseudonym': None, 'revealState': None}
    assert data['opinionGroups'] == []
    # Most supported first; hidden arguments never; text only.
    assert rows[one.id]['arguments'] == {
        'for': ['Strong reason for', 'Weak reason for'], 'against': ['Reason against'],
    }
    assert rows[two.id]['arguments'] == {'for': [], 'against': []}
    serialized = json.dumps(data)
    for name in ('calm-heron', 'brave-lynx', 'odd-newt', 'Hidden reason against', 'voter0'):
        assert name not in serialized
    assert conversation.polis_id not in serialized
    # The moderation filter was read from the Explore round, the round the page uses.
    server.get_statements.assert_called_with(conversation.polis_id)


def test_preview_while_explore_is_open_shows_no_results(admin_client, conversation):
    conversation.phase_submission = True
    db.session.commit()
    _featured(conversation)
    server = _server(counts={1: _counts(12, 5, 3)})

    with patch('app._polis_server_client', return_value=server):
        data = admin_client.get(_url(conversation)).get_json()['data']

    assert data['resultsAvailable'] is False
    assert data['statements'] == []
    server.get_round_vote_counts.assert_not_called()


def test_preview_while_arguments_are_open_leaves_them_out(admin_client, conversation):
    conversation.phase_argument_mapping = True
    db.session.commit()
    one = _featured(conversation)[0]
    _with_arguments(one)

    with patch('app._polis_server_client',
               return_value=_server(counts={1: _counts(12, 5, 3)})):
        data = admin_client.get(_url(conversation)).get_json()['data']

    assert data['resultsAvailable'] is True
    assert data['context']['sources'] == ['submission']
    assert all(row['arguments'] == {'for': [], 'against': []} for row in data['statements'])
    assert 'Strong reason for' not in json.dumps(data)


def test_preview_without_featured_statements_still_has_no_results(admin_client, conversation):
    _after_arguments(conversation)
    with patch('app._polis_server_client', return_value=_server(counts={})):
        data = admin_client.get(_url(conversation)).get_json()['data']

    assert data['resultsAvailable'] is False
    assert data['statements'] == []
    assert data['context']['sources'] == []


def test_explore_results_degrade_without_the_results_database(admin_client, conversation):
    _after_arguments(conversation)
    _featured(conversation)
    server = _server(counts={})
    server.get_round_vote_counts.side_effect = None
    server.get_round_vote_counts.return_value = None
    server.get_statements.return_value = None

    with patch('app._polis_server_client', return_value=server):
        data = admin_client.get(_url(conversation)).get_json()['data']

    assert data['resultsAvailable'] is True
    assert data['dataAvailability']['detailedCounts'] is False
    assert all(row['initial'] is None for row in data['statements'])


def test_a_route_without_the_informed_round_skips_it(admin_client, conversation):
    conversation.phase_route = 'no_informed_vote'
    _after_arguments(conversation)
    one = _featured(conversation)[0]
    _with_arguments(one)
    server = _server(counts={1: _counts(12, 5, 3), 5: _counts(9, 1, 0)}, approved=(1, 5, 6))
    # Tid 6 is a meta statement: never a row (#760).
    server.get_statements.return_value[1][2]['is_meta'] = True

    with patch('app._polis_server_client', return_value=server):
        data = admin_client.get(_url(conversation)).get_json()['data']

    assert data['dataAvailability']['informedRound'] == 'skipped'
    assert data['context']['sources'] == ['submission', 'argument_mapping']
    # Every approved Explore statement, featured or not, in Explore order (#760).
    assert [(row['statementId'], row['featuredStatementId']) for row in data['statements']] == [
        (1, one.id), (5, None),
    ]
    by_tid = {row['statementId']: row for row in data['statements']}
    assert by_tid[5]['statement'] == 'Statement 5'
    assert by_tid[5]['number'] == 5
    assert by_tid[5]['initial']['percentages']['agree'] == {'lower': 90, 'upper': 100}
    assert by_tid[1]['arguments']['for'] == ['Strong reason for']
    assert by_tid[5]['arguments'] == {'for': [], 'against': []}


# The public results payload's keys before #598; the preview adds to them, nothing else does.
_PUBLIC_CONTEXT = {'phase', 'status', 'method'}
_PUBLIC_AVAILABILITY = {'detailedCounts', 'opinionGroups', 'personalLens', 'responseFloor'}
_PUBLIC_STATEMENT = {
    'statementId', 'featuredStatementId', 'statement', 'initial', 'informed', 'agreementShift',
    'viewerChoice', 'viewerGroupChoice', 'viewerMatchesGroup', 'personalDelta',
    'originalStatement',
    'clearMajority',                                 # #699: the server's clear-majority listing
    'number',                                        # #728: the statement number
}


def _assert_public_shape(data, *, explore_only=False):
    assert set(data['context']) == _PUBLIC_CONTEXT
    expected_availability = _PUBLIC_AVAILABILITY | ({'informedRound'} if explore_only else set())
    assert set(data['dataAvailability']) == expected_availability
    for row in data['statements']:
        assert set(row) == _PUBLIC_STATEMENT


@pytest.mark.parametrize('snapshot', [None, {'excluded_tids': [1], 'excluded_pids': []}])
def test_legacy_explore_report_recovers_current_moderation(client, conversation, snapshot):
    conversation.phase_route = 'no_informed_vote'
    conversation.active = False
    conversation.phase_public_results = True
    conversation.closed_at = datetime.now(timezone.utc)
    conversation.report_filter_snapshot = snapshot
    db.session.commit()
    one, *_ = _featured(conversation)
    _with_arguments(one)
    server = _server(counts={1: _counts(12, 5, 3)}, hidden={2, 3}, approved=(1,))

    with patch('app._polis_server_client', return_value=server):
        data = client.get('/api/v1/conversations/test-conv/results').get_json()['data']

    assert data['resultsAvailable'] is True
    assert data['dataAvailability']['informedRound'] == 'skipped'
    assert 'Explore round' in data['context']['method']
    assert data['participation']['initialRound'] == 30
    assert data['participation']['informedRound'] is None
    assert 'matchedRounds' not in data['participation']
    _assert_public_shape(data, explore_only=True)
    assert len(data['statements']) == 1
    row = data['statements'][0]
    assert row['featuredStatementId'] == one.id
    assert row['initial'] == {
        'counts': None,
        'percentages': {'agree': 60, 'pass': 15, 'disagree': 25},
        'belowFloor': False,
    }
    assert row['informed'] is None
    assert row['agreementShift'] is None
    assert 'Strong reason for' not in json.dumps(data)
    # For the moderation filter, the listed statements (#760: no list was saved at
    # publication) and the timeline's statement counts (#728).
    assert server.get_statements.call_args_list == [call(conversation.polis_id)] * 3
    # The results read, then the timeline's responses over the published statements (#728).
    assert server.get_round_vote_counts.call_args_list[0] == call(conversation.polis_id, [1], [])
    assert server.get_round_vote_counts.call_count == 2
    db.session.refresh(conversation)
    assert conversation.report_filter_snapshot == snapshot


def test_final_report_counts_the_timeline_and_numbers_its_statements(admin_client, conversation):
    """#728: statements published (pending ones too) and hidden by moderation, meta
    statements left out; visible arguments only; responses to published, non-meta
    statements. "+N" counts what the moderation note counts. Each statement's number is
    its Explore one."""
    conversation.phase_route = 'no_informed_vote'
    conversation.active = False
    conversation.phase_public_results = True
    conversation.closed_at = datetime.now(timezone.utc)
    db.session.commit()
    one, *_ = _featured(conversation)
    _with_arguments(one)
    db.session.add(Argument(featured_statement_id=one.id, side='con', body='Hidden', hidden=True))
    db.session.commit()
    server = _server(counts={
        1: _counts(12, 5, 3), 7: _counts(2, 1, 1), 5: _counts(9, 9, 9), 9: _counts(9, 9, 9),
    })
    server.get_statements.return_value = (
        [{'tid': 7}],
        [{'tid': tid, 'txt': f'Statement {tid}'} for tid in (1, 2, 3)]
        + [{'tid': 9, 'txt': 'Meta', 'is_meta': True}],
        [{'tid': 5}],
    )

    with patch('app._polis_server_client', return_value=server):
        data = admin_client.get('/api/v1/conversations/test-conv/results').get_json()['data']

    assert data['contributions'] == {
        'statements': {'published': 4, 'unpublished': 1},
        'arguments': 1,
        'responses': {'initial': 24, 'informed': None},
    }
    assert data['contributions']['statements']['unpublished'] == data['moderation']['excludedStatements']
    assert [row['number'] for row in data['statements']] == [1, 2, 3]


def _closed_with_families(conversation):
    """A closed Explore-only consultation: 2 is based on 1, 4 on 2; 3 stands alone."""
    conversation.phase_route = 'no_informed_vote'
    conversation.active = False
    conversation.phase_public_results = True
    conversation.closed_at = datetime.now(timezone.utc)
    db.session.add_all([
        StatementProvenance(conversation_id=conversation.id, polis_statement_id=2, derived_from_tid=1),
        StatementProvenance(conversation_id=conversation.id, polis_statement_id=4, derived_from_tid=2),
    ])
    db.session.commit()
    _featured(conversation)
    server = _server(counts={1: _counts(12, 5, 3), 2: _counts(4, 4, 0), 4: _counts(8, 2, 0)})
    server.get_statements.return_value = (
        [], [{'tid': tid, 'txt': f'Statement {tid}', 'is_seed': tid == 1} for tid in (1, 2, 3, 4)]
        + [{'tid': 9, 'txt': 'Meta', 'is_meta': True}], [],
    )
    # 12 people answered 2 and 4: 11 of them moved from disagree to agree.
    server.get_answer_pair_counts.return_value = {(2, 4): {(1, -1): 11, (-1, -1): 1}}
    return server


def test_full_report_carries_statement_families(admin_client, conversation):
    """#729: the published Explore statements as families, with the paired edit test."""
    server = _closed_with_families(conversation)

    with patch('app._polis_server_client', return_value=server):
        data = admin_client.get('/api/v1/conversations/test-conv/results').get_json()['data']

    families = data['statementFamilies']
    assert (families['statements'], families['families']) == (4, 2)
    assert [(w['number'], w['depth'], w['agree'], w['change'])
            for w in families['list'][0]['wordings']] == [
        (1, 0, 60, None), (2, 1, None, None), (4, 2, 80, 'up'),
    ]
    assert families['edits'] == [
        {'start': 'organizers', 'edits': 2, 'more': 1, 'less': 0},
        {'start': 'participants', 'edits': 0, 'more': 0, 'less': 0},
    ]
    server.get_answer_pair_counts.assert_called_once_with(conversation.polis_id, [1, 2, 4], [])


def test_statement_families_show_a_corrected_statement_in_its_latest_wording(admin_client, conversation):
    """Owner Q57: a corrected statement (#600) in a family carries its latest wording and
    its round-1 wording, as its card does; the others carry no original."""
    server = _closed_with_families(conversation)
    db.session.add_all([
        StatementRevision(conversation_id=conversation.id, polis_statement_id=2,
                          old_text='Statement 2', new_text='Statement two'),
        StatementRevision(conversation_id=conversation.id, polis_statement_id=2,
                          old_text='Statement two', new_text='Statement two, corrected'),
    ])
    db.session.commit()

    with patch('app._polis_server_client', return_value=server):
        data = admin_client.get('/api/v1/conversations/test-conv/results').get_json()['data']

    assert [(w['number'], w['statement'], w['originalStatement'])
            for w in data['statementFamilies']['list'][0]['wordings']] == [
        (1, 'Statement 1', None), (2, 'Statement two, corrected', 'Statement 2'), (4, 'Statement 4', None),
    ]


def test_a_report_without_an_informed_vote_lists_every_approved_statement(admin_client, conversation):
    """#760: on the short route with nothing featured, the published report lists the
    approved Explore statements in Explore order: not the meta statements, not pending or
    hidden ones, and only those saved at publication. A corrected statement shows its
    latest wording, as a featured one does; the row's number is its Explore one."""
    conversation.phase_route = 'short_results'
    conversation.active = False
    conversation.phase_public_results = True
    conversation.closed_at = datetime.now(timezone.utc)
    conversation.report_filter_snapshot = {
        'round': 'submission', 'excluded_tids': [3], 'excluded_pids': [], 'listed_tids': [2, 5, 1],
    }
    db.session.add(StatementRevision(conversation_id=conversation.id, polis_statement_id=5,
                                     old_text='Statement 5', new_text='Statement five'))
    db.session.commit()
    server = _server(counts={1: _counts(12, 5, 3), 2: _counts(4, 2, 1), 5: _counts(10, 0, 0)},
                     hidden={3}, approved=(1, 2, 5, 6))
    server.get_statements.return_value[0].append({'tid': 7, 'txt': 'Pending'})

    with patch('app._polis_server_client', return_value=server):
        data = admin_client.get('/api/v1/conversations/test-conv/results').get_json()['data']

    assert data['resultsAvailable'] is True
    assert data['dataAvailability']['informedRound'] == 'skipped'
    assert [(row['statementId'], row['featuredStatementId'], row['number'], row['statement'])
            for row in data['statements']] == [
        (1, None, 1, 'Statement 1'), (2, None, 2, 'Statement 2'), (5, None, 5, 'Statement five'),
    ]
    assert data['statements'][2]['originalStatement'] == 'Statement 5'
    assert data['statements'][0]['initial']['counts']['voters'] == 20
    assert server.get_round_vote_counts.call_args_list[0] == call(conversation.polis_id, [1, 2, 5], [])


def test_the_published_list_leaves_out_meta_and_unapproved_statements(admin_client, conversation):
    """#760: what publication saves is the approved, non-meta statements the filter keeps."""
    conversation.phase_route = 'short_results'
    conversation.phase_public_results = True
    db.session.commit()
    server = _server(counts={}, hidden={3}, approved=(1, 2, 6))
    server.get_statements.return_value[1][2]['is_meta'] = True
    server.get_statements.return_value[0].append({'tid': 7, 'txt': 'Pending'})

    with patch('app._polis_server_client', return_value=server):
        response = admin_client.post(
            f'/api/v1/admin/conversations/{conversation.id}/publication',
            json=_PUBLICATION_CHECKS,
        )
    assert response.status_code == 201
    db.session.refresh(conversation)
    assert conversation.report_filter_snapshot['listed_tids'] == [1, 2]


def test_public_report_carries_no_statement_families(client, conversation):
    server = _closed_with_families(conversation)

    with patch('app._polis_server_client', return_value=server):
        data = client.get('/api/v1/conversations/test-conv/results').get_json()['data']

    assert 'statementFamilies' not in data
    server.get_answer_pair_counts.assert_not_called()


def test_legacy_explore_report_withholds_results_when_moderation_is_unavailable(
    client, conversation,
):
    conversation.phase_route = 'short_results'
    conversation.active = False
    conversation.phase_public_results = True
    conversation.closed_at = datetime.now(timezone.utc)
    db.session.commit()
    _featured(conversation)
    server = _server(counts={1: _counts(12, 5, 3)})
    server.get_statements.return_value = None

    with patch('app._polis_server_client', return_value=server):
        data = client.get('/api/v1/conversations/test-conv/results').get_json()['data']

    assert data['resultsAvailable'] is False
    assert data['statements'] == []
    server.get_round_vote_counts.assert_not_called()


_PUBLICATION_CHECKS = {
    'confirmedPreconditionIds': [
        'cleanup_reviewed_results', 'cleanup_moderated_flagged',
        'cleanup_reviewed_exclusions', 'cleanup_report_intro',
    ],
}


@pytest.mark.parametrize('route', ['no_informed_vote', 'short_results'])
def test_explore_report_uses_the_moderation_filter_frozen_at_publication(
    admin_client, conversation, route,
):
    conversation.phase_route = route
    conversation.phase_public_results = True
    db.session.commit()
    one, two, _, _ = _featured(conversation)
    server = _server(counts={1: _counts(12, 5, 3), 2: _counts(4, 2, 1)}, hidden={3},
                     approved=(1, 2))

    with patch('app._polis_server_client', return_value=server):
        response = admin_client.post(
            f'/api/v1/admin/conversations/{conversation.id}/publication',
            json=_PUBLICATION_CHECKS,
        )
    assert response.status_code == 201
    db.session.refresh(conversation)
    # No meta statement in this process: an empty list of them is saved with the filter.
    assert conversation.report_filter_snapshot == {
        'round': 'submission', 'excluded_tids': [3], 'excluded_pids': [],
        'listed_tids': [1, 2],
        'explore_meta': {'statements': [], 'counts': [], 'groups': None},
    }
    assert conversation.closed_at is not None
    server.get_statements.assert_any_call(conversation.polis_id)

    with patch('app._polis_server_client', return_value=server):
        published = admin_client.get('/api/v1/conversations/test-conv/results').get_json()['data']
    # Moderation changes after publication: tid 1 is hidden now, tid 3 is not, and tid 8
    # is newly approved (#760: the saved list holds).
    changed = _server(counts={1: _counts(12, 5, 3), 2: _counts(4, 2, 1)}, hidden={1},
                      approved=(2, 3, 8))
    with patch('app._polis_server_client', return_value=changed):
        data = admin_client.get('/api/v1/conversations/test-conv/results').get_json()['data']

    # The featured rows, their counts and the exclusion count are those of publication.
    assert data['statements'] == published['statements']
    assert data['moderation'] == published['moderation']
    # The statement list is still read, for the texts of the meta statements (#322), but
    # the rows follow the saved filter (tid 3), not today's moderation (tid 1).
    assert data['dataAvailability']['informedRound'] == 'skipped'
    assert data['moderation']['excludedStatements'] == 1
    rows = {row['featuredStatementId']: row for row in data['statements']}
    assert set(rows) == {one.id, two.id}
    assert rows[one.id]['initial']['counts']['voters'] == 20
    assert rows[two.id]['initial'] == {'counts': None, 'percentages': None, 'belowFloor': True}


def test_explore_publication_can_be_retried_when_moderation_is_unavailable(
    admin_client, conversation,
):
    conversation.phase_route = 'short_results'
    conversation.phase_public_results = True
    db.session.commit()
    server = _server(counts={})
    server.get_statements.return_value = None
    url = f'/api/v1/admin/conversations/{conversation.id}/publication'

    with patch('app._polis_server_client', return_value=server):
        response = admin_client.post(url, json=_PUBLICATION_CHECKS)
        assert response.status_code == 503
        db.session.refresh(conversation)
        assert conversation.active is True
        assert conversation.closed_at is None
        assert conversation.report_filter_snapshot is None

        server.get_statements.return_value = ([], [], [])
        assert admin_client.post(url, json=_PUBLICATION_CHECKS).status_code == 201


def test_preliminary_results_wait_for_an_informed_round(auth_client, participant, conversation):
    conversation.phase_public_results = True
    db.session.add(Participation(conversation_id=conversation.id, participant_id=participant.id,
                                 pseudonym='steady-otter'))
    db.session.commit()

    response = auth_client.get('/api/v1/conversations/test-conv/results')

    assert response.status_code == 409


def test_public_report_with_the_informed_round_carries_no_arguments(client, conversation):
    conversation.active = False
    conversation.phase_public_results = True
    conversation.closed_at = datetime.now(timezone.utc)
    conversation.phase6_polis_conversation_id = 'private-phase6-id'
    db.session.commit()
    featured = _featured(conversation)[0]
    _with_arguments(featured)
    results = _results()
    results['statements'][0]['fs_id'] = featured.id

    with patch('app._build_phase6_results', return_value=results):
        data = client.get('/api/v1/conversations/test-conv/results').get_json()['data']

    assert data['resultsAvailable'] is True
    _assert_public_shape(data)
    assert 'Strong reason for' not in json.dumps(data)


def test_full_report_carries_every_visible_argument_most_supported_first(admin_client, conversation):
    """#729: the full final report lists every visible argument per side, not only three;
    the public report (above) still carries none."""
    conversation.active = False
    conversation.phase_public_results = True
    conversation.closed_at = datetime.now(timezone.utc)
    conversation.phase6_polis_conversation_id = 'private-phase6-id'
    db.session.commit()
    featured = _featured(conversation)[0]
    _with_arguments(featured)
    db.session.add_all([Argument(featured_statement_id=featured.id, proposer_pseudonym=f'p{i}',
                                 side='pro', body=f'Reason {i}') for i in range(4)]
                       + [Argument(featured_statement_id=featured.id, side='pro', body='Hidden', hidden=True)])
    db.session.commit()
    results = _results()
    results['statements'][0]['fs_id'] = featured.id

    server = _server(counts={})
    server.get_matched_round_participant_count.return_value = 5
    server.get_round_opinion_math.return_value = None
    server.get_answer_change_counts.return_value = None
    server.get_answer_pair_counts.return_value = None
    with patch('app._build_phase6_results', return_value=results), \
            patch('app._polis_server_client', return_value=server):
        data = admin_client.get('/api/v1/conversations/test-conv/results').get_json()['data']

    row = next(item for item in data['statements'] if item['featuredStatementId'] == featured.id)
    assert row['arguments'] == {
        'for': ['Strong reason for', 'Reason 0', 'Reason 1', 'Reason 2', 'Reason 3'], 'against': [],
    }
    # The builder's rows are left as they were: a cached result never carries them.
    assert 'arguments' not in results['statements'][0]


def test_no_moderation_read_when_informed_round_is_absent(app, conversation):
    server = _server(counts={}, hidden={5})
    with patch('app._polis_server_client', return_value=server):
        assert _current_phase6_results_filter(conversation).excluded_tids == frozenset()
    server.get_statements.assert_not_called()


def test_preview_with_the_informed_round_includes_it(admin_client, conversation):
    conversation.phase_public_results = True
    conversation.phase6_polis_conversation_id = 'private-phase6-id'
    db.session.commit()

    with patch('app._build_phase6_results', return_value=_results()):
        data = admin_client.get(_url(conversation)).get_json()['data']

    assert data['dataAvailability']['informedRound'] == 'included'
    assert data['context']['sources'] == ['submission', 'informed_voting']


def test_preview_while_informed_voting_is_open_keeps_only_finished_rounds(admin_client, conversation):
    conversation.phase_informed_voting = True
    conversation.phase6_polis_conversation_id = 'private-phase6-id'
    db.session.commit()
    _featured(conversation)
    server = _server(counts={1: _counts(12, 5, 3)})

    with (
        patch('app._polis_server_client', return_value=server),
        patch('app._build_phase6_results') as informed,
    ):
        data = admin_client.get(_url(conversation)).get_json()['data']

    informed.assert_not_called()
    assert data['dataAvailability']['informedRound'] == 'pending'
    assert data['context']['sources'] == ['submission']
    assert all(row['informed'] is None and row['agreementShift'] is None
               for row in data['statements'])


def test_preview_can_show_finished_explore_groups_without_featured_statements(admin_client, conversation):
    from services.polis_math import OpinionGroup, OpinionPosition, RoundOpinionMath

    conversation.phase_personal_results = True
    db.session.commit()
    server = _server(counts={})
    server.get_statements.return_value = ([], [{'tid': 7, 'txt': 'Visible statement'}], [])
    server.get_round_opinion_math.return_value = RoundOpinionMath(24, (
        OpinionGroup(17, {7: {'n_agree': 9, 'n_voters': 12}}, (OpinionPosition(7, 'agree'),)),
        OpinionGroup(7, {}, ()),
    ), ())

    with patch('app._polis_server_client', return_value=server):
        data = admin_client.get(_url(conversation)).get_json()['data']

    assert data['resultsAvailable'] is False
    assert data['context']['sources'] == ['submission']
    assert data['opinionGroups'] == []
    assert data['initialOpinionGroups'] == [
        {
            'label': 'Group 1', 'memberCount': {'lower': 15, 'upper': 19}, 'belowFloor': False,
            'positions': [{'choice': 'agree', 'statement': 'Visible statement',
                           'percentage': {'lower': 70, 'upper': 80}}],
        },
        {'label': 'Group 2', 'memberCount': None, 'belowFloor': True, 'positions': []},
    ]


def _group_math():
    from services.polis_math import OpinionGroup, OpinionPosition, RoundOpinionMath

    votes = {tid: {'n_agree': 9, 'n_voters': 12} for tid in (7, 8)}
    group = OpinionGroup(15, votes, (OpinionPosition(7, 'agree'), OpinionPosition(8, 'agree')))
    return RoundOpinionMath(30, (group, group), ())


def _group_server():
    server = _server(counts={})
    server.get_statements.return_value = (
        [], [{'tid': 7, 'txt': 'Excluded statement'}, {'tid': 8, 'txt': 'Kept statement'}], [],
    )
    server.get_round_opinion_math.return_value = _group_math()
    return server


def _after_informed_round(conversation):
    conversation.phase_public_results = True
    conversation.phase6_polis_conversation_id = 'private-phase6-id'
    db.session.commit()


def test_preview_groups_leave_out_statements_the_live_filter_excludes(admin_client, conversation):
    """pr-check Batch 2 must-fix 5: both rounds' groups go through the live moderation filter."""
    from app import Phase6ResultsFilter

    _after_informed_round(conversation)
    live = Phase6ResultsFilter(excluded_tids=frozenset({7}), excluded_pids=frozenset())
    with (
        patch('app._polis_server_client', return_value=_group_server()),
        patch('app._build_phase6_results', return_value=_results()),
        patch('app._current_phase6_results_filter', return_value=live),
        patch('app._hidden_statements_filter', return_value=live),
    ):
        data = admin_client.get(_url(conversation)).get_json()['data']

    for key in ('opinionGroups', 'initialOpinionGroups'):
        assert [[row['statement'] for row in group['positions']] for group in data[key]] == [
            ['Kept statement'], ['Kept statement'],
        ], key
    assert 'Excluded statement' not in json.dumps(data)


def test_preview_refuses_a_partial_cohort_before_building_any_totals(admin_client, conversation):
    from app import Phase6ResultsFilter

    _after_informed_round(conversation)
    with (
        patch('app._polis_server_client', return_value=_group_server()),
        patch('app._build_phase6_results') as build,
        patch('app._current_phase6_results_filter', side_effect=lambda *_: Phase6ResultsFilter(
            excluded_tids=frozenset(), excluded_pids=frozenset({3}),
        )),
    ):
        response = admin_client.get(_url(conversation))

    assert response.status_code == 503
    assert 'data' not in response.get_json()
    build.assert_not_called()


def _two_rounds(conversation, hidden):
    """Explore and informed voting have different ids. Only Explore is moderated."""
    _after_informed_round(conversation)
    for tid, informed_tid in ((1, 7), (2, 8)):
        featured = FeaturedStatement(
            conversation_id=conversation.id, polis_statement_id=tid,
            phase6_polis_statement_id=informed_tid, statement_text=f'Featured {tid}',
            confirmed_by_admin=True,
        )
        db.session.add(featured)
        db.session.flush()
        db.session.add(Argument(featured_statement_id=featured.id, side='pro',
                                body=f'Argument on {tid}'))
    db.session.commit()
    server = _server(counts={tid: _counts(12, 3, 0) for tid in (1, 2, 3, 7, 8)})

    def statements(zinvite):
        if zinvite == conversation.polis_id:
            rows = [{'tid': tid, 'txt': f'Explore {tid}'} for tid in (1, 2, 3)]
            return ([], [r for r in rows if r['tid'] not in hidden],
                    [r for r in rows if r['tid'] in hidden])
        return ([], [{'tid': 7, 'txt': 'Featured 1'}, {'tid': 8, 'txt': 'Featured 2'}], [])

    server.get_statements.side_effect = statements
    server.get_round_opinion_math.side_effect = (
        lambda zinvite: None if zinvite == conversation.polis_id else _group_math())
    server.get_matched_round_participant_count.return_value = 30
    server.get_answer_change_counts.return_value = None
    server.get_answer_pair_counts.return_value = None
    return server


def test_hidden_explore_selection_is_excluded_across_reports_and_restored_on_regeneration(
    admin_client, conversation,
):
    hidden = {1}
    server = _two_rounds(conversation, hidden)
    publication = f'/api/v1/admin/conversations/{conversation.id}/publication'
    results = '/api/v1/conversations/test-conv/results'
    with (
        patch('app._polis_server_client', return_value=server),
        patch('app.PolisParticipantClient.get_results', return_value=None),
    ):
        for suffix in ('', '?mode=final'):
            preview = admin_client.get(_url(conversation) + suffix).get_json()['data']
            assert [row['statementId'] for row in preview['statements']] == [2]
            assert 'Argument on 1' not in json.dumps(preview)
            assert 'Featured 1' not in json.dumps(preview)
            assert preview['opinionGroups'][0]['positions'][0]['statement'] == 'Featured 2'
        hidden.clear()
        preview = admin_client.get(_url(conversation)).get_json()['data']
        assert 'Argument on 1' in json.dumps(preview)
        hidden.add(1)
        assert admin_client.post(publication, json=_PUBLICATION_CHECKS).status_code == 201
        hidden.clear()
        frozen = admin_client.get(results).get_json()['data']
        assert frozen['frozen']
        assert 'Featured 1' not in json.dumps(frozen)
        assert 'Argument on 1' not in json.dumps(frozen)
        assert frozen['contributions']['arguments'] == 1
        assert frozen['contributions']['responses']['informed'] == 15
        restored = admin_client.post(results + '/regeneration').get_json()['data']
        assert {row['statementId'] for row in restored['statements']} == {1, 2}
        assert 'Argument on 1' in json.dumps(restored)


def test_preliminary_results_filter_uses_the_mapped_informed_ids(
    auth_client, participant, conversation,
):
    server = _two_rounds(conversation, {1, 8})  # Explore 8 and informed 8 are unrelated.
    db.session.add(Participation(conversation_id=conversation.id, participant_id=participant.id,
                                 pseudonym='steady-otter'))
    db.session.commit()
    with (
        patch('app._polis_server_client', return_value=server),
        patch('app.PolisParticipantClient.get_results', return_value=None),
    ):
        assert _current_phase6_results_filter(conversation).excluded_tids == {7}
        data = auth_client.get('/api/v1/conversations/test-conv/results').get_json()['data']
        assert [row['statementId'] for row in data['statements']] == [2]
        assert 'Featured 1' not in json.dumps(data)


@pytest.mark.parametrize('order', ['hide_first', 'remove_first', 'remove_only'])
@pytest.mark.parametrize('voting_open', [False, True])
def test_a_hidden_statement_stays_out_of_the_groups_after_its_removal_from_featured(
    admin_client, conversation, order, voting_open,
):
    hidden = {1} if order == 'hide_first' else set()
    server = _two_rounds(conversation, hidden)
    selection = FeaturedStatement.query.filter_by(polis_statement_id=1).one()
    conversation.phase_informed_voting = voting_open
    db.session.commit()
    results = '/api/v1/conversations/test-conv/results'
    with (
        patch('app._polis_server_client', return_value=server),
        patch('app.PolisParticipantClient.get_results', return_value=None),
        # Without a reachable statement moderation the round itself cannot hide the text.
        patch('app._sync_phase6_featured', return_value=(True, '')),
    ):
        assert admin_client.delete(
            f'/api/v1/admin/conversations/{conversation.id}/featured-selections/{selection.id}',
        ).status_code == 200
        conversation.phase_informed_voting = False
        db.session.commit()
        if order == 'remove_first':
            hidden.add(1)
        shown = order == 'remove_only'
        for suffix in ('', '?mode=final'):
            preview = admin_client.get(_url(conversation) + suffix).get_json()['data']
            assert ('Featured 1' in json.dumps(preview['opinionGroups'])) is shown
        assert admin_client.post(
            f'/api/v1/admin/conversations/{conversation.id}/publication', json=_PUBLICATION_CHECKS,
        ).status_code == 201
        published = admin_client.get(results).get_json()['data']
        assert ('Featured 1' in json.dumps(published['opinionGroups'])) is shown
        hidden.add(1)
        again = admin_client.post(results + '/regeneration').get_json()['data']
        assert again['opinionGroups'] and 'Featured 1' not in json.dumps(again['opinionGroups'])


@pytest.mark.parametrize('failed_round', ['submission', 'informed_voting'])
def test_publication_requires_moderation_from_both_rounds(admin_client, conversation, failed_round):
    server = _two_rounds(conversation, {1})
    statements = server.get_statements.side_effect
    failed = (conversation.polis_id if failed_round == 'submission'
              else conversation.phase6_polis_conversation_id)
    server.get_statements.side_effect = lambda z: None if z == failed else statements(z)
    with patch('app._polis_server_client', return_value=server):
        response = admin_client.post(
            f'/api/v1/admin/conversations/{conversation.id}/publication', json=_PUBLICATION_CHECKS)
        assert response.status_code == 503
        assert 'moderation' in response.get_json()['error']['message'].lower()
        assert conversation.closed_at is None and conversation.report_filter_snapshot is None


def test_all_selections_hidden_publishes_only_remaining_explore_statements(
    admin_client, conversation,
):
    server = _two_rounds(conversation, {1, 2})
    with patch('app._polis_server_client', return_value=server):
        preview = admin_client.get(_url(conversation)).get_json()['data']
        assert preview['context']['sources'] == ['submission']
        final = admin_client.get(_url(conversation) + '?mode=final').get_json()['data']
        response = admin_client.post(
            f'/api/v1/admin/conversations/{conversation.id}/publication', json=_PUBLICATION_CHECKS)
        assert response.status_code == 201
        published = admin_client.get('/api/v1/conversations/test-conv/results').get_json()['data']
        for view in (final, published):
            assert [row['statementId'] for row in view['statements']] == [3]
            assert 'arguments' not in view['statements'][0]
            assert not view['opinionGroups']
            assert view['dataAvailability']['informedRound'] == 'skipped'
            assert view['contributions']['responses']['informed'] is None
            assert not {'argument_mapping', 'informed_voting'} & {p['key'] for p in view['phases']}
        assert conversation.phase_route == 'default_7'
