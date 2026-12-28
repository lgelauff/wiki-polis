"""Unit tests for polis_admin.py — all DB and HTTP calls are mocked."""
from unittest.mock import MagicMock, patch

import pytest
import requests as _requests

from polis_admin import (
    POLIS_NOT_CONFIGURED_MESSAGE, POLIS_UNREACHABLE_MESSAGE,
    PolisParticipantClient, PolisParticipantError,
    PolisServerClient, PolisServerError, _VALID_VOTE_COUNT_SQL, _not_system_account,
)


# ── helpers ───────────────────────────────────────────────────────────────────

def _mock_ok(json_data):
    resp = MagicMock()
    resp.ok = True
    resp.content = b'data'
    resp.json.return_value = json_data
    return resp


def _mock_err(status=500):
    resp = MagicMock()
    resp.ok = False
    resp.status_code = status
    resp.text = 'error'
    return resp


def _server_client():
    return PolisServerClient('http://polis:8001', 'admin@test.com', 'pass')


def _mock_login(client):
    """Patch _login to return a mock session + empty auth headers."""
    sess = MagicMock()
    return patch.object(type(client), '_login', return_value=(sess, {})), sess


@pytest.mark.parametrize('url', ['', 'polis:8001', 'ftp://polis:8001'])
def test_server_login_rejects_missing_or_invalid_http_config(url):
    client = PolisServerClient(url, 'admin@test.com', 'pass')

    with patch('polis_admin._http.post') as post, \
         pytest.raises(PolisServerError) as exc_info:
        client._login()

    assert str(exc_info.value) == POLIS_NOT_CONFIGURED_MESSAGE
    assert exc_info.value.admin_message == POLIS_NOT_CONFIGURED_MESSAGE
    post.assert_not_called()


def test_server_login_rejects_missing_credentials_before_request():
    client = PolisServerClient('http://polis:8001', '', '')

    with patch('polis_admin._http.post') as post, \
         pytest.raises(PolisServerError) as exc_info:
        client._login()

    assert exc_info.value.admin_message == POLIS_NOT_CONFIGURED_MESSAGE
    post.assert_not_called()


def test_server_login_classifies_unreachable_server_for_admins():
    client = _server_client()

    with patch('polis_admin._http.post', side_effect=_requests.ConnectionError('refused')), \
         pytest.raises(PolisServerError) as exc_info:
        client._login()

    assert exc_info.value.admin_message == POLIS_UNREACHABLE_MESSAGE


# ── PolisParticipantClient.get_statements ─────────────────────────────────────

def test_get_statements_returns_all_as_approved():
    """Particiapi returns a dict; all statements normalised into approved."""
    client = PolisParticipantClient('http://localhost:8000')
    data = {'0': {'text': 'first stmt'}, '1': {'text': 'second stmt'}}
    with patch('polis_admin._http.request', return_value=_mock_ok(data)) as mock_req:
        pending, approved, hid = client.get_statements('abc123')

    assert pending == [] and hid == []
    assert len(approved) == 2
    assert {s['tid'] for s in approved} == {0, 1}
    assert any(s['txt'] == 'first stmt' for s in approved)
    assert mock_req.call_args[0][0] == 'GET'
    assert 'abc123/statements/' in mock_req.call_args[0][1]


def test_get_statements_non_dict_returns_empty():
    client = PolisParticipantClient('http://localhost:8000')
    with patch('polis_admin._http.request', return_value=_mock_ok([])):
        pending, approved, hid = client.get_statements('abc123')
    assert pending == approved == hid == []


def test_get_statements_http_error_raises():
    client = PolisParticipantClient('http://localhost:8000')
    with patch('polis_admin._http.request', return_value=_mock_err(503)):
        with pytest.raises(PolisParticipantError, match='503'):
            client.get_statements('abc123')


def test_get_statements_network_error_raises():
    client = PolisParticipantClient('http://localhost:8000')
    with patch('polis_admin._http.request',
               side_effect=_requests.RequestException('timeout')):
        with pytest.raises(PolisParticipantError, match='timeout'):
            client.get_statements('abc123')


def test_get_results_returns_none_on_error():
    client = PolisParticipantClient('http://localhost:8000')
    with patch('polis_admin._http.request', return_value=_mock_err(404)):
        assert client.get_results('abc123') is None


# ── PolisServerClient.get_polis_stats ─────────────────────────────────────────

def _make_stats_client(db_rows=None, db_error=None):
    client = PolisServerClient('http://polis', 'a@b.com', 'pw',
                               db_url='postgresql://localhost/polis')
    mock_conn = MagicMock()
    cur = mock_conn.cursor.return_value.__enter__.return_value
    if db_error:
        cur.execute.side_effect = db_error
    else:
        cur.fetchall.return_value = [db_rows] if db_rows is not None else []
    return client, mock_conn


def test_stats_no_db_url_returns_none():
    client = PolisServerClient('http://polis', 'a@b.com', 'pw', db_url='')
    assert client.get_polis_stats('abc123') is None


def test_stats_invalid_zinvite_returns_none():
    client = PolisServerClient('http://polis', 'a@b.com', 'pw',
                               db_url='postgresql://localhost/polis')
    for bad in ('bad zinvite!', '', None, 'ab'):
        assert client.get_polis_stats(bad) is None


def test_stats_connection_error_returns_none():
    client = PolisServerClient('http://polis', 'a@b.com', 'pw',
                               db_url='postgresql://localhost/polis')
    with patch('psycopg2.connect', side_effect=Exception('conn refused')):
        assert client.get_polis_stats('abc123') is None


def test_stats_retries_once_on_stale_connection(monkeypatch):
    # #275 M2: a pooled connection closed by the server during idle raises
    # OperationalError on first use; _pg_query retries once with a fresh borrow
    # instead of falsely reporting the stats unavailable.
    import psycopg2
    import polis_admin
    monkeypatch.setattr(polis_admin, '_get_pg_pool', lambda db_url: None)  # force fallback path
    client = PolisServerClient('http://polis', 'a@b.com', 'pw',
                               db_url='postgresql://localhost/polis')
    stale = MagicMock()
    stale.cursor.return_value.__enter__.return_value.execute.side_effect = \
        psycopg2.OperationalError('server closed the connection unexpectedly')
    fresh = MagicMock()
    fresh.cursor.return_value.__enter__.return_value.fetchall.return_value = \
        [(10, 150, 15.0, 12.5, 8, 3)]
    with patch('psycopg2.connect', side_effect=[stale, fresh]) as connect:
        result = client.get_polis_stats('abc123')
    assert result is not None and result['n_participants'] == 10
    assert connect.call_count == 2   # retried once on the stale connection


def test_pg_fallback_is_bounded_and_sheds_when_saturated(monkeypatch):
    # #275 M4: when the pool is exhausted AND the one-off fallback budget is
    # saturated, the read is shed (returns None / degraded) rather than opening an
    # unbounded connection that could exceed Postgres max_connections.
    import threading
    import polis_admin
    monkeypatch.setattr(polis_admin, '_get_pg_pool', lambda db_url: None)  # force fallback path
    saturated = threading.BoundedSemaphore(1)
    saturated.acquire()  # no fallback slots left
    monkeypatch.setattr(polis_admin, '_pg_fallback_sem', saturated)
    client = PolisServerClient('http://polis', 'a@b.com', 'pw',
                               db_url='postgresql://localhost/polis')
    with patch('psycopg2.connect') as connect:
        assert client.get_polis_stats('abc123') is None
        connect.assert_not_called()   # never opened an unbounded one-off connection


def test_stats_empty_row_returns_none():
    client, mock_conn = _make_stats_client(db_rows=None)
    with patch('psycopg2.connect', return_value=mock_conn):
        assert client.get_polis_stats('abc123') is None


def test_stats_returns_correct_dict():
    client, mock_conn = _make_stats_client(db_rows=(10, 150, 15.0, 12.5, 8, 3))
    with patch('psycopg2.connect', return_value=mock_conn):
        result = client.get_polis_stats('abc123')
    assert result == {
        'n_participants': 10, 'n_votes': 150, 'avg_votes': 15.0,
        'median_votes': 12.5, 'n_statements': 8, 'n_seed': 3,
    }
    # Pooled: a successful read returns the connection to the pool, not close().
    mock_conn.close.assert_not_called()


def test_valid_vote_count_returns_latest_vote_rows():
    client, mock_conn = _make_stats_client(db_rows=(7,))
    with patch('psycopg2.connect', return_value=mock_conn):
        assert client.get_valid_vote_count('abc123') == 7


def test_valid_vote_count_leaves_out_the_system_account():
    """Seeding a statement records a pass for the owner; it must not block deletion."""
    assert _not_system_account('v.pid', 'v.zid') in _VALID_VOTE_COUNT_SQL


def test_valid_vote_count_no_db_url_returns_none():
    client = PolisServerClient('http://polis', 'a@b.com', 'pw', db_url='')
    assert client.get_valid_vote_count('abc123') is None


def test_stats_closes_connection_on_error():
    client, mock_conn = _make_stats_client(db_error=Exception('query boom'))
    with patch('psycopg2.connect', return_value=mock_conn):
        assert client.get_polis_stats('abc123') is None
    mock_conn.close.assert_called_once()


# ── PolisServerClient.get_statement_progress_for_participants ────────────────

def test_statement_progress_for_participants_maps_by_xid():
    client = PolisServerClient('http://polis', 'a@b.com', 'pw',
                               db_url='postgresql://localhost/polis')
    mock_conn = MagicMock()
    cur = mock_conn.cursor.return_value.__enter__.return_value
    cur.fetchall.return_value = [('xidA', 5, 3, 2), ('xidB', 5, 0, 5)]
    with patch('psycopg2.connect', return_value=mock_conn):
        result = client.get_statement_progress_for_participants('abc123', ['xidA', 'xidB'])
    assert result == {
        'xidA': {'total': 5, 'voted': 3, 'remaining': 2},
        'xidB': {'total': 5, 'voted': 0, 'remaining': 5},
    }
    cur.execute.assert_called_once()  # one query for all participants, not per-participant


def test_statement_progress_for_participants_guards():
    no_db = PolisServerClient('http://polis', 'a@b.com', 'pw', db_url='')
    assert no_db.get_statement_progress_for_participants('abc123', ['x']) is None
    client = PolisServerClient('http://polis', 'a@b.com', 'pw',
                               db_url='postgresql://localhost/polis')
    assert client.get_statement_progress_for_participants('bad zinvite!', ['x']) is None
    assert client.get_statement_progress_for_participants('abc123', []) == {}


def test_featured_candidates_expose_passes_and_total_votes():
    client = PolisServerClient(
        'http://polis', 'a@b.com', 'pw', db_url='postgresql://localhost/polis',
    )
    row = (7, 'Candidate', False, 4, 2, 3, 9)

    with patch.object(client, '_pg_query', return_value=[row]) as query:
        candidates = client.get_featured_candidates('abc123')

    # LIMIT NULL is unbounded in PostgreSQL. Otherwise seeds and high-agreement
    # rows would crowd out divided statements before the advice sees them.
    sql, params, _ = query.call_args.args
    assert params == ('abc123', None)
    assert 'c.active = TRUE AND c.mod = 1 AND c.is_meta = FALSE' in sql
    assert 'ORDER BY c.tid' in sql

    assert candidates == [{
        'tid': 7,
        'text': 'Candidate',
        'is_seed': False,
        'n_agree': 4,
        'n_disagree': 2,
        'n_pass': 3,
        'n_votes': 9,
    }]


# ── PolisServerClient.create_conversation ────────────────────────────────────

def _setup_create(zinvite='abc123'):
    client = _server_client()
    sess = MagicMock()
    resp = MagicMock()
    resp.ok = True
    resp.json.return_value = {'url': f'https://pol.is/{zinvite}', 'zid': 1}
    sess.post.return_value = resp
    login_patch = patch.object(PolisServerClient, '_login', return_value=(sess, {}))
    return client, sess, login_patch


def test_create_conversation_sends_strict_moderation_false_by_default():
    client, sess, login_patch = _setup_create()
    with login_patch:
        client.create_conversation('My conversation')
    payload = sess.post.call_args[1]['json']
    assert payload['strict_moderation'] is False


def test_create_conversation_strict_moderation_can_be_overridden():
    client, sess, login_patch = _setup_create()
    with login_patch:
        client.create_conversation('My conversation', strict_moderation=False)
    payload = sess.post.call_args[1]['json']
    assert payload['strict_moderation'] is False


def test_create_conversation_returns_zinvite():
    client, sess, login_patch = _setup_create(zinvite='xyz789')
    with login_patch:
        result = client.create_conversation('My conversation')
    assert result == 'xyz789'


def test_create_conversation_raises_on_polis_error():
    client, sess, login_patch = _setup_create()
    sess.post.return_value = _mock_err(500)
    with login_patch:
        with pytest.raises(PolisServerError):
            client.create_conversation('My conversation')


def test_add_seed_classifies_post_login_disconnect_for_admins():
    client = _server_client()
    login_patch, sess = _mock_login(client)
    sess.post.side_effect = _requests.ConnectionError('connection reset')

    with login_patch, pytest.raises(PolisServerError) as exc_info:
        client.add_seed('abc123', 'A seed statement')

    assert exc_info.value.admin_message == POLIS_UNREACHABLE_MESSAGE


def _approval_puts(sess):
    return [
        (call.kwargs['json']['tid'], call.kwargs['json']['mod'])
        for call in sess.put.call_args_list
    ]


def test_add_seed_approves_the_created_statement_on_the_same_session():
    """#240: an organizer seed is approved explicitly (mod=1), not left to whether
    the Polis account happens to moderate the conversation."""
    client = _server_client()
    login_patch, sess = _mock_login(client)
    sess.post.return_value = _mock_ok({'tid': 17})
    sess.put.return_value = _mock_ok({})

    with login_patch as login:
        assert client.add_seed('abc123', 'A seed statement') == (17, True)

    login.assert_called_once()
    assert _approval_puts(sess) == [(17, 1)]
    assert sess.put.call_args.kwargs['json']['conversation_id'] == 'abc123'


def test_add_seed_reports_a_failed_approval_without_hiding_the_created_statement():
    client = _server_client()
    login_patch, sess = _mock_login(client)
    sess.post.return_value = _mock_ok({'tid': 17})
    sess.put.return_value = _mock_err(500)

    with login_patch:
        assert client.add_seed('abc123', 'A seed statement') == (17, False)


def test_bulk_seed_import_posts_and_approves_each_seed_statement():
    client = _server_client()
    login_patch, sess = _mock_login(client)
    sess.post.side_effect = [_mock_ok({'tid': 5}), _mock_ok({'tid': 6})]
    sess.put.return_value = _mock_ok({})

    with login_patch as login:
        successes, failures, failed_approvals = client.bulk_add_seeds(
            'abc123', ['First seed', 'Second seed'],
        )

    assert (successes, failures, failed_approvals) == (2, [], 0)
    login.assert_called_once()
    assert [call.kwargs['json'] for call in sess.post.call_args_list] == [
        {
            'conversation_id': 'abc123', 'txt': 'First seed',
            'is_seed': True, 'vote': 0,
        },
        {
            'conversation_id': 'abc123', 'txt': 'Second seed',
            'is_seed': True, 'vote': 0,
        },
    ]
    assert _approval_puts(sess) == [(5, 1), (6, 1)]


def test_bulk_seed_import_counts_approval_failures_apart_from_creation_failures():
    client = _server_client()
    login_patch, sess = _mock_login(client)
    sess.post.side_effect = [
        _mock_ok({'tid': 5}), _mock_err(500), _mock_ok({'tid': 7}),
    ]
    sess.put.side_effect = [_mock_err(500), _mock_ok({})]

    with login_patch:
        successes, failures, failed_approvals = client.bulk_add_seeds(
            'abc123', ['First', 'Second', 'Third'],
        )

    assert successes == 2
    assert [text for text, _exc in failures] == ['Second']
    assert failed_approvals == 1
    assert _approval_puts(sess) == [(5, 1), (7, 1)]


def test_bulk_seed_import_counts_a_statement_without_a_usable_tid_as_created_unapproved():
    """A 2xx without a usable tid means Polis created the statement: counting it as a
    creation failure invited a re-import of a statement that exists. It is counted as
    created, with its approval failed, since it cannot be approved without its id."""
    client = _server_client()
    login_patch, sess = _mock_login(client)
    sess.post.side_effect = [_mock_ok({}), _mock_ok(['x']), _mock_ok({'tid': 8})]
    sess.put.return_value = _mock_ok({})

    with login_patch:
        successes, failures, failed_approvals = client.bulk_add_seeds(
            'abc123', ['First', 'Second', 'Third'],
        )

    assert (successes, failures, failed_approvals) == (3, [], 2)
    assert _approval_puts(sess) == [(8, 1)]


def test_add_seed_without_a_usable_tid_succeeds_unapproved_rather_than_raising():
    """#240: raising here, after Polis created the statement, made a retry add it twice."""
    client = _server_client()
    login_patch, sess = _mock_login(client)
    sess.post.return_value = _mock_ok({})

    with login_patch:
        assert client.add_seed('abc123', 'A seed statement') == (None, False)

    sess.post.assert_called_once()
    sess.put.assert_not_called()


def test_add_seed_return_id_leaves_moderation_to_its_caller():
    """Phase 6 seeding (add_seed_return_id) is outside #240 and stays unchanged."""
    client = _server_client()
    login_patch, sess = _mock_login(client)
    sess.post.return_value = _mock_ok({'tid': 9})

    with login_patch:
        assert client.add_seed_return_id('abc123', 'A seed statement') == 9

    sess.put.assert_not_called()


def test_close_and_hide_conversation_deactivates_and_hides_results():
    client = _server_client()
    login_patch, sess = _mock_login(client)
    sess.put.return_value = _mock_ok({})
    with login_patch:
        client.close_and_hide_conversation('abc123')

    payload = sess.put.call_args[1]['json']
    assert payload == {
        'conversation_id': 'abc123',
        'is_active': False,
        'vis_type': 0,
    }


def test_close_and_hide_conversation_raises_on_polis_error():
    client = _server_client()
    login_patch, sess = _mock_login(client)
    sess.put.return_value = _mock_err(500)
    with login_patch:
        with pytest.raises(PolisServerError):
            client.close_and_hide_conversation('abc123')


# ── PolisServerClient.get_voted_statements_for_participants (#689) ───────────

def test_voted_statements_for_participants_groups_tids_by_subject():
    client = PolisServerClient('http://polis', 'a@b.com', 'pw',
                               db_url='postgresql://localhost/polis')
    rows = [('subA', 3), ('subA', 5), ('subB', 3)]
    with patch.object(client, '_pg_query', return_value=rows) as query:
        result = client.get_voted_statements_for_participants(
            'abc123', ['subA', None, 'subB', 'subC'])
    # Every subject asked about is in the answer; no votes is an empty set.
    assert result == {'subA': {3, 5}, 'subB': {3}, 'subC': set()}
    query.assert_called_once()      # one query for all participants
    assert query.call_args.args[1][:2] == ('abc123', ['subA', 'subB', 'subC'])


def test_voted_statements_for_participants_guards():
    no_db = PolisServerClient('http://polis', 'a@b.com', 'pw', db_url='')
    assert no_db.get_voted_statements_for_participants('abc123', ['x']) is None
    client = PolisServerClient('http://polis', 'a@b.com', 'pw',
                               db_url='postgresql://localhost/polis')
    assert client.get_voted_statements_for_participants('bad zinvite!', ['x']) is None
    assert client.get_voted_statements_for_participants('abc123', [None]) == {}
    with patch.object(client, '_pg_query', return_value=None):
        assert client.get_voted_statements_for_participants('abc123', ['x']) is None


def test_hidden_statements_are_read_once_for_a_lane_and_scoped_by_round():
    client = PolisServerClient('http://polis', 'a@b.com', 'pw', db_url='postgresql://localhost/polis')
    with patch.object(client, '_pg_query', return_value=[('abc123', 0), ('xyz456', 3)]) as read:
        assert client.get_hidden_statement_ids(['xyz456', 'abc123', 'abc123']) == {
            'abc123': {0}, 'xyz456': {3},
        }
        read.assert_called_once()
        sql, params, _ = read.call_args.args
        assert 'c.mod = -1' in sql and 'votes' not in sql
        assert params == (['abc123', 'xyz456'],)
        assert read.call_args.kwargs['timeout_ms'] > 0
        read.return_value = None
        assert client.get_hidden_statement_ids(['abc123']) is None
        assert client.get_hidden_statement_ids(['bad id']) is None
