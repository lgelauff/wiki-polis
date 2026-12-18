"""The answer tables of #229 leave out the Polis system account (Q173, owner 2026-12-12).

Proto creates and seeds every Polis round with one system account, the conversation's
owner; seeding gives it a pass on every statement. Those passes are not answers, so the
answer-pair and kept-or-changed counts leave out the participant whose uid is
conversations.owner in that round. The exclusion lives in the SQL, apart from the
moderation filter's excluded pids, so it never reads as "participants excluded". These
tests pin the query text and parameters, as the other polis_admin query tests do; there
is no Postgres fixture.
"""

from unittest.mock import patch

import polis_admin
from polis_admin import PolisServerClient

# Found by uid = conversations.owner in that round, never by a fixed pid.
_LOOKUP = ('NOT EXISTS (SELECT 1 FROM conversations sc'
           ' JOIN participants sp ON sp.zid = sc.zid AND sp.uid = sc.owner')


def _client():
    return PolisServerClient('', '', '', db_url='postgresql://polis')


def _flat(query):
    return ' '.join(query.split())


def test_the_answer_pair_counts_leave_out_the_system_account_of_the_round():
    query = _flat(polis_admin._ANSWER_PAIR_COUNTS_SQL)
    assert query.count(_LOOKUP) == 1
    assert 'WHERE sc.zid = v.zid AND sp.pid = v.pid)' in query
    # Inside the vote set both sides of a pair are drawn from, so neither side counts it.
    vote_set = query.split('SELECT a.tid')[0]
    assert _LOOKUP in vote_set


def test_the_answer_change_counts_leave_out_the_system_account_of_each_round():
    query = _flat(polis_admin._ANSWER_CHANGE_COUNTS_SQL)
    assert query.count(_LOOKUP) == 2
    assert 'WHERE sc.zid = p2.zid AND sp.pid = p2.pid)' in query
    assert 'WHERE sc.zid = p6.zid AND sp.pid = p6.pid)' in query


def test_the_lookup_excludes_nobody_without_an_owner_row_and_hard_codes_no_pid():
    for name in ('_ANSWER_PAIR_COUNTS_SQL', '_ANSWER_CHANGE_COUNTS_SQL'):
        query = getattr(polis_admin, name)
        assert 'NOT IN' not in query
        assert 'pid = 0' not in query


def test_the_moderation_filter_parameters_are_unchanged():
    client = _client()
    with patch.object(client, '_pg_query', return_value=[(5, 6, -1, 1, 4)]) as query:
        assert client.get_answer_pair_counts('abc123', [6, 5], [7]) == {(5, 6): {(-1, 1): 4}}
    assert query.call_args.args[1] == ('abc123', [5, 6], [7])
    with patch.object(client, '_pg_query', return_value=[(9, -1, 0, 3)]) as query:
        assert client.get_answer_change_counts(
            'abc123', 'def456', [(5, 9)], p2_excluded_pids=[1], p6_excluded_pids=[2],
        ) == {9: {(-1, 0): 3}}
    assert query.call_args.args[1] == ('abc123', 'def456', [5], [9], [1], [2])
