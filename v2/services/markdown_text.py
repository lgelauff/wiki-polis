"""Organizer texts written in Markdown: the introduction and the closing text (#631).

They are stored as Markdown, as typed. ``render_markdown`` is the one way they reach a
page: Markdown is rendered on the server and the result goes through nh3, so no path
shows stored text without the clean-up.

The subset: paragraphs, line breaks, bold, italic, links, bulleted and numbered lists.
Headings, images, tables, code and quotes are not rendered; what is typed for them stays
visible as text. Typed HTML is removed: its tags are dropped and its text is kept, except
the content of script and style elements. Links keep http, https and mailto addresses
and relative ones; others are dropped. Every link gets ``rel="noopener"``.
"""
from __future__ import annotations

from functools import cache

import nh3

ALLOWED_TAGS = {'p', 'strong', 'em', 'a', 'ul', 'ol', 'li', 'br'}
ALLOWED_ATTRIBUTES = {'a': {'href', 'title'}}
URL_SCHEMES = {'http', 'https', 'mailto'}

_RULES = [
    'list', 'paragraph', 'newline', 'escape', 'emphasis', 'link', 'autolink',
    'entity', 'html_inline', 'html_block',
]


def _drop_inline_html(renderer, tokens, idx, options, env):
    return ''


def _html_block_as_text(renderer, tokens, idx, options, env):
    # A block typed as HTML keeps only its text; nh3 drops script and style content.
    return nh3.clean(tokens[idx].content, tags=set(), strip_comments=True) + '\n'


@cache
def _markdown():
    from markdown_it import MarkdownIt

    parser = MarkdownIt('zero', {'breaks': True, 'html': True}).enable(_RULES)
    parser.add_render_rule('html_inline', _drop_inline_html)
    parser.add_render_rule('html_block', _html_block_as_text)
    return parser


def render_markdown(text: str | None) -> str:
    """Safe HTML for an organizer text stored as Markdown; '' for an empty text."""
    if not text or not text.strip():
        return ''
    html = _markdown().render(text)
    return nh3.clean(
        html, tags=ALLOWED_TAGS, attributes=ALLOWED_ATTRIBUTES, url_schemes=URL_SCHEMES,
        link_rel='noopener', strip_comments=True,
    ).strip()
