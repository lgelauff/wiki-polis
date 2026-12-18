"""Two blocks that widened the page at 360 px (Q92).

The practice banner on a conversation page reused the header pill (.mode-lock), which keeps
its text on one line, so its full sentence made the page about 800 px wide. And on /privacy
the contact URL could not break. jsdom applies no stylesheet, so the vitest suite cannot see
this; like test_space_warn_css.py, this reads style.css and the component.
"""

from pathlib import Path

from tests.test_space_warn_css import _rules

WORKSPACE_PAGE = (
    Path(__file__).resolve().parents[1]
    / 'frontend' / 'src' / 'features' / 'legacy' / 'conversation-workspace-page.tsx'
)


def test_practice_banner_wraps_its_sentence():
    banner = _rules()['.mode-lock--banner']
    assert banner.get('white-space') == 'normal'
    assert banner.get('overflow-wrap') in ('anywhere', 'break-word')


def test_practice_banner_on_the_page_uses_the_wrapping_class():
    source = WORKSPACE_PAGE.read_text(encoding='utf-8')
    banner_lines = [line for line in source.splitlines() if "msg('conv-demo-mode-lock')" in line]
    assert banner_lines, 'the practice banner moved; update this test'
    assert all('mode-lock--banner' in line for line in banner_lines)


def test_landing_sections_break_long_links():
    assert _rules()['.landing-section'].get('overflow-wrap') in ('anywhere', 'break-word')
