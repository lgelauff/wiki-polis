"""The Polis system account stays out of the reported counts (Q173, owner 2026-12-12).

Proto creates and seeds every Polis round with one system account, the conversation's
owner. Its automatic passes are not responses. The exclusion lives in the SQL, apart from
the moderation filter's excluded pids, so it never reads as "participants excluded".
These tests pin the query text and parameters, as the other polis_admin query tests do;
there is no Postgres fixture.
"""

from unittest.mock import patch

import pytest

import polis_admin
from polis_admin import PolisServerClient

# Found by uid = conversations.owner in that round, never by a fixed pid.
_LOOKUP = ('NOT EXISTS (SELECT 1 FROM conversations sc'
           ' JOIN participants sp ON sp.zid = sc.zid AND sp.uid = sc.owner')


def _client():
    return PolisServerClient('', '', '', db_url='postgresql://polis')


@pytest.mark.parametrize(('name', 'pids'), [
    ('_ROUND_VOTE_COUNTS_SQL', ['v.pid']),
    ('_FEATURED_CANDIDATES_SQL', ['v.pid']),
    ('_ROUND_PARTICIPANT_COUNT_SQL', ['v.pid']),
    ('_POLIS_STATS_SQL', ['v.pid']),
    ('_MATCHED_ROUND_PARTICIPANT_COUNT_SQL', ['p2.pid', 'p6.pid']),
    ('_PHASE_RETURNS_SQL', ['p2.pid', 'p6.pid']),
])
def test_reported_counts_leave_out_the_system_account(name, pids):
    query = getattr(polis_admin, name)
    assert query.count(_LOOKUP) == len(pids)
    for pid in pids:
        zid = pid.replace('pid', 'zid')
        assert f'WHERE sc.zid = {zid} AND sp.pid = {pid})' in query
    # NOT EXISTS stays true when the owner has no participant row; no pid is hard-coded.
    assert 'NOT IN' not in query
    assert 'pid = 0' not in query


def test_the_deletion_check_leaves_out_the_system_account():
    """Not a reported figure, but its passes are no responses there either: counting them
    kept every consultation with a seeded statement from being deleted."""
    assert polis_admin._VALID_VOTE_COUNT_SQL.count(_LOOKUP) == 1
    assert 'WHERE sc.zid = v.zid AND sp.pid = v.pid)' in polis_admin._VALID_VOTE_COUNT_SQL


def test_the_statement_counts_of_the_about_figures_are_unchanged():
    vd, statements = polis_admin._POLIS_STATS_SQL.split('ss AS (')
    assert _LOOKUP in vd and _LOOKUP not in statements


def test_the_moderation_filter_parameters_are_unchanged():
    client = _client()
    with patch.object(client, '_pg_query', return_value=[(5, 3, 2, 1, 6)]) as query:
        assert client.get_round_vote_counts('abc123', [5], [7]) == {
            5: {'n_agree': 3, 'n_disagree': 2, 'n_pass': 1, 'n_voters': 6},
        }
    assert query.call_args.args[1] == ('abc123', [5], [7])
    with patch.object(client, '_pg_query', return_value=[(4,)]) as query:
        assert client.get_round_participant_count('abc123') == 4
    assert query.call_args.args[1] == ('abc123', [])
    with patch.object(client, '_pg_query', return_value=[(3, 9, 3.0, 2.0, 11, 11)]) as query:
        assert client.get_polis_stats('abc123')['n_participants'] == 3
    assert query.call_args.args[1] == ('abc123',)


@pytest.mark.parametrize('name', [
    # Work tools and a participant's own view, not reported figures.
    '_STATEMENTS_SQL',
    '_STATEMENT_FLAGS_SQL', '_PERSONAL_VOTES_SQL',
])
def test_work_tool_queries_are_unchanged(name):
    assert 'sc.owner' not in getattr(polis_admin, name)
