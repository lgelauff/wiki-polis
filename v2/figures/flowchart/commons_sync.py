#!/usr/bin/env python3
"""Compare the flowchart SVGs here with their Wikimedia Commons copies, and upload a new version.

  check                                  (default) read-only, no login: per mapped file, report
                                         same/different, languages and <switch> counts on each
                                         side, and which texts differ per language.
  whoami                                 log in and show the account's upload rights and any
                                         block; changes nothing.
  upload FILE --summary "..." --yes      upload FILE as a new version of its Commons title.

Uploads need Lodewijk's yes each time. The bot password (account Eiabot, made at
Special:BotPasswords) is read only during an upload, from the file named by the environment
variable COMMONS_BOTPASSWORD_FILE: line 1 the login name (Eiabot@<botname>), line 2 the
password. The script never prints either.

Exit codes: 0 ok / same, 1 differences found (check), 2 error.
Stdlib only, any folder: python3 v2/figures/flowchart/commons_sync.py [check]
"""
import argparse
import hashlib
import http.cookiejar
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
API = os.environ.get('COMMONS_API_URL', 'https://commons.wikimedia.org/w/api.php')  # override for tests only
if API != 'https://commons.wikimedia.org/w/api.php' and urllib.parse.urlsplit(API).hostname not in ('127.0.0.1', 'localhost'):
    print('error: COMMONS_API_URL may only point at Commons or a local test server', file=sys.stderr)  # never send the bot password elsewhere
    sys.exit(2)
USER_AGENT = 'wiki-polis-commons-sync/1.0 (https://github.com/lgelauff/wiki-polis)'
SVG = '{http://www.w3.org/2000/svg}'

# Local file -> Commons title. The box-*.svg files are added here once they have Commons titles.
FILES = {
    'wiki-polis-flow.svg': 'File:Proto flowchart complete.svg',
}


class Fail(Exception):
    pass


# --- HTTP: one request at a time, maxlag=5, descriptive User-Agent -----------------------------

_jar = http.cookiejar.CookieJar()
_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(_jar))


# Answers that mean "busy, ask again later": a maxlag refusal (HTTP 200 from the API itself,
# but 503 where a proxy turns it into an error status) and 429/503 with Retry-After.
RETRY_STATUS = (429, 503)


def _wait_seconds(retry_after):
    """Retry-After in seconds (an HTTP date or junk counts as 5), capped at 30."""
    try:
        return min(max(int(retry_after), 1), 30)
    except (TypeError, ValueError):
        return 5


def _open(req, retries=3):
    req.add_header('User-Agent', USER_AGENT)
    for attempt in range(retries + 1):
        try:
            with _opener.open(req, timeout=60) as resp:
                body = resp.read()
                retry_after = resp.headers.get('Retry-After')
            busy = bool(retry_after) and b'maxlag' in body[:500]
        except urllib.error.HTTPError as e:
            retry_after = e.headers.get('Retry-After') if e.headers else None
            if e.code not in RETRY_STATUS or attempt == retries:
                raise Fail(f'HTTP {e.code} from {req.full_url.split("?")[0]}') from None
            busy = True
        except urllib.error.URLError as e:
            raise Fail(f'cannot reach {req.full_url.split("?")[0]}: {e.reason}') from None
        if busy and attempt < retries:
            time.sleep(_wait_seconds(retry_after))
            continue
        if busy:
            break
        return body
    raise Fail('server stayed busy (maxlag, 429 or 503); try later')


def api(params, post=False, files=None):
    params = {**params, 'format': 'json', 'formatversion': '2', 'maxlag': '5'}
    if files:
        body, ctype = multipart(params, files)
        req = urllib.request.Request(API, data=body, headers={'Content-Type': ctype})
    elif post:
        req = urllib.request.Request(API, data=urllib.parse.urlencode(params).encode())
    else:
        req = urllib.request.Request(API + '?' + urllib.parse.urlencode(params))
    data = json.loads(_open(req))
    if 'error' in data:
        err = data['error']
        raise Fail(f'API error {err.get("code")}: {err.get("info")}')
    return data


def multipart(fields, files):
    boundary = 'wikipolis-' + uuid.uuid4().hex
    out = []
    for k, v in fields.items():
        out += [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n'.encode(),
                str(v).encode(), b'\r\n']
    for k, (filename, content, ctype) in files.items():
        out += [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; filename="{filename}"\r\n'
                f'Content-Type: {ctype}\r\n\r\n'.encode(), content, b'\r\n']
    out.append(f'--{boundary}--\r\n'.encode())
    return b''.join(out), f'multipart/form-data; boundary={boundary}'


def imageinfo(title):
    data = api({'action': 'query', 'titles': title, 'prop': 'imageinfo',
                'iiprop': 'sha1|timestamp|user|comment|url'})
    page = data['query']['pages'][0]
    if page.get('missing') or 'imageinfo' not in page:
        raise Fail(f'{title} not found on Commons')
    return page['imageinfo'][0]


def fetch(url):
    return _open(urllib.request.Request(url))


# --- SVG comparison ----------------------------------------------------------------------------

def switches(svg_bytes):
    """One dict per <switch>: {language or None (default): text}."""
    root = ET.fromstring(svg_bytes)
    out = []
    for sw in root.iter(SVG + 'switch'):
        texts = {}
        for child in sw:
            if child.tag == SVG + 'text':
                texts[child.get('systemLanguage')] = ' '.join(''.join(child.itertext()).split())
        out.append(texts)
    return out


def languages(sws):
    return sorted({lang for sw in sws for lang in sw if lang}) + (['(default)'] if any(None in sw for sw in sws) else [])


def short(text, n=50):
    return text if len(text) <= n else text[:n - 1] + '…'


def text_diff(local, remote):
    """Lines naming the texts that differ, per language, matching switches by position."""
    lines = []
    if len(local) != len(remote):
        lines.append(f'  switch counts differ; comparing the first {min(len(local), len(remote))} by position')
    per_lang = {}
    for i, (a, b) in enumerate(zip(local, remote)):
        label = short(a.get(None) or a.get('en') or f'#{i}', 40)
        for lang in sorted(set(a) | set(b), key=lambda x: x or ''):
            if lang in a and lang in b and a[lang] != b[lang]:
                per_lang.setdefault(lang or '(default)', []).append(
                    f'    "{label}": local {short(a[lang])!r} / Commons {short(b[lang])!r}')
    for lang, items in per_lang.items():
        lines.append(f'  [{lang}] {len(items)} text(s) differ')
        lines += items[:5] + ([f'    … and {len(items) - 5} more'] if len(items) > 5 else [])
    return lines


def check():
    status = 0
    for name, title in FILES.items():
        local = (HERE / name).read_bytes()
        info = imageinfo(title)
        remote = fetch(info['url'])
        local_sha, remote_sha = hashlib.sha1(local).hexdigest(), hashlib.sha1(remote).hexdigest()
        if remote_sha != info['sha1']:
            print(f'  note: downloaded bytes sha1 {remote_sha} != imageinfo sha1 {info["sha1"]}')
        same = local_sha == info['sha1']
        print(f'{name} <-> {title}: {"SAME" if same else "DIFFERENT"}')
        print(f'  Commons: {info["timestamp"]} by {info["user"]}: {short(info.get("comment", ""), 80)!r}')
        print(f'  sha1 local {local_sha} / Commons {info["sha1"]}')
        if same:
            continue
        status = 1
        ls, rs = switches(local), switches(remote)
        print(f'  local:   {len(ls)} <switch>, languages {", ".join(languages(ls))}')
        print(f'  Commons: {len(rs)} <switch>, languages {", ".join(languages(rs))}')
        only_local = sorted(set(languages(ls)) - set(languages(rs)))
        only_remote = sorted(set(languages(rs)) - set(languages(ls)))
        if only_local or only_remote:
            print(f'  languages only local: {", ".join(only_local) or "-"}; only on Commons: {", ".join(only_remote) or "-"}')
        diff = text_diff(ls, rs)
        print('\n'.join(diff) if diff else '  shared texts identical (difference is in languages or markup)')
    return status


# --- upload ------------------------------------------------------------------------------------

def read_credentials():
    path = os.environ.get('COMMONS_BOTPASSWORD_FILE')
    if not path:
        raise Fail('set COMMONS_BOTPASSWORD_FILE to the bot-password file (line 1 login name, line 2 password)')
    try:
        lines = Path(path).read_text(encoding='utf-8').splitlines()
    except OSError as e:
        raise Fail(f'cannot read COMMONS_BOTPASSWORD_FILE ({e.strerror})') from None
    if len(lines) < 2 or not lines[0].strip() or not lines[1].strip():
        raise Fail('COMMONS_BOTPASSWORD_FILE must have the login name on line 1 and the password on line 2')
    return lines[0].strip(), lines[1].strip()


def login():
    lgname, lgpassword = read_credentials()
    token = api({'action': 'query', 'meta': 'tokens', 'type': 'login'})['query']['tokens']['logintoken']
    result = api({'action': 'login', 'lgname': lgname, 'lgpassword': lgpassword, 'lgtoken': token},
                 post=True).get('login', {})
    del lgpassword
    if result.get('result') != 'Success':
        raise Fail(f'login failed: {result.get("result")} {result.get("reason", "")}'.strip())
    print(f'logged in as {result.get("lgusername")}')


def whoami():
    """Log in and show the session's upload-related rights and any block (nothing is changed)."""
    login()
    ui = api({'action': 'query', 'meta': 'userinfo', 'uiprop': 'rights|blockinfo|groups'})['query']['userinfo']
    wanted = ('upload', 'reupload', 'reupload-own', 'reupload-shared', 'ipblock-exempt', 'edit')
    rights = set(ui.get('rights', []))
    print('groups:', ', '.join(ui.get('groups', [])))
    print('rights:', ', '.join(f'{r}={"yes" if r in rights else "NO"}' for r in wanted))
    if 'blockid' in ui:
        print(f'blocked: {ui.get("blockreason", "")[:200]!r} (by {ui.get("blockedby")}, '
              f'expiry {ui.get("blockexpiry")}, partial={ui.get("blockpartial", False)})')
    else:
        print('blocked: no')
    return 0


def upload(name, summary):
    if name not in FILES:
        raise Fail(f'{name} has no Commons title in FILES (known: {", ".join(FILES)})')
    title = FILES[name]
    local = (HERE / name).read_bytes()
    local_sha = hashlib.sha1(local).hexdigest()
    if imageinfo(title)['sha1'] == local_sha:
        print(f'{name}: Commons already has this version; nothing to upload')
        return 0

    login()
    csrf = api({'action': 'query', 'meta': 'tokens'})['query']['tokens']['csrftoken']
    data = api({'action': 'upload', 'filename': title.split(':', 1)[1], 'comment': summary,
                'ignorewarnings': '1', 'token': csrf},
               files={'file': (name, local, 'image/svg+xml')})
    up = data.get('upload', {})
    if up.get('result') != 'Success':
        raise Fail(f'upload not accepted: {up.get("result")} {json.dumps(up.get("warnings", {}))}')
    after = imageinfo(title)
    if after['sha1'] != local_sha:
        raise Fail(f'uploaded, but Commons sha1 {after["sha1"]} != local {local_sha}')
    print(f'uploaded {name} -> {title} at {after["timestamp"]} by {after["user"]}; sha1 matches ({local_sha})')
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = p.add_subparsers(dest='cmd')
    sub.add_parser('check', help='compare local files with Commons (read-only, default)')
    sub.add_parser('whoami', help='log in and show upload rights and any block (changes nothing)')
    u = sub.add_parser('upload', help='upload FILE as a new version on Commons')
    u.add_argument('file', help=f'one of: {", ".join(FILES)}')
    u.add_argument('--summary', required=True, help='upload comment shown in the file history')
    u.add_argument('--yes', action='store_true', help='required: confirms Lodewijk approved this upload')
    args = p.parse_args(argv)
    try:
        if args.cmd == 'upload':
            if not args.yes:
                raise Fail('refusing to upload without --yes (each upload needs Lodewijk\'s yes)')
            return upload(Path(args.file).name, args.summary)
        if args.cmd == 'whoami':
            return whoami()
        return check()
    except Fail as e:
        print(f'error: {e}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
