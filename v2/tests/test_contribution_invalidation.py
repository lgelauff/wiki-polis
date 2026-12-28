"""Rehearse the boundary between vote filtering and publishable results (#407, #660).

A suppression list in one round does not identify the same person in the
other round. These examples do not grant the report permission to omit voters.
"""

from contextlib import closing
import json
import sqlite3
from unittest.mock import patch

import pytest

from app import Phase6ResultsFilter, _UnsupportedReportCohort
from polis_admin import PolisServerClient
from services.reporting_rules import tally


def test_removing_one_person_needs_two_pid_sets_and_preserves_every_statement():
    with closing(sqlite3.connect(':memory:')) as conn:
        conn.executescript("""
            CREATE TABLE zinvites (zinvite, zid);
            INSERT INTO zinvites VALUES ('abc123', 1), ('def456', 2);
            CREATE TABLE conversations (zid, owner);
            INSERT INTO conversations VALUES (1, 100), (2, 100);
            CREATE TABLE participants (zid, uid, pid);
            INSERT INTO participants VALUES
                (1,100,0), (1,101,7), (1,102,9), (2,100,0), (2,101,9), (2,102,7);
            CREATE TABLE comments (zid, tid, pid, txt);
            INSERT INTO comments VALUES (1,3,7,'Keep this wording'), (1,4,9,'One response');
            CREATE TABLE votes_latest_unique (zid, pid, tid, vote);
            INSERT INTO votes_latest_unique VALUES
                (1,0,3,0), (1,7,3,1), (1,9,3,-1), (1,7,4,0),
                (2,0,5,0), (2,9,5,-1), (2,7,5,1);
        """)

        def query(sql, params, label):
            # Translate the array operator only. Execute the actual counts and joins.
            sql = sql.replace('= ANY(%s)', 'IN (SELECT value FROM json_each(?))')
            args = [json.dumps(p) if isinstance(p, list) else p for p in params]
            return conn.execute(sql.replace('%s', '?'), args).fetchall()

        client = PolisServerClient('', '', '', 'configured')
        with patch.object(client, '_pg_query', side_effect=query):
            def matched(explore, informed):
                return client.get_matched_round_participant_count(
                    'abc123', 'def456', p2_excluded_pids=explore, p6_excluded_pids=informed)

            assert matched([], []) == 2
            assert matched([7], [7]) == 0  # removes two different people
            assert matched([7], [9]) == 1
            assert client.get_round_participant_count('abc123', [7]) == 1
            assert client.get_round_participant_count('def456', [9]) == 1
            rows = client.get_round_vote_counts('abc123', [3, 4], [7])
            assert rows[3]['n_agree'] == 1 and rows[3]['n_voters'] == 1
            assert client.get_round_vote_counts('def456', [5], [9])[5]['n_disagree'] == 1
            # The last response can disappear. No invented share or division by zero.
            assert 4 not in rows
            assert tally(rows.get(4, {}), exact_counts=True, floor=10) == {
                'counts': None, 'percentages': None, 'belowFloor': True,
            }
            assert conn.execute('SELECT txt FROM comments ORDER BY tid').fetchall() == [
                ('Keep this wording',), ('One response',)]
            assert client.get_round_vote_counts('abc123', [3, 4], [])[4]['n_pass'] == 1
            assert matched([], []) == 2

        # Even two correct sets of IDs cannot recompute the saved opinion groups.
        with pytest.raises(_UnsupportedReportCohort):
            Phase6ResultsFilter.from_snapshot({
                'explore_filter': {'excluded_pids': [7]}, 'excluded_pids': [9],
            })
