"""The two ways through step 1 of argument mapping look like equal buttons (GitHub #461),
and the colour tokens the progress-circle contrast test uses match style.css (#464).

"Add your argument …" was a dashed box in muted text and "Nothing to add" a borderless link,
so participants did not see either as something to press, or skipping as a choice. jsdom
applies no stylesheet, so the vitest suite cannot see this; this reads style.css.
"""

import re
from pathlib import Path

import tinycss2

from tests.css_colors import contrast, rgb

V2 = Path(__file__).resolve().parents[1]
STYLE_CSS = V2 / 'static' / 'style.css'
PANEL_TEST = V2 / 'frontend' / 'src' / 'features' / 'legacy' / 'argument-mapping-panel.test.tsx'
ADD = '.at-contribute--idle'
SKIP = '.at-direct-skip'
# Every class the two idle buttons carry (argument-mapping-panel.tsx, Contribution).
BUTTON_CLASSES = ('.at-contribute', ADD, '.contribute-affordance', SKIP, '.contribute-direct-skip')
LOOK = {'border', 'border-color', 'border-style', 'border-width', 'background', 'background-color', 'color'}


def _rules():
    """(selectors, declarations) for every top-level rule in style.css."""
    for node in tinycss2.parse_stylesheet(
        STYLE_CSS.read_text(encoding='utf-8'), skip_comments=True, skip_whitespace=True,
    ):
        if node.type != 'qualified-rule':
            continue
        selectors = [part.strip() for part in tinycss2.serialize(node.prelude).split(',')]
        declarations = {
            decl.lower_name: tinycss2.serialize(decl.value).strip()
            for decl in tinycss2.parse_declaration_list(
                node.content, skip_comments=True, skip_whitespace=True,
            )
            if decl.type == 'declaration'
        }
        yield selectors, declarations


def _resting_target(selector: str) -> bool:
    """Whether the selector's last compound picks out one of the buttons in its resting state
    (no :hover, :focus-visible, :disabled …)."""
    last = re.split(r'\s+|>|\+|~', selector.strip())[-1]
    if ':' in last:
        return False
    classes = re.findall(r'\.[\w-]+', last)
    return any(cls in BUTTON_CLASSES for cls in classes)


def test_add_and_nothing_to_add_share_one_button_style():
    """One rule styles both, so neither can drift back to a lesser look on its own."""
    shared = [declarations for selectors, declarations in _rules()
              if ADD in selectors and SKIP in selectors]

    assert shared, f'no rule styles {ADD} and {SKIP} together'
    style = shared[0]
    assert 'solid' in style.get('border', ''), 'a button has a solid edge, not a dashed or no border'
    assert style.get('background') not in (None, 'transparent', 'none')
    assert style.get('cursor') == 'pointer'


def _root_tokens() -> dict:
    return next(declarations for selectors, declarations in _rules() if selectors == [':root'])


def test_the_idle_buttons_edge_stands_out_from_the_fill_and_the_page():
    """WCAG 1.4.11: the edge is what makes the idle buttons read as buttons, so it needs
    3:1 against the button's own fill and the page behind it. A faint tint failed this."""
    tokens = _root_tokens()
    style = next(declarations for selectors, declarations in _rules()
                 if ADD in selectors and SKIP in selectors)
    edge = style.get('border-color') or re.sub(r'^\S+\s+\S+\s+', '', style['border'])
    fill = rgb(style['background'], tokens)
    for name, behind in (('the button fill', fill), ('the page', rgb(tokens['--bg'], tokens))):
        ratio = contrast(rgb(edge, tokens, behind), behind)
        assert ratio >= 3, f'idle button edge {edge} is {ratio:.2f}:1 against {name}'


def test_no_other_rule_gives_either_button_its_own_resting_look():
    """Apart from the shared rule, no rule on any class the buttons carry, however it is
    qualified, sets an edge, fill or text colour for the resting state (hover, focus and
    disabled may). The old dashed green/red box came from such a rule."""
    for selectors, declarations in _rules():
        if ADD in selectors and SKIP in selectors:
            continue
        clash = LOOK & declarations.keys()
        for selector in selectors:
            assert not (clash and _resting_target(selector)), (
                f'{selector} restyles an idle argument button on its own: {sorted(clash)}'
            )


def test_the_circle_contrast_test_uses_the_colours_style_css_defines():
    """The vitest contrast check copies :root colours (vite will not serve style.css to it).
    A changed token must change the copy too, or that test checks stale colours."""
    root = next(declarations for selectors, declarations in _rules() if selectors == [':root'])
    table = re.search(r'const TOKENS[^{]*\{(.*?)\};', PANEL_TEST.read_text(encoding='utf-8'), re.S)
    assert table, 'no TOKENS table in the panel test'
    copied = dict(re.findall(r"'(--[\w-]+)':\s*'(#[0-9a-fA-F]{6})'", table.group(1)))

    assert copied, 'the TOKENS table is empty'
    for name, value in copied.items():
        assert root.get(name, '').lower() == value.lower(), f'{name}: test has {value}, style.css {root.get(name)}'


def test_the_argument_guidance_line_reads_as_text_not_as_a_hint():
    """The guidance line above the argument box (#401) takes the body-text colour, not the
    muted hint tone, so it does not run together with the field's placeholder."""
    colours = [declarations.get('color') for selectors, declarations in _rules()
               if '.contribute-guidance' in selectors]

    assert colours, 'no rule styles .contribute-guidance'
    assert colours[-1] in ('var(--body)', 'var(--ink)'), f'guidance colour is {colours[-1]}'


def test_a_finished_panel_keeps_the_header_that_opens_it_again():
    """The header is the only control that reopens the arguments, and the navigation the only
    way to the other statements, so a folded panel may hide neither."""
    hidden = {
        selector for selectors, declarations in _rules()
        if declarations.get('display') == 'none'
        for selector in selectors if '.at-panel--done' in selector
    }
    assert any(selector.endswith('.at-cols') for selector in hidden)
    assert not [s for s in hidden if s.endswith(('.at-head', '.at-nav', '.at-circles-legend'))]
