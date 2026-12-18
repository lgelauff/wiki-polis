"""No third-party URL in anything the browser is served (#292).

Toolforge's terms promise that every end-user request reaches the tool through its
anonymising front proxy, so the browser must not call out to a third party: no CDN
script, hosted font, analytics beacon or remote image. The CSP in
``app._security_headers`` already makes the browser refuse such loads; this test is the
second line, and fails in CI before a reference like that is ever deployed.

What is scanned (see v2/docs/ref_toolforge-compliance.md, requirement R1):

* the SPA shell source, the frontend source (not its tests, not the generated API
  types), the stylesheets and SVGs under ``static/``;
* the built bundle in ``static/spa/``. It is gitignored and built at deploy time, so a
  plain ``pytest`` run before ``npm run build`` skips this part. Set
  ``REQUIRE_SPA_BUILD=1`` and a missing bundle fails instead of skipping; the CI
  ``frontend`` and ``test`` jobs do that after ``npm run build``, which is where a third-party
  URL arriving through an npm dependency would show up;
* the HTML the server writes itself: any absolute URL in a resource attribute
  (``src``, ``href``, ``action`` ...) in the Python modules that emit pages, and the
  rendered 404 page and SPA shell.

Rule: every absolute URL (http, https, ws, wss or scheme-relative) must be on a host we
serve. Two narrow exceptions, each pinned to how the URL is used: link-only hosts, allowed
only as the target of an ``<a href>`` (the user follows it; the browser loads nothing), and
XML namespace identifiers, which are names, not addresses that are fetched. Wikimedia's
domains are link-only too: the CSP (``default-src 'self'``) blocks a load from them like
from any other host, so a script, stylesheet or image from Wikimedia would break in
production. In the built bundle a JSX ``<a href>`` is a compiled call,
``jsx("a",{href:"..."})``, so that form counts as an anchor too. A link-only URL may also be
the visible text of an anchor whose target is that same URL (``<a href="X">X</a>``, or
``jsx("a",{href:"X",children:"X"})``), such as the contact address on the privacy page.
"""
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

import pytest

V2 = Path(__file__).resolve().parent.parent

# Hosts that are this tool: matched exactly. Every other *.toolforge.org host is another
# person's tool, so it is a third party here.
OWN_HOSTS = (
    'wiki-polis.toolforge.org',
    'wiki-polis-dev.toolforge.org',
)

# Hosts that may appear only as the target of a link the user chooses to follow. Matched as
# the host itself or a subdomain of it, with a path prefix.
# Wikimedia's domains: links to wiki pages, such as Special:Preferences. The
# CSP blocks loads from them, so they are never allowed as a resource.
# creativecommons.org: the licence link. github.com/lgelauff/: the issue tracker link.
LINK_ONLY = (
    ('wikimedia.org', '/'),
    ('wikipedia.org', '/'),
    ('wikidata.org', '/'),
    ('mediawiki.org', '/'),
    ('creativecommons.org', '/'),
    ('github.com', '/lgelauff/'),
)

# XML namespace names. Written into markup as identifiers, never requested.
XML_NAMESPACES = {
    'http://www.w3.org/1999/xhtml',
    'http://www.w3.org/2000/svg',
    'http://www.w3.org/1999/xlink',
    'http://www.w3.org/1998/Math/MathML',
    'http://www.w3.org/XML/1998/namespace',
    'http://www.w3.org/2000/xmlns/',
}

# Strings that React, React Router and ProseMirror keep in the built bundle, found by the
# first scan of a real build. Each is text in an error message or a dummy base for URL
# parsing; the library prints it, and never requests it. Exact match, and only for the built
# bundle: a source file naming one of these is still reported.
BUNDLE_MESSAGE_STRINGS = {
    'https://react.dev/errors/',
    'https://reactrouter.com/en/main/routers/picking-a-router',
    'http://localhost',
    # prosemirror-model, in the error for a node without a way to create it (#631 part b).
    'https://prosemirror.net/docs/guide/#generatable',
}

# An absolute URL: http(s)://host..., ws(s)://host..., or //host.tld... (a bare `//word` is
# a comment).
ABSOLUTE_RE = re.compile(
    r'''(?<![\w:/.-])(?P<url>(?:https?|wss?)://[A-Za-z0-9][A-Za-z0-9.-]*[^\s"'`<>)\\]*'''
    r'''|//[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+[^\s"'`<>)\\]*)''')
ANCHOR_LEAD_RE = re.compile(r'''<a\s[^>]*\bhref=["']$''', re.I)
# The same anchor after the JSX compiler: jsx("a",{href:"..."}), React.createElement("a",
# {...}) or a minified alias. Earlier props (style:{...}, className:...) may come first, but
# no parenthesis may sit in between, so the window cannot reach back into another call
# such as jsx("a",{...}),jsx("link",{href:"...
COMPILED_ANCHOR_LEAD_RE = re.compile(
    r'''\(\s*["'`]a["'`]\s*,\s*\{[^()]{0,200}?(?<![\w$])["']?href["']?\s*:\s*["'`]$''')
ANCHOR_WINDOW = 240
NAMESPACE_LEAD_RE = re.compile(r'''xmlns(?::\w+)?\s*=\s*["']$''', re.I)
# A resource attribute whose value is absolute, in a Python module that writes HTML.
RESOURCE_ATTR_RE = re.compile(
    r'''<(?:script|img|iframe|link|source|embed|object|video|audio|form|input)\b[^>]*?'''
    r'''\b(?:src|href|action|data|poster|srcset)\s*=\s*["']?(?P<url>(?:(?:https?|wss?):)?//[^\s"'>]+)''',
    re.I)
# A srcset lists several candidates ("a.png 1x, https://x/b.png 2x"); every one is a load.
SRCSET_RE = re.compile(r'''\bsrcset\s*=\s*(?:"(?P<dq>[^"]*)"|'(?P<sq>[^']*)')''', re.I)
CSS_REF_RE = re.compile(
    r'''(?:url\(\s*["']?|@import\s+["']?)(?P<url>(?:(?:https?|wss?):)?//[^\s"')]+)''', re.I)


def _split(url: str):
    """urlsplit, with a scheme supplied for a scheme-relative URL; None if unparseable."""
    try:
        return urlsplit(url if '://' in url else 'https:' + url)
    except ValueError:
        return None


def _host(url: str) -> str:
    # urlsplit drops userinfo, so https://en.wikipedia.org:x@evil.example/ is evil.example.
    parts = _split(url)
    return (parts.hostname or '') if parts else ''


def _on_domain(host: str, domain: str) -> bool:
    return host == domain or host.endswith('.' + domain)


def _allowed_everywhere(url: str) -> bool:
    return _host(url) in OWN_HOSTS


def _allowed_as_link(url: str) -> bool:
    parts = _split(url)
    if parts is None or parts.scheme not in ('http', 'https'):
        return False
    host, path = parts.hostname or '', parts.path or '/'
    return any(_on_domain(host, h) and path.startswith(prefix) for h, prefix in LINK_ONLY)


def _is_text_of_its_own_anchor(url: str, before: str, after: str) -> bool:
    """True when *url* is the whole visible text of an anchor whose href is *url* itself."""
    same = re.escape(url)
    # The tag and attribute names in any case; the URL itself only exactly.
    source = (re.search(rf'''(?i:<a\s[^>]*(?<![\w-])href=)(["']){same}\1[^>]*>\s*$''',
                        before[-(len(url) + 160):])
              and re.match(r'\s*</a\s*>', after, re.I))
    compiled = (re.search(
        rf'''\(\s*["'`]a["'`]\s*,\s*\{{[^()]{{0,200}}?(?<![\w$-])["']?href["']?\s*:\s*(["'`]){same}\1'''
        rf'''[^()]{{0,200}}?(?<![\w$])["']?children["']?\s*:\s*(["'`])$''', before)
        and re.match(r'["\'`]', after))
    return bool(source or compiled)


def offending_urls(text: str, ignore=frozenset()) -> list[str]:
    """Absolute URLs in *text* that are neither ours nor an allowed link."""
    found = []
    for match in ABSOLUTE_RE.finditer(text):
        url = match.group('url').rstrip('.,;')
        if _allowed_everywhere(url) or url in ignore:
            continue
        before = text[max(0, match.start('url') - ANCHOR_WINDOW):match.start('url')]
        if _allowed_as_link(url) and (
                ANCHOR_LEAD_RE.search(before[-80:]) or COMPILED_ANCHOR_LEAD_RE.search(before)
                or _is_text_of_its_own_anchor(url, before, text[match.start('url') + len(url):][:20])):
            continue
        # The exact namespace strings are names, never fetched; a bundler keeps them as
        # constants without an xmlns= in front, so the lead is not required.
        if url in XML_NAMESPACES or (NAMESPACE_LEAD_RE.search(before) and url.startswith('http://www.w3.org/')):
            continue
        found.append(url)
    return found


def resource_urls_in_markup(text: str) -> list[str]:
    """Absolute URLs in resource attributes or CSS references, minus our own hosts."""
    urls = [m.group('url') for m in RESOURCE_ATTR_RE.finditer(text)]
    for m in SRCSET_RE.finditer(text):
        for candidate in (m.group('dq') if m.group('dq') is not None else m.group('sq')).split(','):
            ref = candidate.strip().split(' ', 1)[0]
            if re.match(r'(?:(?:https?|wss?):)?//', ref, re.I):
                urls.append(ref)
    urls += [m.group('url') for m in CSS_REF_RE.finditer(text)]
    return [u for u in urls if not _allowed_everywhere(u)]


def _is_test_source(path: Path) -> bool:
    name = path.name
    return (
        '.test.' in name or '.spec.' in name or name == 'schema.ts'
        or '__tests__' in path.parts or name.startswith('setup')
        # Vitest's fixtures and mock server. If served code imported one, the bundle scan
        # would still see its URLs.
        or (V2 / 'frontend' / 'src' / 'test') in path.parents
    )


def _served_source_files() -> list[Path]:
    files = [V2 / 'frontend' / 'index.html']
    for pattern in ('*.ts', '*.tsx', '*.css', '*.html'):
        files += [p for p in (V2 / 'frontend' / 'src').rglob(pattern) if not _is_test_source(p)]
    static = V2 / 'static'
    for pattern in ('*.css', '*.svg', '*.html', '*.js'):
        files += [p for p in static.rglob(pattern) if 'spa' not in p.relative_to(static).parts]
    return sorted(set(files))


def _built_files() -> list[Path]:
    built = V2 / 'static' / 'spa'
    if not built.is_dir():
        return []
    return sorted(p for ext in ('*.html', '*.js', '*.css', '*.svg') for p in built.rglob(ext))


def _report(per_file: dict) -> str:
    return '\n'.join(f'{path}: {sorted(set(urls))}' for path, urls in per_file.items())


def _scan(files, ignore=frozenset()) -> dict:
    bad = {}
    for path in files:
        urls = offending_urls(path.read_text(encoding='utf-8', errors='replace'), ignore)
        if urls:
            bad[path.relative_to(V2)] = urls
    return bad


def test_served_sources_reference_no_third_party_url():
    files = _served_source_files()
    assert V2 / 'frontend' / 'index.html' in files and len(files) > 10, 'scan found nothing: wrong root?'
    bad = _scan(files)
    assert not bad, 'third-party URL in a served source:\n' + _report(bad)


def test_built_bundle_references_no_third_party_url():
    files = _built_files()
    if not files and os.environ.get('REQUIRE_SPA_BUILD'):
        pytest.fail('REQUIRE_SPA_BUILD is set but static/spa has no built files: run `npm run build` first')
    if not files:
        pytest.skip('static/spa is not built (gitignored; build with `npm run build`)')
    bad = _scan(files, BUNDLE_MESSAGE_STRINGS)
    assert not bad, 'third-party URL in the built bundle:\n' + _report(bad)


def test_a_bundle_message_string_is_ignored_only_in_the_bundle_scan():
    text = 'throw Error("see https://react.dev/errors/")'
    assert offending_urls(text)
    assert offending_urls(text, BUNDLE_MESSAGE_STRINGS) == []
    assert offending_urls('fetch("https://react.dev/errors/x.js")', BUNDLE_MESSAGE_STRINGS)


def test_python_modules_that_write_html_load_nothing_from_a_third_party():
    bad = {}
    for name in ('app.py', 'error_pages.py', 'maintenance.py'):
        path = V2 / name
        assert path.is_file(), f'{name} is listed for the scan but missing: update the list'
        urls = resource_urls_in_markup(path.read_text(encoding='utf-8'))
        if urls:
            bad[name] = urls
    assert not bad, 'third-party resource in server-written HTML:\n' + _report(bad)


def test_rendered_pages_reference_no_third_party_url(client):
    for path in ('/', '/no-such-page-292'):
        body = client.get(path).get_data(as_text=True)
        assert offending_urls(body) == [], f'{path} references a third-party URL'
        assert resource_urls_in_markup(body) == [], f'{path} loads a third-party resource'


@pytest.mark.parametrize('text', [
    '<script src="https://cdn.example.com/x.js"></script>',
    '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter">',
    '<img src="//tracker.example.net/p.gif">',
    "@import url('https://fonts.example.org/a.css');",
    "fetch('https://api.analytics.example/collect')",
    '<a href="https://example.com/">x</a>',
    '<a href="https://github.com/someone-else/repo">x</a>',
    '<link rel="stylesheet" href="https://evilwikimedia.org/a.css">',
    '<a href="https://evilwikimedia.org/">x</a>',
    '<script src="https://other-tool.toolforge.org/x.js"></script>',
    '<script src="https://evil-tool.toolforge.org/x.js"></script>',
    '<script src="https://toolforge.org/x.js"></script>',
    # Compiled JSX: a link-only host is not allowed outside an anchor, nor any other host in one.
    'jsx("link",{rel:"stylesheet",href:"https://creativecommons.org/x.css"})',
    'jsx("a",{href:"https://example.com/",children:"x"})',
    'jsx("a",{children:"x"}),jsx("link",{href:"https://creativecommons.org/x.css"})',
    'jsx("a",{children:"x"}),jsx("img",{src:"https://github.com/lgelauff/p.png"})',
    'jsx("img",{src:"https://creativecommons.org/i/cc0.png"})',
    # WebSocket URLs, and userinfo that puts an allowed name in front of another host.
    'new WebSocket("wss://socket.example.net/s")',
    'new WebSocket("ws://socket.example.net/s")',
    '<script src="https://en.wikipedia.org:x@evil.example/a.js"></script>',
    '<script src="https://wiki-polis.toolforge.org:x@evil.example/a.js"></script>',
    '<a href="https://creativecommons.org:x@evil.example/">x</a>',
    # Wikimedia is link-only: the CSP blocks every load from it (owner Q17, 2026-11-30).
    '<img src="https://upload.wikimedia.org/x.png">',
    '<script src="https://en.wikipedia.org/w/index.php?title=X&action=raw"></script>',
    '<link rel="stylesheet" href="https://meta.wikimedia.org/w/load.php?only=styles">',
    "@import url('https://www.mediawiki.org/a.css');",
    "fetch('https://www.wikidata.org/w/api.php')",
    'jsx("img",{src:"https://upload.wikimedia.org/x.png"})',
    'jsx("a",{children:"x"}),jsx("link",{href:"https://en.wikipedia.org/x.css"})',
    # A link-only URL as text is allowed only inside an anchor to that same URL (#569).
    '<p>https://meta.wikimedia.org/wiki/Talk:Proto</p>',
    '<a href="https://meta.wikimedia.org/wiki/A">https://meta.wikimedia.org/wiki/B</a>',
    '<a href="https://meta.wikimedia.org/wiki/A">see https://meta.wikimedia.org/wiki/A</a>',
    '<a href="https://meta.wikimedia.org/wiki/A">https://meta.wikimedia.org/wiki/a</a>',
    '<a data-href="https://meta.wikimedia.org/wiki/A">https://meta.wikimedia.org/wiki/A</a>',
    'jsx("a",{"data-href":"https://meta.wikimedia.org/wiki/A",children:"https://meta.wikimedia.org/wiki/A"})',
    '<a href="https://example.com/">https://example.com/</a>',
    '<a href="https://meta.wikimedia.org/x"><img src="https://meta.wikimedia.org/x">',
    'jsx("a",{href:"https://meta.wikimedia.org/wiki/A",children:"https://meta.wikimedia.org/wiki/B"})',
    'jsx("span",{title:"https://meta.wikimedia.org/wiki/A",children:"https://meta.wikimedia.org/wiki/A"})',
    'jsx("a",{href:"https://example.com/",children:"https://example.com/"})',
    'jsx("a",{href:"https://meta.wikimedia.org/wiki/A"}),jsx("img",{children:"https://meta.wikimedia.org/wiki/A"})',
])
def test_the_scanner_catches_third_party_references(text):
    assert offending_urls(text) or resource_urls_in_markup(text)


@pytest.mark.parametrize('text', [
    '<img srcset="/a.png 1x, https://cdn.example.com/b.png 2x">',
    "<img srcset='/a.png 1x,//cdn.example.com/b.png 2x'>",
    '<script src="https://en.wikipedia.org:x@evil.example/a.js"></script>',
    '<script src="https://wiki-polis.toolforge.org:x@evil.example/a.js"></script>',
    '<script src="wss://socket.example.net/s"></script>',
    '<img src="https://upload.wikimedia.org/x.png">',
    '<link rel="stylesheet" href="//en.wikipedia.org/x.css">',
])
def test_the_markup_scan_reads_every_resource_reference(text):
    # The Python-module scan uses only this function, so it must see past the first
    # srcset candidate and past userinfo on its own.
    assert resource_urls_in_markup(text)


@pytest.mark.parametrize('text', [
    '<link rel="stylesheet" href="/static/fonts/fonts.css">',
    '<script src="https://wiki-polis.toolforge.org/static/a.js"></script>',
    '<script src="https://wiki-polis-dev.toolforge.org/static/a.js"></script>',
    '<a href="https://creativecommons.org/publicdomain/zero/1.0/">CC0</a>',
    '<a href="https://meta.wikimedia.org/wiki/Special:Preferences#mw-prefsection-personal" target="_blank">x</a>',
    '<a href="https://nl.wikipedia.org/wiki/Wikipedia:Stemprocedure">x</a>',
    '<a href="https://www.mediawiki.org/wiki/Help:Contents">x</a>',
    'jsx("a",{href:"https://www.wikidata.org/wiki/Q1",children:"Q1"})',
    '<a href="https://github.com/lgelauff/wiki-polis/issues/new">issue</a>',
    '<svg xmlns="http://www.w3.org/2000/svg"></svg>',
    '// a comment with no address',
    # A JSX anchor as the bundler compiles it, with and without earlier props.
    'jsx("a",{href:"https://creativecommons.org/publicdomain/zero/1.0/",target:"_blank",children:"CC0"})',
    'e.jsx("a",{style:{color:"inherit"},className:"x",href:"https://creativecommons.org/publicdomain/zero/1.0/"})',
    'React.createElement("a",{"href":"https://github.com/lgelauff/wiki-polis/issues/new"},"issue")',
    '<img srcset="/a.png 1x, /b.png 2x">',
    'new WebSocket("wss://wiki-polis.toolforge.org/s")',
    # The address as the visible text of its own link, in source and as compiled JSX (#569).
    'contact <a href="https://meta.wikimedia.org/wiki/user:Example">https://meta.wikimedia.org/wiki/user:Example</a>.',
    'jsx("a",{href:"https://meta.wikimedia.org/wiki/user:Example",children:"https://meta.wikimedia.org/wiki/user:Example"})',
])
def test_the_scanner_accepts_our_own_wikimedia_and_allowed_links(text):
    assert offending_urls(text) == []
    assert resource_urls_in_markup(text) == []
