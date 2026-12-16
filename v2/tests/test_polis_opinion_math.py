from unittest.mock import Mock

import pytest

from polis_admin import PolisServerClient
from services.polis_math import ConsensusPosition, OpinionPosition, parse_round_opinion_math


@pytest.fixture
def saved_math():
    # Shape written by the pinned Polis math service before its API transforms it.
    return (
        27,
        [{'id': 8, 'members': [4, 6]}, {'id': 0, 'members': [1, 2]}],
        {
            '0': {'n-members': 12, 'votes': {
                '5': {'A': 7, 'D': 3, 'S': 12},
                '9': {'A': 3, 'D': 5, 'S': 10},
                '18': {'A': 2, 'D': 1, 'S': 3},
            }},
            '8': {'n-members': 13, 'votes': {'5': {'A': 2, 'D': 11, 'S': 13}}},
        },
        {
            '0': [
                {'tid': 9, 'repful-for': 'disagree', 'p-success': 0.5},
                {'tid': 5, 'repful-for': 'agree', 'p-success': 0.571},
            ],
            '8': [{'tid': 5, 'repful-for': 'disagree'}],
        },
        {'agree': [{'tid': 2, 'n-success': 16, 'n-trials': 21, 'p-success': 0.74}]},
    )


@pytest.fixture
def client(monkeypatch, saved_math):
    client = PolisServerClient('', '', '', db_url='postgresql://unused')
    monkeypatch.setattr(client, '_pg_query', Mock(return_value=[saved_math]))
    return client


def test_read_and_normalize_polis_math(client):
    results = client.get_round_opinion_math('abc123')
    query, parameters, label = client._pg_query.call_args.args
    assert 'FROM math_main m JOIN zinvites z ON z.zid = m.zid' in query
    assert "m.math_env = 'prod'" in query
    assert parameters == ('abc123',)
    assert results.participant_count == 27
    assert [group.member_count for group in results.groups] == [12, 13]
    assert results.groups[0].votes[5] == {
        'n_agree': 7, 'n_disagree': 3, 'n_pass': 2, 'n_voters': 12,
    }
    # Future meta reporting can use a tally even if it is absent from repness.
    assert results.groups[0].votes[18]['n_voters'] == 3
    assert results.groups[0].positions == (
        OpinionPosition(9, 'disagree'), OpinionPosition(5, 'agree'),
    )
    assert results.consensus == (ConsensusPosition(2, 'agree', 16, 21),)


def test_incomplete_group_data_does_not_hide_unrelated_consensus(client, saved_math):
    saved_math[2].pop('8')
    results = client.get_round_opinion_math('abc123')
    assert results.groups == ()
    assert results.consensus == (ConsensusPosition(2, 'agree', 16, 21),)


def test_invalid_bases_are_unavailable(client, saved_math):
    saved_math[2]['0']['votes'].update({
        '20': {'A': 8, 'D': 4, 'S': 11},  # More agree/disagree than responses.
        '21': {'A': 8, 'D': 4, 'S': 13},  # More responses than group members.
        '22': {'A': True, 'D': 4, 'S': 10},
        'bad-tid': {'A': 3, 'D': 4, 'S': 10},
    })
    saved_math[4]['agree'].append({'tid': 24, 'n-success': 12, 'n-trials': 28})
    results = client.get_round_opinion_math('abc123')
    assert set(results.groups[0].votes) == {5, 9, 18}
    assert results.consensus == (ConsensusPosition(2, 'agree', 16, 21),)


@pytest.mark.parametrize('rows', [None, [], [(None, None, None, None, None)]])
def test_missing_math_is_unavailable(client, rows):
    client._pg_query.return_value = rows
    assert client.get_round_opinion_math('abc123') is None


def test_unsafe_id_does_not_query_postgres(client):
    assert client.get_round_opinion_math('abc123\n') is None
    client._pg_query.assert_not_called()


# ── The Polis system account (Q173) ───────────────────────────────────────────
# It creates and seeds the round. Its automatic passes are not responses, but Polis
# counts it and clusters it like anyone else; the parser takes it back out.

def _parse(saved_math, group_ids, voted, votes):
    return parse_round_opinion_math(*saved_math, group_ids, voted, votes)


def test_the_saved_math_reads_the_system_account_columns(client, saved_math):
    client._pg_query.return_value = [(*saved_math, [0], True, [[5, 0]])]
    results = client.get_round_opinion_math('abc123')
    query = client._pg_query.call_args.args[0]
    # The membership is worked out in Postgres; only the system account's own part leaves it.
    assert "m.data -> 'base-clusters' AS base_clusters" in query
    assert "m.base_clusters -> 'id'" in query and "m.base_clusters -> 'members'" in query
    # Whether it was counted comes from the snapshot, keyed by the pid as text.
    assert "m.data -> 'user-vote-counts' AS vote_counts" in query
    assert 'm.vote_counts ? s.pid::text' in query
    assert 'bm.members @> to_jsonb(s.pid)' in query
    assert 'p.uid = c.owner' in query
    # Its votes are those the saved math saw: the last one per statement in the history,
    # up to the math's last vote. A live read would take out a vote cast after the math ran.
    votes = query.split('jsonb_build_array(v.tid, v.vote)')[1]
    assert 'votes_latest_unique' not in votes
    assert 'FROM votes h' in votes
    assert 'h.created <= m.last_vote_timestamp' in votes
    assert 'DISTINCT ON (h.tid)' in votes and 'ORDER BY h.tid, h.created DESC, h.vote' in votes
    assert results.participant_count == 26
    assert results.groups[0].member_count == 11


def test_the_system_account_leaves_its_group_and_the_consensus(saved_math):
    results = _parse(saved_math, [0], True, [[2, 0], [5, 0], [18, -1]])
    assert results.participant_count == 26
    first, second = results.groups
    assert first.member_count == 11
    assert first.votes[5] == {'n_agree': 7, 'n_disagree': 3, 'n_pass': 1, 'n_voters': 11}
    assert first.votes[18] == {'n_agree': 1, 'n_disagree': 1, 'n_pass': 0, 'n_voters': 2}
    # A statement it did not answer keeps its tally.
    assert first.votes[9] == {'n_agree': 3, 'n_disagree': 5, 'n_pass': 2, 'n_voters': 10}
    # The other group never counted it.
    assert second == parse_round_opinion_math(*saved_math).groups[1]
    # The grouping and the distinguishing statements cannot be recomputed: they stay.
    assert first.positions == (OpinionPosition(9, 'disagree'), OpinionPosition(5, 'agree'))
    # A pass is a trial, not a success.
    assert results.consensus == (ConsensusPosition(2, 'agree', 16, 20),)


def test_a_consensus_answer_in_the_same_direction_is_a_success(saved_math):
    saved_math[4]['disagree'] = [{'tid': 3, 'n-success': 12, 'n-trials': 18}]
    results = _parse(saved_math, [], True, [[2, -1], [3, 1]])
    assert results.consensus == (
        ConsensusPosition(2, 'agree', 15, 20), ConsensusPosition(3, 'disagree', 11, 17),
    )


def test_a_system_account_in_no_group_leaves_only_the_totals(saved_math):
    results = _parse(saved_math, [], True, [[5, 0]])
    assert results.participant_count == 26
    assert results.groups == parse_round_opinion_math(*saved_math).groups


@pytest.mark.parametrize('system', [([], False, []), (None, None, None)])
def test_without_votes_of_the_system_account_nothing_changes(saved_math, system):
    assert _parse(saved_math, *system) == parse_round_opinion_math(*saved_math)


@pytest.mark.parametrize('change', [
    lambda math: math[2]['0'].update({'n-members': 0}),           # No member to take out.
    lambda math: math[2]['0']['votes'].update({'5': {'A': 7, 'D': 3, 'S': 0}}),
    lambda math: math[2]['0']['votes'].update({'5': {'A': 0, 'D': 3, 'S': 12}}),
])
def test_a_group_that_does_not_fit_the_system_account_is_unreadable(saved_math, change):
    change(saved_math)
    results = _parse(saved_math, [0], True, [[5, -1]])
    assert results.groups == ()
    assert results.participant_count == 26
    assert results.consensus == (ConsensusPosition(2, 'agree', 16, 21),)


def test_a_group_unknown_to_the_clusters_is_unreadable(saved_math):
    assert _parse(saved_math, [3], True, [[5, 0]]).groups == ()


def test_a_consensus_position_that_does_not_fit_is_left_out(saved_math):
    saved_math[4]['agree'] = [{'tid': 2, 'n-success': 0, 'n-trials': 0}]
    assert _parse(saved_math, [], True, [[2, -1]]).consensus == ()


@pytest.mark.parametrize('system', [
    ([0, 8], True, [[5, 0]]),      # In two groups.
    ([0], False, [[5, 0]]),        # Clustered, but not counted by the math.
    ([0], False, []),
    ([], True, [[5, 2]]),          # Not a vote.
    ([], True, [[5, 0], [5, 0]]),  # Two votes on one statement.
    ('0', True, []),
    # Counted by the math, yet no vote it saw: the votes do not match the math.
    ([], True, []),
    ([8], True, []),
    ([], 1, []),
])
def test_unreadable_system_account_values_make_the_math_unreadable(saved_math, system):
    assert _parse(saved_math, *system) is None


def test_votes_newer_than_the_saved_math_change_nothing(saved_math):
    assert _parse(saved_math, [], False, [[2, 0], [5, 0]]) == parse_round_opinion_math(*saved_math)


def test_a_count_that_cannot_lose_the_system_account_is_unreadable():
    assert parse_round_opinion_math(0, [], {}, {}, {}, [], True, [[1, 0]]) is None
