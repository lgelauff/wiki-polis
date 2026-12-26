"""Voucher code generation, redemption, and access provider (#368).

A code is entered through POST /api/v1/conversations/<slug>/access-code, with the code
in the JSON body. The code page (/c/<slug>/v) is a page of the React app; what it shows
is tested in frontend/src/features/legacy/access-code-page.test.tsx.
"""

import re
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from flask import g

import pytest

import app as app_module

from db import (
    ACCOUNT_KIND_VOUCHER,
    Conversation,
    EligibilityVerdict,
    Participant,
    Participation,
    VoucherBatch,
    VoucherCode,
    db,
)
from services.access import check_access
from services.identity import create_voucher_participant
from services.vouchers import (
    classify_voucher,
    generate_voucher_code,
    generate_voucher_codes,
    has_excluded_letters,
    import_voucher_codes,
    lookup_voucher,
    normalize_code,
    redeem_voucher_code,
    revoke_voucher,
    voucher_code_hmac,
)

# Any time before the suite runs, and any time after it: the unusable-code cases below
# care about which side of now a date falls, never about how far.
_LONG_PAST = datetime(2020, 1, 1, tzinfo=timezone.utc)
_LONG_FUTURE = datetime(2099, 1, 1, tzinfo=timezone.utc)

CODE = 'X7F3K9M2ABCD'


@pytest.fixture
def voucher_conv(conversation):
    conversation.gated = True
    conversation.gating_type = 'voucher'
    db.session.commit()
    return conversation


def _make_voucher(conversation, code=CODE, **kwargs):
    batch = VoucherBatch(conversation_id=conversation.id)
    db.session.add(batch)
    db.session.flush()
    voucher = VoucherCode(
        batch_id=batch.id,
        code_hmac=voucher_code_hmac(code, conversation.id),
        **kwargs,
    )
    db.session.add(voucher)
    db.session.commit()
    return voucher


def _voucher_account(conversation, xid='v' * 64):
    participant = create_voucher_participant(conversation_id=conversation.id, xid=xid)
    db.session.add(participant)
    db.session.commit()
    return participant


def _entry_url(conversation):
    return f'/api/v1/conversations/{conversation.slug}/access-code'


def _redeem(client, conversation, code=CODE, **more):
    """Enter *code* as the code page does: in the JSON body of the entry API."""
    return client.post(_entry_url(conversation), json={'code': code, **more})


def _open_link(client, conversation, code=CODE):
    """What the code page does with a code from a link: the same call, marked linked."""
    return _redeem(client, conversation, code=code, linked=True)


def _refusal(resp):
    return resp.get_json()['error']['code']


def _next_page(resp):
    return resp.get_json()['data']['links']['conversation']


@pytest.fixture
def spa_build(tmp_path, monkeypatch):
    """A stand-in for the built React shell, which the test app does not have."""
    build_dir = tmp_path / 'spa'
    build_dir.mkdir()
    (build_dir / 'index.html').write_text(
        '<!doctype html><html><div id="root"></div></html>', encoding='utf-8')
    monkeypatch.setattr(app_module, '_SPA_BUILD_DIR', str(build_dir))


def _session_xid(client):
    with client.session_transaction() as sess:
        return sess.get('xid')


def _voucher_participants():
    return Participant.query.filter_by(account_kind=ACCOUNT_KIND_VOUCHER).all()


# ── Code generation and normalisation ─────────────────────────────────────────

def test_generated_code_is_12_char_crockford():
    for _ in range(100):
        code = generate_voucher_code()
        assert len(code) == 12
        assert re.match(r'^[0-9A-HJKMNP-TV-Z]{12}$', code), code


def test_generated_codes_are_unique():
    codes = {generate_voucher_code() for _ in range(100)}
    assert len(codes) == 100


def test_normalize_strips_whitespace_and_hyphens():
    assert normalize_code('abc def-ghj') == 'ABCDEFGHJ'
    assert normalize_code('  X7F3-K9M2  ') == 'X7F3K9M2'


def test_normalize_is_case_insensitive():
    assert normalize_code('x7f3k9m2abcd') == CODE


def test_normalize_never_rewrites_letters():
    assert normalize_code('o0il') == 'O0IL'
    assert normalize_code('x7f3-k9m2-abcd') == normalize_code('X7F3 K9M2 ABCD')


def test_excluded_letters_are_detected_in_any_case():
    assert has_excluded_letters('x7f3 k9m2 abco')
    assert has_excluded_letters('ILOU')
    assert not has_excluded_letters(CODE)


def test_generated_codes_never_use_excluded_letters():
    assert not any(has_excluded_letters(generate_voucher_code()) for _ in range(500))


# ── Import ────────────────────────────────────────────────────────────────────

def _batch(conversation):
    batch = VoucherBatch(conversation_id=conversation.id)
    db.session.add(batch)
    db.session.flush()
    return batch


def test_codes_for_an_unflushed_batch_hash_with_its_conversation(app, conversation):
    """A batch built with conversation= has no conversation_id until flushed; the
    HMAC must still be scoped to the conversation, not to None."""
    batch = VoucherBatch(conversation=conversation)
    db.session.add(batch)
    codes = generate_voucher_codes(batch, 1)
    import_voucher_codes(batch, ['ROOM-101'])
    db.session.commit()
    assert lookup_voucher(codes[0], conversation.id) is not None
    assert lookup_voucher('ROOM101', conversation.id) is not None


def test_import_normalises_and_skips_blank_lines(app, conversation):
    result = import_voucher_codes(_batch(conversation), ['wiki-ola-01\n', '\n', '  Smith 2024 \n'])
    db.session.commit()

    assert result.added == ['WIKIOLA01', 'SMITH2024']
    # Stored codes are found however they are typed, excluded letters included.
    assert lookup_voucher('Wiki Ola 01', conversation.id) is not None
    assert lookup_voucher('smith-2024', conversation.id) is not None


def test_import_reports_duplicates_and_rejects(app, conversation):
    _make_voucher(conversation, code='EXISTING1')
    result = import_voucher_codes(_batch(conversation), [
        'ABCDE',        # five characters is the floor
        'abc-de',       # same code as the line above once normalised
        'existing-1',   # already in this conversation
        'ABCD',         # too short
        'café-2024',    # not ASCII letters and digits
        'A' * 65,       # too long
    ])
    assert result.added == ['ABCDE']
    assert result.duplicates == ['ABCDE', 'EXISTING1']
    assert result.rejected == ['ABCD', 'CAFÉ2024', 'A' * 65]


def test_the_same_imported_list_works_in_two_processes(app, client, voucher_conv):
    """Organizers keep one list of codes across processes; each process gets its
    own rows, and each code makes a separate account per process."""
    conv2 = Conversation(
        slug='process-two', polis_id='def4567890', title='Second Process', active=True,
        gated=True, gating_type='voucher',
    )
    db.session.add(conv2)
    db.session.commit()
    for conv in (voucher_conv, conv2):
        assert import_voucher_codes(_batch(conv), ['ROOM-101']).added == ['ROOM101']
    db.session.commit()

    _redeem(client, voucher_conv, code='room 101')
    first = _session_xid(client)
    other = app.test_client()
    _redeem(other, conv2, code='room 101')

    assert first and _session_xid(other) and first != _session_xid(other)
    assert len(_voucher_participants()) == 2


# ── HMAC ──────────────────────────────────────────────────────────────────────

def test_hmac_is_scoped_by_conversation_id(app):
    assert voucher_code_hmac(CODE, 1) != voucher_code_hmac(CODE, 2)


def test_hmac_is_stable_for_same_input(app):
    assert voucher_code_hmac(CODE, 42) == voucher_code_hmac(CODE, 42)


def test_hmac_matches_a_hand_copied_code(app):
    assert voucher_code_hmac('x7f3-k9m2-abcd', 42) == voucher_code_hmac(CODE, 42)


# ── Batch generation ──────────────────────────────────────────────────────────

def test_generate_voucher_codes_persists_rows(app, conversation):
    batch = VoucherBatch(conversation_id=conversation.id, label='Test')
    db.session.add(batch)
    codes = generate_voucher_codes(batch, 5)
    db.session.commit()

    assert len(set(codes)) == 5
    rows = VoucherCode.query.filter_by(batch_id=batch.id).all()
    assert len(rows) == 5
    assert {row.status for row in rows} == {'unused'}
    assert all(lookup_voucher(code, conversation.id) is not None for code in codes)


# ── Lookup and classification ─────────────────────────────────────────────────

def test_lookup_finds_unused_voucher(app, conversation):
    v = _make_voucher(conversation)
    found = lookup_voucher(CODE, conversation.id)
    assert found is not None
    assert found.id == v.id


def test_lookup_returns_none_for_wrong_code(app, conversation):
    _make_voucher(conversation)
    assert lookup_voucher('ZZZZZZZZZZZZ', conversation.id) is None


def test_lookup_returns_none_for_wrong_conversation(app, conversation):
    _make_voucher(conversation)
    conv2 = Conversation(slug='other-conv', polis_id='xyz9876543', title='Other', active=True)
    db.session.add(conv2)
    db.session.commit()
    assert lookup_voucher(CODE, conv2.id) is None


def test_revoke_sets_status_and_timestamp(app, conversation):
    v = _make_voucher(conversation)
    revoke_voucher(v)
    db.session.commit()
    assert v.status == 'revoked'
    assert v.revoked_at is not None


def test_redeemed_code_whose_account_is_gone_cannot_mint_another(app, conversation):
    """participant_id is SET NULL on delete; the code must not fall back to 'unused'."""
    _make_voucher(conversation, status='redeemed', participant_id=None)
    assert classify_voucher(CODE, conversation.id).outcome == 'invalid'


def test_concurrent_first_use_creates_one_account(app, voucher_conv):
    """Both requests classify the code as unused; the second claim loses and
    resumes the winner's account instead of creating a second one."""
    _make_voucher(voucher_conv)
    first = classify_voucher(CODE, voucher_conv.id)
    second = classify_voucher(CODE, voucher_conv.id)
    assert first.outcome == second.outcome == 'redeem'

    def factory(xid):
        return lambda: create_voucher_participant(conversation_id=voucher_conv.id, xid=xid)

    winner = redeem_voucher_code(first.voucher, voucher_conv.id, factory('a' * 64))
    loser = redeem_voucher_code(second.voucher, voucher_conv.id, factory('b' * 64))

    assert winner is not None
    assert loser is not None and loser.id == winner.id
    assert len(_voucher_participants()) == 1


def test_expired_code_cannot_be_claimed(app, voucher_conv):
    voucher = _make_voucher(
        voucher_conv, expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
    )
    created = redeem_voucher_code(
        voucher, voucher_conv.id,
        lambda: create_voucher_participant(conversation_id=voucher_conv.id, xid='a' * 64),
    )
    assert created is None
    assert _voucher_participants() == []


# ── The code page: the app's shell, and no GET redeems ────────────────────────

def test_the_code_page_is_the_app_shell_and_is_never_stored(app, client, voucher_conv, spa_build):
    resp = client.get(f'/c/{voucher_conv.slug}/v')
    assert resp.status_code == 200
    assert '<div id="root">' in resp.get_data(as_text=True)
    assert resp.headers['Cache-Control'] == 'no-store'
    assert resp.headers['Referrer-Policy'] == 'strict-origin'
    assert 'noindex' in resp.headers['X-Robots-Tag']


@pytest.mark.parametrize('method', ['get', 'head'])
def test_opening_a_link_redeems_nothing(app, client, voucher_conv, spa_build, method):
    """A link only serves the page. The page sends the code by POST, so a GET (a link
    preview, a prefetch, a crawler) never uses a code or signs anyone in."""
    voucher = _make_voucher(voucher_conv)
    resp = getattr(client, method)(f'/c/{voucher_conv.slug}/v?v={CODE}')
    assert resp.status_code == 200
    assert resp.headers['Cache-Control'] == 'no-store'
    assert resp.headers['Referrer-Policy'] == 'strict-origin'
    assert CODE not in resp.get_data(as_text=True)
    assert 'Location' not in resp.headers
    db.session.refresh(voucher)
    assert voucher.status == 'unused'
    assert _voucher_participants() == []
    assert _session_xid(client) is None


def test_opening_a_link_does_not_swap_a_signed_in_identity(
    app, client, voucher_conv, participant, spa_build,
):
    _make_voucher(voucher_conv)
    with client.session_transaction() as sess:
        sess['username'] = 'testuser'
        sess['xid'] = participant.xid
    client.get(f'/c/{voucher_conv.slug}/v?v={CODE}')
    assert _session_xid(client) == participant.xid
    assert _voucher_participants() == []


def test_the_old_form_post_is_gone(app, client, voucher_conv):
    """One way in: the code page posts to the entry API, not to its own address."""
    _make_voucher(voucher_conv)
    resp = client.post(f'/c/{voucher_conv.slug}/v', data={'code': CODE})
    assert resp.status_code in (404, 405)
    assert _voucher_participants() == []


def test_there_is_no_top_level_voucher_url(app, client, voucher_conv):
    """Conversations live under /c/; /<slug>/v is not a second door."""
    _make_voucher(voucher_conv)
    assert client.get(f'/{voucher_conv.slug}/v').status_code == 404
    assert client.get(f'/{voucher_conv.slug}/v?v={CODE}').status_code == 404
    assert _voucher_participants() == []


# ── What the code page reads before a code is entered ─────────────────────────

def test_the_code_page_read_names_the_consultation(app, client, voucher_conv):
    resp = client.get(_entry_url(voucher_conv))
    assert resp.status_code == 200
    assert resp.get_json()['data'] == {
        'title': voucher_conv.title,
        'links': {'conversation': f'/c/{voucher_conv.slug}'},
    }
    assert resp.headers['Cache-Control'] == 'no-store'


def test_read_and_entry_are_404_on_a_conversation_without_voucher_gating(
    app, client, conversation,
):
    _make_voucher(conversation)
    assert client.get(_entry_url(conversation)).status_code == 404
    refused = _redeem(client, conversation)
    assert (refused.status_code, _refusal(refused)) == (404, 'not_found')
    assert _voucher_participants() == []


def test_read_and_entry_are_404_on_an_unknown_consultation(app, client):
    url = '/api/v1/conversations/no-such-consultation/access-code'
    assert client.get(url).status_code == 404
    refused = client.post(url, json={'code': CODE})
    assert (refused.status_code, _refusal(refused)) == (404, 'not_found')
    assert CODE not in refused.get_data(as_text=True)


# ── Voucher entry endpoint ────────────────────────────────────────────────────

def test_typed_code_redeems_with_csrf_enabled(app, client, voucher_conv):
    """The production config protects every POST; the page sends the session's token."""
    _make_voucher(voucher_conv)
    app.config['WTF_CSRF_ENABLED'] = True
    token = client.get('/api/v1/session').get_json()['data']['csrfToken']

    resp = client.post(_entry_url(voucher_conv), json={'code': CODE},
                       headers={'X-CSRFToken': token})

    assert resp.status_code == 200
    assert _session_xid(client) is not None


def _https_browser(app):
    """A fresh HTTPS browser with a session: (client, csrf token)."""
    # The test app keeps one app context, so Flask-WTF's per-request token cache
    # in g would otherwise hand this browser the previous browser's token.
    g.pop('csrf_token', None)
    client = app.test_client()
    token = client.get('/api/v1/session', base_url='https://localhost').get_json()[
        'data']['csrfToken']
    return client, token


def test_https_entry_needs_the_referer_the_page_policy_allows(app, voucher_conv, spa_build):
    """Over HTTPS Flask-WTF refuses a POST without a Referer, so the code page's
    referrer policy must let the browser send one (staging: "The referrer header is
    missing" under no-referrer). Each POST uses its own fresh session, so the
    refusal can only come from the Referer check."""
    _make_voucher(voucher_conv)
    app.config['WTF_CSRF_ENABLED'] = True
    page = app.test_client().get(f'/c/{voucher_conv.slug}/v', base_url='https://localhost')
    assert page.headers['Referrer-Policy'] == 'strict-origin'

    client, token = _https_browser(app)
    refused = client.post(_entry_url(voucher_conv), base_url='https://localhost',
                          json={'code': CODE}, headers={'X-CSRFToken': token})
    assert (refused.status_code, _refusal(refused)) == (400, 'csrf_failed')
    assert _voucher_participants() == []

    # Under strict-origin the browser sends just the origin, which is enough.
    client, token = _https_browser(app)
    accepted = client.post(_entry_url(voucher_conv), base_url='https://localhost',
                           json={'code': CODE},
                           headers={'X-CSRFToken': token, 'Referer': 'https://localhost/'})
    assert accepted.status_code == 200, accepted.get_data(as_text=True)


def test_post_without_csrf_token_is_refused_when_csrf_is_enabled(app, client, voucher_conv):
    _make_voucher(voucher_conv)
    app.config['WTF_CSRF_ENABLED'] = True
    refused = _redeem(client, voucher_conv)
    assert (refused.status_code, _refusal(refused)) == (400, 'csrf_failed')
    assert _voucher_participants() == []


@pytest.mark.parametrize('body', [
    pytest.param(None, id='no-body'),
    pytest.param([CODE], id='not-an-object'),
    pytest.param({}, id='no-code'),
    pytest.param({'code': 12345678}, id='code-not-text'),
    pytest.param({'code': CODE, 'confirm': '1'}, id='confirm-not-boolean'),
    pytest.param({'code': CODE, 'linked': 'yes'}, id='linked-not-boolean'),
    pytest.param({'code': CODE, 'next': '/elsewhere'}, id='unknown-field'),
])
def test_a_malformed_entry_is_refused_and_uses_no_code(app, client, voucher_conv, body):
    voucher = _make_voucher(voucher_conv)
    refused = client.post(_entry_url(voucher_conv), json=body)
    assert (refused.status_code, _refusal(refused)) == (400, 'validation_failed')
    assert CODE not in refused.get_data(as_text=True)
    db.session.refresh(voucher)
    assert voucher.status == 'unused'


def test_a_code_in_the_address_of_the_entry_api_is_ignored(app, client, voucher_conv):
    """The code travels in the body only: ?v= on the API signs nobody in."""
    _make_voucher(voucher_conv)
    refused = client.post(f'{_entry_url(voucher_conv)}?v={CODE}', json={'code': ''})
    assert _refusal(refused) == 'access_code_required'
    assert _voucher_participants() == []
    assert client.get(f'{_entry_url(voucher_conv)}?v={CODE}').status_code == 200
    assert _voucher_participants() == []


def test_too_short_input_says_so_and_is_not_repeated(app, client, voucher_conv):
    refused = _redeem(client, voucher_conv, code='ab-c')
    assert (refused.status_code, _refusal(refused)) == (400, 'access_code_too_short')
    assert refused.get_json()['error']['details'] == {'minLength': 5}
    assert 'ab-c' not in refused.get_data(as_text=True)


def test_redemption_answers_with_the_conversation_page(app, client, voucher_conv):
    _make_voucher(voucher_conv)
    resp = _redeem(client, voucher_conv)
    assert resp.status_code == 200
    assert resp.get_json() == {'data': {'links': {'conversation': f'/c/{voucher_conv.slug}'}}}
    assert resp.headers['Cache-Control'] == 'no-store'
    assert CODE not in resp.get_data(as_text=True)


def test_linked_code_redeems(app, client, voucher_conv):
    _make_voucher(voucher_conv)
    resp = _open_link(client, voucher_conv, code=CODE.lower())
    assert resp.status_code == 200
    assert _next_page(resp) == f'/c/{voucher_conv.slug}'
    assert _session_xid(client) is not None


def test_code_on_the_conversation_link_goes_to_the_code_page(
    app, client, voucher_conv, spa_build,
):
    """/c/<slug>?v=<code> is handed to the code page, which is only served: the code
    is used when the page posts it."""
    _make_voucher(voucher_conv)
    first = client.get(f'/c/{voucher_conv.slug}?v={CODE}')
    assert first.status_code == 302
    assert first.headers['Location'] == f'/c/{voucher_conv.slug}/v?v={CODE}'
    assert first.headers['Referrer-Policy'] == 'strict-origin'

    landed = client.get(first.headers['Location'])
    assert landed.status_code == 200
    assert 'Location' not in landed.headers
    assert _session_xid(client) is None
    assert _voucher_participants() == []


def test_code_on_a_conversation_without_vouchers_is_dropped(app, client, conversation):
    resp = client.get(f'/c/{conversation.slug}?v={CODE}')
    assert resp.status_code == 302
    assert resp.headers['Location'] == f'/c/{conversation.slug}'
    assert _voucher_participants() == []


# qqx is never an enabled locale, so no cookie remembers it: only the address can.

def test_other_parameters_survive_a_linked_code(app, client, voucher_conv):
    _make_voucher(voucher_conv)
    first = client.get(f'/c/{voucher_conv.slug}?v={CODE}&uselang=qqx')
    assert first.headers['Location'] == f'/c/{voucher_conv.slug}/v?v={CODE}&uselang=qqx'


def test_other_parameters_survive_a_dropped_code(app, client, conversation):
    resp = client.get(f'/c/{conversation.slug}?v={CODE}&uselang=qqx&v=again')
    assert resp.headers['Location'] == f'/c/{conversation.slug}?uselang=qqx'


def test_missed_code_with_excluded_letters_gets_a_hint(app, client, voucher_conv):
    """A misread 0 or 1 is pointed out rather than silently corrected."""
    _make_voucher(voucher_conv, code='0011ABCDEFGH')
    resp = _redeem(client, voucher_conv, code='OO1l-abcd-efgh')
    assert (resp.status_code, _refusal(resp)) == (403, 'access_code_invalid')
    assert resp.get_json()['error']['details'] == {'excludedLetters': True}
    assert 'OO1l-abcd-efgh' not in resp.get_data(as_text=True)
    assert _voucher_participants() == []


def test_imported_code_with_excluded_letters_redeems(app, client, voucher_conv):
    """Organizers' own codes may contain I, L, O or U; entry must not refuse them."""
    import_voucher_codes(_batch(voucher_conv), ['OLIU-2024'])
    db.session.commit()
    assert _redeem(client, voucher_conv, code='oliu 2024').status_code == 200


def test_short_imported_code_redeems(app, client, voucher_conv):
    import_voucher_codes(_batch(voucher_conv), ['K7Q2M'])
    db.session.commit()
    assert _redeem(client, voucher_conv, code='k7q2m').status_code == 200


# Sentinel dates, not offsets from now: the cases only need "already over" and "not over
# yet", and a date cannot be overtaken by a slow suite. A reservation five minutes ahead,
# computed when this file was imported, could be: a run that took longer than that to reach
# this test found it expired, and an expired reservation is claimable
# (services/vouchers.py:225), so the code redeemed instead of being refused.
@pytest.mark.parametrize('unusable', [
    pytest.param({'status': 'revoked'}, id='revoked'),
    pytest.param({'expires_at': _LONG_PAST}, id='expired'),
    pytest.param({'status': 'reserved', 'reserved_until': _LONG_FUTURE}, id='reserved'),
])
@pytest.mark.parametrize('code,wrong_code', [
    (CODE, 'ZZZZZZZZZZZZ'),
    ('OLIU2024', 'OLIU2025'),  # the excluded-letter hint depends on the input only
])
def test_unusable_codes_get_the_same_answer_as_a_wrong_code(
    app, client, voucher_conv, unusable, code, wrong_code,
):
    _make_voucher(voucher_conv, code=code, **unusable)
    wrong = _redeem(client, voucher_conv, code=wrong_code)
    refused = _redeem(client, voucher_conv, code=code)
    assert _refusal(refused) == 'access_code_invalid'
    assert refused.status_code == wrong.status_code
    assert refused.get_json() == wrong.get_json()
    assert _voucher_participants() == []


def test_empty_code_is_refused_by_name(app, client, voucher_conv):
    for nothing in ('', '   '):
        empty = _redeem(client, voucher_conv, code=nothing)
        assert (empty.status_code, _refusal(empty)) == (400, 'access_code_required')


def test_a_missed_code_is_not_echoed_back(app, client, voucher_conv):
    refused = _redeem(client, voucher_conv, code='ZZZZZZZZZZZZ')
    assert _refusal(refused) == 'access_code_invalid'
    assert refused.get_json()['error']['details'] == {'excludedLetters': False}
    assert 'ZZZZZZZZZZZZ' not in refused.get_data(as_text=True)


def test_no_answer_of_the_entry_api_repeats_the_code(app, client, voucher_conv, participant):
    """Every answer: signed in, refused, the switch question. The client already has
    what it sent."""
    _make_voucher(voucher_conv)
    answers = [_redeem(app.test_client(), voucher_conv, code='ZZZZZZZZZZZZ'),
               _redeem(app.test_client(), voucher_conv)]
    with client.session_transaction() as sess:
        sess['username'] = 'testuser'
        sess['xid'] = participant.xid
    answers.append(_open_link(client, voucher_conv))
    answers.append(_redeem(client, voucher_conv, confirm=True))
    assert [a.status_code for a in answers] == [403, 200, 409, 200]
    for answer in answers:
        text = answer.get_data(as_text=True) + repr(sorted(answer.headers.items()))
        assert CODE not in text and CODE.lower() not in text
        assert 'ZZZZZZZZZZZZ' not in text


# ── CLI ───────────────────────────────────────────────────────────────────────

def test_cli_generates_codes_that_redeem(app, client, voucher_conv):
    result = app.test_cli_runner().invoke(
        args=['vouchers', 'generate', voucher_conv.slug, '3', '--label', 'Workshop'],
    )
    assert result.exit_code == 0, result.output
    codes = result.output.split('\n')[:3]
    assert all(re.fullmatch(r'[0-9A-Z]{4} [0-9A-Z]{4} [0-9A-Z]{4}', c) for c in codes)
    assert VoucherBatch.query.filter_by(label='Workshop').one().conversation_id == voucher_conv.id
    assert _redeem(client, voucher_conv, code=codes[0]).status_code == 200


def test_cli_imports_codes_and_reports_skips(app, voucher_conv, tmp_path):
    source = tmp_path / 'codes.txt'
    source.write_text('ROOM-101\nroom101\nAB\n', encoding='utf-8')
    result = app.test_cli_runner().invoke(
        args=['vouchers', 'import', voucher_conv.slug, str(source)],
    )
    assert result.exit_code == 0, result.output
    assert 'Imported 1 codes.' in result.output
    assert 'Skipped 1 duplicates.' in result.output
    assert '  AB' in result.output
    assert lookup_voucher('room 101', voucher_conv.id) is not None


def test_cli_import_warns_about_weak_codes_without_printing_them(app, voucher_conv, tmp_path):
    source = tmp_path / 'codes.txt'
    source.write_text('12345\n67890\nK7Q2M-X9Z\nROOMCODE-2024\n', encoding='utf-8')
    result = app.test_cli_runner().invoke(
        args=['vouchers', 'import', voucher_conv.slug, str(source)],
    )
    assert result.exit_code == 0, result.output
    assert 'Imported 4 codes.' in result.output
    assert 'Warning: 2 of these codes are digits only or shorter than 8' in result.output
    assert '12345' not in result.output


def test_cli_refuses_an_unknown_conversation(app, tmp_path):
    result = app.test_cli_runner().invoke(args=['vouchers', 'generate', 'no-such-slug', '1'])
    assert result.exit_code != 0
    assert 'No conversation' in result.output


def test_voucher_account_is_conversation_scoped(app, client, voucher_conv):
    _make_voucher(voucher_conv)
    _redeem(client, voucher_conv)

    p = Participant.query.filter_by(xid=_session_xid(client)).first()
    assert p.account_kind == ACCOUNT_KIND_VOUCHER
    assert p.conversation_id == voucher_conv.id
    assert p.mw_user_id is None
    assert p.mw_username is None


def test_the_code_resumes_the_same_account_in_another_browser(app, voucher_conv):
    """#412: the code joins once and authenticates that account thereafter."""
    _make_voucher(voucher_conv)
    first, second = app.test_client(), app.test_client()
    _redeem(first, voucher_conv)
    _redeem(second, voucher_conv)
    assert _session_xid(first) == _session_xid(second)
    assert len(_voucher_participants()) == 1


def test_expiry_does_not_end_an_account_that_already_redeemed(app, client, voucher_conv):
    voucher = _make_voucher(voucher_conv)
    _redeem(client, voucher_conv)
    xid = _session_xid(client)
    voucher.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
    db.session.commit()

    other = app.test_client()
    assert _redeem(other, voucher_conv).status_code == 200
    assert _session_xid(other) == xid


# ── Session identity ──────────────────────────────────────────────────────────

def test_wikimedia_session_is_asked_before_it_is_replaced(app, client, voucher_conv, participant):
    _make_voucher(voucher_conv)
    with client.session_transaction() as sess:
        sess['username'] = 'testuser'
        sess['xid'] = participant.xid

    # A link must not silently swap the identity.
    resp = _open_link(client, voucher_conv)
    assert resp.status_code == 409
    assert _refusal(resp) == 'access_code_switch_required'
    assert _session_xid(client) == participant.xid
    assert _voucher_participants() == []

    resp = _redeem(client, voucher_conv, confirm=True)
    assert resp.status_code == 200
    with client.session_transaction() as sess:
        assert 'username' not in sess
        voucher_xid = sess['xid']
    assert voucher_xid != participant.xid


def test_voucher_session_carries_nothing_from_the_previous_one(app, client, voucher_conv):
    _make_voucher(voucher_conv)
    with client.session_transaction() as sess:
        sess['demo_conversation_id'] = 99
        sess['particiapi_api_sessions'] = {str(voucher_conv.id): 'someone-else'}
        sess['space'] = 'demo'
    _redeem(client, voucher_conv)
    with client.session_transaction() as sess:
        assert set(sess.keys()) - {'_permanent', '_fresh', 'csrf_token'} == {
            'xid', 'emailable'}


def test_second_code_in_the_same_session_is_refused_and_stays_unused(app, client, voucher_conv):
    _make_voucher(voucher_conv)
    second = _make_voucher(voucher_conv, code='ABCDEFGHJKMN')
    _redeem(client, voucher_conv)
    xid = _session_xid(client)

    resp = _redeem(client, voucher_conv, code='ABCDEFGHJKMN', confirm=True)

    assert (resp.status_code, _refusal(resp)) == (409, 'access_code_already_joined')
    assert _session_xid(client) == xid
    db.session.refresh(second)
    assert second.status == 'unused'


def test_reopening_your_own_code_keeps_the_session(app, client, voucher_conv):
    _make_voucher(voucher_conv)
    _redeem(client, voucher_conv)
    xid = _session_xid(client)
    resp = _open_link(client, voucher_conv)
    assert resp.status_code == 200
    assert _session_xid(client) == xid


def test_voucher_account_joins_without_the_wikimedia_eligibility_check(
    app, client, voucher_conv,
):
    """The #146 eligibility gate checks a Wikimedia username; a voucher account has
    none, and holding the voucher is its admission (staging: eligibility_unavailable)."""
    voucher_conv.eligibility_event_id = 'some-canivote-policy'
    db.session.commit()
    _make_voucher(voucher_conv)
    _redeem(client, voucher_conv)

    with patch('services.eligibility.requests.get') as upstream:
        joined = client.post(
            f'/api/v1/conversations/{voucher_conv.slug}/participation',
            json={'consent': True, 'pseudonym': 'quiet-otter'},
        )
    assert joined.status_code == 201, joined.get_data(as_text=True)
    upstream.assert_not_called()
    assert Participation.query.filter_by(conversation_id=voucher_conv.id).count() == 1
    assert EligibilityVerdict.query.count() == 0


# ── Access provider ───────────────────────────────────────────────────────────

def test_redeemed_voucher_account_is_admitted(app, voucher_conv):
    voucher = _make_voucher(voucher_conv)
    participant = _voucher_account(voucher_conv)
    voucher.participant_id = participant.id
    voucher.status = 'redeemed'
    db.session.commit()

    assert check_access(voucher_conv, participant).allowed is True


def test_voucher_account_without_a_redeemed_code_is_refused(app, voucher_conv):
    """Fail closed: being a voucher account scoped here is not enough."""
    participant = _voucher_account(voucher_conv)
    decision = check_access(voucher_conv, participant)
    assert decision.allowed is False
    assert decision.reason == 'access-voucher-needed'


def test_voucher_account_is_refused_once_its_batch_is_deleted(app, voucher_conv):
    voucher = _make_voucher(voucher_conv)
    participant = _voucher_account(voucher_conv)
    voucher.participant_id = participant.id
    voucher.status = 'redeemed'
    db.session.commit()
    db.session.delete(voucher.batch)
    db.session.commit()

    assert check_access(voucher_conv, participant).allowed is False


def test_voucher_account_refused_when_revoked(app, voucher_conv):
    voucher = _make_voucher(voucher_conv)
    participant = _voucher_account(voucher_conv, xid='w' * 64)
    voucher.participant_id = participant.id
    voucher.status = 'revoked'
    db.session.commit()

    decision = check_access(voucher_conv, participant)
    assert decision.allowed is False
    assert decision.reason == 'access-voucher-revoked'


def test_revoked_participant_is_in_access_lost(app, voucher_conv):
    voucher = _make_voucher(voucher_conv)
    participant = _voucher_account(voucher_conv)
    voucher.participant_id = participant.id
    voucher.status = 'revoked'
    db.session.add(Participation(
        participant_id=participant.id, conversation_id=voucher_conv.id,
        pseudonym='quiet-otter',
    ))
    db.session.commit()

    assert check_access(voucher_conv, participant).viewer == 'access_lost'


@pytest.mark.parametrize('other', [
    {'gated': True, 'gating_type': 'voucher'},
    {'gated': False, 'gating_type': None},
    {'gated': True, 'gating_type': 'invite_only'},
])
def test_voucher_account_refused_on_every_other_process(app, conversation, other):
    participant = _voucher_account(conversation)
    conv2 = Conversation(
        slug='other-conv', polis_id='xyz9876543', title='Other', active=True, **other,
    )
    db.session.add(conv2)
    db.session.commit()

    decision = check_access(conv2, participant)
    assert decision.allowed is False
    assert decision.reason == 'access-voucher-other'


def test_wikimedia_account_refused_on_voucher_process(app, voucher_conv, participant):
    decision = check_access(voucher_conv, participant)
    assert decision.allowed is False
    assert decision.reason == 'access-voucher-needed'


def test_same_raw_code_in_two_processes_is_independent(app, conversation):
    """Two processes can use the same code string without collision."""
    _make_voucher(conversation)
    conv2 = Conversation(slug='process-two', polis_id='def4567890', title='Second Process', active=True)
    db.session.add(conv2)
    db.session.commit()
    _make_voucher(conv2)

    v1 = lookup_voucher(CODE, conversation.id)
    v2 = lookup_voucher(CODE, conv2.id)
    assert v1.id != v2.id
    assert v1.code_hmac != v2.code_hmac


# ── Referrer policy ───────────────────────────────────────────────────────────

def test_other_pages_use_strict_origin_referrer(client):
    resp = client.get('/')
    assert 'strict-origin-when-cross-origin' in resp.headers.get('Referrer-Policy', '')


# ── Log redaction ─────────────────────────────────────────────────────────────

def test_voucher_query_param_is_redacted_in_url():
    from logging_setup import _redact
    redacted = _redact(f'GET /c/demo/v?v={CODE} HTTP/1.1')
    assert CODE not in redacted
    assert 'v=[redacted]' in redacted


def test_voucher_path_segment_is_redacted():
    from logging_setup import _redact
    redacted = _redact(f'GET /v/{CODE} HTTP/1.1')
    assert CODE not in redacted
    assert '/v/[redacted]' in redacted


# ── End-to-end: redemption → session → API → revoke ──────────────────────────

def test_voucher_redemption_and_access_flow(app, client, voucher_conv):
    batch = VoucherBatch(conversation_id=voucher_conv.id, label='E2E Test')
    db.session.add(batch)
    codes = generate_voucher_codes(batch, 2)
    db.session.commit()

    # Logged out: the workspace refuses and says this is a voucher process.
    refused = client.get(f'/api/v1/conversations/{voucher_conv.slug}/workspace')
    assert refused.status_code == 403
    assert refused.get_json()['error']['details']['gatingType'] == 'voucher'

    # Typing a code redeems it and names the conversation page as the next one.
    resp = _redeem(client, voucher_conv, code=codes[0])
    assert _next_page(resp) == f'/c/{voucher_conv.slug}'

    # The SPA sees a signed-in voucher session, and the workspace admits it.
    session_state = client.get('/api/v1/session').get_json()['data']
    assert session_state['state'] == 'voucher'
    assert session_state['user'] is None
    assert session_state['capabilities']['administerSite'] is False
    workspace = client.get(f'/api/v1/conversations/{voucher_conv.slug}/workspace')
    assert workspace.status_code == 200, workspace.get_data(as_text=True)

    # Joining works and never opts a voucher account into talk-page notices.
    joined = client.post(
        f'/api/v1/conversations/{voucher_conv.slug}/participation',
        json={'consent': True, 'pseudonym': 'quiet-otter', 'notifyEmail': True, 'notifyTalkPage': True},
    )
    assert joined.status_code == 201, joined.get_data(as_text=True)
    assert joined.get_json()['data']['notifications'] == {'email': False, 'talkPage': False}

    participant = Participant.query.filter_by(xid=_session_xid(client)).first()

    # Revoking the code puts the account in "joined, access lost".
    voucher = VoucherCode.query.filter_by(participant_id=participant.id).first()
    revoke_voucher(voucher)
    db.session.commit()
    lost = client.get(f'/api/v1/conversations/{voucher_conv.slug}/workspace')
    assert lost.status_code == 403
    details = lost.get_json()['error']['details']
    assert details['viewer'] == 'access_lost'
    assert details['reason'] == 'access-voucher-revoked'

    # The revoked code no longer opens anything.
    assert _refusal(_redeem(client, voucher_conv, code=codes[0])) == 'access_code_invalid'


# ── The switch question names the consultation; the one-time logout note (#514) ──

def test_switch_question_carries_the_title_and_the_start_of_the_introduction(
    app, client, voucher_conv, participant,
):
    voucher_conv.intro_text = ('Help shape **the plan** & <script>x</script>its budget.\n\n'
                               'Second paragraph.')
    voucher_conv.title = 'Plan <b>2027</b>'
    db.session.commit()
    _make_voucher(voucher_conv)
    with client.session_transaction() as sess:
        sess['username'] = 'testuser'
        sess['xid'] = participant.xid
    resp = _open_link(client, voucher_conv)
    assert _refusal(resp) == 'access_code_switch_required'
    # Plain text, as stored: the page shows it as text, never as markup.
    assert resp.get_json()['error']['details']['consultation'] == {
        'title': 'Plan <b>2027</b>',
        'excerpt': 'Help shape the plan & xits budget.',
    }


def test_intro_excerpt_is_cut_at_a_word_with_an_ellipsis():
    from app import _intro_excerpt
    long = '<p>' + ' '.join(['word'] * 100) + '</p>'
    excerpt = _intro_excerpt(long)
    assert excerpt.endswith('word…')
    assert len(excerpt) <= 301
    assert _intro_excerpt(None) == ''
    assert _intro_excerpt('Plain text, no paragraph.') == 'Plain text, no paragraph.'


def _redeem_and_log_out(client, conv, code=CODE, **logout_form):
    _redeem(client, conv, code=code)
    return client.post('/logout', data=logout_form)


def _assert_no_code_in_session(client, *codes):
    """No session value holds a voucher code, in any spelling (#514: codes are never kept)."""
    import json
    with client.session_transaction() as sess:
        stored = json.dumps(dict(sess), default=str)
    for code in codes:
        assert code not in stored
        assert code.lower() not in stored


def _logout_notice(client):
    """What the SPA is told to show once, as /api/v1/session hands it out."""
    return client.get('/api/v1/session').get_json()['data']['logoutNotice']


def test_redemption_stores_no_code_in_the_session(app, client, voucher_conv):
    _make_voucher(voucher_conv)
    _redeem(client, voucher_conv, code='x7f3-k9m2 abcd')
    assert _session_xid(client)
    _assert_no_code_in_session(client, CODE, 'x7f3-k9m2 abcd', 'X7F3-K9M2', 'K9M2')


def test_a_voucher_logout_lands_home_with_the_reminder_once(app, client, voucher_conv):
    _make_voucher(voucher_conv)
    out = _redeem_and_log_out(client, voucher_conv)
    assert out.status_code == 302
    assert out.headers['Location'] == '/'
    with client.session_transaction() as sess:
        assert 'xid' not in sess
        # Only which note to show: no code, no consultation.
        assert set(sess.keys()) - {'_permanent', '_fresh', 'csrf_token'} == {'logout_notice'}
        assert sess['logout_notice'] == 'voucher'
    _assert_no_code_in_session(client, CODE)

    assert _logout_notice(client) == 'voucher'
    # Gone once read: a reload or the next page shows nothing.
    assert _logout_notice(client) is None


def test_a_wikimedia_logout_also_leaves_the_note(app, auth_client):
    resp = auth_client.post('/logout')
    assert resp.headers['Location'] == '/'
    data = auth_client.get('/api/v1/session').get_json()['data']
    assert data['state'] == 'anonymous'
    assert data['logoutNotice'] == 'logged-out'
    assert _logout_notice(auth_client) is None


def test_no_note_when_nobody_was_logged_in(app, client):
    demo = Conversation(slug='demo-conv', polis_id='demo123456', title='Demo',
                        active=True, access_policy='demo')
    db.session.add(demo)
    db.session.commit()
    client.get('/api/v1/conversations/demo-conv/workspace')
    resp = client.post('/logout', data={'next': '/demo'})
    assert resp.headers['Location'] == '/demo'
    assert _logout_notice(client) is None


def test_there_is_no_separate_logged_out_page(app, client, voucher_conv):
    _make_voucher(voucher_conv)
    _redeem_and_log_out(client, voucher_conv)
    assert client.get('/signed-out').status_code == 404
    assert not any(rule.rule == '/signed-out' for rule in app.url_map.iter_rules())


def test_logging_out_towards_a_page_continues_there(app, client, voucher_conv):
    _make_voucher(voucher_conv)
    out = _redeem_and_log_out(client, voucher_conv, next='/c/other/reveal?uselang=en')
    assert out.headers['Location'] == '/c/other/reveal?uselang=en'
    assert _logout_notice(client) == 'voucher'


def test_logging_out_drops_a_code_from_the_next_page(app, client, voucher_conv):
    _make_voucher(voucher_conv)
    out = _redeem_and_log_out(client, voucher_conv, next=f'/c/other?v={CODE}&uselang=en')
    assert out.headers['Location'] == '/c/other?uselang=en'
    _assert_no_code_in_session(client, CODE)


def test_logging_out_never_continues_off_the_site(app, client, voucher_conv):
    _make_voucher(voucher_conv)
    out = _redeem_and_log_out(client, voucher_conv, next='//evil.example/')
    assert out.headers['Location'] == '/'


def _other_voucher_conv():
    other = Conversation(slug='other-conv', polis_id='other12345', title='Other <i>one</i>',
                         active=True, access_policy='public', gated=True,
                         gating_type='voucher')
    db.session.add(other)
    db.session.commit()
    return other


def test_switch_question_for_a_logged_in_voucher_account(app, client, voucher_conv):
    other = _other_voucher_conv()
    _make_voucher(voucher_conv)
    _make_voucher(other, code='Q2W3E4R5T6Y7')
    _redeem(client, voucher_conv)

    resp = _open_link(client, other, code='Q2W3E4R5T6Y7')
    assert (resp.status_code, _refusal(resp)) == (409, 'access_code_switch_required')
    # Both consultations are named. Cancel keeps the account: back to its own consultation.
    assert resp.get_json()['error']['details'] == {
        'current': 'access-code',
        'currentConsultation': {'title': voucher_conv.title, 'href': f'/c/{voucher_conv.slug}'},
        'consultation': {'title': 'Other <i>one</i>', 'excerpt': ''},
    }
    assert 'Q2W3E4R5T6Y7' not in resp.get_data(as_text=True)


def test_switch_question_for_a_logged_in_wikimedia_account(
    app, client, voucher_conv, participant,
):
    _make_voucher(voucher_conv)
    with client.session_transaction() as sess:
        sess['username'] = 'testuser'
        sess['xid'] = participant.xid
    details = _open_link(client, voucher_conv).get_json()['error']['details']
    assert details['current'] == 'wikimedia'
    assert details['currentConsultation'] is None


def test_switching_voucher_accounts_lands_on_the_new_one_with_the_reminder(
    app, client, voucher_conv,
):
    other = _other_voucher_conv()
    _make_voucher(voucher_conv)
    _make_voucher(other, code='Q2W3E4R5T6Y7')
    _redeem(client, voucher_conv)

    switched = _redeem(client, other, code='Q2W3E4R5T6Y7', confirm=True)
    assert _next_page(switched) == '/c/other-conv'
    _assert_no_code_in_session(client, CODE, 'Q2W3E4R5T6Y7')
    data = client.get('/api/v1/session').get_json()['data']
    assert data['state'] == 'voucher'
    assert data['voucherConsultation']['slug'] == 'other-conv'
    assert data['logoutNotice'] == 'voucher'
    assert _logout_notice(client) is None


def test_switching_from_wikimedia_leaves_the_plain_note(app, client, voucher_conv, participant):
    _make_voucher(voucher_conv)
    with client.session_transaction() as sess:
        sess['username'] = 'testuser'
        sess['xid'] = participant.xid
    resp = _redeem(client, voucher_conv, confirm=True)
    assert _next_page(resp) == f'/c/{voucher_conv.slug}'
    assert _logout_notice(client) == 'logged-out'


def test_the_code_page_leaves_the_logout_note_to_the_app(app, client, voucher_conv, spa_build):
    """The code page is the app's shell: serving it does not take the note. The app
    reads it once from /api/v1/session and shows its own toast."""
    _make_voucher(voucher_conv)
    _redeem_and_log_out(client, voucher_conv, next=f'/c/{voucher_conv.slug}/v')
    page = client.get(f'/c/{voucher_conv.slug}/v')
    assert page.status_code == 200
    assert CODE not in page.get_data(as_text=True)
    assert _logout_notice(client) == 'voucher'
    assert _logout_notice(client) is None


def test_a_revoked_code_logs_the_account_out_with_its_own_note(app, client, voucher_conv):
    _make_voucher(voucher_conv)
    _redeem(client, voucher_conv)
    participant = Participant.query.filter_by(xid=_session_xid(client)).one()
    revoke_voucher(VoucherCode.query.filter_by(participant_id=participant.id).one())
    db.session.commit()

    lost = client.get(f'/api/v1/conversations/{voucher_conv.slug}/workspace')
    assert lost.status_code == 403
    assert lost.get_json()['error']['details']['reason'] == 'access-voucher-revoked'
    with client.session_transaction() as sess:
        assert 'xid' not in sess
    data = client.get('/api/v1/session').get_json()['data']
    assert data['state'] == 'anonymous'
    assert data['logoutNotice'] == 'revoked'
    assert _logout_notice(client) is None


def test_the_code_stays_out_of_logs_pages_and_addresses(app, client, voucher_conv, caplog):
    """After redemption: the code is POSTed in a JSON body, so no request line carries
    it. A link with ?v= is a GET and can reach a web server's access log before the app
    sees it."""
    import logging
    _make_voucher(voucher_conv)
    with caplog.at_level(logging.DEBUG):
        redeemed = _redeem(client, voucher_conv)
        page = client.get(f'/c/{voucher_conv.slug}')
        session_api = client.get('/api/v1/session')
        out = client.post('/logout')
        notice = client.get('/api/v1/session')
    assert caplog.records  # the requests were logged, so the check is not vacuous
    assert CODE not in caplog.text
    for resp in (redeemed, page, session_api, out, notice):
        assert CODE not in resp.headers.get('Location', '')
        assert CODE not in resp.headers.get('Set-Cookie', '')
        assert CODE not in resp.get_data(as_text=True)


def test_the_session_names_the_voucher_accounts_consultation(app, client, voucher_conv):
    _make_voucher(voucher_conv)
    _redeem(client, voucher_conv)
    data = client.get('/api/v1/session').get_json()['data']
    assert data['state'] == 'voucher'
    assert data['voucherConsultation'] == {'slug': voucher_conv.slug, 'title': voucher_conv.title}
    assert data['logoutNotice'] is None


def test_other_sessions_name_no_voucher_consultation(app, auth_client):
    assert auth_client.get('/api/v1/session').get_json()['data']['voucherConsultation'] is None


# ── #412: an optional last day on which a link resumes ────────────────────────

def _ended_batch(voucher, *, days=1):
    voucher.batch.link_resume_until = (datetime.now(timezone.utc).replace(tzinfo=None)
                                       - timedelta(days=days))
    db.session.commit()


def test_after_the_date_a_link_asks_for_the_code_to_be_typed(app, voucher_conv):
    voucher = _make_voucher(voucher_conv)
    holder = app.test_client()
    _redeem(holder, voucher_conv)
    _ended_batch(voucher)

    finder = app.test_client()
    resp = _open_link(finder, voucher_conv)
    assert (resp.status_code, _refusal(resp)) == (403, 'access_code_link_ended')
    assert CODE not in resp.get_data(as_text=True)      # the answer never repeats the code
    assert _session_xid(finder) is None


def test_after_the_date_the_typed_code_still_resumes(app, voucher_conv):
    voucher = _make_voucher(voucher_conv)
    holder = app.test_client()
    _redeem(holder, voucher_conv)
    _ended_batch(voucher)

    other = app.test_client()
    assert _redeem(other, voucher_conv).status_code == 200
    assert _session_xid(other) == _session_xid(holder)


def test_before_the_date_a_link_resumes(app, voucher_conv):
    voucher = _make_voucher(voucher_conv)
    holder = app.test_client()
    _redeem(holder, voucher_conv)
    _ended_batch(voucher, days=-1)                      # the date is tomorrow

    other = app.test_client()
    assert _open_link(other, voucher_conv).status_code == 200
    assert _session_xid(other) == _session_xid(holder)


def test_the_date_only_ends_resuming_a_first_use_by_link_still_joins(app, client, voucher_conv):
    voucher = _make_voucher(voucher_conv)
    _ended_batch(voucher)
    assert _open_link(client, voucher_conv).status_code == 200
    assert len(_voucher_participants()) == 1


def test_the_same_account_opening_its_ended_link_is_not_asked_again(app, client, voucher_conv):
    voucher = _make_voucher(voucher_conv)
    _redeem(client, voucher_conv)
    xid = _session_xid(client)
    _ended_batch(voucher)
    resp = _open_link(client, voucher_conv)
    assert resp.status_code == 200
    assert _session_xid(client) == xid


def test_cli_sets_the_last_day_links_resume(app, voucher_conv):
    result = app.test_cli_runner().invoke(args=[
        'vouchers', 'generate', voucher_conv.slug, '1', '--label', 'Event',
        '--link-resume-until', '2026-12-01',
    ])
    assert result.exit_code == 0, result.output
    batch = VoucherBatch.query.filter_by(label='Event').one()
    assert batch.link_resume_until == datetime(2026, 12, 2)   # links work all of 1 December


def test_cli_changes_and_clears_the_last_day(app, voucher_conv):
    _make_voucher(voucher_conv)
    runner = app.test_cli_runner()
    changed = runner.invoke(args=['vouchers', 'set-link-resume', voucher_conv.slug, '2026-12-01'])
    assert changed.exit_code == 0, changed.output
    assert VoucherBatch.query.one().link_resume_until == datetime(2026, 12, 2)
    cleared = runner.invoke(args=['vouchers', 'set-link-resume', voucher_conv.slug, 'never-ends'])
    assert cleared.exit_code == 0, cleared.output
    assert VoucherBatch.query.one().link_resume_until is None
    bad = runner.invoke(args=['vouchers', 'set-link-resume', voucher_conv.slug, 'tomorrow'])
    assert bad.exit_code != 0
    none = runner.invoke(args=['vouchers', 'set-link-resume', voucher_conv.slug, '2026-12-01',
                               '--label', 'no such batch'])
    assert none.exit_code != 0


def test_a_voucher_account_cannot_silently_switch_to_practice(client, voucher_conv):
    _make_voucher(voucher_conv)
    _redeem(client, voucher_conv)
    xid = _session_xid(client)
    demo = Conversation(slug='practice', title='Practice', polis_id='demo001',
                        access_policy='demo', active=True)
    db.session.add(demo)
    db.session.commit()

    for url in ('/api/v1/conversations?space=demo', '/api/v1/conversations/practice/workspace'):
        response = client.get(url)
        assert (response.status_code, _refusal(response)) == (403, 'logout_required')
    assert _session_xid(client) == xid
    assert Participant.query.filter_by(is_demo=True).count() == 0


def test_a_voucher_account_can_read_public_pages_and_its_own_workspace(client, voucher_conv):
    _make_voucher(voucher_conv)
    _redeem(client, voucher_conv)
    other = Conversation(slug='other', title='Public', intro_text='Welcome',
                         polis_id='public001', access_policy='public', active=True)
    db.session.add(other)
    db.session.commit()
    assert client.get('/api/v1/conversations').status_code == 200
    assert client.get(f'/api/v1/conversations/{voucher_conv.slug}/workspace').status_code == 200
    about = client.get('/api/v1/conversations/other/about')
    assert about.status_code == 200
    assert about.get_json()['data']['descriptionHtml'] == '<p>Welcome</p>'

    before = '/api/v1/conversations/other/'
    for page in ('workspace', 'participation-entry', 'results', 'moderation-log'):
        response = client.get(before + page)
        assert (response.status_code, _refusal(response)) == (403, 'logout_required')
        assert 'Public' not in response.text
    for method in ('GET', 'POST'):
        response = client.open(f'/api/v1/conversations/{voucher_conv.slug}/identity-reveal', method=method)
        assert (response.status_code, _refusal(response)) == (403, 'logout_required')

    other.active = False
    other.closed_at = datetime.now(timezone.utc)
    db.session.commit()
    assert client.get(before + 'results').status_code == 200
    assert client.get(before + 'moderation-log').status_code == 200


def test_oauth_never_replaces_a_voucher_account_without_a_logout(app, client, voucher_conv):
    app.config['OAUTH_CLIENT_ID'] = 'client'
    _make_voucher(voucher_conv)
    _redeem(client, voucher_conv)
    xid = _session_xid(client)
    login = client.get('/login', query_string={'next': '/c/other?v=SECRET&uselang=en'})
    assert login.location == '/switch-account?next=%2Fc%2Fother%3Fuselang%3Den'
    callback = client.get('/oauth-callback?state=not-for-this-account&code=SECRET')
    assert callback.location == '/switch-account?next=%2Fconsultations'
    assert _session_xid(client) == xid
    with client.session_transaction() as state:
        assert 'oauth_state' not in state
    assert client.post('/logout', data={'next': '/c/other?uselang=en'}).location == '/c/other?uselang=en'
    assert client.get('/api/v1/session').get_json()['data']['logoutNotice'] == 'voucher'
    assert client.get('/login').location.startswith('https://meta.wikimedia.org/')


def test_private_destination_is_never_named_before_logout(client, voucher_conv):
    _make_voucher(voucher_conv)
    _redeem(client, voucher_conv)
    xid = _session_xid(client)
    other = Conversation(slug='private', title='Private board', intro_text='Private text',
                         polis_id='private001', access_policy='invite_only',
                         gated=True, gating_type='invite_only', active=True)
    db.session.add(other)
    db.session.commit()

    for path in ('admin/home', 'conversations/private/about', 'conversations/private/workspace',
                 'conversations/private/participation-entry', 'conversations/private/results'):
        response = client.get('/api/v1/' + path)
        assert (response.status_code, _refusal(response)) == (403, 'logout_required')
        assert 'Private board' not in response.text and 'Private text' not in response.text
        assert _session_xid(client) == xid

    # After close, the title is public but the description is still restricted.
    other.active = False
    other.closed_at = datetime.now(timezone.utc)
    db.session.commit()
    about = client.get('/api/v1/conversations/private/about').get_json()['data']
    assert about['title'] == other.title
    assert about['descriptionHtml'] is None
    assert _session_xid(client) == xid


def test_confirmed_logout_drops_code_and_returns_to_normal_login(client, voucher_conv):
    _make_voucher(voucher_conv)
    _redeem(client, voucher_conv)
    other = Conversation(slug='other', title='Public', polis_id='public001',
                         access_policy='public', active=True)
    db.session.add(other)
    db.session.commit()
    target = '/api/v1/conversations/other/workspace'
    assert _refusal(client.get(target)) == 'logout_required'
    logout = client.post('/logout', data={'next': '/c/other?v=SECRET&uselang=en&v=MORE'})
    assert logout.location == '/c/other?uselang=en'
    assert _session_xid(client) is None
    assert client.get('/api/v1/session').get_json()['data']['logoutNotice'] == 'voucher'
    assert _refusal(client.get(target)) == 'unauthorized'
