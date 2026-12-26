"""Per-route rate limits on /api/v1, and the envelope a breach returns.

The rest of the suite runs with RATELIMIT_ENABLED False, so a decorator can be
added and never exercised. These tests build an app with the limiter actually
ON and hammer a real endpoint past its limit -- asserting that a 429 happens at
the documented boundary and that it arrives as the API's JSON error envelope
rather than an HTML page.

The independence test is load-bearing for the read limits: Flask-Limiter scopes
an unscoped decorator to the view function (flask_limiter/_limits.py, scope_for),
so each endpoint gets its own bucket. That is why the SPA fanning one page view
across several read endpoints does not concentrate consumption the way it would
under a shared limit.
"""
import os
import re
from pathlib import Path
from unittest.mock import patch

import pytest
from cachelib.file import FileSystemCache
from flask import session
from limits import parse as parse_limit

from app import _ratelimit_identity_key, create_app, declared_rate_limits
from db import db


@pytest.fixture
def limited_app(tmp_path):
    """App with rate limiting ON and an in-process (per-app) limiter store."""
    session_dir = tmp_path / 'sessions'
    session_dir.mkdir(exist_ok=True)
    env = {
        'FLASK_DEBUG': '0',
        'DEV_LOGIN_USER': '',
        'RATELIMIT_STORAGE_URI': '',
        'RATELIMIT_KEY_PREFIX': '',
        'RATELIMIT_IDENTITY_SECRET': '',
        'TRUST_PROXY_HEADERS': '',
        'TOOL_TOOLFORGE_API_URL': '',
        'TOOL_REDIS_URI': '',
    }
    with patch.dict(os.environ, env, clear=False):
        a = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': f'sqlite:///{tmp_path}/test.db',
            'SQLALCHEMY_ENGINE_OPTIONS': {'connect_args': {'check_same_thread': False}},
            'WTF_CSRF_ENABLED': False,
            'RATELIMIT_ENABLED': True,
            'RATELIMIT_STORAGE_URI': 'memory://',
            'SECRET_KEY': 'test-secret',
            'SESSION_TYPE': 'cachelib',
            'SESSION_CACHELIB': FileSystemCache(str(session_dir)),
            'SESSION_PERMANENT': False,
            'POLIS_DATABASE_URL': '',
            'POLIS_SERVER_URL': '',
        })
    with a.app_context():
        db.create_all()
        yield a
        db.session.remove()


# The identity-reveal POST is limited to 5/min and rejects a malformed body with
# a 400 before touching the DB -- so the limiter, which runs first, is the only
# thing under test here. A rejected request still consumes budget, which is the
# behaviour we want: a flood of junk must not be free.
REVEAL_LIMIT = 5


def test_identity_reveal_post_returns_429_after_its_limit(limited_app):
    client = limited_app.test_client()
    url = '/api/v1/conversations/anything/identity-reveal'

    statuses = [client.post(url, json={}).status_code for _ in range(REVEAL_LIMIT)]
    assert 429 not in statuses, (
        f'limit fired early, within its own budget: {statuses}'
    )

    breach = client.post(url, json={})
    assert breach.status_code == 429


def test_rate_limited_api_response_uses_the_json_envelope(limited_app):
    client = limited_app.test_client()
    url = '/api/v1/conversations/anything/identity-reveal'
    for _ in range(REVEAL_LIMIT):
        client.post(url, json={})

    breach = client.post(url, json={})

    assert breach.status_code == 429
    assert breach.mimetype == 'application/json', (
        'a rate-limited /api/v1 request must not fall back to an HTML page'
    )
    body = breach.get_json()
    assert set(body) == {'error'}
    assert body['error']['code'] == 'rate_limited'
    assert isinstance(body['error']['message'], str) and body['error']['message']
    # Same no-store contract as every other API response.
    assert breach.headers['Cache-Control'] == 'no-store'


def test_each_endpoint_gets_its_own_budget(limited_app):
    """Exhausting one route must not spend another route's allowance.

    This is the mechanism the read limits are sized against: the SPA renders one
    conversation page from several endpoints, each with an independent bucket.
    """
    client = limited_app.test_client()
    reveal = '/api/v1/conversations/anything/identity-reveal'
    for _ in range(REVEAL_LIMIT + 1):
        client.post(reveal, json={})
    assert client.post(reveal, json={}).status_code == 429

    # A different view function, well inside its own 120/min budget.
    other = client.get('/api/v1/conversations/anything/about')
    assert other.status_code != 429


# The entry page may ask canivote for an account that has not joined (#406 part b), so
# it is limited like the pseudonym suggestions next to it.
ENTRY_LIMIT = 30


def test_participation_entry_returns_429_after_its_limit(limited_app):
    client = limited_app.test_client()
    url = '/api/v1/conversations/anything/participation-entry'

    statuses = [client.get(url).status_code for _ in range(ENTRY_LIMIT)]
    assert 429 not in statuses, f'limit fired early, within its own budget: {statuses}'

    assert client.get(url).status_code == 429


def test_unauthenticated_site_budget_survives_session_rotation(limited_app):
    """Discarding the session cookie cannot mint an unlimited login budget."""
    limited_app.config['UNAUTHENTICATED_SITE_RATE_LIMIT'] = '3 per minute'
    client = limited_app.test_client()

    # Toolforge deliberately keys the route-specific limit by the server-side
    # session. The shared unauthenticated ceiling must remain site-wide anyway.
    with patch.dict(os.environ, {
        'TOOL_TOOLFORGE_API_URL': 'https://toolforge.example.test',
    }, clear=False):
        statuses = []
        for index in range(3):
            client.set_cookie('session', f'rotated-session-{index}')
            statuses.append(client.get('/login').status_code)

        client.set_cookie('session', 'rotated-session-breach')
        breach = client.get('/login')

    assert 429 not in statuses
    assert breach.status_code == 429


# --- The inventory in docs/ref_rate-limits.md is guarded (#350 part b) -------------

RATE_LIMITS_DOC = Path(__file__).resolve().parent.parent / 'docs' / 'ref_rate-limits.md'
_HTTP_METHODS = {'GET', 'POST', 'PUT', 'PATCH', 'DELETE'}
_ROUTE_CELL = re.compile(r'^`(/api/v1[^`]*)`$')


def _documented_limits() -> dict[tuple[str, str], str]:
    """(method, route) -> Limit cell, for every table row whose first cell is a method.

    Lenient on whitespace, strict on the first cell: a row that does not start with
    an HTTP method is not an inventory row (the "Decided by the owner" table starts
    with an R number), so it is skipped.
    """
    rows: dict[tuple[str, str], str] = {}
    for line in RATE_LIMITS_DOC.read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if not line.startswith('|'):
            continue
        cells = [cell.strip() for cell in line.strip('|').split('|')]
        if len(cells) < 3 or cells[0] not in _HTTP_METHODS:
            continue
        match = _ROUTE_CELL.match(cells[1])
        assert match, f'route cell is not a backticked /api/v1 path: {line}'
        key = (cells[0], match.group(1))
        assert key not in rows, f'two rows for {key}'
        rows[key] = cells[2]
    return rows


def test_every_api_route_has_a_row(limited_app):
    """Each /api/v1 method + route has one row in the doc, and the row's limit is the code's.

    A new route without a row fails, a row for a route that is gone fails, and a
    limit added, removed or changed on one side only fails.
    """
    declared = declared_rate_limits(limited_app)
    documented = _documented_limits()

    missing_rows = sorted(set(declared) - set(documented))
    stale_rows = sorted(set(documented) - set(declared))
    assert not missing_rows, f'routes with no row in {RATE_LIMITS_DOC.name}: {missing_rows}'
    assert not stale_rows, f'rows for routes that do not exist: {stale_rows}'

    mismatches = []
    for key, cell in sorted(documented.items()):
        if cell.startswith('limit:'):
            # A route with two limits lists both, separated by ';'.
            expected = [parse_limit(part.strip())
                        for part in cell.removeprefix('limit:').split(';')]
        elif cell.startswith('no limit, because'):
            expected = []
        else:
            mismatches.append((key, f'unreadable Limit cell: {cell!r}'))
            continue
        if sorted(declared[key], key=str) != sorted(expected, key=str):
            mismatches.append((key, f'doc says {expected}, code has {declared[key]}'))
    assert not mismatches, mismatches


# Phase 6 initialization (R4) creates and seeds a Polis conversation; its limit is
# 3 per minute. The limiter runs before the view's own role check, so unauthenticated
# calls spend the budget too, which is what lets this test reach the limit without
# a staff session or a Polis backend.
PHASE6_INIT_LIMIT = 3


def test_phase6_initialization_returns_429_after_three(limited_app):
    client = limited_app.test_client()
    url = '/api/v1/admin/conversations/1/phase6-initialization'

    statuses = [client.post(url, json={}).status_code for _ in range(PHASE6_INIT_LIMIT)]
    assert 429 not in statuses, f'limit fired early, within its own budget: {statuses}'

    breach = client.post(url, json={})
    assert breach.status_code == 429
    assert breach.mimetype == 'application/json'
    assert breach.get_json()['error']['code'] == 'rate_limited'


# "Check again" for paused wiki-mail (#580) can ask two wikis per call; its limit is
# 3 per minute. The limiter runs before the sign-in check, so signed-out calls spend
# the budget too and no wiki is ever reached here.
MAIL_CHECK_LIMIT = 3


def test_reminder_mail_check_returns_429_after_three(limited_app):
    client = limited_app.test_client()
    url = '/api/v1/reminder-mail-check'

    statuses = [client.post(url).status_code for _ in range(MAIL_CHECK_LIMIT)]
    assert statuses == [401] * MAIL_CHECK_LIMIT, f'limit fired early, or no sign-in check: {statuses}'

    breach = client.post(url)
    assert breach.status_code == 429
    assert breach.mimetype == 'application/json'
    assert breach.get_json()['error']['code'] == 'rate_limited'
    assert _documented_limits()[('POST', url)] == f'limit: {MAIL_CHECK_LIMIT} per minute'


# #411: Toolforge does not pass a client address that tells visitors apart, and
# it keeps a forged X-Forwarded-For as the first entry. Limits there are keyed
# on the signed-in account (or the browser session), never on forwarded headers.
TOOLFORGE_ENV = {'TOOL_TOOLFORGE_API_URL': 'https://toolforge.example.test'}
REVEAL_URL = '/api/v1/conversations/anything/identity-reveal'


def _signed_in_client(app, xid):
    client = app.test_client()
    with client.session_transaction() as browser_session:
        browser_session['xid'] = xid
    return client


def test_two_accounts_do_not_share_a_limit_on_toolforge(limited_app):
    account_a = _signed_in_client(limited_app, 'a' * 64)
    account_b = _signed_in_client(limited_app, 'b' * 64)
    same_address = {'REMOTE_ADDR': '192.0.2.10'}

    with patch.dict(os.environ, TOOLFORGE_ENV, clear=False):
        for _ in range(REVEAL_LIMIT):
            account_a.post(REVEAL_URL, json={}, environ_base=same_address)
        breach = account_a.post(REVEAL_URL, json={}, environ_base=same_address)
        other_account = account_b.post(REVEAL_URL, json={}, environ_base=same_address)

    assert breach.status_code == 429
    # The other account is not limited: the reveal POST rejects its empty body
    # with the usual 400.
    assert other_account.status_code == 400


def test_a_signed_in_request_is_keyed_on_the_account_on_toolforge(limited_app):
    """Guards the two tests around it: they hold only if the key is the account."""
    with patch.dict(os.environ, TOOLFORGE_ENV, clear=False):
        with limited_app.test_request_context(REVEAL_URL, method='POST'):
            session['xid'] = 'd' * 64
            key = _ratelimit_identity_key()

    assert key.startswith('account:')


def test_one_account_shares_its_limit_across_browsers_on_toolforge(limited_app):
    """The same xid in two separate clients (two sessions) spends one budget."""
    first_browser = _signed_in_client(limited_app, 'e' * 64)
    second_browser = _signed_in_client(limited_app, 'e' * 64)

    with patch.dict(os.environ, TOOLFORGE_ENV, clear=False):
        statuses = [
            first_browser.post(REVEAL_URL, json={}).status_code
            for _ in range(REVEAL_LIMIT)
        ]
        past_the_limit = second_browser.post(REVEAL_URL, json={})

    assert statuses == [400] * REVEAL_LIMIT
    assert past_the_limit.status_code == 429


def test_forged_forwarded_for_does_not_reset_a_limit_on_toolforge(limited_app):
    client = _signed_in_client(limited_app, 'c' * 64)

    with patch.dict(os.environ, TOOLFORGE_ENV, clear=False):
        statuses = [
            client.post(
                REVEAL_URL,
                json={},
                headers={'X-Forwarded-For': f'203.0.113.{index}, 172.16.0.4'},
                environ_base={'REMOTE_ADDR': '192.0.2.10'},
            ).status_code
            for index in range(REVEAL_LIMIT + 1)
        ]

    assert 429 not in statuses[:REVEAL_LIMIT]
    assert statuses[REVEAL_LIMIT] == 429


def test_forged_forwarded_for_does_not_reset_a_limit_without_trusted_proxy(limited_app):
    """Off Toolforge, with TRUST_PROXY_HEADERS off, the socket address is the key."""
    client = limited_app.test_client()

    statuses = [
        client.post(
            REVEAL_URL,
            json={},
            headers={'X-Forwarded-For': f'203.0.113.{index}'},
            environ_base={'REMOTE_ADDR': '192.0.2.10'},
        ).status_code
        for index in range(REVEAL_LIMIT + 1)
    ]

    assert 429 not in statuses[:REVEAL_LIMIT]
    assert statuses[REVEAL_LIMIT] == 429


def test_similarity_has_its_own_ceiling_without_spending_the_submission_budget(limited_app):
    client = limited_app.test_client()
    root = '/api/v1/conversations/example/'
    similar = root + 'statement-checks/similar'
    # Invalid bodies exercise the real limiter without any data or database reads.
    for _ in range(30):
        assert client.post(similar, json={}).status_code == 400
    assert client.post(similar, json={}).status_code == 429
    assert client.post(root + 'statement-checks/question', json={}).status_code == 400
    assert client.post(root + 'statements', json={}).status_code == 400


def test_twenty_four_full_draft_checks_share_one_budget(limited_app):
    client = limited_app.test_client()
    check = '/api/v1/conversations/example/statement-checks/'
    for _ in range(24):
        for name in ('contact', 'question', 'framing', 'topic', 'similar'):
            assert client.post(check + name, json={}).status_code == 400
    assert client.post(check + 'question', json={}).status_code == 429
