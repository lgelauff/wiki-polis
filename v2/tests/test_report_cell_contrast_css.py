"""The participant count on a shaded cell of the report's two-statement table is readable.

The grey behind it gets darker with the share, up to 60% of the muted colour, and muted text
on that grey fell to 3.9:1 at a share of 50%. jsdom applies no stylesheet, so this reads
style.css.
"""

import re

from tests.test_space_warn_css import _rules


def _rgb(value):
    return [int(value.strip()[i:i + 2], 16) for i in (1, 3, 5)]


def _luminance(rgb):
    linear = [c / 12.92 if c <= .03928 else ((c + .055) / 1.055) ** 2.4 for c in (v / 255 for v in rgb)]
    return .2126 * linear[0] + .7152 * linear[1] + .0722 * linear[2]


def test_the_count_keeps_its_contrast_on_the_darkest_cell():
    rules = _rules()
    root = rules[':root']
    colour = rules['.lens-grid td.lens-cell--shaded .lens-cell-count']['color']
    text = _rgb(root[re.fullmatch(r'var\((--[\w-]+)\)', colour)[1]])
    muted, page = _rgb(root['--muted']), _rgb(root['--bg'])
    darkest = [m * .6 + p * .4 for m, p in zip(muted, page)]
    light, dark = sorted((_luminance(text), _luminance(darkest)), reverse=True)
    assert (light + .05) / (dark + .05) >= 4.5
