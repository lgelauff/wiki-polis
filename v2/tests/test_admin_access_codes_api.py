"""Access codes in the admin console (#544): batches, counts, generate, import, withdraw.

Synthetic codes only. What must hold everywhere in this file: a code is returned once,
when it is made, and by nothing else; a batch id only works on its own consultation;
organizers and site admins write, moderators read the counts.

That no code reaches a log, a table row or a stored session is checked in
tests/test_codes_out_of_logs.py.
"""
import re

import pytest
from flask import g
from sqlalchemy import event

from db import (AdminRole, AuditEvent, CommandReceipt, Conversation, Participant,
                Participation, VoucherBatch, VoucherCode, db)
from services.vouchers import BATCH_MAX_CODES, import_voucher_codes, voucher_code_hmac
from tests.conftest import CONSENTED, _xid, login

CODES = ['K7Q2M9X4TBCD', 'M3N8P5R6SVWX', 'A1B2C3D4E5F6', 'G7H8J9K0M1N2']


@pytest.fixture(autouse=True)
def _one_caller_per_request(app):
    """The test's app context outlives a request, and with it the cached caller in `g`.
    These tests switch between browsers, so every request starts without one."""
    def forget_the_caller():
        g.pop('participant', None)

    app.before_request_funcs.setdefault(None, []).insert(0, forget_the_caller)


@pytest.fixture
def room(app):
    """A consultation behind access codes."""
    conv = Conversation(slug='room', polis_id='room123456', title='Process room',
                        active=True, gated=True, gating_type='voucher')
    db.session.add(conv)
    db.session.commit()
    return conv


def _batch(conversation, codes, label='Workshop'):
    batch = VoucherBatch(conversation_id=conversation.id, label=label)
    db.session.add(batch)
    import_voucher_codes(batch, codes)
    db.session.commit()
    return batch


def _staff(app, conversation, role, username=None):
    """A client logged in with *role* on *conversation* ('site admin' for a site admin)."""
    username = username or f'{role.replace(" ", "-")}-of-{conversation.slug}'
    uid = 5000 + Participant.query.count()
    person = Participant(mw_user_id=uid, mw_username=username, xid=_xid(uid),
                         is_global_admin=(role == 'site admin'))
    db.session.add(person)
    db.session.commit()
    if role in ('organizer', 'moderator'):
        db.session.add(AdminRole(participant_id=person.id, conversation_id=conversation.id,
                                 role=role))
        db.session.commit()
    client = app.test_client()
    login(client, username)
    return client


def _url(conversation, tail='access-code-batches'):
    return f'/api/v1/admin/conversations/{conversation.id}/{tail}'


def _enter(app, conversation, code):
    """Join with *code* in a browser of its own, as the code page does."""
    response = app.test_client().post(
        f'/api/v1/conversations/{conversation.slug}/access-code', json={'code': code})
    assert response.status_code == 200, response.get_json()
    return response


def _counts(client, conversation):
    data = client.get(_url(conversation)).get_json()['data']
    return {row['label']: row['counts'] for row in data['batches']}


def _holds_a_code(response, conversation, codes=CODES) -> bool:
    """Whether the answer holds one of *codes*, or the HMAC that stands for it."""
    text = response.get_data(as_text=True).lower()
    return any(code.lower() in text
               or voucher_code_hmac(code, conversation.id) in text for code in codes)


# ── Counts per batch ──────────────────────────────────────────────────────────

def test_batches_list_label_day_and_counts_and_never_a_code(app, room):
    _batch(room, CODES[:3], label='Workshop')
    _batch(room, CODES[3:], label=None)  # a batch made on the command line
    organizer = _staff(app, room, 'organizer')

    response = organizer.get(_url(room))

    assert response.status_code == 200
    assert response.headers['Cache-Control'] == 'no-store'
    data = response.get_json()['data']
    assert data['limits'] == {'codesPerRequest': 20000, 'codeMinLength': 5,
                              'codeMaxLength': 64, 'weakCodeLength': 8}
    assert [(row['label'], row['counts']) for row in data['batches']] == [
        (None, {'unused': 1, 'redeemed': 0, 'withdrawn': 0}),
        ('Workshop', {'unused': 3, 'redeemed': 0, 'withdrawn': 0}),
    ]
    assert all(set(row) == {'id', 'label', 'createdAt', 'counts'} for row in data['batches'])
    assert all(row['createdAt'].endswith('Z') for row in data['batches'])
    assert data['links']['entry'] == '/c/room/v'
    assert not _holds_a_code(response, room)


def test_counts_move_when_a_code_is_used(app, room):
    _batch(room, CODES[:3])
    organizer = _staff(app, room, 'organizer')
    assert _counts(organizer, room) == {'Workshop': {'unused': 3, 'redeemed': 0, 'withdrawn': 0}}

    _enter(app, room, CODES[0])

    assert _counts(organizer, room) == {'Workshop': {'unused': 2, 'redeemed': 1, 'withdrawn': 0}}


def test_a_batch_without_codes_counts_zero(app, room):
    db.session.add(VoucherBatch(conversation_id=room.id, label='Empty'))
    db.session.commit()

    assert _counts(_staff(app, room, 'organizer'), room) == {
        'Empty': {'unused': 0, 'redeemed': 0, 'withdrawn': 0}}


def test_batches_of_another_consultation_are_not_listed(app, room, conversation):
    _batch(room, CODES[:2], label='Ours')
    _batch(conversation, CODES[2:], label='Theirs')

    assert list(_counts(_staff(app, room, 'organizer'), room)) == ['Ours']


@pytest.mark.parametrize('role, manage', [
    ('moderator', False), ('organizer', True), ('site admin', True),
])
def test_who_reads_the_counts_and_who_may_manage(app, room, role, manage):
    _batch(room, CODES[:2])

    data = _staff(app, room, role).get(_url(room)).get_json()['data']

    assert data['capabilities'] == {'manage': manage}
    assert [row['counts']['unused'] for row in data['batches']] == [2]


def test_the_counts_need_a_role_on_this_consultation(app, room, conversation, client):
    _batch(room, CODES[:2])
    elsewhere = _staff(app, conversation, 'organizer')
    no_role = _staff(app, room, 'no role')

    assert client.get(_url(room)).status_code == 401
    assert no_role.get(_url(room)).status_code == 403
    assert elsewhere.get(_url(room)).status_code == 403
    assert client.get(_url(room).replace(str(room.id), '999')).status_code == 404




# ── Generate ──────────────────────────────────────────────────────────────────

def _generate(client, conversation, count=3, label='Workshop'):
    return client.post(_url(conversation), json={'label': label, 'count': count})


def _admin_reads(app, conversation):
    """Every GET of the admin API, with this consultation's id where a rule takes one."""
    paths = []
    for rule in app.url_map.iter_rules():
        if rule.rule.startswith('/api/v1/admin') and 'GET' in rule.methods:
            paths.append(re.sub(r'<int:[a-z_]+>', '1', rule.rule.replace(
                '<int:conversation_id>', str(conversation.id))))
    return sorted(paths)


def test_generate_returns_the_codes_once_and_stores_only_their_hmacs(app, room):
    organizer = _staff(app, room, 'organizer')

    response = _generate(organizer, room, count=4, label=' Workshop Utrecht ')

    assert response.status_code == 201
    assert response.headers['Cache-Control'] == 'no-store'
    data = response.get_json()['data']
    codes = data['codes']
    assert len(set(codes)) == 4 and all(len(code) == 12 for code in codes)
    batch = db.session.get(VoucherBatch, data['batchId'])
    assert (batch.conversation_id, batch.label) == (room.id, 'Workshop Utrecht')
    assert {row.code_hmac for row in batch.vouchers} == {
        voucher_code_hmac(code, room.id) for code in codes}
    assert data['batches'][0]['counts'] == {'unused': 4, 'redeemed': 0, 'withdrawn': 0}
    _enter(app, room, codes[0])  # a returned code works


def test_no_later_read_returns_a_generated_code(app, room):
    """Returned once: no read of the admin API holds a code afterwards, for the
    organizer who made them or for a site admin."""
    organizer = _staff(app, room, 'organizer')
    site_admin = _staff(app, room, 'site admin')
    app.config['PROPAGATE_EXCEPTIONS'] = False  # a read that needs Polis answers 5xx
    codes = _generate(organizer, room, count=5).get_json()['data']['codes']
    _enter(app, room, codes[0])

    reads = _admin_reads(app, room)
    assert _url(room) in reads and len(reads) > 10
    for path in reads:
        for caller in (organizer, site_admin):
            assert not _holds_a_code(caller.get(path), room, codes), path
    # Nor does a second request for "the same" batch: it makes other codes.
    again = _generate(organizer, room, count=5).get_json()['data']
    assert not set(again['codes']) & set(codes)
    assert not _holds_a_code(_import(organizer, room, codes[:2]), room, codes)


def test_generate_leaves_no_code_in_the_audit_row_or_an_idempotency_receipt(app, room):
    organizer = _staff(app, room, 'organizer')

    data = organizer.post(_url(room), json={'label': 'Workshop', 'count': 2},
                          headers={'Idempotency-Key': 'generate-0001'}).get_json()['data']

    event = AuditEvent.query.filter_by(operation='access_code.generate').one()
    assert (event.conversation_id, event.target_type, event.target_id, event.detail) == (
        room.id, 'voucher_batch', str(data['batchId']), {'count': 2})
    # No receipt: a stored copy of the answer would be codes in plain text.
    assert CommandReceipt.query.count() == 0


@pytest.mark.parametrize('body', [
    pytest.param({'count': 3}, id='no-label'),
    pytest.param({'label': '  ', 'count': 3}, id='blank-label'),
    pytest.param({'label': 'x' * 256, 'count': 3}, id='label-too-long'),
    pytest.param({'label': 'Workshop'}, id='no-count'),
    pytest.param({'label': 'Workshop', 'count': 0}, id='zero'),
    pytest.param({'label': 'Workshop', 'count': BATCH_MAX_CODES + 1}, id='over-the-cap'),
    pytest.param({'label': 'Workshop', 'count': '3'}, id='count-as-text'),
    pytest.param({'label': 'Workshop', 'count': True}, id='count-as-boolean'),
    pytest.param({'label': 'Workshop', 'count': 2.5}, id='count-not-whole'),
    pytest.param({'label': 'Workshop', 'count': 3, 'linkResumeUntil': '2027-01-01'}, id='end-date'),
])
def test_generate_refuses_a_malformed_body_and_makes_nothing(app, room, body):
    response = _staff(app, room, 'organizer').post(_url(room), json=body)

    assert response.status_code == 400
    assert response.get_json()['error']['code'] == 'validation_failed'
    assert (VoucherBatch.query.count(), VoucherCode.query.count()) == (0, 0)


def test_generate_takes_the_cap_and_no_more(app, room, monkeypatch):
    """The cap is the command line's: 20000 codes a request."""
    assert BATCH_MAX_CODES == 20000
    made = []
    monkeypatch.setattr('app.generate_voucher_codes',
                        lambda batch, count: made.append(count) or [])

    response = _generate(_staff(app, room, 'organizer'), room, count=BATCH_MAX_CODES)

    assert (response.status_code, made) == (201, [BATCH_MAX_CODES])


def test_generate_is_for_organizers_and_site_admins(app, room, conversation, client):
    callers = {
        'signed out': (client, 401),
        'no role': (_staff(app, room, 'no role'), 403),
        'moderator': (_staff(app, room, 'moderator'), 403),
        'organizer elsewhere': (_staff(app, conversation, 'organizer'), 403),
    }

    answers = {name: _generate(caller, room).status_code
               for name, (caller, _expected) in callers.items()}

    assert answers == {name: expected for name, (_caller, expected) in callers.items()}
    assert VoucherBatch.query.count() == 0
    assert _generate(_staff(app, room, 'site admin'), room).status_code == 201


# ── Import ────────────────────────────────────────────────────────────────────

def _import(client, conversation, lines, label='Own codes'):
    return client.post(_url(conversation, 'access-code-imports'),
                       json={'label': label, 'codes': lines})


def test_import_saves_a_labelled_batch_and_reports_what_it_left_out(app, room):
    _batch(room, [CODES[0]], label='Earlier')
    organizer = _staff(app, room, 'organizer')

    response = _import(organizer, room, [
        CODES[1], f' {CODES[2][:4]}-{CODES[2][4:8]} {CODES[2][8:]} '.lower(),  # two new codes
        CODES[1],            # listed twice
        CODES[0],            # exists in this consultation already
        '12345678',          # digits only: imported, counted as weak
        'AB1', 'not a code!',  # not codes
        '', '   ',           # blank lines
    ])

    assert response.status_code == 200
    assert response.headers['Cache-Control'] == 'no-store'
    data = response.get_json()['data']
    assert data['outcome'] == {
        'added': 3, 'duplicates': 2, 'weak': 1, 'rejected': ['AB1', 'NOTACODE!'],
    }
    batch = db.session.get(VoucherBatch, data['batchId'])
    assert (batch.conversation_id, batch.label, len(batch.vouchers)) == (room.id, 'Own codes', 3)
    assert {row['label']: row['counts']['unused'] for row in data['batches']} == {
        'Earlier': 1, 'Own codes': 3}
    # Duplicates and weak codes may be live codes: counted, not listed.
    assert not _holds_a_code(response, room, CODES[:3] + ['12345678'])
    # Each imported code works at entry, however it was written in the list.
    _enter(app, room, CODES[2])


def test_import_stores_the_hmac_and_an_audit_row_without_a_code(app, room):
    organizer = _staff(app, room, 'organizer')

    data = _import(organizer, room, CODES[:2]).get_json()['data']

    assert {row.code_hmac for row in VoucherCode.query.all()} == {
        voucher_code_hmac(code, room.id) for code in CODES[:2]}
    event = AuditEvent.query.filter_by(operation='access_code.import').one()
    assert (event.conversation_id, event.target_type, event.target_id, event.detail) == (
        room.id, 'voucher_batch', str(data['batchId']), {'count': 2, 'duplicates': 0, 'rejected': 0})


def test_import_saves_nothing_when_no_line_is_a_new_code(app, room):
    _batch(room, [CODES[0]], label='Earlier')
    organizer = _staff(app, room, 'organizer')

    response = _import(organizer, room, [CODES[0], 'AB1'])

    assert response.status_code == 200
    data = response.get_json()['data']
    assert data['batchId'] is None
    assert data['outcome'] == {'added': 0, 'duplicates': 1, 'weak': 0, 'rejected': ['AB1']}
    assert [batch.label for batch in VoucherBatch.query.all()] == ['Earlier']
    assert VoucherCode.query.count() == 1
    # Still recorded: a run of imports that add nothing is how codes would be probed.
    event = AuditEvent.query.filter_by(operation='access_code.import').one()
    assert (event.conversation_id, event.target_type, event.target_id, event.detail) == (
        room.id, None, None, {'count': 0, 'duplicates': 1, 'rejected': 1})


def test_import_takes_the_consoles_own_csv_as_it_is(app, room):
    """The download is `code,url` with a header line; it imports as is (#473)."""
    organizer = _staff(app, room, 'organizer')

    data = _import(organizer, room, [
        'code,url',
        f'{CODES[0]},https://proto.example/c/other/v?v={CODES[0]}',
        f'{CODES[1]},https://proto.example/c/other/v?v={CODES[1]}',
    ]).get_json()['data']

    assert data['outcome'] == {'added': 2, 'duplicates': 0, 'weak': 0, 'rejected': []}
    _enter(app, room, CODES[1])


def test_the_same_code_can_be_imported_into_two_consultations(app, room, conversation):
    site_admin = _staff(app, room, 'site admin')

    first = _import(site_admin, room, [CODES[0]]).get_json()['data']
    second = _import(site_admin, conversation, [CODES[0]]).get_json()['data']

    assert (first['outcome']['added'], second['outcome']['added']) == (1, 1)


@pytest.mark.parametrize('body', [
    pytest.param({'codes': [CODES[0]]}, id='no-label'),
    pytest.param({'label': '   ', 'codes': [CODES[0]]}, id='blank-label'),
    pytest.param({'label': 'x' * 256, 'codes': [CODES[0]]}, id='label-too-long'),
    pytest.param({'label': 'Own', 'codes': []}, id='no-lines'),
    pytest.param({'label': 'Own', 'codes': CODES[0]}, id='codes-not-a-list'),
    pytest.param({'label': 'Own', 'codes': [CODES[0], 7]}, id='line-not-text'),
    pytest.param({'label': 'Own', 'codes': ['A' * 2049]}, id='line-too-long'),
    pytest.param({'label': 'Own', 'codes': ['ABCDE'] * (BATCH_MAX_CODES + 1)}, id='too-many-lines'),
    pytest.param({'label': 'Own', 'codes': [CODES[0]], 'expires': '2027-01-01'}, id='extra-field'),
])
def test_import_refuses_a_malformed_body_without_repeating_it(app, room, body):
    response = _staff(app, room, 'organizer').post(
        _url(room, 'access-code-imports'), json=body)

    assert response.status_code == 400
    assert response.get_json()['error']['code'] == 'validation_failed'
    assert not _holds_a_code(response, room)
    assert VoucherBatch.query.count() == 0


def test_import_is_for_organizers_and_site_admins(app, room, conversation, client):
    callers = {
        'signed out': (client, 401),
        'no role': (_staff(app, room, 'no role'), 403),
        'moderator': (_staff(app, room, 'moderator'), 403),
        'organizer elsewhere': (_staff(app, conversation, 'organizer'), 403),
    }

    answers = {name: _import(caller, room, [CODES[0]]).status_code
               for name, (caller, _expected) in callers.items()}

    assert answers == {name: expected for name, (_caller, expected) in callers.items()}
    assert VoucherBatch.query.count() == 0
    assert _import(_staff(app, room, 'site admin'), room, [CODES[0]]).status_code == 200


def test_two_imports_of_one_code_at_the_same_moment_save_one(app, room, monkeypatch):
    """The second import passes its duplicate check before the first is saved. The
    unique HMAC refuses it; nothing of that batch is kept."""
    _batch(room, [CODES[0]], label='Earlier')
    monkeypatch.setattr('services.vouchers._existing_hmacs', lambda hmacs, conversation_id: set())

    response = _import(_staff(app, room, 'organizer'), room, [CODES[0], CODES[1]])

    assert response.status_code == 503
    assert response.get_json()['error']['code'] == 'save_failed'
    assert [batch.label for batch in VoucherBatch.query.all()] == ['Earlier']
    assert VoucherCode.query.count() == 1



def test_import_asks_the_database_per_few_hundred_lines_not_per_line(app, room):
    """20000 lines are allowed in one request. The number of statements must not grow
    with the number of lines: one lookup per 500 codes, and the rows written in bulk."""
    alphabet = 'ABCDEFGHJKMNPQRSTVWXYZ23456789'
    lines = [f'LOAD{alphabet[i // 900]}{alphabet[i // 30 % 30]}{alphabet[i % 30]}X7' for i in range(1200)]
    assert len(set(lines)) == 1200
    _batch(room, lines[:3], label='Earlier')
    organizer = _staff(app, room, 'organizer')
    statements = []

    def note(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement.split(None, 1)[0].upper())

    event.listen(db.engine, 'before_cursor_execute', note)
    try:
        response = _import(organizer, room, [*lines, lines[5], 'no!good'])
    finally:
        event.remove(db.engine, 'before_cursor_execute', note)

    assert response.status_code == 200
    outcome = response.get_json()['data']['outcome']
    assert (outcome['added'], outcome['duplicates'], outcome['rejected']) == (1197, 4, ['NO!GOOD'])
    # 1200 codes are 3 lookups; the rest is the caller, the batch, the audit row and the
    # counts. A statement per line would be over a thousand.
    assert statements.count('SELECT') <= 20
    assert len(statements) <= 60


def test_import_reports_duplicates_and_added_codes_in_the_order_of_the_list(app, room):
    """What the chunked lookup must keep, line for line."""
    _batch(room, [CODES[0]], label='Earlier')
    batch = VoucherBatch(conversation_id=room.id, label='Now')
    db.session.add(batch)

    result = import_voucher_codes(batch, [
        CODES[1], CODES[0], ' ', 'x!', CODES[2].lower(), CODES[1], CODES[0], CODES[3]])

    assert result.added == [CODES[1], CODES[2], CODES[3]]
    assert result.duplicates == [CODES[0], CODES[1], CODES[0]]
    assert result.rejected == ['X!']


def test_a_summary_read_that_fails_cannot_lose_saved_codes(app, room, monkeypatch):
    """The answer is put together before the commit. If the counts cannot be read, no
    batch is saved: there are never saved codes that nobody was shown."""
    organizer = _staff(app, room, 'organizer')
    app.config['PROPAGATE_EXCEPTIONS'] = False

    def broken(conversation_id):
        raise RuntimeError('counts unavailable')

    monkeypatch.setattr('app.batch_summaries', broken)

    response = _generate(organizer, room, count=3)

    assert response.status_code == 500
    db.session.rollback()
    assert (VoucherBatch.query.count(), VoucherCode.query.count()) == (0, 0)
    assert AuditEvent.query.filter_by(operation='access_code.generate').count() == 0


def test_generate_answers_with_the_codes_even_when_the_audit_row_fails(app, room, monkeypatch):
    """After the commit nothing may stand between the codes and the answer."""
    organizer = _staff(app, room, 'organizer')

    def broken(*args, **kwargs):
        raise RuntimeError('audit unavailable')

    monkeypatch.setattr('app.record_audit', broken)

    response = _generate(organizer, room, count=3)

    assert response.status_code == 201
    assert len(response.get_json()['data']['codes']) == 3
    assert VoucherCode.query.count() == 3


@pytest.mark.parametrize('label', [
    pytest.param('Work\nshop', id='line-break'),
    pytest.param('Work\x00shop', id='nul'),
    pytest.param('Work\x1bshop', id='escape'),
    pytest.param('Work\u202eshop', id='direction-override'),
    pytest.param('Work\u2066shop', id='direction-isolate'),
    pytest.param('Work\u200bshop', id='zero-width-space'),
    pytest.param('Work\ufeffshop', id='byte-order-mark'),
])
def test_a_label_with_control_or_format_characters_is_refused(app, room, label):
    organizer = _staff(app, room, 'organizer')

    made = organizer.post(_url(room), json={'label': label, 'count': 2})
    imported = _import(organizer, room, [CODES[0]], label=label)

    for response in (made, imported):
        assert response.status_code == 400
        assert response.get_json()['error']['code'] == 'validation_failed'
    assert (VoucherBatch.query.count(), VoucherCode.query.count()) == (0, 0)


def test_a_label_keeps_the_joiners_that_ordinary_words_need(app, room):
    label = '\u06a9\u0627\u0631\u06af\u0627\u0647\u200c\u0647\u0627'  # Persian, with a non-joiner

    response = _staff(app, room, 'organizer').post(_url(room), json={'label': label, 'count': 1})

    assert response.status_code == 201
    assert VoucherBatch.query.one().label == label


@pytest.mark.parametrize('send', [
    pytest.param(lambda c, room, ids: c.post(_url(room), json={'label': 'Workshop', 'count': 2}),
                 id='generate'),
    pytest.param(lambda c, room, ids: _import(c, room, [CODES[2]]), id='import'),
    pytest.param(lambda c, room, ids: _withdraw_batch(c, room, ids['batch']), id='withdraw-batch'),
    pytest.param(lambda c, room, ids: _withdraw_code(c, room, CODES[1]), id='withdraw-code'),
    pytest.param(lambda c, room, ids: _withdraw_participant(c, room, ids['account']),
                 id='withdraw-participant'),
])
def test_a_write_without_a_csrf_token_is_refused_when_csrf_is_on(app, room, send):
    """The other tests run with CSRF off. None of these routes may be exempt."""
    batch = _batch(room, CODES[:2])
    _, account = _join(app, room, CODES[0], 'quiet-otter')
    organizer = _staff(app, room, 'organizer')
    app.config['WTF_CSRF_ENABLED'] = True

    response = send(organizer, room, {'batch': batch.id, 'account': account})

    assert response.status_code == 400
    assert response.get_json()['error']['code'] == 'csrf_failed'
    assert VoucherBatch.query.count() == 1
    assert [_status(code, room) for code in CODES[:2]] == ['redeemed', 'unused']
    assert AuditEvent.query.filter(AuditEvent.operation.like('access_code.%')).count() == 0


# ── Withdraw ──────────────────────────────────────────────────────────────────

WITHDRAWN = {'withdrawn': True, 'accountLoggedOut': False}
WITHDRAWN_IN_USE = {'withdrawn': True, 'accountLoggedOut': True}


def _join(app, conversation, code, pseudonym):
    """Join with *code* and take part under *pseudonym*; returns (browser, account id)."""
    browser = app.test_client()
    response = browser.post(
        f'/api/v1/conversations/{conversation.slug}/access-code', json={'code': code})
    assert response.status_code == 200, response.get_json()
    voucher = VoucherCode.query.filter_by(
        code_hmac=voucher_code_hmac(code, conversation.id)).one()
    db.session.add(Participation(**CONSENTED, participant_id=voucher.participant_id,
                                 conversation_id=conversation.id, pseudonym=pseudonym))
    db.session.commit()
    return browser, voucher.participant_id


def _withdraw_code(client, conversation, code):
    return client.post(_url(conversation, 'access-code-withdrawals'), json={'code': code})


def _withdraw_batch(client, conversation, batch_id):
    return client.post(_url(conversation, f'access-code-batches/{batch_id}/withdrawal'))


def _withdraw_participant(client, conversation, participant_id):
    return client.post(_url(conversation, f'participants/{participant_id}/access-withdrawal'))


def _status(code, conversation):
    return VoucherCode.query.filter_by(
        code_hmac=voucher_code_hmac(code, conversation.id)).one().status


def _entry_answer(app, conversation, code):
    response = app.test_client().post(
        f'/api/v1/conversations/{conversation.slug}/access-code', json={'code': code})
    return response.status_code, (response.get_json().get('error') or {}).get('code')


def _roster(client, conversation):
    return client.get(_url(conversation, 'participants')).get_json()['data']['participants']


def test_withdrawing_a_batch_touches_only_codes_nobody_joined_with(app, room):
    batch = _batch(room, CODES[:3])
    other = _batch(room, [CODES[3]], label='Other batch')
    browser, _account = _join(app, room, CODES[0], 'quiet-otter')
    organizer = _staff(app, room, 'organizer')

    response = _withdraw_batch(organizer, room, batch.id)

    assert response.status_code == 200
    assert response.headers['Cache-Control'] == 'no-store'
    data = response.get_json()['data']
    assert (data['batchId'], data['withdrawn']) == (batch.id, 2)
    assert {row['label']: row['counts'] for row in data['batches']} == {
        'Workshop': {'unused': 0, 'redeemed': 1, 'withdrawn': 2},
        'Other batch': {'unused': 1, 'redeemed': 0, 'withdrawn': 0},
    }
    assert [_status(code, room) for code in CODES] == [
        'redeemed', 'revoked', 'revoked', 'unused']
    assert other.id != batch.id
    # A withdrawn code is answered like a wrong one; the code in use still works.
    assert _entry_answer(app, room, CODES[1]) == _entry_answer(app, room, 'ZZ99YY88XX77') == (
        403, 'access_code_invalid')
    assert browser.get(f'/api/v1/conversations/{room.slug}/workspace').status_code == 200
    event = AuditEvent.query.filter_by(operation='access_code.withdraw_batch').one()
    assert (event.target_type, event.target_id, event.detail) == (
        'voucher_batch', str(batch.id), {'count': 2})
    # Again: nothing left to withdraw, and no second audit row.
    assert _withdraw_batch(organizer, room, batch.id).get_json()['data']['withdrawn'] == 0
    assert AuditEvent.query.filter_by(operation='access_code.withdraw_batch').count() == 1


def test_a_batch_of_another_consultation_answers_404_and_stays_as_it_is(app, room, conversation):
    """The batch id is checked against the consultation in the address."""
    theirs = _batch(conversation, CODES[:2], label='Theirs')
    organizer = _staff(app, room, 'organizer')

    response = _withdraw_batch(organizer, room, theirs.id)
    missing = _withdraw_batch(organizer, room, 999)

    assert (response.status_code, missing.status_code) == (404, 404)
    assert response.get_json() == missing.get_json()
    assert [_status(code, conversation) for code in CODES[:2]] == ['unused', 'unused']
    assert AuditEvent.query.count() == 0


def test_a_typed_code_is_answered_alike_whether_unknown_withdrawn_or_valid(app, room):
    _batch(room, CODES[:2])
    organizer = _staff(app, room, 'organizer')
    _withdraw_code(organizer, room, CODES[1])  # withdrawn before

    answers = {
        'valid until now': _withdraw_code(organizer, room, f' {CODES[0][:4]}-{CODES[0][4:]} '.lower()),
        'withdrawn before': _withdraw_code(organizer, room, CODES[1]),
        'never existed': _withdraw_code(organizer, room, 'ZZ99YY88XX77'),
        'too long to be a code': _withdraw_code(organizer, room, 'A' * 80),
    }

    for name, response in answers.items():
        assert (response.status_code, response.get_json()) == (200, {'data': WITHDRAWN}), name
        assert response.headers['Cache-Control'] == 'no-store'
        assert not _holds_a_code(response, room)
    assert len({response.get_data() for response in answers.values()}) == 1
    assert [_status(code, room) for code in CODES[:2]] == ['revoked', 'revoked']
    assert _entry_answer(app, room, CODES[0]) == (403, 'access_code_invalid')


def test_a_typed_code_in_use_logs_its_account_out_and_never_names_it(app, room):
    _batch(room, CODES[:2])
    browser, account = _join(app, room, CODES[0], 'quiet-otter')
    organizer = _staff(app, room, 'organizer')
    assert browser.get(f'/api/v1/conversations/{room.slug}/workspace').status_code == 200

    response = _withdraw_code(organizer, room, CODES[0])

    assert (response.status_code, response.get_json()) == (200, {'data': WITHDRAWN_IN_USE})
    text = response.get_data(as_text=True)
    assert 'quiet-otter' not in text and str(account) not in text
    # The account is refused and logged out on its next request; its participation stays.
    refused = browser.get(f'/api/v1/conversations/{room.slug}/explore')
    assert refused.status_code == 403
    assert refused.get_json()['error']['details']['reason'] == 'access-voucher-revoked'
    assert browser.get('/api/v1/session').get_json()['data']['state'] == 'anonymous'
    assert Participation.query.filter_by(participant_id=account).one().pseudonym == 'quiet-otter'
    # The same answer every time for a code somebody joined with.
    assert _withdraw_code(organizer, room, CODES[0]).get_json() == {'data': WITHDRAWN_IN_USE}
    event = AuditEvent.query.filter_by(operation='access_code.withdraw_code').one()
    assert (event.target_type, event.target_id, event.detail) == (None, None, {'in_use': True})


@pytest.mark.parametrize('body', [
    pytest.param({}, id='nothing'),
    pytest.param({'code': ''}, id='empty'),
    pytest.param({'code': 'AB-1 2'}, id='shorter-than-any-code'),
    pytest.param({'code': 12345678}, id='not-text'),
    pytest.param({'code': 'A' * 2049}, id='too-long'),
    pytest.param({'code': CODES[0], 'participantId': 1}, id='extra-field'),
])
def test_what_cannot_be_a_code_is_refused_without_repeating_it(app, room, body):
    _batch(room, CODES[:1])

    response = _staff(app, room, 'organizer').post(
        _url(room, 'access-code-withdrawals'), json=body)

    assert response.status_code == 400
    assert not _holds_a_code(response, room)
    assert _status(CODES[0], room) == 'unused'


def test_withdrawing_access_by_pseudonym_never_says_anything_about_the_code(app, room):
    batch = _batch(room, CODES[:2], label='Workshop Utrecht')
    browser, account = _join(app, room, CODES[0], 'quiet-otter')
    organizer = _staff(app, room, 'organizer')

    response = _withdraw_participant(organizer, room, account)

    assert response.status_code == 200
    assert response.headers['Cache-Control'] == 'no-store'
    assert response.get_json() == {'data': {'participantId': account, 'withdrawn': True}}
    text = response.get_data(as_text=True)
    assert not _holds_a_code(response, room)
    assert 'Workshop' not in text and f'"batchId": {batch.id}' not in text
    assert _status(CODES[0], room) == 'revoked'
    refused = browser.get(f'/api/v1/conversations/{room.slug}/explore')
    assert refused.get_json()['error']['details']['reason'] == 'access-voucher-revoked'
    # Again, the same answer: it does not tell a valid code from a withdrawn one.
    assert _withdraw_participant(organizer, room, account).get_data() == response.get_data()
    event = AuditEvent.query.filter_by(operation='access_code.withdraw_participant').one()
    assert (event.target_type, event.target_id, event.detail) == ('participant', str(account), {})


def test_the_two_withdraw_screens_do_not_link_a_code_to_a_pseudonym(app, room):
    """Both directions (owner, 2026-12-10). Whatever is withdrawn on one screen, the
    other screen answers exactly as it would have without it, and neither read (the
    participants, the batch counts) changes with a withdrawal of an account's code."""
    _batch(room, CODES[:3], label='Workshop Utrecht')
    _join(app, room, CODES[0], 'quiet-otter')
    _join(app, room, CODES[1], 'brisk-heron')
    organizer = _staff(app, room, 'organizer')
    accounts = {row['pseudonym']: row['participantId'] for row in _roster(organizer, room)}
    roster_before = organizer.get(_url(room, 'participants')).get_data()
    counts_before = organizer.get(_url(room)).get_data()
    audit = _url(room, 'audit')
    log_before = organizer.get(audit).get_json()['data']
    access_before = organizer.get(audit + '?category=access').get_json()['data']

    # Direction 1: a code is withdrawn by typing it. Nothing about any participant moves,
    # and withdrawing by pseudonym answers the same for its account as for the other one.
    by_code = _withdraw_code(organizer, room, CODES[0])
    assert organizer.get(_url(room, 'participants')).get_data() == roster_before
    assert organizer.get(_url(room)).get_data() == counts_before
    its_account = _withdraw_participant(organizer, room, accounts['quiet-otter'])
    assert its_account.get_json()['data'] == {
        'participantId': accounts['quiet-otter'], 'withdrawn': True}

    # Direction 2: access is withdrawn by pseudonym. No count of any batch moves, and
    # typing that account's code answers as typing the first one did.
    other_account = _withdraw_participant(organizer, room, accounts['brisk-heron'])
    assert set(other_account.get_json()['data']) == set(its_account.get_json()['data'])
    assert organizer.get(_url(room, 'participants')).get_data() == roster_before
    assert organizer.get(_url(room)).get_data() == counts_before
    assert _withdraw_code(organizer, room, CODES[1]).get_data() == by_code.get_data()

    # The internal audit records only successful changes, so even the presence
    # or absence of a log entry could link the two screens. No rows, filters or
    # CSV download should distinguish which withdrawal changed the account.
    assert organizer.get(audit).get_json()['data'] == log_before
    assert organizer.get(audit + '?category=access').get_json()['data'] == access_before

    # Neither screen's answers hold what the other one knows.
    for row in _roster(organizer, room):
        assert set(row) == {'participantId', 'username', 'pseudonym', 'statementProgress',
                            'informedProgress', 'arguments', 'lastEngagementAt', 'canWithdrawAccess', 'access'}
    for response in (by_code, organizer.get(_url(room))):
        text = response.get_data(as_text=True)
        assert 'quiet-otter' not in text and 'brisk-heron' not in text
    for response in (its_account, other_account, organizer.get(_url(room, 'participants'))):
        assert not _holds_a_code(response, room)
        assert 'Workshop' not in response.get_data(as_text=True)


def test_the_roster_offers_withdrawing_access_to_organizers_for_code_accounts_only(
        app, room, participant):
    _batch(room, CODES[:1])
    _join(app, room, CODES[0], 'quiet-otter')
    db.session.add(Participation(**CONSENTED, participant_id=participant.id,
                                 conversation_id=room.id, pseudonym='wiki-person'))
    db.session.commit()

    def offered(role):
        return {row['pseudonym']: row['canWithdrawAccess']
                for row in _roster(_staff(app, room, role), room)}

    assert offered('organizer') == {'quiet-otter': True, 'wiki-person': False}
    assert offered('site admin') == {'quiet-otter': True, 'wiki-person': False}
    assert offered('moderator') == {'quiet-otter': False, 'wiki-person': False}


def test_withdrawing_access_is_for_code_accounts_of_this_consultation(
        app, room, conversation, participant):
    _batch(room, CODES[:1])
    _batch(conversation, CODES[1:2])
    conversation.gated, conversation.gating_type = True, 'voucher'
    db.session.add(Participation(**CONSENTED, participant_id=participant.id,
                                 conversation_id=room.id, pseudonym='wiki-person'))
    db.session.commit()
    _, elsewhere = _join(app, conversation, CODES[1], 'far-away')
    organizer = _staff(app, room, 'organizer')

    wikimedia = _withdraw_participant(organizer, room, participant.id)
    other_consultation = _withdraw_participant(organizer, room, elsewhere)
    nobody = _withdraw_participant(organizer, room, 999)

    assert (wikimedia.status_code, wikimedia.get_json()['error']['code']) == (
        409, 'not_a_code_account')
    assert (other_consultation.status_code, nobody.status_code) == (404, 404)
    assert _status(CODES[1], conversation) == 'redeemed'
    assert AuditEvent.query.count() == 0


@pytest.mark.parametrize('withdraw', [
    pytest.param(lambda c, room, ids: _withdraw_batch(c, room, ids['batch']), id='batch'),
    pytest.param(lambda c, room, ids: _withdraw_code(c, room, CODES[1]), id='code'),
    pytest.param(lambda c, room, ids: _withdraw_participant(c, room, ids['account']),
                 id='participant'),
])
def test_withdrawing_is_for_organizers_and_site_admins(app, room, conversation, client, withdraw):
    batch = _batch(room, CODES[:2])
    _, account = _join(app, room, CODES[0], 'quiet-otter')
    ids = {'batch': batch.id, 'account': account}
    callers = {
        'signed out': (client, 401),
        'no role': (_staff(app, room, 'no role'), 403),
        'moderator': (_staff(app, room, 'moderator'), 403),
        'organizer elsewhere': (_staff(app, conversation, 'organizer'), 403),
        'the code account itself': (None, 403),
    }
    code_account = app.test_client()
    with code_account.session_transaction() as sess:
        sess['xid'] = db.session.get(Participant, account).xid
    callers['the code account itself'] = (code_account, 403)

    answers = {name: withdraw(caller, room, ids).status_code
               for name, (caller, _expected) in callers.items()}

    assert answers == {name: expected for name, (_caller, expected) in callers.items()}
    assert [_status(code, room) for code in CODES[:2]] == ['redeemed', 'unused']
    assert withdraw(_staff(app, room, 'site admin'), room, ids).status_code == 200


def test_openapi_documents_the_batch_counts(client):
    spec = client.get('/api/v1/openapi.json').get_json()
    path = spec['paths']['/admin/conversations/{conversationId}/access-code-batches']

    assert path['get']['operationId'] == 'getAdminConversationAccessCodeBatches'
    batch = spec['components']['schemas']['AdminAccessCodeBatch']
    assert set(batch['properties']) == {'id', 'label', 'createdAt', 'counts'}
    assert batch['additionalProperties'] is False
