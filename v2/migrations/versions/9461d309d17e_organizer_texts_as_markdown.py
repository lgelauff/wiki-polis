"""introduction and closing texts are stored as Markdown (#631 part a)

Revision ID: 9461d309d17e
Revises: e9f0a1b2c3d4
Create Date: 2026-12-17 00:30:00.000000

conversations.intro_text and conversations.outro_text held HTML, cleaned by nh3 to
p, strong, em, a, ul, ol, li and br. They now hold Markdown, and the page gets HTML
rendered from it on the server (services/markdown_text.py). This converts every stored
text once: paragraphs, line breaks, bold, italic, links and lists become their Markdown
form, and text that Markdown would read as formatting is escaped.

Check first, on each server, before migrating: ``flask markdown-check`` (read-only)
prints every text whose converted form would not render to the same thing, with the
text before and after. Fix those texts by hand, then migrate. The check and this
migration use the same functions below, so what the check reports is what happens.

Everything here is frozen on purpose: a later change to the page renderer must not change
what this migration does.

Rollback: the downgrade renders the stored Markdown back to HTML with the same subset,
so the old code shows the texts as before.
"""
from __future__ import annotations

import logging
import re
from html.parser import HTMLParser
from urllib.parse import unquote

from alembic import op
import nh3
import sqlalchemy as sa
from markdown_it import MarkdownIt


revision = '9461d309d17e'
down_revision = 'e9f0a1b2c3d4'
branch_labels = None
depends_on = None

COLUMNS = ('intro_text', 'outro_text')

log = logging.getLogger('alembic.runtime.migration')

# --- Markdown to HTML (a frozen copy of services/markdown_text.py) ---------------------

_TAGS = {'p', 'strong', 'em', 'a', 'ul', 'ol', 'li', 'br'}
_ATTRIBUTES = {'a': {'href', 'title'}}
_SCHEMES = {'http', 'https', 'mailto'}
_MARKDOWN = MarkdownIt('zero', {'breaks': True, 'html': True}).enable([
    'list', 'paragraph', 'newline', 'escape', 'emphasis', 'link', 'autolink',
    'entity', 'html_inline', 'html_block',
])
_MARKDOWN.add_render_rule('html_inline', lambda renderer, tokens, idx, options, env: '')
_MARKDOWN.add_render_rule(
    'html_block',
    lambda renderer, tokens, idx, options, env:
        nh3.clean(tokens[idx].content, tags=set(), strip_comments=True) + '\n',
)


def render(markdown: str | None) -> str:
    if not markdown or not markdown.strip():
        return ''
    return nh3.clean(
        _MARKDOWN.render(markdown), tags=_TAGS, attributes=_ATTRIBUTES,
        url_schemes=_SCHEMES, link_rel='noopener', strip_comments=True,
    ).strip()


# --- stored HTML to Markdown ------------------------------------------------------------

class _Tree(HTMLParser):
    """The HTML as nested (tag, attrs, children) tuples; text as str."""

    _VOID = {'br'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root: list = []
        self._open: list = [('', {}, self.root)]

    def handle_starttag(self, tag, attrs):
        node = (tag, dict(attrs), [])
        self._open[-1][2].append(node)
        if tag not in self._VOID:
            self._open.append(node)

    def handle_startendtag(self, tag, attrs):
        self._open[-1][2].append((tag, dict(attrs), []))

    def handle_endtag(self, tag):
        for depth in range(len(self._open) - 1, 0, -1):
            if self._open[depth][0] == tag:
                del self._open[depth:]
                return

    def handle_data(self, data):
        self._open[-1][2].append(data)


_SPECIAL = re.compile(r'([\\*_\[\]<>&])')
# HTML collapses only these; a no-break space (U+00A0) is kept.
_HTML_SPACE = re.compile(r'[ \t\n\r\f]+')
_BULLET_START = re.compile(r'^([-+])(?=\s|$)')
_NUMBER_START = re.compile(r'^(\d+)([.)])(?=\s|$)')
_BLOCKS = {'p', 'ul', 'ol', 'li'}


def _escape(text: str) -> str:
    return _SPECIAL.sub(r'\\\1', _HTML_SPACE.sub(' ', text))


def _destination(href: str) -> str:
    for char, code in (('\\', '%5C'), (' ', '%20'), ('\t', '%09'), ('\n', '%0A'), ('\r', '%0D'),
                       ('(', '%28'), (')', '%29'), ('<', '%3C'), ('>', '%3E')):
        href = href.replace(char, code)
    return href


def _merge_marks(nodes) -> list:
    """Adjacent <em>a</em><em>b</em> as one <em>ab</em>: '*a**b*' would not read back."""
    merged: list = []
    for node in nodes:
        if (not isinstance(node, str) and node[0] in ('strong', 'em') and merged
                and not isinstance(merged[-1], str) and merged[-1][0] == node[0]):
            merged[-1] = (node[0], {}, merged[-1][2] + node[2])
        else:
            merged.append(node)
    return merged


def _inline(nodes) -> str:
    out = []
    for node in _merge_marks(nodes):
        if isinstance(node, str):
            out.append(_escape(node))
            continue
        tag, attrs, children = node
        if tag == 'br':
            out.append('\n')
            continue
        inner = _inline(children)
        if tag in ('strong', 'em') and inner.strip():
            core = inner.strip()
            lead = inner[:len(inner) - len(inner.lstrip())]
            trail = inner[len(inner.rstrip()):]
            mark = '**' if tag == 'strong' else '*'
            out.append(f'{lead}{mark}{core}{mark}{trail}')
        elif tag == 'a' and attrs.get('href') and inner.strip():
            title = attrs.get('title')
            title_part = ' "' + title.replace('\\', '\\\\').replace('"', '\\"') + '"' if title else ''
            out.append(f'[{inner.strip()}]({_destination(attrs["href"])}{title_part})')
        else:
            out.append(inner)
    return ''.join(out)


def _paragraph(nodes) -> str:
    lines = []
    for line in _inline(nodes).split('\n'):
        line = line.strip()
        if line:
            line = _BULLET_START.sub(r'\\\1', line)
            lines.append(_NUMBER_START.sub(r'\1\\\2', line))
    return '\n'.join(lines)


def _list(tag, children) -> str:
    items = []
    number = 0
    for child in children:
        if isinstance(child, str) and not child.strip():
            continue
        number += 1
        marker = f'{number}. ' if tag == 'ol' else '- '
        content = child[2] if not isinstance(child, str) and child[0] == 'li' else [child]
        body = _blocks(content, tight=True)
        pad = ' ' * len(marker)
        lines = body.split('\n') if body else ['']
        items.append(marker + lines[0] + ''.join('\n' + (pad + line if line else '') for line in lines[1:]))
    return '\n'.join(items)


def _blocks(nodes, tight: bool = False) -> str:
    blocks: list[str] = []
    run: list = []

    def flush():
        if run:
            text = _paragraph(run)
            if text:
                blocks.append(('p', text))
            run.clear()

    for node in nodes:
        if isinstance(node, str) or node[0] not in _BLOCKS:
            run.append(node)
            continue
        flush()
        tag, _attrs, children = node
        if tag in ('ul', 'ol'):
            text = _list(tag, children)
            if text:
                blocks.append(('list', text))
        else:
            text = _blocks(children, tight=tight)
            if text:
                blocks.append(('p', text))
    flush()
    out = ''
    for index, (kind, text) in enumerate(blocks):
        if index:
            out += '\n' if tight and kind == 'list' else '\n\n'
        out += text
    return out


def to_markdown(html: str | None) -> str:
    """The Markdown form of a stored HTML text."""
    if not html or not html.strip():
        return ''
    tree = _Tree()
    tree.feed(html)
    tree.close()
    return _blocks(tree.root)


# --- comparing what a reader sees -------------------------------------------------------

class _Visible(HTMLParser):
    _STRUCTURE = {'ul', 'ol', 'li'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tokens: list = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'p':
            self.tokens.append('BLOCK')
        elif tag == 'br':
            self.tokens.append('BR')
        elif tag == 'a':
            self.tokens.append(('a', unquote(attrs.get('href') or ''), attrs.get('title') or ''))
        elif tag in self._STRUCTURE or tag in ('strong', 'em'):
            self.tokens.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag == 'p':
            self.tokens.append('BLOCK')
        elif tag in self._STRUCTURE or tag in ('strong', 'em', 'a'):
            self.tokens.append('/' + tag)

    def handle_data(self, data):
        self.tokens.append(('text', data))


def visible(html: str | None) -> tuple:
    """What a reader sees, as tokens: whitespace and paragraph tags inside lists ignored."""
    parser = _Visible()
    parser.feed(html or '')
    parser.close()
    joined: list = []
    for token in parser.tokens:
        # </em><em> with nothing between reads as one emphasis.
        if joined and token in ('strong', 'em') and joined[-1] == '/' + token:
            joined.pop()
            continue
        if (isinstance(token, tuple) and token[0] == 'text' and joined
                and isinstance(joined[-1], tuple) and joined[-1][0] == 'text'):
            joined[-1] = ('text', joined[-1][1] + token[1])
            continue
        joined.append(token)
    merged: list = []
    for token in joined:
        if isinstance(token, tuple) and token[0] == 'text':
            text = _HTML_SPACE.sub(' ', token[1]).strip(' ')
            if text:
                merged.append(('text', text))
        else:
            merged.append(token)
    out: list = []
    for token in merged:
        structural = token in ('ul', 'ol', 'li', '/ul', '/ol', '/li')
        if token == 'BLOCK' and (not out or out[-1] == 'BLOCK' or out[-1] in (
                'ul', 'ol', 'li', '/ul', '/ol', '/li')):
            continue
        if structural and out and out[-1] == 'BLOCK':
            out.pop()
        out.append(token)
    while out and out[-1] == 'BLOCK':
        out.pop()
    # A line break at the very start or end of a block shows nothing.
    edges = ('BLOCK', 'ul', 'ol', 'li', '/ul', '/ol', '/li')
    kept = [token for index, token in enumerate(out) if token != 'BR' or (
        0 < index < len(out) - 1 and out[index - 1] not in edges and out[index + 1] not in edges)]
    return tuple(kept)


def changes(html: str | None) -> tuple[str, str] | None:
    """(Markdown, its rendering) when the rendering would not look like *html*; else None."""
    markdown = to_markdown(html)
    rendered = render(markdown)
    if visible(rendered) == visible(html):
        return None
    return markdown, rendered


# --- the migration ----------------------------------------------------------------------

def _convert(bind, convert) -> None:
    rows = bind.execute(sa.text(
        'SELECT id, intro_text, outro_text FROM conversations'
    )).fetchall()
    changed = 0
    for row in rows:
        values = {}
        for column, value in zip(COLUMNS, row[1:]):
            if value is None:
                continue
            new = convert(value)
            if new != value:
                values[column] = new
        if values:
            assignments = ', '.join(f'{column} = :{column}' for column in values)
            bind.execute(sa.text(
                f'UPDATE conversations SET {assignments} WHERE id = :id'
            ), {**values, 'id': row[0]})
            changed += 1
    log.info('organizer texts: %d of %d consultations rewritten', changed, len(rows))


def upgrade():
    _convert(op.get_bind(), to_markdown)


def downgrade():
    _convert(op.get_bind(), render)
