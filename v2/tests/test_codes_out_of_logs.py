"""An access code never reaches a log or a store we control (#663).

A code arrives in a link (/c/<slug>/v?v=<code> or /c/<slug>?v=<code>) or in the
form on the code page. Either way the code page sends it in the JSON body of
POST /api/v1/conversations/<slug>/access-code; opening a link only serves the
page. Whatever the answer is (signed in, wrong code, throttled, a server error),
the code must be in no log record of any logger at any level, in nothing written
to stdout or stderr, in no row of any table (audit rows included), and in no
stored session.

The rule holds for every route that takes a code, not for one page. To cover a
new route, add one line to CODE_ROUTES.

The admin console has routes of its own that take or return codes (#544). They need
an organizer, so they have their own list, ADMIN_CODE_ROUTES, and their own
scenarios, further down. A new console route that takes or returns a code gets a
line there.

The last tests read v2/ops/uwsgi.ini: uWSGI writes its own request log, outside
the app, and that log must not hold the query string either.
"""
import configparser
import logging
import re
import sys
import traceback
from pathlib import Path

import pytest
from flask import g

from app import _VOUCHER_SESSION_FAILURE_LIMIT, limiter
from db import AdminRole, Conversation, Participant, VoucherBatch, VoucherCode, db
from logging_setup import RedactingJsonFormatter, RedactingTextFormatter
from services.vouchers import import_voucher_codes
from tests.conftest import _xid, login
from tests.test_api_rate_limits import limited_app  # noqa: F401  (fixture)

# Synthetic codes. CODE is imported into the test consultation; WRONG is not.
CODE = 'K7Q2M9X4TBCD'
WRONG = 'ZZ99YY88XX77'
SLUG = 'room'
SESSION_BUDGET = int(_VOUCHER_SESSION_FAILURE_LIMIT.split()[0])

# Every way a code can reach the app: (client, slug, code) -> the final response.
# A new route that takes a code MUST get a line here; it is then held to every
# scenario below. A route that works differently (a code in a JSON body, say)
# brings its own request function: only the three arguments and the returned
# response are fixed.
def _enter(c, slug, code, **more):
    """What the code page does with a code: the JSON body of the entry API."""
    return c.post(f'/api/v1/conversations/{slug}/access-code', json={'code': code, **more})


def _open_link(c, address, slug, code):
    """A link: the address is opened, then the page it serves sends the code."""
    c.get(address, follow_redirects=True)
    return _enter(c, slug, code, linked=True)


CODE_ROUTES = [
    pytest.param(lambda c, slug, code: _open_link(c, f'/c/{slug}/v?v={code}', slug, code),
                 id='entry-link'),
    pytest.param(lambda c, slug, code: _open_link(c, f'/c/{slug}?v={code}', slug, code),
                 id='conversation-link'),
    pytest.param(_enter, id='entry-api'),
]


# ── Helpers ───────────────────────────────────────────────────────────────────

def _record_text(record: logging.LogRecord) -> str:
    """Everything a handler could write for *record*: the message template, its
    arguments, the formatted message, every extra field, and the traceback."""
    parts = [repr(vars(record))]
    try:
        parts.append(record.getMessage())
    except Exception:  # a record whose arguments do not fit its template
        pass
    if record.exc_info and record.exc_info[0] is not None:
        parts.append(''.join(traceback.format_exception(*record.exc_info)))
    return '\n'.join(parts)


def _records_holding(records, code: str) -> list[str]:
    needle = code.lower()
    return [text for text in map(_record_text, records) if needle in text.lower()]


def _rows_holding(code: str) -> list[str]:
    """Rows of any table that hold *code*, as 'table: row'. Audit rows are rows of
    one of these tables."""
    needle = code.lower()
    found = []
    for table in db.metadata.sorted_tables:
        for row in db.session.execute(table.select()):
            if needle in repr(tuple(row)).lower():
                found.append(f'{table.name}: {tuple(row)!r}')
    return found


def _session_files(session_dir: Path) -> list[bytes]:
    return [f.read_bytes() for f in session_dir.rglob('*') if f.is_file()]


def _sessions_holding(session_dir: Path, code: str) -> list[str]:
    """Stored sessions that hold *code*.

    The test app keeps sessions in files; production keeps them in the `sessions`
    table. Both store what the same session interface saved, so the files show
    what a session row would hold.
    """
    needle = code.lower().encode()
    return [f'session: {data!r}' for data in _session_files(session_dir)
            if needle in data.lower()]


class Recorded:
    """Everything the app wrote while a test ran, and where to look for a code."""

    def __init__(self, records, session_dir, capfd):
        self.records = records
        self._session_dir = session_dir
        self._capfd = capfd
        self._printed = ''

    def holding(self, code: str) -> list[str]:
        """Every place that holds *code*; empty when it was not recorded."""
        out, err = self._capfd.readouterr()
        self._printed += out + err  # kept: a test may ask about a second code
        found = _records_holding(self.records, code)
        if code.lower() in self._printed.lower():
            found.append(f'stdout/stderr: {self._printed!r}')
        return found + _rows_holding(code) + _sessions_holding(self._session_dir, code)

    def assert_not_recorded(self, code: str) -> None:
        assert any(getattr(r, 'http_path', None) for r in self.records), \
            'no request line was captured, so the check would prove nothing'
        assert self.holding(code) == []


@pytest.fixture
def every_log_record():
    """Each record any logger handles, at every level, while the test runs.

    pytest's caplog only sees records that reach the root logger at the levels the
    loggers are set to. This opens every logger to DEBUG and taps Logger.handle, so
    a logger that does not propagate, or one normally kept at WARNING, is seen too.
    """
    records: list[logging.LogRecord] = []
    loggers = [logging.getLogger()] + [
        lg for lg in logging.Logger.manager.loggerDict.values()
        if isinstance(lg, logging.Logger)
    ]
    levels = [(lg, lg.level) for lg in loggers]
    original = logging.Logger.handle

    def tap(self, record):
        records.append(record)
        return original(self, record)

    logging.Logger.handle = tap
    for lg in loggers:
        lg.setLevel(logging.DEBUG)
    try:
        yield records
    finally:
        logging.Logger.handle = original
        for lg, level in levels:
            lg.setLevel(level)


@pytest.fixture
def recorded(every_log_record, tmp_path, capfd):
    """Log records, output that bypasses logging (print, sys.stderr), table rows and
    stored sessions. limited_app keeps its sessions under tmp_path/sessions."""
    return Recorded(every_log_record, tmp_path / 'sessions', capfd)


@pytest.fixture
def slug(limited_app):  # noqa: F811
    """A consultation behind access codes, with CODE imported and unused."""
    limiter.reset()
    conv = Conversation(slug=SLUG, polis_id=f'{SLUG}123456', title='Process room',
                        active=True, gated=True, gating_type='voucher')
    db.session.add(conv)
    db.session.flush()
    batch = VoucherBatch(conversation_id=conv.id)
    db.session.add(batch)
    import_voucher_codes(batch, [CODE])
    db.session.commit()
    return conv.slug


# ── Every route, every answer ─────────────────────────────────────────────────

@pytest.mark.parametrize('send', CODE_ROUTES)
def test_a_code_that_signs_in_is_not_recorded(limited_app, slug, recorded, send):  # noqa: F811
    send(limited_app.test_client(), slug, CODE)

    assert VoucherCode.query.filter_by(status='redeemed').count() == 1  # it was used
    recorded.assert_not_recorded(CODE)


@pytest.mark.parametrize('send', CODE_ROUTES)
def test_a_wrong_code_is_not_recorded(limited_app, slug, recorded, send):  # noqa: F811
    send(limited_app.test_client(), slug, WRONG)

    assert VoucherCode.query.filter_by(status='redeemed').count() == 0
    recorded.assert_not_recorded(WRONG)


@pytest.mark.parametrize('send', CODE_ROUTES)
def test_a_throttled_code_is_not_recorded(limited_app, slug, recorded, send):  # noqa: F811
    client = limited_app.test_client()
    for _ in range(SESSION_BUDGET):
        send(client, slug, WRONG)

    throttled = send(client, slug, CODE)

    assert throttled.status_code == 429
    recorded.assert_not_recorded(CODE)
    recorded.assert_not_recorded(WRONG)


@pytest.mark.parametrize('send', CODE_ROUTES)
def test_a_code_for_an_unknown_consultation_is_not_recorded(
        limited_app, slug, recorded, send):  # noqa: F811
    send(limited_app.test_client(), 'no-such-consultation', CODE)

    recorded.assert_not_recorded(CODE)


@pytest.mark.parametrize('send', CODE_ROUTES)
def test_a_server_error_does_not_record_the_code(
        limited_app, slug, recorded, monkeypatch, send):  # noqa: F811
    """Every view fails, so the request ends in Flask's own exception log and the
    500 handler. Neither may carry the address with its query string."""
    def boom(**_view_args):
        raise RuntimeError('induced failure')

    limited_app.config['PROPAGATE_EXCEPTIONS'] = False  # log and answer 500, as in production
    for endpoint in list(limited_app.view_functions):
        monkeypatch.setitem(limited_app.view_functions, endpoint, boom)

    response = send(limited_app.test_client(), slug, CODE)

    assert response.status_code == 500
    assert any(r.exc_info for r in recorded.records)  # the traceback was logged
    recorded.assert_not_recorded(CODE)


# ── The admin console's code routes (#544) ────────────────────────────────────
# Each entry: (client, conversation id, code) -> the response. `limit` is the route's
# own rate limit per minute, for the throttled scenario.

NEW = 'P4R8S2T6VWXY'  # a synthetic code that is not in the consultation yet


def _admin_url(conversation_id, tail):
    return f'/api/v1/admin/conversations/{conversation_id}/{tail}'


def _import_codes(c, conversation_id, code):
    return c.post(_admin_url(conversation_id, 'access-code-imports'),
                  json={'label': 'Own codes', 'codes': [code]})


def _withdraw_typed_code(c, conversation_id, code):
    return c.post(_admin_url(conversation_id, 'access-code-withdrawals'), json={'code': code})


ADMIN_CODE_ROUTES = [
    pytest.param(_import_codes, 5, id='import'),
    pytest.param(_withdraw_typed_code, 10, id='withdraw-typed-code'),
]


@pytest.fixture
def room(slug):
    return Conversation.query.filter_by(slug=slug).one()


def _staff_client(app, room, role):
    """A browser logged in with *role* on the consultation (None: no role)."""
    uid = 7000 + Participant.query.count()
    person = Participant(mw_user_id=uid, mw_username=f'staff-{uid}', xid=_xid(uid))
    db.session.add(person)
    db.session.commit()
    if role:
        db.session.add(AdminRole(participant_id=person.id, conversation_id=room.id, role=role))
        db.session.commit()
    client = app.test_client()
    login(client, person.mw_username)
    return client


@pytest.mark.parametrize('send, limit', ADMIN_CODE_ROUTES)
def test_a_code_an_organizer_sends_is_not_recorded(limited_app, room, recorded, send, limit):  # noqa: F811
    response = send(_staff_client(limited_app, room, 'organizer'), room.id, NEW)

    assert response.status_code == 200
    recorded.assert_not_recorded(NEW)


@pytest.mark.parametrize('send, limit', ADMIN_CODE_ROUTES)
@pytest.mark.parametrize('role, status', [
    pytest.param(False, 401, id='signed-out'),
    pytest.param(None, 403, id='no-role'),
    pytest.param('moderator', 403, id='moderator'),
])
def test_a_code_sent_by_someone_who_may_not_is_not_recorded(
        limited_app, room, recorded, send, limit, role, status):  # noqa: F811
    client = (limited_app.test_client() if role is False
              else _staff_client(limited_app, room, role))

    response = send(client, room.id, CODE)

    assert response.status_code == status
    recorded.assert_not_recorded(CODE)


@pytest.mark.parametrize('send, limit', ADMIN_CODE_ROUTES)
def test_a_code_sent_to_an_unknown_consultation_is_not_recorded(
        limited_app, room, recorded, send, limit):  # noqa: F811
    response = send(_staff_client(limited_app, room, 'organizer'), 999, CODE)

    assert response.status_code == 404
    recorded.assert_not_recorded(CODE)


@pytest.mark.parametrize('send, limit', ADMIN_CODE_ROUTES)
def test_a_throttled_admin_request_does_not_record_the_code(
        limited_app, room, recorded, send, limit):  # noqa: F811
    client = _staff_client(limited_app, room, 'organizer')
    for _ in range(limit):
        send(client, room.id, WRONG)

    throttled = send(client, room.id, CODE)

    assert throttled.status_code == 429
    recorded.assert_not_recorded(CODE)
    recorded.assert_not_recorded(WRONG)


@pytest.mark.parametrize('send, limit', ADMIN_CODE_ROUTES)
def test_a_server_error_on_an_admin_route_does_not_record_the_code(
        limited_app, room, recorded, monkeypatch, send, limit):  # noqa: F811
    def boom(**_view_args):
        raise RuntimeError('induced failure')

    client = _staff_client(limited_app, room, 'organizer')
    limited_app.config['PROPAGATE_EXCEPTIONS'] = False
    for endpoint in list(limited_app.view_functions):
        monkeypatch.setitem(limited_app.view_functions, endpoint, boom)

    response = send(client, room.id, CODE)

    assert response.status_code == 500
    assert any(r.exc_info for r in recorded.records)
    recorded.assert_not_recorded(CODE)


def test_a_failed_save_of_an_import_does_not_record_the_codes(
        limited_app, room, recorded, monkeypatch):  # noqa: F811
    """Two imports of one code at the same moment: the database refuses the second
    with an error that names the statement and its parameters. The parameters are
    HMACs, and neither the answer nor a log line may hold the code."""
    monkeypatch.setattr('services.vouchers._existing_hmacs', lambda hmacs, conversation_id: set())

    response = _import_codes(_staff_client(limited_app, room, 'organizer'), room.id, CODE)

    assert response.status_code == 503
    assert CODE.lower() not in response.get_data(as_text=True).lower()
    recorded.assert_not_recorded(CODE)


@pytest.mark.parametrize('in_use', [False, True], ids=['unused', 'in-use'])
def test_a_withdrawn_code_is_not_recorded(limited_app, room, recorded, in_use):  # noqa: F811
    """CODE exists. Withdrawn by typing it, unused or after somebody joined with it,
    it is in no log record, no table row (the audit row included) and no session."""
    if in_use:
        assert _enter(limited_app.test_client(), room.slug, CODE).status_code == 200
        g.pop('participant', None)  # the test's app context outlives that request

    response = _withdraw_typed_code(_staff_client(limited_app, room, 'organizer'), room.id, CODE)

    assert response.get_json() == {'data': {'withdrawn': True, 'accountLoggedOut': in_use}}
    assert VoucherCode.query.one().status == 'revoked'
    recorded.assert_not_recorded(CODE)


@pytest.mark.parametrize('body', [
    pytest.param({'code': CODE, CODE: True}, id='extra-field'),
    pytest.param({'code': [CODE]}, id='not-text'),
    pytest.param({'kode': CODE}, id='wrong-name'),
])
def test_a_malformed_withdrawal_is_refused_without_recording_or_repeating_it(
        limited_app, room, recorded, body):  # noqa: F811
    response = _staff_client(limited_app, room, 'organizer').post(
        _admin_url(room.id, 'access-code-withdrawals'), json=body)

    assert response.status_code == 400
    assert CODE.lower() not in response.get_data(as_text=True).lower()
    assert VoucherCode.query.one().status == 'unused'
    recorded.assert_not_recorded(CODE)


# Generating returns codes instead of taking one, so it has its own scenarios. The
# codes are fixed here, so that a request that fails after making them can be checked.

MADE = ['G4H8J2K6MNPQ', 'R3S7T9V5WXYZ']


@pytest.fixture
def made(monkeypatch):
    """The codes the next generate request makes."""
    fresh = iter(MADE)
    monkeypatch.setattr('services.vouchers.generate_voucher_code', lambda: next(fresh))
    return MADE


def _generate_codes(c, conversation_id, count=len(MADE)):
    return c.post(_admin_url(conversation_id, 'access-code-batches'),
                  json={'label': 'Workshop', 'count': count})


def test_generated_codes_are_in_the_answer_and_recorded_nowhere(
        limited_app, room, recorded, made):  # noqa: F811
    response = _generate_codes(_staff_client(limited_app, room, 'organizer'), room.id)

    assert response.status_code == 201
    assert response.get_json()['data']['codes'] == made
    assert VoucherCode.query.count() == 1 + len(made)  # saved, as HMACs
    for code in made:
        recorded.assert_not_recorded(code)


def test_a_generated_code_that_is_then_used_is_not_recorded(
        limited_app, room, recorded, made):  # noqa: F811
    _generate_codes(_staff_client(limited_app, room, 'organizer'), room.id)

    g.pop('participant', None)  # the test's app context outlives the organizer's request
    entered = _enter(limited_app.test_client(), room.slug, made[0])

    assert entered.status_code == 200
    for code in made:
        recorded.assert_not_recorded(code)


def _boom(*_args, **_kwargs):
    raise RuntimeError('induced failure')


def test_a_failure_before_the_codes_are_saved_does_not_record_them(
        limited_app, room, recorded, made, monkeypatch):  # noqa: F811
    """The answer is put together before the commit. When that fails the codes were
    made in memory and none is saved: the traceback and the 500 hold none."""
    limited_app.config['PROPAGATE_EXCEPTIONS'] = False
    monkeypatch.setattr('app.batch_summaries', _boom)

    response = _generate_codes(_staff_client(limited_app, room, 'organizer'), room.id)

    assert response.status_code == 500
    db.session.rollback()
    assert VoucherCode.query.count() == 1
    assert any(r.exc_info for r in recorded.records)
    for code in made:
        assert code.lower() not in response.get_data(as_text=True).lower()
        recorded.assert_not_recorded(code)


def test_a_failed_audit_row_does_not_record_the_saved_codes(
        limited_app, room, recorded, made, monkeypatch):  # noqa: F811
    """The codes are saved and the audit row fails: the answer still has the codes,
    and the logged traceback holds none."""
    monkeypatch.setattr('app.record_audit', _boom)

    response = _generate_codes(_staff_client(limited_app, room, 'organizer'), room.id)

    assert response.status_code == 201
    assert response.get_json()['data']['codes'] == made
    assert VoucherCode.query.count() == 1 + len(made)
    assert any(r.exc_info for r in recorded.records)
    for code in made:
        recorded.assert_not_recorded(code)


def test_a_failed_save_of_generated_codes_does_not_record_them(
        limited_app, room, recorded, monkeypatch):  # noqa: F811
    """A made code that exists already (CODE) is refused by the unique HMAC."""
    monkeypatch.setattr('services.vouchers.generate_voucher_code', lambda: CODE)

    response = _generate_codes(_staff_client(limited_app, room, 'organizer'), room.id, 1)

    assert response.status_code == 503
    assert VoucherCode.query.count() == 1
    recorded.assert_not_recorded(CODE)


@pytest.mark.parametrize('body', [
    pytest.param({'label': 'Own codes', 'codes': NEW}, id='codes-not-a-list'),
    pytest.param({'label': '', 'codes': [NEW]}, id='no-label'),
    pytest.param({'label': 'Own codes', 'codes': [NEW], NEW: NEW}, id='extra-field'),
])
def test_a_malformed_import_is_refused_without_recording_or_repeating_it(
        limited_app, room, recorded, body):  # noqa: F811
    response = _staff_client(limited_app, room, 'organizer').post(
        _admin_url(room.id, 'access-code-imports'), json=body)

    assert response.status_code == 400
    assert NEW.lower() not in response.get_data(as_text=True).lower()
    recorded.assert_not_recorded(NEW)


def test_what_an_import_leaves_out_is_not_recorded(limited_app, room, recorded):  # noqa: F811
    """A duplicate may be a live code: it is counted, never listed. A line that is
    not a code is listed in the answer, and still reaches no log or table."""
    not_a_code = 'QX-77.ZK/91'

    response = _staff_client(limited_app, room, 'organizer').post(
        _admin_url(room.id, 'access-code-imports'),
        json={'label': 'Own codes', 'codes': [CODE, not_a_code, NEW]})

    outcome = response.get_json()['data']['outcome']
    assert (outcome['added'], outcome['duplicates'], len(outcome['rejected'])) == (1, 1, 1)
    assert CODE.lower() not in response.get_data(as_text=True).lower()
    recorded.assert_not_recorded(CODE)
    recorded.assert_not_recorded(NEW)
    recorded.assert_not_recorded(outcome['rejected'][0])


# ── A code inside ?next= of the login link ────────────────────────────────────

@pytest.mark.parametrize('next_value', [
    pytest.param(f'/c/{SLUG}/v?v={CODE}', id='plain'),
    pytest.param(f'%2Fc%2F{SLUG}%2Fv%3Fv%3D{CODE}', id='percent-encoded'),
    pytest.param(f'/c/{SLUG}/v?uselang=en%26v%3D{CODE}', id='second-parameter'),
])
def test_a_code_in_a_login_next_is_not_kept(limited_app, slug, recorded, tmp_path, next_value):  # noqa: F811
    """/login keeps ?next= in the session until the Wikimedia login is done. A code
    link given as next is kept without its code, so no session row holds it."""
    limited_app.config['OAUTH_CLIENT_ID'] = 'test-client'
    limited_app.config['OAUTH_REDIRECT_URI'] = 'https://proto.example/oauth-callback'
    client = limited_app.test_client()

    response = client.get(f'/login?next={next_value}')

    assert response.status_code == 302
    with client.session_transaction() as kept:
        assert kept['next'].split('?')[0] == f'/c/{SLUG}/v'  # the page itself is kept
    assert CODE not in response.headers['Location']
    recorded.assert_not_recorded(CODE)


# ── The check itself ──────────────────────────────────────────────────────────

def _record(msg, args=(), exc_info=None, **extra):
    record = logging.LogRecord('probe', logging.INFO, __file__, 1, msg, args, exc_info)
    vars(record).update(extra)
    return record


def _raised(message):
    try:
        raise RuntimeError(message)
    except RuntimeError as exc:
        return (type(exc), exc, exc.__traceback__)


@pytest.mark.parametrize('record', [
    pytest.param(_record(f'GET /c/room/v?v={CODE}'), id='message'),
    pytest.param(_record('GET %s', (f'/c/room/v?v={CODE}',)), id='argument'),
    pytest.param(_record('GET /c/room/v', http_query=f'v={CODE.lower()}'), id='extra-field'),
    pytest.param(_record('failed', exc_info=_raised(f'no code {CODE}')), id='traceback'),
])
def test_the_check_finds_a_code_wherever_a_record_can_hold_it(record):
    assert _records_holding([record], CODE)


def test_every_log_record_sees_a_quiet_logger_that_does_not_propagate(every_log_record):
    quiet = logging.getLogger('test_codes_out_of_logs.quiet')
    quiet.propagate = False
    quiet.debug('probe %s', CODE)
    assert _records_holding(every_log_record, CODE)


@pytest.mark.parametrize('write', [
    pytest.param(lambda: print(f'attempt {CODE}'), id='stdout'),
    pytest.param(lambda: sys.stderr.write(f'attempt {CODE.lower()}\n'), id='stderr'),
])
def test_the_check_finds_a_code_written_past_logging(limited_app, recorded, write):  # noqa: F811
    write()
    assert recorded.holding(CODE)


def test_the_check_finds_a_code_in_a_stored_session(limited_app, recorded):  # noqa: F811
    client = limited_app.test_client()
    with client.session_transaction() as kept:
        kept['next'] = f'/c/{SLUG}/v?v={CODE}'
    assert recorded.holding(CODE)


def test_the_check_finds_a_code_in_a_table_row(limited_app, recorded):  # noqa: F811
    db.session.add(Conversation(slug='leak', polis_id='leak123456', title=f'Room {CODE}',
                                active=True))
    db.session.commit()
    assert recorded.holding(CODE)


# ── Output of the app's formatters ────────────────────────────────────────────

@pytest.mark.parametrize('formatter', [
    pytest.param(RedactingJsonFormatter(), id='json'),
    pytest.param(RedactingTextFormatter('%(name)s: %(message)s'), id='text'),
])
def test_a_request_line_from_another_logger_is_written_without_the_code(formatter):
    """The development server logs the full request line. The app's formatters take
    the code out before the line is written."""
    record = logging.LogRecord(
        'werkzeug', logging.INFO, __file__, 1, '%s - - [%s] "%s" %s %s',
        ('127.0.0.1', '10/Dec/2026 12:00:00', f'GET /c/{SLUG}/v?v={CODE}&uselang=en HTTP/1.1',
         '200', '-'), None)
    record.request_id = '-'
    record.participant_id = None

    assert CODE not in formatter.format(record)


# ── uWSGI's own request log ───────────────────────────────────────────────────

UWSGI_INI = Path(__file__).resolve().parents[1] / 'ops' / 'uwsgi.ini'

# Variables a uWSGI log-format may use here. Not on the list, on purpose: uri,
# var.REQUEST_URI, var.QUERY_STRING and referer (each can carry a code).
_SAFE_LOG_VARIABLES = {
    'method', 'var.PATH_INFO', 'status', 'proto',
    'pid', 'wid', 'core', 'switches',
    'secs', 'msecs', 'micros', 'time', 'ctime', 'epoch', 'ltime', 'ftime', 'tmsecs', 'tmicros',
    'size', 'hsize', 'rsize', 'cl',
    'werr', 'rerr', 'ioerr',  # counts of failed reads and writes
}


def _uwsgi_options() -> dict[str, str]:
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.read_string(UWSGI_INI.read_text(encoding='utf-8'))
    return dict(parser['uwsgi'])


def test_uwsgi_request_log_has_no_query_string():
    options = _uwsgi_options()
    if options.get('disable-logging', '').lower() == 'true':
        return  # no request log at all
    log_format = options.get('log-format') or options.get('logformat')
    assert log_format, 'without a log-format uWSGI logs the full request URI'
    variables = set(re.findall(r'%\(([^)]+)\)', log_format))
    assert variables, 'the format logs nothing about the request'
    assert variables <= _SAFE_LOG_VARIABLES, sorted(variables - _SAFE_LOG_VARIABLES)


def test_uwsgi_error_lines_that_print_the_request_uri_are_off():
    """uWSGI prints the full request URI when a write to a client fails, in the
    SIGPIPE report of a worker with fewer than 2 threads, and when harakiri kills a
    slow request."""
    options = _uwsgi_options()
    assert options.get('ignore-sigpipe', '').lower() == 'true'
    assert options.get('ignore-write-errors', '').lower() == 'true'
    assert 'harakiri' not in options
