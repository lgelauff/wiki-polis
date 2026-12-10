"""An access code never reaches a log or a database row we control (#663).

A code arrives in a link (/c/<slug>/v?v=<code> or /c/<slug>?v=<code>) or in the
form on the code page. Either way the code page sends it in the JSON body of
POST /api/v1/conversations/<slug>/access-code; opening a link only serves the
page. Whatever the answer is (signed in, wrong code, throttled, a server error),
the code must be in no log record of any logger at any level, and in no row of
any table, audit rows included.

The rule holds for every route that takes a code, not for one page. To cover a
new route, add one line to CODE_ROUTES.

The last tests read v2/ops/uwsgi.ini: uWSGI writes its own request log, outside
the app, and that log must not hold the query string either.
"""
import configparser
import logging
import re
import traceback
from pathlib import Path

import pytest

from app import _VOUCHER_SESSION_FAILURE_LIMIT, limiter
from db import AuditEvent, Conversation, VoucherBatch, VoucherCode, db
from logging_setup import RedactingJsonFormatter, RedactingTextFormatter
from services.vouchers import import_voucher_codes
from tests.test_api_rate_limits import limited_app  # noqa: F401  (fixture)

# Synthetic codes. CODE is imported into the test consultation; WRONG is not.
CODE = 'K7Q2M9X4TBCD'
WRONG = 'ZZ99YY88XX77'
SLUG = 'room'
SESSION_BUDGET = int(_VOUCHER_SESSION_FAILURE_LIMIT.split()[0])

# Every way a code can reach the app: (client, slug, code) -> the final response.
# One line per route. A new route that takes a code gets a line here and is then
# held to every scenario below.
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
    """Rows of any table that hold *code*, as 'table: row'."""
    needle = code.lower()
    found = []
    for table in db.metadata.sorted_tables:
        for row in db.session.execute(table.select()):
            if needle in repr(tuple(row)).lower():
                found.append(f'{table.name}: {tuple(row)!r}')
    return found


def assert_code_was_not_recorded(records, code: str) -> None:
    assert any(getattr(r, 'http_path', None) for r in records), \
        'no request line was captured, so the check would prove nothing'
    assert _records_holding(records, code) == []
    assert _rows_holding(code) == []
    for event in AuditEvent.query.all():
        assert code.lower() not in repr(
            (event.operation, event.target_type, event.target_id, event.outcome,
             event.detail)).lower()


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
def test_a_code_that_signs_in_is_not_recorded(limited_app, slug, every_log_record, send):  # noqa: F811
    send(limited_app.test_client(), slug, CODE)

    assert VoucherCode.query.filter_by(status='redeemed').count() == 1  # it was used
    assert_code_was_not_recorded(every_log_record, CODE)


@pytest.mark.parametrize('send', CODE_ROUTES)
def test_a_wrong_code_is_not_recorded(limited_app, slug, every_log_record, send):  # noqa: F811
    send(limited_app.test_client(), slug, WRONG)

    assert VoucherCode.query.filter_by(status='redeemed').count() == 0
    assert_code_was_not_recorded(every_log_record, WRONG)


@pytest.mark.parametrize('send', CODE_ROUTES)
def test_a_throttled_code_is_not_recorded(limited_app, slug, every_log_record, send):  # noqa: F811
    client = limited_app.test_client()
    for _ in range(SESSION_BUDGET):
        send(client, slug, WRONG)

    throttled = send(client, slug, CODE)

    assert throttled.status_code == 429
    assert_code_was_not_recorded(every_log_record, CODE)
    assert_code_was_not_recorded(every_log_record, WRONG)


@pytest.mark.parametrize('send', CODE_ROUTES)
def test_a_code_for_an_unknown_consultation_is_not_recorded(
        limited_app, slug, every_log_record, send):  # noqa: F811
    send(limited_app.test_client(), 'no-such-consultation', CODE)

    assert_code_was_not_recorded(every_log_record, CODE)


@pytest.mark.parametrize('send', CODE_ROUTES)
def test_a_server_error_does_not_record_the_code(
        limited_app, slug, every_log_record, monkeypatch, send):  # noqa: F811
    """Every view fails, so the request ends in Flask's own exception log and the
    500 handler. Neither may carry the address with its query string."""
    def boom(**_view_args):
        raise RuntimeError('induced failure')

    limited_app.config['PROPAGATE_EXCEPTIONS'] = False  # log and answer 500, as in production
    for endpoint in list(limited_app.view_functions):
        monkeypatch.setitem(limited_app.view_functions, endpoint, boom)

    response = send(limited_app.test_client(), slug, CODE)

    assert response.status_code == 500
    assert any(r.exc_info for r in every_log_record)  # the traceback was logged
    assert_code_was_not_recorded(every_log_record, CODE)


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
    """uWSGI prints the full request URI when a client goes away mid-answer, and
    when harakiri kills a slow request."""
    options = _uwsgi_options()
    assert options.get('ignore-sigpipe', '').lower() == 'true'
    assert options.get('ignore-write-errors', '').lower() == 'true'
    assert 'harakiri' not in options
