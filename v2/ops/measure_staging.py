"""Measure an anonymous first load or a wiki-polis-dev restart (#536)."""
import argparse
from http.client import HTTPException
import json
import re
import sys
import time
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request

_STAGING = 'https://wiki-polis-dev.toolforge.org'


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _read(path):
    # A redirect, error page, timeout or malformed JSON is not readiness. Never
    # echo bodies or exception details (the session contains a CSRF token).
    request = Request(_STAGING + path, headers={'Cache-Control': 'no-cache'})
    try:
        with build_opener(_NoRedirect()).open(request, timeout=4) as response:
            if response.status == 200:
                data = json.loads(response.read(256 * 1024))
                if isinstance(data, dict):
                    return data
    except (OSError, HTTPException, ValueError):
        pass
    return {}


def readiness(revision, elapsed):
    start = time.monotonic()
    healthy = False
    while time.monotonic() - start < 120:
        health = _read('/health')
        if all(health.get(key) == 'ok' for key in ('status', 'db', 'particiapi')):
            if not healthy:
                healthy = True
                print(f'First healthy response after restart: {elapsed + time.monotonic() - start:.1f}s')
            session = _read('/api/v1/session').get('data')
            version = session.get('gitVersion') if isinstance(session, dict) else None
            if (isinstance(version, str) and re.fullmatch('[a-f0-9]{7,40}', version)
                    and revision.startswith(version)):
                print(f'Expected revision responding after restart: {elapsed + time.monotonic() - start:.1f}s')
                return True
        time.sleep(2)
    print('Timed out waiting for health and the expected revision. Check the serving job.', file=sys.stderr)
    return False


def _stage(path):
    if path == '/':
        return 'shell'
    if path == '/api/v1/session':
        return 'session'
    if path.startswith('/api/v1/i18n/'):
        return 'messages'
    return 'assets'


def browser(origin, executable):
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError:
        sys.exit('Use a local Python with playwright and Chromium installed.')
    # New context, no account, cold caches. Keep URL paths, response data and
    # cookies out of the report, including on failure.
    pending = {}
    failed = set()
    started = time.monotonic()

    def track(request):
        pending[request] = _stage(urlsplit(request.url).path)

    def complete(request):
        name = pending.pop(request, None)
        response = request.response()
        if response is None or response.status >= 400:
            failed.add(name or 'unknown')
        elif name in ('shell', 'session', 'messages'):
            timing = request.timing
            print(f"{name}: first byte {timing['responseStart']:.0f} ms, total {timing['responseEnd']:.0f} ms")

    try:
        with sync_playwright() as driver:
            chromium = driver.chromium.launch(executable_path=executable)
            page = chromium.new_page(service_workers='block')
            page.route('**/*', lambda route: route.continue_()
                       if route.request.url.startswith(origin + '/') and route.request.method == 'GET'
                       else route.abort())
            page.on('request', track)
            page.on('requestfinished', complete)
            page.on('requestfailed', complete)
            started = time.monotonic()
            page.goto(origin + '/', wait_until='commit', timeout=45000)
            page.locator('#main a[href="/consultations"]').wait_for(
                state='visible', timeout=max(1, 45000 - (time.monotonic() - started) * 1000))
            print(f'Home action visible after {(time.monotonic() - started) * 1000:.0f} ms')
            chromium.close()
    except Error:
        print('Browser load failed. Check Chromium and the page within the 45s budget.', file=sys.stderr)
        failed.add('browser')
    if pending or failed:
        print('Pending:', sorted(pending.values()), 'Failed:', sorted(failed))
    return not failed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    ready = commands.add_parser('readiness', help='Check only wiki-polis-dev')
    ready.add_argument('revision', help='Full expected Git commit SHA')
    ready.add_argument('--elapsed', type=int, default=0, help='Restart command time in seconds')
    page = commands.add_parser('browser', help='Check localhost or wiki-polis-dev in a fresh browser')
    host = page.add_mutually_exclusive_group()
    host.add_argument('--staging', action='store_true')
    host.add_argument('--local-port', type=int, default=5000)
    page.add_argument('--chromium', help='Optional path to a local Chromium executable')
    args = parser.parse_args()
    if args.command == 'readiness':
        if not re.fullmatch('[a-f0-9]{40}', args.revision) or args.elapsed < 0:
            parser.error('Supply a full lowercase SHA and nonnegative elapsed seconds')
        return readiness(args.revision, args.elapsed)
    if not 1 <= args.local_port <= 65535:
        parser.error('Invalid local port')
    return browser(_STAGING if args.staging else f'http://127.0.0.1:{args.local_port}', args.chromium)


if __name__ == '__main__':
    sys.exit(0 if main() else 1)
