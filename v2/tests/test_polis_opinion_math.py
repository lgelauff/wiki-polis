from unittest.mock import Mock

import pytest

from polis_admin import PolisServerClient
from services.polis_math import ConsensusPosition, OpinionPosition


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
