"""Deployment probes only address staging or loopback, without logging response data."""
from io import BytesIO
import sys
import types

import pytest

from ops import measure_staging as probe


def test_readiness_waits_through_degraded_and_old_workers(monkeypatch, capsys):
    healthy = {'status': 'ok', 'db': 'ok', 'particiapi': 'ok'}
    replies = iter([
        {'status': 'degraded'}, healthy,
        {'data': {'gitVersion': 'bbbbbbb', 'csrfToken': 'not-for-logs'}},
        healthy, {'data': {'gitVersion': 'aaaaaaa', 'csrfToken': 'not-for-logs'}},
    ])
    calls = []

    def read(path):
        calls.append(path)
        return next(replies)

    monkeypatch.setattr(probe, '_read', read)
    monkeypatch.setattr(probe, 'time', types.SimpleNamespace(monotonic=lambda: 0, sleep=lambda _: None))
    assert probe.readiness('a' * 40, 4)
    assert calls == ['/health', '/health', '/api/v1/session', '/health', '/api/v1/session']
    output = capsys.readouterr()
    assert output.out.count('4.0s') == 2 and 'not-for-logs' not in output.out + output.err


@pytest.mark.parametrize('bad_version', ['unknown', 'a', 'AAAAAAA', 1, None])
def test_bad_revision_times_out(monkeypatch, capsys, bad_version):
    clock = iter([0, 0, 1, 122])
    monkeypatch.setattr(probe, 'time', types.SimpleNamespace(monotonic=lambda: next(clock), sleep=lambda _: None))
    monkeypatch.setattr(probe, '_read', lambda _: {
        'status': 'ok', 'db': 'ok', 'particiapi': 'ok', 'data': {'gitVersion': bad_version}})
    assert not probe.readiness('a' * 40, 0)
    assert 'Timed out' in capsys.readouterr().err


def test_reader_rejects_redirects_and_malformed_bodies_without_logging(monkeypatch, capsys):
    def open_request(request, timeout):
        assert request.full_url == 'https://wiki-polis-dev.toolforge.org/health'
        assert timeout == 4
        response = BytesIO(b'untrusted error page')
        response.status = 200
        return response

    def opener(handler):
        assert handler.redirect_request() is None
        return types.SimpleNamespace(open=open_request)

    monkeypatch.setattr(probe, 'build_opener', opener)
    assert probe._read('/health') == {}
    output = capsys.readouterr()
    assert not output.out + output.err


def test_browser_defaults_to_loopback(monkeypatch):
    origins = []
    monkeypatch.setattr(probe, 'browser', lambda origin, _: origins.append(origin))
    for options in ([], ['--staging']):
        monkeypatch.setattr(sys, 'argv', ['check', 'browser', *options])
        probe.main()
    assert origins == ['http://127.0.0.1:5000', 'https://wiki-polis-dev.toolforge.org']
