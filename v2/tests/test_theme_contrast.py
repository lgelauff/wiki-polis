"""Both parts of the SPA cascade should follow the chosen theme (#721)."""

from pathlib import Path

import tinycss2

from tests.css_colors import contrast, rgb

V2 = Path(__file__).resolve().parents[1]


def _theme():
    tokens = {}
    for path in (V2 / 'frontend/src/styles.css', V2 / 'static/style.css'):
        rules = tinycss2.parse_stylesheet(path.read_text(encoding='utf-8'), skip_comments=True)
        for rule in rules:
            if rule.type != 'at-rule' or rule.lower_at_keyword != 'media':
                continue
            media = tinycss2.serialize(rule.prelude)
            assert 'prefers-color-scheme' not in media, 'static/theme.js reads the device setting'
            if 'forced-colors: none' not in media:
                continue
            assert 'screen' in media
            for root in tinycss2.parse_rule_list(rule.content):
                if root.type != 'qualified-rule' or tinycss2.serialize(root.prelude).strip() != ':root[data-theme="dark"]':
                    continue
                for item in tinycss2.parse_declaration_list(root.content):
                    if item.type == 'declaration':
                        tokens[item.name] = tinycss2.serialize(item.value).strip()
    assert tokens['color-scheme'] == 'dark'
    return tokens


def test_dark_text_controls_and_opinion_colours():
    theme = _theme()

    def color(name):
        return rgb(theme['--' + name], theme)

    def check(fg, bg, minimum=4.5):
        ratio = contrast(color(fg), color(bg))
        assert ratio >= minimum, f'{fg} on {bg} has contrast {ratio:.2f}'

    for background in ('bg', 'paper', 'surface', 'surface2', 'surface3', 'demo-fill'):
        for text in ('ink', 'body', 'muted', 'pass', 'spot', 'blue-dark', 'civic',
                     'signal', 'success', 'danger', 'consensus', 'dissent', 'agree', 'disagree'):
            check(text, background)
        for outline in ('hairline', 'rule', 'opinion-pass-edge', 'flow-copy'):
            check(outline, background, 3)
    for solid in ('ink', 'accent', 'spot', 'pass', 'civic', 'agree', 'disagree',
                  'blue-dark', 'success', 'danger', 'warning-action', 'opinion-pass-edge'):
        check('on-solid', solid)
    for tone in ('error', 'warning', 'success', 'info'):
        check(tone + '-text', tone + '-fill')
        check(tone + '-edge', tone + '-fill', 3)
    for opinion in ('agree', 'disagree'):
        # Opposing text labels appear on their own tinted backgrounds.
        foreground = color(opinion)
        tint = tuple(.12 * a + .88 * b for a, b in zip(foreground, color('surface')))
        assert contrast(foreground, tint) >= 4.5
    check('opinion-pass', 'surface', 3)
    check('blue-dark', 'demo-fill')
    check('success', 'success-hover')
