import hashlib
from datetime import datetime, timezone
import os
from unittest.mock import patch

import pytest
from cachelib.file import FileSystemCache

import polis_admin
from app import create_app
from db import Conversation, Participant, db

# A participation that joined through the join page has its consent recorded (#517); one
# without a record is asked the tick before it may contribute (#518, Q73). Fixtures that
# build a joined participation by hand spread this, so they stand for a joined participant.
CONSENTED = {
    'consent_at': datetime(2026, 1, 1, tzinfo=timezone.utc),
    'consent_version': 'accept-consent@00000000',
}


@pytest.fixture(autouse=True)
def _reset_polis_pg_pools():
    """Drop the process-wide Polis-Postgres connection pools around each test.

    _pg_query pools connections per db_url for the life of the process. Tests
    patch psycopg2.connect per-test; without a reset the first test's pooled
    (mock) connection would be reused by later tests. Cheap no-op when no pool
    has been built.
    """
    polis_admin._reset_pg_pools()
    yield
    polis_admin._reset_pg_pools()


@pytest.fixture(autouse=True)
def _disable_phase6_results_cache():
    """Disable the in-process Phase 6 results cache in tests so mocked client
    return values are always seen fresh (no cross-test or within-test staleness)."""
    import app as _app
    saved = _app._PHASE6_AGG_TTL
    _app._PHASE6_AGG_TTL = 0.0
    # Also clear the process-local Phase-6 vote-session share cache/locks so a
    # bootstrap from one test can't be reused in another (SQLite ids reset per test).
    _app._p6_session_cache.clear()
    _app._p6_bootstrap_locks.clear()
    yield
    _app._PHASE6_AGG_TTL = saved
    _app._invalidate_phase6_results_cache()
    _app._p6_session_cache.clear()
    _app._p6_bootstrap_locks.clear()


@pytest.fixture(autouse=True)
def _clear_eligibility_policy_cache():
    """canivote's policy list is cached per process (#530); no test sees another's."""
    from services.eligibility_policies import POLICY_CACHE
    POLICY_CACHE.clear()
    yield
    POLICY_CACHE.clear()


# canivote's policies as a fake `GET /policies` (+ details) serves them, after
# `fetch_policies` has normalised them (#530).
CANIVOTE_POLICIES = [
    {
        'id': 'nlwiki-stemprocedure',
        'title': 'Voting eligibility on Dutch Wikipedia',
        'wiki': 'nl.wikipedia.org',
        'rules': [
            {'metric': 'has_global_account', 'operator': 'is', 'value': True},
            {'metric': 'is_blocked', 'wiki': 'nl.wikipedia.org', 'operator': 'is', 'value': False},
            {'metric': 'time_since_first_edit', 'wiki': 'nl.wikipedia.org',
             'operator': 'at_least', 'value': {'amount': 2, 'unit': 'weeks'}},
            {'metric': 'edit_count', 'wiki': 'nl.wikipedia.org',
             'operator': 'more_than', 'value': 100},
        ],
        'sources': ['https://nl.wikipedia.org/wiki/Wikipedia:Stemprocedure'],
    },
    {
        'id': 'meta-global',
        'title': 'Not blocked anywhere in the movement',
        'wiki': 'meta.wikimedia.org',
        'rules': [
            {'metric': 'is_globally_locked', 'operator': 'is', 'value': False},
        ],
        'sources': [],
    },
]


@pytest.fixture
def canivote_policies(app, monkeypatch):
    """canivote configured and answering with `CANIVOTE_POLICIES`; returns a list that
    records each fetch, so a test can tell the cache from a new request."""
    from services import eligibility_policies
    fetches = []

    def fake_fetch(base_url, *, user_agent, get=None):
        fetches.append(base_url)
        return [dict(policy) for policy in CANIVOTE_POLICIES]

    app.config['ACCOUNT_ELIGIBILITY_URL'] = 'https://canivote.example'
    monkeypatch.setattr(eligibility_policies, 'fetch_policies', fake_fetch)
    return fetches


@pytest.fixture
def app(tmp_path):
    """Fresh Flask app with isolated SQLite DB and filesystem sessions per test.

    FLASK_DEBUG and DEV_LOGIN_USER are cleared so the test app never enters dev
    mode — which would otherwise redirect /login → /dev-login and write to
    the dev.db instead of the isolated test DB.
    """
    session_dir = tmp_path / 'sessions'
    session_dir.mkdir()

    env_overrides = {
        'FLASK_DEBUG': '0',
        'DEV_LOGIN_USER': '',
        'RATELIMIT_STORAGE_URI': '',
        'RATELIMIT_KEY_PREFIX': '',
        'RATELIMIT_IDENTITY_SECRET': '',
        'TRUST_PROXY_HEADERS': '',
        'TOOL_TOOLFORGE_API_URL': '',
        'TOOL_REDIS_URI': '',
    }
    with patch.dict(os.environ, env_overrides, clear=False):
        a = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': f'sqlite:///{tmp_path}/test.db',
            'SQLALCHEMY_ENGINE_OPTIONS': {'connect_args': {'check_same_thread': False}},
            'WTF_CSRF_ENABLED': False,
            'RATELIMIT_ENABLED': False,
            'SECRET_KEY': 'test-secret',
            'SESSION_TYPE': 'cachelib',
            'SESSION_CACHELIB': FileSystemCache(str(session_dir)),
            'SESSION_PERMANENT': False,
            # Test behavior must not depend on developer .env/secrets or live
            # local Polis processes. Individual tests opt in with config/mocks.
            'POLIS_DATABASE_URL': '',
            'POLIS_SERVER_URL': '',
            'POLIS_ADMIN_EMAIL': '',
            'POLIS_ADMIN_PASSWORD': '',
            # The bot's real logins must never reach a test, even from a shell that
            # exported them (#583); reminder tests set their own.
            'REMINDERS_BOT_EMAIL_USERNAME': '', 'REMINDERS_BOT_EMAIL_PASSWORD': '',
            'REMINDERS_BOT_TALK_USERNAME': '', 'REMINDERS_BOT_TALK_PASSWORD': '',
            'REMINDERS_TEST_RECIPIENTS': [],
            # Maintenance mode (#619) is off unless a test creates this file; never the
            # developer's own ~/maintenance.flag.
            'MAINTENANCE_FLAG_PATH': str(tmp_path / 'maintenance.flag'),
        })
    with a.app_context():
        db.create_all()
        yield a
        db.session.remove()


@pytest.fixture
def client(app):
    return app.test_client()


# ── DB helpers ────────────────────────────────────────────────────────────────

def _xid(mw_user_id: int) -> str:
    return hashlib.sha256(str(mw_user_id).encode()).hexdigest()


@pytest.fixture
def participant(app):
    """A regular Participant in the test DB."""
    p = Participant(mw_user_id=99999, mw_username='testuser', xid=_xid(99999))
    db.session.add(p)
    db.session.commit()
    return p


@pytest.fixture
def admin_participant(app):
    """A Participant with is_global_admin=True in the test DB."""
    p = Participant(mw_user_id=88888, mw_username='adminuser', xid=_xid(88888),
                    is_global_admin=True)
    db.session.add(p)
    db.session.commit()
    return p


@pytest.fixture
def conversation(app):
    """A public active Conversation in the test DB."""
    c = Conversation(
        slug='test-conv', polis_id='abc1234567',
        title='Test Conversation', active=True, access_policy='public',
    )
    db.session.add(c)
    db.session.commit()
    return c


# ── Session helpers ───────────────────────────────────────────────────────────

def login(client, username: str, emailable: bool = True) -> None:
    participant = Participant.query.filter_by(mw_username=username).first()
    xid = participant.xid if participant else hashlib.sha256(username.encode()).hexdigest()
    with client.session_transaction() as sess:
        sess['username'] = username
        sess['xid'] = xid
        sess['emailable'] = emailable


@pytest.fixture
def auth_client(client, participant):
    """Test client logged in as the regular participant."""
    login(client, 'testuser')
    return client


@pytest.fixture
def admin_client(client, admin_participant):
    """Test client logged in as the global admin."""
    login(client, 'adminuser')
    return client


def particiapi_state(cookie, csrf_token, *, bound_at=None, owner=None):
    """A cached Particiapi session as wiki-polis stores it, fresh unless told otherwise.

    State cached without ``boundAt`` is re-bound on first use (its age is unknown), so a
    test that means "the participant already has a usable session" must seed this shape.
    State is only used by the participant it was bound for (#354): ``owner`` defaults to
    the ``participant`` fixture's xid.
    """
    import time

    return {
        'cookie': cookie,
        'csrfToken': csrf_token,
        'boundAt': time.time() if bound_at is None else bound_at,
        'owner': _xid(99999) if owner is None else owner,
    }
