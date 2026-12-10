"""Access codes in the admin console (#544): batches, counts, generate, import, withdraw.

Synthetic codes only. What must hold everywhere in this file: a code is returned once,
when it is made, and by nothing else; a batch id only works on its own consultation;
organizers and site admins write, moderators read the counts.

That no code reaches a log, a table row or a stored session is checked in
tests/test_codes_out_of_logs.py.
"""
import pytest
from flask import g

from db import (AdminRole, AuditEvent, Conversation, Participant, VoucherBatch, VoucherCode,
                db)
from services.vouchers import BATCH_MAX_CODES, import_voucher_codes, voucher_code_hmac
from tests.conftest import _xid, login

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
        room.id, 'voucher_batch', str(data['batchId']), {'count': 2})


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
    assert AuditEvent.query.filter_by(operation='access_code.import').count() == 0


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
    monkeypatch.setattr('services.vouchers.lookup_voucher', lambda code, conversation_id: None)

    response = _import(_staff(app, room, 'organizer'), room, [CODES[0], CODES[1]])

    assert response.status_code == 503
    assert response.get_json()['error']['code'] == 'save_failed'
    assert [batch.label for batch in VoucherBatch.query.all()] == ['Earlier']
    assert VoucherCode.query.count() == 1


def test_openapi_documents_the_batch_counts(client):
    spec = client.get('/api/v1/openapi.json').get_json()
    path = spec['paths']['/admin/conversations/{conversationId}/access-code-batches']

    assert path['get']['operationId'] == 'getAdminConversationAccessCodeBatches'
    batch = spec['components']['schemas']['AdminAccessCodeBatch']
    assert set(batch['properties']) == {'id', 'label', 'createdAt', 'counts'}
    assert batch['additionalProperties'] is False
