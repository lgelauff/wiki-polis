"""The report's meta statements (#322): overall answers, and answers per opinion group.

The per-group table is for organizers and site admins only. These tests check who receives
it, when, and what it holds. The "<5" rule itself is in test_cell_suppression.py.
"""

import json
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest
from flask import g

import app as app_module
from db import (
    ACCOUNT_KIND_VOUCHER, AdminRole, FeaturedStatement, Participant, Participation, db,
)
from services import meta_report, opinion_results
from services.polis_math import OpinionGroup, RoundOpinionMath, parse_round_opinion_math
from tests.conftest import login
from tests.test_results_report_api import _results

META_TEXT = 'I would stand as a candidate.'
OPINION_TEXT = 'The committee should have nine seats.'
RESULTS_URL = '/api/v1/conversations/test-conv/results'


def _tally(agree, disagree, pass_):
    return {'n_agree': agree, 'n_disagree': disagree, 'n_pass': pass_,
            'n_voters': agree + disagree + pass_}


def _math(*groups, members=None):
    """Explore opinion groups: one {tid: tally} per group."""
    members = members or [max(sum(t['n_voters'] for t in votes.values()), 12) for votes in groups]
    return RoundOpinionMath(
        sum(members),
        tuple(OpinionGroup(count, votes, ()) for count, votes in zip(members, groups)),
        (),
    )


STATEMENTS = [{'tid': 7, 'text': META_TEXT}]
# Group 1 has two passes: a small cell. Group 2 has none.
MATH = _math({7: _tally(8, 10, 2)}, {7: _tally(9, 20, 6)})


def _counts(math, tid=7, extra=(0, 0, 0)):
    """Overall counts: the groups' answers plus ``extra`` from voters in no group."""
    tallies = [group.votes[tid] for group in math.groups if tid in group.votes]
    sums = [sum(t['n_' + c] for t in tallies) + more
            for c, more in zip(('agree', 'disagree', 'pass'), extra)]
    return {tid: _tally(*sums)}


# Every voter of the endpoint tests' server (17 / 30 / 8) is in a group of MATH.
COUNTS = _counts(MATH)


def _server(math=MATH):
    """A Polis client with one meta statement (tid 7) and one opinion statement (tid 3)."""
    server = MagicMock()
    server.get_statements.return_value = ([], [
        {'tid': 3, 'txt': OPINION_TEXT, 'is_meta': False},
        {'tid': 7, 'txt': META_TEXT, 'is_meta': True},
    ], [{'tid': 9, 'txt': 'A hidden meta statement.', 'is_meta': True}])
    server.get_round_vote_counts.side_effect = (
        lambda _zinvite, tids, _pids: {tid: _tally(17, 30, 8) for tid in tids}
    )
    server.get_round_opinion_math.return_value = math
    server.get_matched_round_participant_count.return_value = None
    # A report without an informed vote lists the opinion statement as a row (#760).
    server.get_round_participant_count.return_value = 55
    return server


def _close(conversation, snapshot=None):
    conversation.active = False
    conversation.phase_public_results = True
    conversation.closed_at = datetime.now(timezone.utc)
    conversation.report_filter_snapshot = snapshot
    db.session.commit()


def _person(name, *, role=None, joined=None, conversation, **fields):
    person = Participant(mw_username=name, xid=f'xid-{name}', **fields)
    db.session.add(person)
    db.session.flush()
    if role:
        db.session.add(AdminRole(
            participant_id=person.id, conversation_id=conversation.id, role=role))
    if joined:
        db.session.add(Participation(
            participant_id=person.id, conversation_id=conversation.id, pseudonym=joined))
    db.session.commit()
    return person


def _as(app, name):
    """A client signed in as ``name`` (None: signed out).

    The test's app context outlives a request, so the participant kept on ``g`` is dropped.
    """
    g.pop('participant', None)
    client = app.test_client()
    if name:
        login(client, name)
    return client


def _get(client, server, url=RESULTS_URL):
    with patch('app._polis_server_client', return_value=server):
        response = client.get(url)
    assert response.status_code == 200, response.get_json()
    return response.get_json()['data']


# ── Who receives what, after close ────────────────────────────────────────────

def _viewers(conversation):
    """name -> (reads the overall answers, reads the per-group table)."""
    _person('joined', joined='calm-heron', conversation=conversation)
    _person('moderator', role='moderator', conversation=conversation)
    _person('joined-moderator', role='moderator', joined='brave-lynx', conversation=conversation)
    _person('code-account', joined='odd-newt', conversation=conversation,
            account_kind=ACCOUNT_KIND_VOUCHER, conversation_id=conversation.id)
    _person('practice', joined='shy-wren', conversation=conversation, is_demo=True)
    _person('stranger', conversation=conversation)
    _person('organizer', role='organizer', conversation=conversation)
    _person('joined-organizer', role='organizer', joined='keen-ibis', conversation=conversation)
    _person('site-admin', conversation=conversation, is_global_admin=True)
    return {
        None: (False, False),  # signed out
        'stranger': (False, False),
        'moderator': (False, False),
        'joined': (True, False),
        'joined-moderator': (True, False),
        'code-account': (True, False),
        'practice': (True, False),
        'organizer': (True, True),
        'joined-organizer': (True, True),
        'site-admin': (True, True),
    }


def test_only_organizers_and_site_admins_receive_the_table_per_group(app, conversation):
    _close(conversation)
    for name, (overall, by_group) in _viewers(conversation).items():
        client = _as(app, name)
        server = _server()
        data = _get(client, server)
        assert ('metaStatements' in data) == overall, name
        assert ('metaStatementsByGroup' in data) == by_group, name
        assert (META_TEXT in json.dumps(data)) == overall, name
        # Nobody else's request reads the group data at all.
        assert server.get_round_opinion_math.called == by_group, name
        if by_group:
            assert data['metaStatementsByGroup']['status'] == 'shown'


def test_a_report_built_for_an_organizer_is_not_served_to_someone_else(
    app, conversation, monkeypatch,
):
    """With the results cache on, each request still gets its own audience's payload."""
    _close(conversation)
    _viewers(conversation)
    monkeypatch.setattr(app_module, '_PHASE6_AGG_TTL', 300.0)
    app_module._invalidate_phase6_results_cache()
    server = _server()
    organizer = _as(app, 'organizer')
    first = _get(organizer, server)
    assert first['metaStatementsByGroup']['status'] == 'shown'

    for name in ('joined', 'moderator', None):
        client = _as(app, name)
        with patch('app._polis_server_client', return_value=server):
            response = client.get(RESULTS_URL)
        assert response.headers['Cache-Control'].startswith('no-store')
        assert 'metaStatementsByGroup' not in response.get_json()['data'], name
    # No stored copy either: nothing on the conversation row holds report content.
    db.session.refresh(conversation)
    assert conversation.report_filter_snapshot is None
    assert not any('meta' in str(key).lower() for key in app_module._phase6_agg_cache)


# ── Before close ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize('name', ['joined-organizer', 'joined'])
def test_no_meta_statements_in_the_results_before_close(app, conversation, name):
    """Preliminary results cover the informed round alone, for organizers too."""
    _viewers(conversation)
    conversation.phase_public_results = True
    conversation.phase_informed_voting = False
    conversation.phase6_polis_conversation_id = 'private-phase6-id'
    db.session.commit()
    client = _as(app, name)
    server = _server()
    with patch('app._build_phase6_results', return_value=_results()):
        data = _get(client, server)
    assert data['publication'] == 'preliminary'
    assert 'metaStatements' not in data
    assert 'metaStatementsByGroup' not in data
    assert not server.get_round_opinion_math.called


def _preview_url(conversation):
    return f'/api/v1/admin/conversations/{conversation.id}/report-preview'


def test_before_close_the_table_is_in_the_staff_preview_only(app, conversation):
    _viewers(conversation)
    conversation.phase_submission = False
    conversation.phase_argument_mapping = True
    db.session.commit()
    admin = _as(app, 'site-admin')
    data = _get(admin, _server(), _preview_url(conversation))
    assert data['publication'] == 'preview'
    assert data['metaStatements'][0]['statement'] == META_TEXT
    # Before close the preview's overall answers are bands, as every other tally (Q191).
    tally = data['metaStatements'][0]['tally']
    assert set(tally['percentages']['agree']) == {'lower', 'upper'}
    assert tally['counts']['agree'] is None
    assert data['metaStatementsByGroup']['status'] == 'shown'
    shown = [cell for item in data['metaStatementsByGroup']['statements']
             for group in item['groups'] for cell in group.values() if cell['display'] == 'exact']
    assert shown and all(cell['count'] is None and set(cell['percentage']) == {'lower', 'upper'}
                         for cell in shown)

    # Organizers may open the preview with the per-group table too (owner, 2026-12-20).
    organizer = _as(app, 'organizer')
    data = _get(organizer, _server(), _preview_url(conversation))
    assert data['metaStatements'][0]['statement'] == META_TEXT
    assert data['metaStatementsByGroup']['status'] == 'shown'
    with patch('app._polis_server_client', return_value=_server()):
        assert organizer.get(RESULTS_URL).status_code == 403


def test_the_preview_has_no_meta_statements_while_explore_runs(app, conversation):
    _viewers(conversation)
    conversation.phase_submission = True
    db.session.commit()
    admin = _as(app, 'site-admin')
    server = _server()
    data = _get(admin, server, _preview_url(conversation))
    assert 'metaStatements' not in data
    assert 'metaStatementsByGroup' not in data
    assert not server.get_round_opinion_math.called


# ── When the table is withheld ────────────────────────────────────────────────

WITHHELD = {'status': 'withheld', 'smallCountLimit': 5, 'statements': []}


def test_a_group_under_ten_withholds_the_whole_table(app, conversation):
    _close(conversation)
    _viewers(conversation)
    client = _as(app, 'organizer')
    small = _math({7: _tally(8, 10, 2)}, {7: _tally(3, 4, 2)}, members=[20, 9])
    data = _get(client, _server(small))
    # One fixed form: no number, no group, no statement.
    assert data['metaStatementsByGroup'] == WITHHELD
    assert data['metaStatements'][0]['tally']['counts']['voters'] == 55


def _explore_count_calls(server):
    """The Explore count reads for the meta statement (tid 7). The report timeline's
    responses read (#728) and the statement families (#729) read the other statements'
    counts separately, so they are left out here."""
    return [call.args for call in server.get_round_vote_counts.call_args_list
            if call.args[0] == 'abc1234567' and 7 in call.args[1]]


@pytest.mark.parametrize('snapshot', [
    {'round': 'submission', 'excluded_tids': [9], 'excluded_pids': [4]},
    {'excluded_tids': [], 'excluded_pids': [4]},
    {'excluded_pids': [], 'explore_filter': {'excluded_pids': [4]}},
])
@pytest.mark.parametrize('viewer', [None, 'joined', 'site-admin'])
def test_unmatched_round_exclusions_block_every_report_view(app, conversation, snapshot, viewer):
    _close(conversation, snapshot)
    if snapshot.get('round') == 'submission':
        conversation.phase_route = 'no_informed_vote'
        db.session.commit()
    _viewers(conversation)
    server = _server()
    with patch('app._polis_server_client', return_value=server):
        response = _as(app, viewer).get(RESULTS_URL)
    assert response.status_code == 503
    assert 'data' not in response.get_json()
    assert not server.get_round_vote_counts.called
    assert not server.get_round_opinion_math.called


def test_the_table_is_withheld_when_the_groups_cannot_be_read():
    assert meta_report.by_group(STATEMENTS, None, COUNTS, participants_excluded=False, banded=False) == WITHHELD
    assert meta_report.by_group(STATEMENTS, _math(), COUNTS, participants_excluded=False, banded=False) == WITHHELD


# ── What a shown table holds ──────────────────────────────────────────────────

def test_small_counts_and_the_cells_that_would_reveal_them_carry_no_number():
    block = meta_report.by_group(STATEMENTS, MATH, COUNTS, participants_excluded=False, banded=False)
    assert block['status'] == 'shown' and block['smallCountLimit'] == 5
    statement, = block['statements']
    first, second = statement['groups']
    assert first['pass'] == {'display': 'small', 'count': None, 'percentage': None}
    hidden = [cell for group in (first, second) for cell in group.values()
              if cell['display'] == 'withheld']
    assert len(hidden) == 3
    assert all(cell['count'] is None and cell['percentage'] is None for cell in hidden)
    # A shown cell has its count and a whole percentage of the group's responses.
    assert first['disagree'] == {'display': 'exact', 'count': 10, 'percentage': 50}
    assert second['disagree'] == {'display': 'exact', 'count': 20, 'percentage': 57}
    # Before the final report the same cells are hidden, and a shown cell is a band
    # without its count (owner, Q196).
    banded = meta_report.by_group(STATEMENTS, MATH, COUNTS, participants_excluded=False, banded=True)
    b_first, b_second = banded['statements'][0]['groups']
    assert [cell['display'] for group in (b_first, b_second) for cell in group.values()] == [
        cell['display'] for group in (first, second) for cell in group.values()]
    assert b_first['disagree'] == {'display': 'exact', 'count': None, 'percentage': {'lower': 50, 'upper': 60}}
    assert b_second['disagree'] == {'display': 'exact', 'count': None, 'percentage': {'lower': 50, 'upper': 60}}
    # The two passes appear nowhere in what is sent.
    assert '"count": 2,' not in json.dumps(block)


def test_a_table_without_small_counts_is_sent_in_full():
    math = _math({7: _tally(8, 10, 0)}, {7: _tally(9, 20, 6)})
    statement, = meta_report.by_group(
        STATEMENTS, math, _counts(math), participants_excluded=False, banded=False,
    )['statements']
    assert [cell['count'] for group in statement['groups'] for cell in group.values()] == [
        8, 10, 0, 9, 20, 6,
    ]


@pytest.mark.parametrize('math', [
    # Group 2 gave fewer than 10 responses to the statement: no percentage base.
    _math({7: _tally(8, 10, 0)}, {7: _tally(0, 9, 0)}, members=[20, 12]),
    # Group 2 has no tally for the statement.
    _math({7: _tally(8, 10, 2)}, {3: _tally(9, 20, 6)}),
    # One agree in all: any "<5" in that column would be exactly 1.
    _math({7: _tally(1, 10, 0)}, {7: _tally(0, 20, 0)}),
])
def test_one_statement_is_withheld_when_it_cannot_be_shown_safely(math):
    block = meta_report.by_group(STATEMENTS, math, _counts(math), participants_excluded=False, banded=False)
    assert block['status'] == 'shown'
    assert block['statements'] == [{'statement': META_TEXT, 'status': 'withheld', 'groups': []}]


# ── Voters in no opinion group ────────────────────────────────────────────────

def _derivable_small_cell(statement, overall):
    """A choice whose answers from voters in no group a reader can work out as 1 to 4."""
    for choice in ('agree', 'disagree', 'pass'):
        cells = [group[choice] for group in statement['groups']]
        if all(cell['display'] == 'exact' for cell in cells):
            left = overall['n_' + choice] - sum(cell['count'] for cell in cells)
            if 0 < left < 5:
                return choice
    return None


def test_overall_minus_the_groups_does_not_give_away_voters_in_no_group():
    """Groups 6/6/0 and 7/0/7, overall 14/6/7: one voter in no group agreed."""
    math = _math({7: _tally(6, 6, 0)}, {7: _tally(7, 0, 7)})
    counts = {7: _tally(14, 6, 7)}
    statement, = meta_report.by_group(STATEMENTS, math, counts, participants_excluded=False, banded=False)[
        'statements']
    # No choice of hidden cells covers that one answer, so the statement is withheld.
    assert statement == {'statement': META_TEXT, 'status': 'withheld', 'groups': []}


def test_voters_in_no_group_are_checked_but_never_shown_as_a_row():
    math = _math({7: _tally(8, 10, 0)}, {7: _tally(9, 20, 6)})
    counts = _counts(math, extra=(2, 2, 0))
    statement, = meta_report.by_group(STATEMENTS, math, counts, participants_excluded=False, banded=False)[
        'statements']
    assert statement['status'] == 'shown'
    assert len(statement['groups']) == 2
    # Group 1's agree and disagree are hidden: with them shown, the two agrees and two
    # disagrees from voters in no group would follow from the overall answers.
    assert [cell['display'] for cell in statement['groups'][0].values()] == [
        'withheld', 'withheld', 'exact',
    ]
    assert _derivable_small_cell(statement, counts[7]) is None


@pytest.mark.parametrize('extra', [(1, 0, 0), (0, 3, 0), (0, 0, 4), (2, 2, 0)])
def test_no_answer_of_voters_in_no_group_can_be_worked_out_below_five(extra):
    math = _math({7: _tally(8, 10, 0)}, {7: _tally(9, 20, 6)})
    counts = _counts(math, extra=extra)
    block = meta_report.by_group(STATEMENTS, math, counts, participants_excluded=False, banded=False)
    statement, = block['statements']
    if statement['status'] == 'shown':
        assert len(statement['groups']) == 2
        assert _derivable_small_cell(statement, counts[7]) is None


def test_five_or_more_voters_in_no_group_leave_the_table_as_it_was():
    math = _math({7: _tally(8, 10, 0)}, {7: _tally(9, 20, 6)})
    statement, = meta_report.by_group(
        STATEMENTS, math, _counts(math, extra=(5, 0, 6)), participants_excluded=False, banded=False,
    )['statements']
    assert [cell['count'] for group in statement['groups'] for cell in group.values()] == [
        8, 10, 0, 9, 20, 6,
    ]


def test_groups_with_more_answers_than_the_overall_withhold_the_statement():
    """The two reads are out of step: nothing can be said safely."""
    math = _math({7: _tally(8, 10, 0)}, {7: _tally(9, 20, 6)})
    counts = {7: _tally(17, 29, 6)}
    statement, = meta_report.by_group(STATEMENTS, math, counts, participants_excluded=False, banded=False)[
        'statements']
    assert statement == {'statement': META_TEXT, 'status': 'withheld', 'groups': []}


# ── The Polis system account (Q173) ───────────────────────────────────────────
# It seeds every meta statement with an automatic pass. The overall counts leave it out in
# SQL; the opinion math leaves it out in the parser. Both must agree, or the hidden row of
# voters in no group goes wrong.

def _saved_math(first_members=21):
    """Saved math for tid 7 with the system account's pass inside group 0."""
    return (
        first_members + 35 + 1,
        [{'id': 0, 'members': [0, 1]}, {'id': 1, 'members': [2]}],
        {'0': {'n-members': first_members, 'votes': {'7': {'A': 8, 'D': 10, 'S': 19}}},
         '1': {'n-members': 35, 'votes': {'7': {'A': 9, 'D': 20, 'S': 35}}}},
        {}, {},
    )


# get_round_vote_counts, owner already left out: 17 agree, 30 disagree, 6 pass.
SQL_COUNTS = {7: _tally(17, 30, 6)}


def test_the_system_account_leaves_the_groups_and_the_overall_alike():
    math = parse_round_opinion_math(*_saved_math(), [0], True, [[7, 0]])
    assert [group.votes[7] for group in math.groups] == [_tally(8, 10, 0), _tally(9, 20, 6)]
    # Overall minus the groups leaves no one: the table is sent in full.
    statement, = meta_report.by_group(
        STATEMENTS, math, SQL_COUNTS, participants_excluded=False, banded=False,
    )['statements']
    assert [cell['count'] for group in statement['groups'] for cell in group.values()] == [
        8, 10, 0, 9, 20, 6,
    ]
    # Left in the groups only, its pass would make the reads disagree.
    unadjusted = parse_round_opinion_math(*_saved_math())
    statement, = meta_report.by_group(
        STATEMENTS, unadjusted, SQL_COUNTS, participants_excluded=False, banded=False,
    )['statements']
    assert statement['status'] == 'withheld'


def test_a_group_under_ten_without_the_system_account_withholds_the_table():
    math = parse_round_opinion_math(*_saved_math(first_members=10), [0], True, [[7, 0]])
    assert [group.member_count for group in math.groups] == [9, 35]
    assert meta_report.by_group(
        STATEMENTS, math, SQL_COUNTS, participants_excluded=False, banded=False,
    ) == WITHHELD
    assert opinion_results.opinion_groups(math, {7: META_TEXT}) == []


def test_overall_answers_follow_the_response_floor():
    few, enough = meta_report.overall(
        [{'tid': 1, 'text': 'a'}, {'tid': 2, 'text': 'b'}],
        {1: _tally(4, 3, 2), 2: _tally(6, 3, 1)}, banded=False,
    )
    assert few['tally'] == {'counts': None, 'percentages': None, 'belowFloor': True}
    assert enough['tally']['counts'] == {'agree': 6, 'pass': 1, 'disagree': 3, 'voters': 10}
    assert enough['tally']['percentages']['agree'] == 60


def test_overall_answers_before_the_final_report_are_bands():
    [item] = meta_report.overall([{'tid': 2, 'text': 'b'}], {2: _tally(6, 3, 1)}, banded=True)
    assert item['tally']['percentages']['agree'] == {'lower': 60, 'upper': 70}
    assert item['tally']['counts']['agree'] is None
    assert not isinstance(item['tally']['counts']['voters'], int)


def test_only_approved_meta_statements_are_reported():
    rows = _server().get_statements.return_value
    assert meta_report.meta_statements(rows) == STATEMENTS


def test_a_filter_saved_at_publication_decides_which_meta_statements_are_reported():
    rows = _server().get_statements.return_value
    hidden_text = 'A hidden meta statement.'
    # Hidden after publication (tid 9): still reported. Hidden at publication (tid 7): not.
    assert meta_report.meta_statements(rows, frozen_excluded_tids=frozenset({7})) == [
        {'tid': 9, 'text': hidden_text},
    ]
    assert meta_report.meta_statements(rows, frozen_excluded_tids=frozenset()) == [
        *STATEMENTS, {'tid': 9, 'text': hidden_text},
    ]


def test_an_explore_only_report_uses_its_saved_filter_for_meta_statements(app, conversation):
    _close(conversation, {'round': 'submission', 'excluded_tids': [7], 'excluded_pids': []})
    conversation.phase_route = 'no_informed_vote'
    db.session.commit()
    _viewers(conversation)
    data = _get(_as(app, 'joined'), _server())
    assert [item['statement'] for item in data['metaStatements']] == ['A hidden meta statement.']


def test_a_failed_read_leaves_the_meta_statements_out(app, conversation):
    _close(conversation)
    _viewers(conversation)
    client = _as(app, 'organizer')
    server = _server()
    server.get_round_vote_counts.side_effect = None
    server.get_round_vote_counts.return_value = None
    data = _get(client, server)
    assert 'metaStatements' not in data and 'metaStatementsByGroup' not in data


def test_a_failed_group_read_keeps_the_overall_answers(app, conversation):
    _viewers(conversation)
    _close(conversation)
    server = _server()
    server.get_round_opinion_math.side_effect = RuntimeError('math read failed')
    data = _get(_as(app, 'organizer'), server)
    assert data['metaStatements'][0]['tally']['counts']['voters'] == 55
    assert data['metaStatementsByGroup'] == WITHHELD


def test_openapi_documents_the_meta_statements(client):
    schemas = client.get('/api/v1/openapi.json').get_json()['components']['schemas']
    report = schemas['ResultsReport']
    assert 'metaStatements' not in report['required']
    assert 'metaStatementsByGroup' not in report['required']
    cell = schemas['ResultsGroupCell']['properties']
    assert cell['display']['enum'] == ['exact', 'small', 'withheld']


# ── Saved at publication (B3-P20 a) ───────────────────────────────────────────

def _publish(conversation, server):
    # This fixture has no informed-vote conversation.
    conversation.phase_route = 'no_informed_vote'
    with patch('app._polis_server_client', return_value=server):
        app_module._publish_final_report(conversation)
    db.session.commit()
    # Through JSON, as the column stores it.
    return json.loads(json.dumps(conversation.report_filter_snapshot['explore_meta']))


def _moved(server):
    """Polis after publication: the meta statement hidden, the groups rebuilt."""
    server.get_statements.return_value = ([], [
        {'tid': 3, 'txt': OPINION_TEXT, 'is_meta': False},
    ], [{'tid': 7, 'txt': META_TEXT, 'is_meta': True},
        {'tid': 9, 'txt': 'A hidden meta statement.', 'is_meta': True}])
    server.get_round_opinion_math.return_value = _math(
        {7: _tally(30, 1, 1)}, {7: _tally(1, 30, 1)}, {7: _tally(1, 1, 30)},
    )
    return server


def _reopen(conversation):
    conversation.active = True
    conversation.closed_at = None
    db.session.commit()


def test_the_published_report_keeps_the_meta_statements_saved_at_publication(app, conversation):
    _viewers(conversation)
    # The live read, as reports published without a saved copy show it.
    _close(conversation)
    live = {name: _get(_as(app, name), _server()) for name in ('organizer', 'joined')}
    assert live['organizer']['metaStatementsByGroup']['status'] == 'shown'
    _reopen(conversation)

    saved = _publish(conversation, _server())
    assert [item['tid'] for item in saved['statements']] == [7]
    # Built from the saved copy, the report is what the live read gave.
    for name, expected in live.items():
        data = _get(_as(app, name), _server())
        assert data['metaStatements'] == expected['metaStatements'], name
        assert data.get('metaStatementsByGroup') == expected.get('metaStatementsByGroup'), name

    # A moderator hides the meta statement and Polis regroups after publication.
    server = _moved(_server())
    for name, expected in live.items():
        data = _get(_as(app, name), server)
        assert data['metaStatements'] == expected['metaStatements'], name
        assert data.get('metaStatementsByGroup') == expected.get('metaStatementsByGroup'), name
    assert not server.get_round_opinion_math.called
    assert not _explore_count_calls(server)


def test_saved_meta_inputs_cannot_bypass_the_report_cohort(
    app, conversation,
):
    _viewers(conversation)
    _close(conversation, {
        'round': 'submission', 'excluded_tids': [], 'excluded_pids': [5],
        'explore_meta': meta_report.to_snapshot(STATEMENTS, COUNTS, MATH),
    })
    conversation.phase_route = 'no_informed_vote'
    db.session.commit()
    server = _server()
    with patch('app._polis_server_client', return_value=server):
        response = _as(app, 'organizer').get(RESULTS_URL)
    assert response.status_code == 503
    assert META_TEXT not in response.get_data(as_text=True)
    assert not _explore_count_calls(server)


def test_a_saved_copy_that_cannot_be_read_falls_back_to_polis(app, conversation):
    _viewers(conversation)
    _close(conversation, {'explore_meta': {'statements': [{'tid': 7}]}})
    server = _server()
    data = _get(_as(app, 'organizer'), server)
    assert data['metaStatements'][0]['statement'] == META_TEXT
    assert server.get_round_vote_counts.called


def test_a_report_published_without_saved_inputs_reads_polis_live(app, conversation):
    _viewers(conversation)
    _close(conversation)
    # Polis regrouped after publication: three groups, no small cell.
    server = _server(math=_math(
        {7: _tally(20, 10, 10)}, {7: _tally(10, 20, 10)}, {7: _tally(10, 10, 20)}))
    server.get_round_vote_counts.side_effect = (
        lambda _zinvite, tids, _pids: {tid: _tally(40, 40, 40) for tid in tids})
    data = _get(_as(app, 'organizer'), server)
    assert len(data['metaStatementsByGroup']['statements'][0]['groups']) == 3


def test_publishing_after_ending_early_saves_the_meta_statements(app, conversation):
    """#738 with #715: after End participation (#770) the shorter route publishes from
    Report through the same snapshot; there is no early publish (owner, 2026-12-24)."""
    _viewers(conversation)
    conversation.phase_route = 'default_7'
    conversation.phase_submission = False
    conversation.phase_personal_results = True
    # Ending early from Featured selection needs a confirmed featured statement.
    db.session.add(FeaturedStatement(
        conversation_id=conversation.id, polis_statement_id=1, confirmed_by_admin=True,
    ))
    db.session.commit()
    admin = _as(app, 'site-admin')
    # The answer's lifecycle would read the mocked Polis stats; it is not what is tested.
    with patch('app._polis_server_client', return_value=_server()), \
            patch('app._admin_lifecycle_api_payload', return_value={}):
        ended = admin.post(
            f'/api/v1/admin/conversations/{conversation.id}/participation-end',
            json={'phaseRoute': 'short_results'},
        )
        assert ended.status_code == 200, ended.get_json()
        response = admin.post(
            f'/api/v1/admin/conversations/{conversation.id}/publication',
            json={'confirmedPreconditionIds': [
                'cleanup_reviewed_results', 'cleanup_moderated_flagged',
                'cleanup_reviewed_exclusions', 'cleanup_report_intro',
            ]},
        )
    assert response.status_code == 201, response.get_json()
    db.session.refresh(conversation)
    assert conversation.phase_route == 'short_results'
    assert conversation.closed_at is not None
    assert 'explore_meta' in conversation.report_filter_snapshot


def test_a_failed_read_at_publication_saves_nothing(app, conversation):
    conversation.phase_route = 'no_informed_vote'
    server = _server()
    server.get_round_vote_counts.side_effect = None
    server.get_round_vote_counts.return_value = None
    with patch('app._polis_server_client', return_value=server):
        app_module._publish_final_report(conversation)
    assert 'explore_meta' not in (conversation.report_filter_snapshot or {})
    assert conversation.closed_at is not None


def test_a_failed_group_read_at_publication_saves_nothing(app, conversation):
    conversation.phase_route = 'no_informed_vote'
    server = _server()
    server.get_round_opinion_math.side_effect = RuntimeError('math read failed')
    with patch('app._polis_server_client', return_value=server):
        app_module._publish_final_report(conversation)
    assert 'explore_meta' not in (conversation.report_filter_snapshot or {})
    assert conversation.closed_at is not None


def test_polis_without_groups_is_saved_as_no_groups(app, conversation):
    server = _server(math=None)
    saved = _publish(conversation, server)
    assert saved['groups'] is None
    assert meta_report.from_snapshot(saved)['math'] is None


def test_the_saved_inputs_build_the_same_tables_as_the_live_read():
    saved = json.loads(json.dumps(meta_report.to_snapshot(STATEMENTS, COUNTS, MATH)))
    inputs = meta_report.from_snapshot(saved)
    assert inputs['statements'] == STATEMENTS and inputs['counts'] == COUNTS
    for banded in (False, True):
        assert meta_report.by_group(
            inputs['statements'], inputs['math'], inputs['counts'],
            participants_excluded=False, banded=banded,
        ) == meta_report.by_group(STATEMENTS, MATH, COUNTS, participants_excluded=False,
                                  banded=banded)


def test_only_the_meta_statements_answers_per_group_are_saved():
    math = _math({7: _tally(8, 10, 2), 3: _tally(5, 5, 5)}, {7: _tally(9, 20, 6)})
    saved = meta_report.to_snapshot(STATEMENTS, _counts(math), math)
    assert [[row['tid'] for row in group['votes']] for group in saved['groups']] == [[7], [7]]
