"""#631 part a: organizer texts are Markdown, rendered on the server and cleaned by nh3."""
from html.parser import HTMLParser

import pytest

from services.markdown_text import render_markdown


@pytest.mark.parametrize('markdown, html', [
    ('Plain text.', '<p>Plain text.</p>'),
    ('One **bold** and *italic* word.', '<p>One <strong>bold</strong> and <em>italic</em> word.</p>'),
    ('First line\nsecond line', '<p>First line<br>\nsecond line</p>'),
    ('One.\n\nTwo.', '<p>One.</p>\n<p>Two.</p>'),
    ('- a\n- b', '<ul>\n<li>a</li>\n<li>b</li>\n</ul>'),
    ('1. a\n2. b', '<ol>\n<li>a</li>\n<li>b</li>\n</ol>'),
    ('[Meta](https://meta.wikimedia.org "Title")',
     '<p><a href="https://meta.wikimedia.org" title="Title" rel="noopener">Meta</a></p>'),
    ('[Mail](mailto:a@example.org)', '<p><a href="mailto:a@example.org" rel="noopener">Mail</a></p>'),
    ('<https://example.org>', '<p><a href="https://example.org" rel="noopener">https://example.org</a></p>'),
    ('Tom & Jerry 1 < 2', '<p>Tom &amp; Jerry 1 &lt; 2</p>'),
])
def test_the_subset_renders(markdown, html):
    assert render_markdown(markdown) == html


class _Elements(HTMLParser):
    def __init__(self):
        super().__init__()
        self.elements = []

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))


@pytest.mark.parametrize('markdown', [
    '<script>alert(1)</script>',
    'Text <script>alert(1)</script> more',
    '<img src=x onerror=alert(1)>',
    '<a href="javascript:alert(1)">x</a>',
    '[x](javascript:alert(1))',
    '[x](JaVaScRiPt:alert(1))',
    '[x](data:text/html;base64,PHNjcmlwdD4=)',
    '[x](vbscript:msgbox(1))',
    '<div onclick="alert(1)">text</div>',
    '<p style="background:url(javascript:alert(1))">text</p>',
    '[x](https://example.org "a\\" onmouseover=\\"alert(1)")',
    '**[x](javascript:alert(1))**',
    '<svg onload=alert(1)>',
    '<iframe src="https://example.org"></iframe>',
])
def test_nothing_executable_survives(markdown):
    # Unsafe words may remain as visible text; what matters is the tags and attributes.
    parser = _Elements()
    parser.feed(render_markdown(markdown))
    for tag, attrs in parser.elements:
        assert tag in {'p', 'strong', 'em', 'a', 'ul', 'ol', 'li', 'br'}, (markdown, tag)
        assert set(attrs) <= {'href', 'title', 'rel'}, (markdown, attrs)
        href = (attrs.get('href') or '').strip().lower()
        assert not href or href.startswith(('http://', 'https://', 'mailto:', '/')), href


def test_typed_html_is_removed_and_its_text_kept():
    assert render_markdown('Hello <b>bold</b> world') == '<p>Hello bold world</p>'
    assert render_markdown('Typed <strong>tag</strong> here') == '<p>Typed tag here</p>'
    assert render_markdown('<div>Block text</div>') == 'Block text'
    assert render_markdown('<p>A <strong>typed</strong> block</p>') == 'A typed block'
    assert render_markdown('<script>secret()</script>') == ''


def test_other_link_schemes_lose_their_address():
    assert render_markdown('[x](ftp://example.org)') == '<p><a rel="noopener">x</a></p>'


def test_formatting_outside_the_subset_stays_text():
    assert render_markdown('# Heading') == '<p># Heading</p>'
    assert render_markdown('> quote') == '<p>&gt; quote</p>'
    assert render_markdown('`code`') == '<p>`code`</p>'
    assert '<img' not in render_markdown('![alt](https://example.org/x.png)')


@pytest.mark.parametrize('text', [None, '', '   \n  '])
def test_an_empty_text_renders_empty(text):
    assert render_markdown(text) == ''
