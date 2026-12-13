"""Privacy-safe preliminary/final results API contract tests."""

import json
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest
from flask import g

from app import Phase6ResultsFilter
from db import Argument, ArgumentVote, FeaturedStatement, Participant, Participation, db


def _results(*, pg_available=True):
    return {
        'statements': [{
            'fs_id': 8,
            'text': 'Communities should share infrastructure.',
            'p2': {
                'n_agree': 12, 'n_pass': 3, 'n_disagree': 5, 'n_voters': 20,
            },
            'p6': {
                'n_agree': 14, 'n_pass': 4, 'n_disagree': 2, 'n_voters': 20,
            },
            'shift': 10.0,
            'my_p6_vote': -1,          # raw Polis value: -1 = Agree
        }],
        'p2_participants': 25,
        'p6_participants': 22,
        'matched_participants': None,
        'filter': Phase6ResultsFilter(
            excluded_tids=frozenset({42}), excluded_pids=frozenset({7, 9}),
        ),
        'clusters': [{
            'n_members': 11,
            'agree': [{'statement_text': 'Shared maintenance matters', 'value': .82}],
            'disagree': [{'statement_text': 'Centralize every budget', 'value': .64}],
        }],
        'pg_available': pg_available,
    }


def test_final_results_api_uses_snapshot_and_preserves_pass_tallies(
    client, conversation,
):
    conversation.active = False
    conversation.phase_public_results = True
    conversation.closed_at = datetime.now(timezone.utc)
    conversation.phase6_polis_conversation_id = 'private-phase6-id'
    conversation.report_filter_snapshot = {
        'excluded_tids': [42], 'excluded_pids': [7, 9],
    }
    db.session.commit()
    seen = {}

    def build(_conversation, participation, results_filter=None):
        seen['participation'] = participation
        seen['filter'] = results_filter
        return _results()

    with patch('app._build_phase6_results', side_effect=build):
        response = client.get('/api/v1/conversations/test-conv/results')

    assert response.status_code == 200
    data = response.get_json()['data']
    assert data['publication'] == 'final'
    assert data['resultsAvailable'] is True
    assert data['context']['status'] == 'final'
    assert data['moderation'] == {
        'excludedStatements': None, 'excludedParticipants': None,
    }
    # A logged-out reader gets the public view (decision 4, D8): whole percentages and the
    # shift, but no exact counts and no opinion groups.
    assert data['statements'][0]['initial'] == {
        'counts': None,
        'percentages': {'agree': 60, 'pass': 15, 'disagree': 25},
        'belowFloor': False,
    }
    assert data['statements'][0]['informed']['percentages'] == {
        'agree': 70, 'pass': 20, 'disagree': 10,
    }
    assert data['statements'][0]['informed']['counts'] is None
    assert data['statements'][0]['agreementShift'] == 10.0
    assert data['statements'][0]['viewerChoice'] is None
    assert data['opinionGroups'] == []
    assert data['dataAvailability']['opinionGroups'] is False
    assert data['dataAvailability']['responseFloor'] == 10
    assert data['viewer'] == {
        'participating': False, 'pseudonym': None, 'revealState': 'pending',
    }
    assert seen['participation'] is None
    assert seen['filter'] == Phase6ResultsFilter(
        excluded_tids=frozenset({42}), excluded_pids=frozenset({7, 9}),
    )
    serialized = json.dumps(data)
    assert conversation.polis_id not in serialized
    assert conversation.phase6_polis_conversation_id not in serialized


def test_results_api_does_not_turn_database_outage_into_zero_tallies(
    auth_client, conversation, participant,
):
    conversation.phase_public_results = True
    conversation.phase_informed_voting = False  # report phase: the informed round has ended
    conversation.phase6_polis_conversation_id = 'private-phase6-id'
    db.session.add(Participation(conversation_id=conversation.id, participant_id=participant.id,
                                 pseudonym='steady-otter'))
    db.session.commit()

    with patch('app._build_phase6_results', return_value=_results(pg_available=False)):
        data = auth_client.get('/api/v1/conversations/test-conv/results').get_json()['data']

    assert data['publication'] == 'preliminary'
    assert data['dataAvailability']['detailedCounts'] is False
    assert data['statements'][0]['initial'] is None
    assert data['statements'][0]['informed'] is None
    assert data['statements'][0]['agreementShift'] is None


def test_results_api_rejects_unpublished_results(auth_client, conversation, participant):
    db.session.add(Participation(conversation_id=conversation.id, participant_id=participant.id,
                                 pseudonym='steady-otter'))
    db.session.commit()
    response = auth_client.get('/api/v1/conversations/test-conv/results')

    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'conflict'


def test_results_api_exposes_privacy_safe_viewer_report_state(
    auth_client, conversation, participant,
):
    conversation.active = False
    conversation.phase_public_results = True
    conversation.closed_at = datetime.now(timezone.utc)
    conversation.phase6_polis_conversation_id = 'private-phase6-id'
    db.session.add(Participation(
        participant_id=participant.id,
        conversation_id=conversation.id,
        pseudonym='curious-fox',
    ))
    db.session.commit()

    with (
        patch('app._build_phase6_results', return_value=None),
        patch('app._reveal_context', return_value={'state': 'open'}),
    ):
        data = auth_client.get(
            '/api/v1/conversations/test-conv/results',
        ).get_json()['data']

    assert data['resultsAvailable'] is False
    assert data['viewer'] == {
        'participating': True,
        'pseudonym': 'curious-fox',
        'revealState': 'open',
    }
    assert data['links']['identityReveal'] == '/c/test-conv/reveal'


def test_preliminary_results_passes_participation_for_private_vote_overlay(
    auth_client, conversation, participant,
):
    conversation.phase_public_results = True
    conversation.phase_informed_voting = False  # report phase: the informed round has ended
    conversation.phase6_polis_conversation_id = 'private-phase6-id'
    participation = Participation(
        participant_id=participant.id,
        conversation_id=conversation.id,
        pseudonym='reflective-fox',
    )
    db.session.add(participation)
    db.session.commit()
    seen = {}

    def build(_conversation, participation=None, results_filter=None):
        seen['participation'] = participation
        return _results()

    with patch('app._build_phase6_results', side_effect=build):
        data = auth_client.get(
            '/api/v1/conversations/test-conv/results',
        ).get_json()['data']

    assert seen['participation'].id == participation.id
    # The own choice in a results table waits for the personal lens (owner, 2026-10-17).
    assert data['statements'][0]['viewerChoice'] is None


def test_openapi_documents_results_report_and_pass_counts(client):
    spec = client.get('/api/v1/openapi.json').get_json()
    operation = spec['paths']['/conversations/{slug}/results']['get']
    counts = spec['components']['schemas']['VoteTally']['properties']['counts']

    assert operation['operationId'] == 'getResultsReport'
    assert 'pass' in counts['required']
    assert 'pass' in counts['properties']
    report_schema = spec['components']['schemas']['ResultsReport']
    availability = report_schema['properties']['dataAvailability']
    assert 'personalLens' in availability['required']
    assert 'personalLens' in availability['properties']
    statement_schema = spec['components']['schemas']['ResultsStatement']
    assert {'viewerGroupChoice', 'viewerMatchesGroup', 'personalDelta'} <= set(statement_schema['required'])
    assert spec['components']['schemas']['PersonalDelta']['required'] == [
        'initial', 'informed', 'changed',
    ]


def test_viewer_choice_maps_every_raw_polis_vote():
    """Guards the bug this fixture used to hide.

    `_build_phase6_results` emits the raw Polis vote; `_choice` used to parse an English
    label instead and returned None for every real vote, so the "Yours" column rendered
    an em dash for every statement. The fixture above hand-wrote 'Agree', a value the
    producer never emits, so the suite agreed with itself. Pin the whole mapping.
    """
    from services.results_report import _choice

    # ref_polis-data-model.md:147 -- the vote table and API use -1 = Agree, 1 = Disagree,
    # 0 = Pass. The data export inverts the sign; this is not the export.
    assert _choice(-1) == 'agree'
    assert _choice(1) == 'disagree'
    assert _choice(0) == 'pass'
    assert _choice(None) is None
    # Identifiers, never display text: the SPA translates these.
    assert {_choice(v) for v in (-1, 1, 0)} == {'agree', 'disagree', 'pass'}


def test_row_keys_the_report_reads_are_keys_the_producer_emits():
    """Tie the two halves of the row contract together statically.

    Every test in this file patches `_build_phase6_results` and hand-writes its rows, so
    nothing otherwise connects the keys the producer emits to the keys the consumer reads.
    That gap is what hid the original bug: the fixture said 'my_p6_label': 'Agree', a value
    the producer never emitted, and `_choice` silently returned None for every real vote.
    Rename a row key today and the whole suite stays green while viewerChoice reverts to
    always-null -- so check the contract itself rather than a fixture's idea of it.
    """
    import ast
    import pathlib

    v2 = pathlib.Path(__file__).resolve().parent.parent

    # Producers: the keys of the dict literals inside each row builder (the informed round's
    # and, before it, the Explore round's, #598), plus the keys _attach_report_arguments
    # sets on every row afterwards.
    producer = ast.parse((v2 / 'app.py').read_text(encoding='utf-8'))
    functions = {
        node.name: node for node in ast.walk(producer) if isinstance(node, ast.FunctionDef)
    }

    def dict_keys(name):
        return {
            k.value
            for inner in ast.walk(functions[name]) if isinstance(inner, ast.Dict)
            for k in inner.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)
        }

    attached = {
        inner.slice.value
        for inner in ast.walk(functions['_attach_report_arguments'])
        if isinstance(inner, ast.Subscript) and isinstance(inner.ctx, ast.Store)
        and isinstance(inner.slice, ast.Constant)
    }
    assert 'arguments' in attached, (
        'guard is looking in the wrong place: _attach_report_arguments no longer sets '
        "row['arguments']"
    )
    builders = {name: dict_keys(name) | attached
                for name in ('_build_phase6_results', '_build_explore_results')}
    for name, emitted in builders.items():
        assert 'my_p6_vote' in emitted, (
            f'guard is looking in the wrong place: {name} no longer emits a dict '
            'literal containing my_p6_vote'
        )

    # Consumer: every row.get('...') in build_results_report.
    consumer = ast.parse((v2 / 'services' / 'results_report.py').read_text(encoding='utf-8'))
    read: set[str] = set()
    for node in ast.walk(consumer):
        if (isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute) and node.func.attr == 'get'
                and isinstance(node.func.value, ast.Name) and node.func.value.id == 'row'
                and node.args and isinstance(node.args[0], ast.Constant)):
            read.add(node.args[0].value)
    assert read, 'guard found no row.get(...) call sites in results_report.py'

    for name, emitted in builders.items():
        missing = sorted(read - emitted)
        assert not missing, (
            f'results_report reads row keys that {name} does not emit — '
            f'viewerChoice and friends will silently be None: {missing}'
        )


def test_preliminary_results_exposes_only_the_informed_round_to_joined_participants(
    auth_client, conversation, participant,
):
    conversation.phase_public_results = True
    conversation.phase_informed_voting = False  # report phase: the informed round has ended
    conversation.phase6_polis_conversation_id = 'private-phase6-id'
    db.session.add(Participation(conversation_id=conversation.id, participant_id=participant.id,
                                 pseudonym='steady-otter'))
    db.session.commit()

    with patch('app._build_phase6_results', return_value=_results()):
        data = auth_client.get(
            '/api/v1/conversations/test-conv/results',
        ).get_json()['data']

    statement = data['statements'][0]
    assert statement['initial'] is None
    assert statement['informed']['counts'] is None
    # Before the final report: bands, not whole percentages (14, 4 and 2 of 20).
    assert statement['informed']['percentages'] == {
        'agree': {'lower': 70, 'upper': 80},
        'pass': {'lower': 20, 'upper': 30},
        'disagree': {'lower': 10, 'upper': 20},
    }
    assert statement['agreementShift'] is None
    assert data['participation']['initialRound'] is None
    assert data['participation']['informedRound'] == {'lower': 20, 'upper': 24}
    assert 'matchedRounds' not in data['participation']
    assert data['dataAvailability']['opinionGroups'] is False
    assert data['dataAvailability']['personalLens'] is False
    assert data['opinionGroups'] == []
    assert statement['viewerGroupChoice'] is None
    assert statement['viewerMatchesGroup'] is None
    assert statement['personalDelta'] is None


@pytest.mark.parametrize('public_results, featured_selection', [
    (False, False), (True, False), (False, True), (True, True),
])
def test_no_results_while_the_informed_round_is_open(
    app, auth_client, conversation, participant, public_results, featured_selection,
):
    """No live informed-round results (owner, 2026-10-13). An organizer can set Results or
    Featured selection (phase_personal_results) alongside informed voting; while that round
    is open nothing is served, to a visitor, a logged-in non-member or a joined participant."""
    conversation.phase_informed_voting = True
    conversation.phase_public_results = public_results
    conversation.phase_personal_results = featured_selection
    conversation.phase6_polis_conversation_id = 'private-phase6-id'
    db.session.commit()

    with patch('app._build_phase6_results', return_value=_results()) as build:
        anonymous = app.test_client().get('/api/v1/conversations/test-conv/results')
        g.pop('participant', None)
        not_joined = auth_client.get('/api/v1/conversations/test-conv/results')
        db.session.add(Participation(
            participant_id=participant.id,
            conversation_id=conversation.id,
            pseudonym='patient-owl',
        ))
        db.session.commit()
        joined = auth_client.get('/api/v1/conversations/test-conv/results')

    assert [anonymous.status_code, not_joined.status_code, joined.status_code] == [401, 403, 409]
    build.assert_not_called()


def test_preliminary_results_mark_the_own_answer_and_never_a_group_comparison(
    auth_client, conversation, participant,
):
    conversation.phase_public_results = True
    conversation.phase_informed_voting = False  # report phase: the informed round has ended
    conversation.phase6_polis_conversation_id = 'private-phase6-id'
    participation = Participation(
        participant_id=participant.id,
        conversation_id=conversation.id,
        pseudonym='reflective-fox',
    )
    db.session.add(participation)
    db.session.commit()
    results = _results()
    results['p6_participants'] = 30
    results['personal_lens_available'] = True
    results['statements'][0].update({
        'my_p2_vote': 1,
        'my_p6_vote': -1,
        'my_group_votes': {
            'n_agree': 8, 'n_disagree': 17, 'n_pass': 5, 'n_voters': 30,
        },
    })

    with patch('app._build_phase6_results', return_value=results):
        data = auth_client.get(
            '/api/v1/conversations/test-conv/results',
        ).get_json()['data']

    statement = data['statements'][0]
    assert data['dataAvailability']['personalLens'] is True
    assert statement['viewerChoice'] == 'agree'
    # Opinion groups are out of the personal view: a row that carries group votes
    # still yields no group comparison.
    assert statement['viewerGroupChoice'] is None
    assert statement['viewerMatchesGroup'] is None
    # The own Explore answer is part of the final report's change table only (#229).
    assert statement['personalDelta'] is None


def test_final_report_returns_own_answers_to_the_participant(
    auth_client, conversation, participant,
):
    conversation.active = False
    conversation.phase_public_results = True
    conversation.closed_at = datetime.now(timezone.utc)
    conversation.phase6_polis_conversation_id = 'private-phase6-id'
    db.session.add(Participation(
        participant_id=participant.id,
        conversation_id=conversation.id,
        pseudonym='reflective-fox',
    ))
    db.session.commit()
    results = _results()
    results['p6_participants'] = 30
    results['personal_lens_available'] = True
    results['statements'][0].update({
        'my_p2_vote': 1,
        'my_p6_vote': -1,
        'my_group_votes': {
            'n_agree': 8, 'n_disagree': 17, 'n_pass': 5, 'n_voters': 30,
        },
    })

    with patch('app._build_phase6_results', return_value=results):
        data = auth_client.get(
            '/api/v1/conversations/test-conv/results',
        ).get_json()['data']

    assert data['publication'] == 'final'
    assert data['dataAvailability']['personalLens'] is True
    statement = data['statements'][0]
    assert statement['viewerChoice'] == 'agree'
    assert statement['viewerGroupChoice'] is None
    assert statement['viewerMatchesGroup'] is None
    # The own Explore answer goes out only with the change table (#229), absent here.
    assert statement['personalDelta'] is None
    assert 'answerChanges' not in data


def test_preliminary_personal_view_omits_tied_group_choice(
    auth_client, conversation, participant,
):
    conversation.phase_public_results = True
    conversation.phase_informed_voting = False  # report phase: the informed round has ended
    conversation.phase6_polis_conversation_id = 'private-phase6-id'
    db.session.add(Participation(
        participant_id=participant.id,
        conversation_id=conversation.id,
        pseudonym='reflective-fox',
    ))
    db.session.commit()
    results = _results()
    results['personal_lens_available'] = True
    results['statements'][0].update({
        'my_p2_vote': -1,
        'my_p6_vote': -1,
        'my_group_votes': {
            'n_agree': 10, 'n_disagree': 10, 'n_pass': 0, 'n_voters': 20,
        },
    })

    with patch('app._build_phase6_results', return_value=results):
        data = auth_client.get(
            '/api/v1/conversations/test-conv/results',
        ).get_json()['data']

    statement = data['statements'][0]
    assert statement['viewerGroupChoice'] is None
    assert statement['viewerMatchesGroup'] is None
    assert statement['personalDelta'] is None


def test_the_shared_results_builder_reads_no_own_answers_and_no_groups(
    conversation, participant,
):
    from app import _build_phase6_results

    conversation.phase6_polis_conversation_id = 'phase6abc123'
    statement = FeaturedStatement(
        conversation_id=conversation.id,
        polis_statement_id=11,
        phase6_polis_statement_id=51,
        statement_text='A featured statement',
        confirmed_by_admin=True,
    )
    participation = Participation(
        participant_id=participant.id,
        conversation_id=conversation.id,
        pseudonym='reflective-fox',
    )
    db.session.add_all([statement, participation])
    db.session.commit()

    polis = MagicMock()
    polis.get_phase6_vote_counts.side_effect = [
        {51: {'n_agree': 3, 'n_disagree': 1, 'n_pass': 0, 'n_voters': 4}},
        {11: {'n_agree': 1, 'n_disagree': 2, 'n_pass': 0, 'n_voters': 3}},
    ]
    polis.get_phase6_participant_count.side_effect = [30, 20]
    with (
        patch('app._polis_server_client', return_value=polis),
        patch('app._phase6_agg_cached',
              side_effect=lambda _key, producer, cacheable=None: producer()),
        patch('app.PolisParticipantClient') as participant_client,
    ):
        participant_client.return_value.get_results.return_value = None
        result = _build_phase6_results(conversation, participation)

    assert result['personal_lens_available'] is False
    assert result['statements'][0]['my_group_votes'] is None
    polis.get_personal_votes.assert_not_called()
    polis.get_own_votes.assert_not_called()


def test_preliminary_results_order_does_not_depend_on_cross_round_shift(
    app, conversation,
):
    from app import _build_phase6_results
    from services.results_report import build_results_report

    conversation.phase6_polis_conversation_id = 'phase6abc123'
    db.session.commit()
    specs = [(11, 51, 4), (12, 52, 1), (13, 53, 2), (14, 54, 3)]
    featured = [
        FeaturedStatement(
            conversation_id=conversation.id,
            polis_statement_id=p2_tid,
            phase6_polis_statement_id=p6_tid,
            statement_text=f'Statement {index}',
            confirmed_by_admin=True,
        )
        for index, (p2_tid, p6_tid, _) in enumerate(specs, start=1)
    ]
    db.session.add_all(featured)
    db.session.commit()

    p6_counts = {
        p6_tid: {'n_agree': 5, 'n_disagree': 5, 'n_pass': 0, 'n_voters': 10}
        for _, p6_tid, _ in specs
    }
    p2_counts = {
        p2_tid: {
            'n_agree': p2_agree,
            'n_disagree': 10 - p2_agree,
            'n_pass': 0,
            'n_voters': 10,
        }
        for p2_tid, _, p2_agree in specs
    }
    polis = MagicMock()
    polis.get_phase6_vote_counts.side_effect = lambda zinvite, *_args: (
        p6_counts if zinvite == conversation.phase6_polis_conversation_id else p2_counts
    )
    polis.get_phase6_participant_count.return_value = 10
    with (
        patch('app._polis_server_client', return_value=polis),
        patch('app._phase6_agg_cached',
              side_effect=lambda _key, producer, cacheable=None: producer()),
        patch('app.PolisParticipantClient') as participant_client,
    ):
        participant_client.return_value.get_results.return_value = None
        results = _build_phase6_results(
            conversation, None, Phase6ResultsFilter.empty(),
        )

    data = build_results_report(
        conversation=conversation,
        phase6_results=results,
        output_context={
            'phase': 'informed-voting', 'status': 'provisional',
            'method': 'deliberation',
        },
        participation=None,
        reveal_state=None,
        self_link='/results',
        conversation_link='/c/test-conv',
        about_link='/about',
        identity_reveal_link=None,
        full_view=False,
        phases=[],
    )

    # Identical informed tallies must not let different P2→P6 shifts choose which
    # statements survive the public top-three tie cutoff.
    assert len({row['p6']['n_agree'] for row in results['statements']}) == 1
    assert len({row['shift'] for row in results['statements']}) == 4
    assert [row['featuredStatementId'] for row in data['statements']] == [
        row.id for row in featured
    ]
    assert all(row['initial'] is None and row['agreementShift'] is None
               for row in data['statements'])


@pytest.mark.parametrize(('particiapi_members', 'warned'), [
    (10, False),  # The system account in no group.
    (11, False),  # Clustered: Postgres leaves it out (Q173), Particiapi does not.
    (12, True),
    (9, True),
])
def test_the_system_account_alone_is_no_source_divergence(
    app, conversation, caplog, particiapi_members, warned,
):
    from app import _build_phase6_results

    conversation.phase6_polis_conversation_id = 'phase6abc123'
    db.session.add(FeaturedStatement(
        conversation_id=conversation.id, polis_statement_id=11,
        phase6_polis_statement_id=51, statement_text='A featured statement',
        confirmed_by_admin=True,
    ))
    db.session.commit()
    polis = MagicMock()
    polis.get_phase6_vote_counts.return_value = {
        51: {'n_agree': 5, 'n_disagree': 5, 'n_pass': 0, 'n_voters': 10},
    }
    polis.get_phase6_participant_count.return_value = 10
    with (
        patch('app._polis_server_client', return_value=polis),
        patch('app._phase6_agg_cached',
              side_effect=lambda _key, producer, cacheable=None: producer()),
        patch('app.PolisParticipantClient') as participant_client,
        caplog.at_level('WARNING'),
    ):
        participant_client.return_value.get_results.return_value = {
            'majority': {'agree': []},
            'groups': [{'n_members': particiapi_members - 5}, {'n_members': 5}],
        }
        _build_phase6_results(conversation, None, Phase6ResultsFilter.empty())

    assert ('source divergence' in caplog.text) is warned


def test_an_archived_consultation_keeps_its_results(admin_client, conversation, admin_participant):
    """Archiving leaves the results settings alone (owner, 2026-10-17 and 2026-11-07, #258)."""
    conversation.phase_public_results = True
    conversation.phase_informed_voting = False  # report phase: the informed round has ended
    conversation.phase6_polis_conversation_id = 'private-phase6-id'
    db.session.add(Participation(conversation_id=conversation.id, participant_id=admin_participant.id,
                                 pseudonym='steady-otter'))
    db.session.commit()

    archived = admin_client.put(
        f'/api/v1/admin/conversations/{conversation.id}/archive', json={'archived': True},
    )
    with patch('app._build_phase6_results', return_value=_results()):
        response = admin_client.get('/api/v1/conversations/test-conv/results')

    assert archived.status_code == 200
    assert response.status_code == 200
    assert response.get_json()['data']['resultsAvailable'] is True


def _seed_ranked_arguments(conversation):
    """Five visible arguments in favour and two against statement 8, plus a hidden one.

    Support, in favour: 'second' 3, 'fourth' 2, 'first' and 'third' 1 each, 'fifth' 0.
    """
    db.session.add(FeaturedStatement(
        id=8, conversation_id=conversation.id, polis_statement_id=73,
        statement_text='Communities should share infrastructure.', confirmed_by_admin=True,
    ))
    voters = [
        Participant(mw_user_id=70000 + index, mw_username=f'voter-{index}',
                    xid=f'{index:064x}')
        for index in range(4)
    ]
    db.session.add_all(voters)
    db.session.flush()
    favour = {
        name: Argument(featured_statement_id=8, side='pro', body=f'In favour, {name}.',
                       proposer_pseudonym=f'quiet-{name}')
        for name in ('first', 'second', 'third', 'fourth', 'fifth')
    }
    against = [
        Argument(featured_statement_id=8, side='con', body='Against, first.'),
        Argument(featured_statement_id=8, side='con', body='Against, second.'),
    ]
    hidden = Argument(featured_statement_id=8, side='pro', body='Hidden by a moderator.',
                      hidden=True)
    for argument in [*favour.values(), *against, hidden]:
        db.session.add(argument)
        db.session.flush()   # ids in this order: the tie-break is by age
    support = {'second': 3, 'fourth': 2, 'first': 1, 'third': 1}
    for name, count in support.items():
        db.session.add_all(
            ArgumentVote(argument_id=favour[name].id, participant_id=voter.id)
            for voter in voters[:count]
        )
    db.session.add_all(
        ArgumentVote(argument_id=hidden.id, participant_id=voter.id) for voter in voters
    )
    db.session.add(ArgumentVote(argument_id=against[1].id, participant_id=voters[0].id))
    db.session.commit()


_RANKED_FOR = [
    'In favour, second.', 'In favour, fourth.', 'In favour, first.', 'In favour, third.',
    'In favour, fifth.',
]
_RANKED_AGAINST = ['Against, second.', 'Against, first.']


def _close(conversation):
    conversation.active = False
    conversation.phase_public_results = True
    conversation.closed_at = datetime.now(timezone.utc)
    conversation.phase6_polis_conversation_id = 'private-phase6-id'
    conversation.report_filter_snapshot = {'excluded_tids': [], 'excluded_pids': []}


def test_published_report_lists_every_argument_ranked_for_a_logged_out_reader(
    client, conversation,
):
    """#232: all visible arguments, most supported first, ties by age; text only."""
    _close(conversation)
    _seed_ranked_arguments(conversation)

    with patch('app._build_phase6_results', return_value=_results()):
        data = client.get('/api/v1/conversations/test-conv/results').get_json()['data']

    assert data['publication'] == 'final'
    assert data['viewer']['participating'] is False
    assert data['statements'][0]['arguments'] == {
        'for': _RANKED_FOR, 'against': _RANKED_AGAINST,
    }


def test_report_arguments_are_text_only_and_leave_hidden_ones_out(client, conversation):
    """No count, no author, no identifier: each argument is a bare string."""
    _close(conversation)
    _seed_ranked_arguments(conversation)

    with patch('app._build_phase6_results', return_value=_results()):
        response = client.get('/api/v1/conversations/test-conv/results')

    arguments = response.get_json()['data']['statements'][0]['arguments']
    assert set(arguments) == {'for', 'against'}
    assert all(isinstance(item, str) for side in arguments.values() for item in side)
    body = response.get_data(as_text=True)
    assert 'Hidden by a moderator.' not in body
    assert 'quiet-' not in body
    assert 'voter-' not in body


def test_preliminary_results_carry_no_arguments(auth_client, conversation, participant):
    """Before close the Arguments phase can be opened again: no ranked list yet."""
    conversation.phase_public_results = True
    conversation.phase6_polis_conversation_id = 'private-phase6-id'
    db.session.add(Participation(conversation_id=conversation.id, participant_id=participant.id,
                                 pseudonym='steady-otter'))
    _seed_ranked_arguments(conversation)

    with patch('app._build_phase6_results', return_value=_results()):
        data = auth_client.get('/api/v1/conversations/test-conv/results').get_json()['data']

    assert data['publication'] == 'preliminary'
    assert data['statements'][0]['arguments'] == {'for': [], 'against': []}


def test_published_report_of_a_route_without_arguments_carries_none(client, conversation):
    """Leftover or seeded rows on a route that never had an Arguments phase stay out."""
    _close(conversation)
    conversation.phase_route = 'short_results'
    _seed_ranked_arguments(conversation)

    with patch('app._build_phase6_results', return_value=_results()), \
            patch('app._published_explore_results', return_value=_results()):
        data = client.get('/api/v1/conversations/test-conv/results').get_json()['data']

    assert data['statements'][0]['arguments'] == {'for': [], 'against': []}


def test_an_argument_hidden_after_publication_leaves_the_report(client, conversation):
    _close(conversation)
    _seed_ranked_arguments(conversation)
    Argument.query.filter_by(body='In favour, second.').one().hidden = True
    db.session.commit()

    with patch('app._build_phase6_results', return_value=_results()):
        data = client.get('/api/v1/conversations/test-conv/results').get_json()['data']

    assert data['statements'][0]['arguments']['for'] == _RANKED_FOR[1:]
