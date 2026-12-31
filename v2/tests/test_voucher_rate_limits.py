"""Failed-attempt budget on voucher entry (#368).

Run with the limiter ON (see test_api_rate_limits). Only misses spend it, and it
locks out the guessing browser, never the consultation: other people keep
getting in. Nothing is locked or invalidated.

Entry is POST /api/v1/conversations/<slug>/access-code. A code from a link is
sent the same way by the code page, marked ``linked``; opening the link's address
only serves the page and spends nothing.
"""

import os
from unittest.mock import patch

import pytest

import app as app_module
from app import _VOUCHER_SESSION_FAILURE_LIMIT, limiter
from db import Conversation, VoucherBatch, VoucherCode, db
from services.vouchers import import_voucher_codes
from tests.test_api_rate_limits import limited_app  # noqa: F401  (fixture)

SESSION_BUDGET = int(_VOUCHER_SESSION_FAILURE_LIMIT.split()[0])
CODE = 'ROOM-2024'


def _process(slug='room'):
    conv = Conversation(
        slug=slug, polis_id=f'{slug}123456', title=f'Process {slug}', active=True,
        gated=True, gating_type='voucher',
    )
    db.session.add(conv)
    db.session.flush()
    batch = VoucherBatch(conversation_id=conv.id)
    db.session.add(batch)
    import_voucher_codes(batch, [CODE, 'SPARE-001'])
    db.session.commit()
    return conv


MISS, IN = 403, 200  # a wrong code; a code that signs in


def _url(conv):
    return f'/api/v1/conversations/{conv.slug}/access-code'


def _try(client, conv, code, **more):
    return client.post(_url(conv), json={'code': code, **more})


def _code(response):
    return response.get_json()['error']['code']


@pytest.fixture
def spa_build(tmp_path, monkeypatch):
    """A stand-in for the built React shell, which the test app does not have."""
    build_dir = tmp_path / 'spa'
    build_dir.mkdir()
    (build_dir / 'index.html').write_text(
        '<!doctype html><html><div id="root"></div></html>', encoding='utf-8')
    monkeypatch.setattr(app_module, '_SPA_BUILD_DIR', str(build_dir))


@pytest.fixture
def conv(limited_app):  # noqa: F811
    limiter.reset()
    return _process()


def test_a_session_is_throttled_after_its_budget_of_misses(limited_app, conv):  # noqa: F811
    client = limited_app.test_client()
    statuses = [_try(client, conv, f'WRONG{i:04d}').status_code for i in range(SESSION_BUDGET)]
    assert statuses == [MISS] * SESSION_BUDGET

    breach = _try(client, conv, 'WRONG9999')
    assert breach.status_code == 429
    assert _code(breach) == 'access_code_throttled'
    wait = int(breach.headers['Retry-After'])
    assert 0 < wait <= 60
    assert breach.get_json()['error']['details'] == {'retryAfterSeconds': wait}
    assert breach.headers['Cache-Control'] == 'no-store'
    assert 'WRONG9999' not in breach.get_data(as_text=True)

    # While throttled even a valid code waits, but it is not spent or locked.
    assert _try(client, conv, CODE).status_code == 429
    assert {v.status for v in VoucherCode.query.all()} == {'unused'}
    # Dashboard attempts count only entries that reached a decision (#664).
    db.session.refresh(conv)
    assert (conv.code_entries_accepted, conv.code_entries_invalid) == (0, SESSION_BUDGET)


def test_valid_codes_and_resumes_never_spend_the_budget(limited_app, conv):  # noqa: F811
    client = limited_app.test_client()
    for _ in range(SESSION_BUDGET * 2):
        assert _try(client, conv, CODE).status_code == IN
    db.session.refresh(conv)
    assert (conv.code_entries_accepted, conv.code_entries_invalid) == (SESSION_BUDGET * 2, 0)


def test_empty_submissions_are_not_counted_as_guesses(limited_app, conv):  # noqa: F811
    client = limited_app.test_client()
    for _ in range(SESSION_BUDGET + 1):
        assert _try(client, conv, '').status_code == 400


def test_a_valid_code_redeems_once_the_window_has_passed(limited_app, conv):  # noqa: F811
    client = limited_app.test_client()
    for i in range(SESSION_BUDGET + 1):
        _try(client, conv, f'WRONG{i:04d}')
    assert _try(client, conv, CODE).status_code == 429

    limiter.reset()  # the window passing, without sleeping a minute

    assert _try(client, conv, CODE).status_code == IN


def _linked(client, conv, code):
    return _try(client, conv, code, linked=True)


def test_wrong_codes_in_links_count_too(limited_app, conv):  # noqa: F811
    client = limited_app.test_client()
    for i in range(SESSION_BUDGET):
        assert _linked(client, conv, f'WRONG{i:04d}').status_code == MISS
    assert _linked(client, conv, 'WRONG9999').status_code == 429


def test_repeated_valid_links_are_never_throttled(limited_app, conv):  # noqa: F811
    client = limited_app.test_client()
    for _ in range(SESSION_BUDGET * 2):
        assert _linked(client, conv, CODE).status_code == IN


def test_opening_link_addresses_spends_nothing(limited_app, conv, spa_build):  # noqa: F811
    """A GET of a link only serves the page, so it is no guess: any number of them
    leaves the budget whole."""
    client = limited_app.test_client()
    for i in range(SESSION_BUDGET * 3):
        assert client.get(f'/c/{conv.slug}/v?v=WRONG{i:04d}').status_code == 200
    assert _try(client, conv, 'WRONG9999').status_code == MISS


def test_the_page_read_counts_against_the_site_ceiling(limited_app, conv):  # noqa: F811
    """The read is public. Its own limit is per browser session, so a new session
    cookie would reset it; the site-wide ceiling is one count for everyone."""
    limited_app.config['UNAUTHENTICATED_SITE_RATE_LIMIT'] = '3 per minute'
    client = limited_app.test_client()
    with patch.dict(os.environ, {
        'TOOL_TOOLFORGE_API_URL': 'https://toolforge.example.test',
    }, clear=False):
        statuses = []
        for index in range(3):
            client.set_cookie('session', f'rotated-session-{index}')
            statuses.append(client.get(_url(conv)).status_code)
        client.set_cookie('session', 'rotated-session-breach')
        breach = client.get(_url(conv))
        # One count with the other unauthenticated entry points.
        login = client.get('/login')

    assert statuses == [200, 200, 200]
    assert breach.status_code == 429
    assert login.status_code == 429


def test_the_page_read_survives_throttling(limited_app, conv):  # noqa: F811
    client = limited_app.test_client()
    for i in range(SESSION_BUDGET):
        _try(client, conv, f'WRONG{i:04d}')
    assert _try(client, conv, 'ROOM-2O24').status_code == 429
    assert client.get(_url(conv)).status_code == 200  # the blank form still loads


def test_unknown_slugs_and_short_inputs_are_not_charged(limited_app, conv):  # noqa: F811
    client = limited_app.test_client()
    for i in range(SESSION_BUDGET + 10):
        assert client.post('/api/v1/conversations/no-such-process/access-code',
                           json={'code': f'WRONG{i:04d}'}).status_code == 404
    for _ in range(SESSION_BUDGET + 1):
        assert _try(client, conv, 'AB-C').status_code == 400
    assert _try(client, conv, 'WRONG0001').status_code == MISS


def test_a_post_refused_by_csrf_is_not_charged(limited_app, conv):  # noqa: F811
    limited_app.config['WTF_CSRF_ENABLED'] = True
    client = limited_app.test_client()
    for i in range(SESSION_BUDGET + 1):
        assert _try(client, conv, f'WRONG{i:04d}').status_code == 400
    limited_app.config['WTF_CSRF_ENABLED'] = False
    assert _try(client, conv, 'WRONG0001').status_code == MISS


def test_a_malformed_body_is_not_charged(limited_app, conv):  # noqa: F811
    client = limited_app.test_client()
    for _ in range(SESSION_BUDGET + 1):
        assert client.post(_url(conv), json={'code': 12345678}).status_code == 400
    assert _try(client, conv, 'WRONG0001').status_code == MISS


def test_the_session_budget_is_per_process(limited_app, conv):  # noqa: F811
    other = _process('other-room')
    client = limited_app.test_client()
    for i in range(SESSION_BUDGET + 1):
        _try(client, conv, f'WRONG{i:04d}')
    assert _try(client, conv, 'WRONG9999').status_code == 429
    assert _try(client, other, 'WRONG9999').status_code == MISS


def test_checking_codes_through_the_switch_question_is_charged(limited_app, conv):  # noqa: F811
    """A signed-in browser gets the switch question for a valid code without using it;
    that reveals validity, so it spends the budget like a miss."""
    from db import Participant
    wiki = Participant(mw_user_id=4242, mw_username='Someone', xid='w' * 64)
    db.session.add(wiki)
    db.session.commit()
    client = limited_app.test_client()
    with client.session_transaction() as sess:
        sess['username'] = 'Someone'
        sess['xid'] = wiki.xid
    for _ in range(SESSION_BUDGET):
        assert _code(_try(client, conv, CODE)) == 'access_code_switch_required'
    assert _try(client, conv, CODE).status_code == 429


def test_many_browsers_guessing_never_locks_the_consultation(limited_app, conv):  # noqa: F811
    """A guess from each of many fresh sessions is answered 'not valid', never
    throttled, and a real holder still gets in: the consultation is not locked."""
    for i in range(100):
        assert _try(limited_app.test_client(), conv, f'GUESS{i:04d}').status_code == MISS
    assert _try(limited_app.test_client(), conv, CODE).status_code == IN


def test_the_browser_budget_is_three_wrong_codes(limited_app, conv):  # noqa: F811
    assert SESSION_BUDGET == 3
    client = limited_app.test_client()
    assert [_try(client, conv, f'WRONG{i}0000').status_code for i in range(4)] == [
        MISS, MISS, MISS, 429]


def test_operators_can_change_the_browser_budget(limited_app, conv):  # noqa: F811
    limited_app.config['VOUCHER_SESSION_FAILURE_LIMIT'] = '5 per minute'
    try:
        client = limited_app.test_client()
        statuses = [_try(client, conv, f'WRONG{i}0000').status_code for i in range(6)]
        assert statuses == [MISS] * 5 + [429]
    finally:
        limited_app.config.pop('VOUCHER_SESSION_FAILURE_LIMIT')


def test_a_throttled_linked_code_is_not_repeated(limited_app, conv):  # noqa: F811
    """The 429 for a linked code names no code, like every other answer."""
    client = limited_app.test_client()
    for i in range(SESSION_BUDGET):
        _linked(client, conv, f'WRONG{i:04d}')
    breach = _linked(client, conv, 'WRONG9999')
    assert breach.status_code == 429
    assert 'WRONG9999' not in breach.get_data(as_text=True)


def test_an_ended_link_spends_the_budget_like_a_miss(limited_app, conv):  # noqa: F811
    """#412: the "type the code" answer shows the code is valid, so a link past its
    date cannot be used to test codes unthrottled."""
    # The code is redeemed directly in the database, so the test needs no second browser.
    from datetime import datetime, timedelta, timezone
    from services.identity import create_voucher_participant
    from services.vouchers import lookup_voucher
    holder = create_voucher_participant(conversation_id=conv.id, xid='h' * 64)
    db.session.add(holder)
    db.session.flush()
    voucher = lookup_voucher(CODE, conv.id)
    voucher.status, voucher.participant_id = 'redeemed', holder.id
    batch = VoucherBatch.query.one()
    batch.link_resume_until = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=1)
    db.session.commit()
    finder = limited_app.test_client()
    responses = [_linked(finder, conv, CODE) for _ in range(SESSION_BUDGET + 1)]
    assert [r.status_code for r in responses] == [403] * SESSION_BUDGET + [429]
    assert _code(responses[0]) == 'access_code_link_ended'
    assert CODE not in responses[-1].get_data(as_text=True)   # the 429 shows no code
