#!/usr/bin/env python3
"""Build the flowchart SVG exports from templates/ and the message catalogue.

Every text slot in a template is a ``<text data-slot="flow-…">`` element. It becomes a
``<switch>`` with one child per language in v2/i18n/*.json (qqq skipped) that has the key,
English among them as ``systemLanguage="en"``, and the English text again last without
``systemLanguage`` as the default, as Wikimedia Commons expects. A viewer or Commons
(``?lang=xx``) then shows the reader's language. ``{{key}}`` elsewhere in a template (title,
desc, aria-label) is filled with the English text.

Slot attributes, removed from the output:
  data-chars  word-wrap budget per line, in characters
  data-y      baselines per line count, e.g. "222|214,230": one line at 222, two at 214/230
  data-upper  render the text in capitals

A text that needs more lines than the slot has is still written, but reported as a warning.

Run: python3 v2/figures/flowchart/build_translated_svgs.py   (stdlib only, any folder)
     --help / -h prints this text and builds nothing.
"""
import json
import re
import sys
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent
I18N = HERE.parent.parent / 'i18n'
TEMPLATES = HERE / 'templates'
SLOT = re.compile(r'<text ([^>]*)></text>')
FILL = re.compile(r'\{\{([a-z0-9-]+)\}\}')


def load_catalogue():
    langs = {}
    for path in sorted(I18N.glob('*.json')):
        if path.stem == 'qqq':
            continue
        langs[path.stem] = {k: v for k, v in json.loads(path.read_text(encoding='utf-8')).items()
                            if not k.startswith('@')}
    return langs


def greedy_lines(words, budget):
    lines, cur = [], ''
    for w in words:
        if cur and len(cur) + 1 + len(w) > budget:
            lines.append(cur)
            cur = w
        else:
            cur = f'{cur} {w}' if cur else w
    return lines + [cur] if cur else lines


def wrap(text, budget):
    """Fewest lines within the budget, then the most even split of the words over them."""
    words = text.split()
    n = len(greedy_lines(words, budget))
    if n <= 1:
        return [' '.join(words)]
    best = None

    def split(rest, k):
        if k == 1:
            yield [' '.join(rest)]
            return
        for i in range(1, len(rest) - k + 2):
            for tail in split(rest[i:], k - 1):
                yield [' '.join(rest[:i])] + tail

    if len(words) <= 24:
        for cand in split(words, n):
            if max(map(len, cand)) <= budget and (best is None or max(map(len, cand)) < max(map(len, best))):
                best = cand
    return best or greedy_lines(words, budget)


def attrs_of(raw):
    return dict(re.findall(r'([\w:-]+)="([^"]*)"', raw))


def render_slot(raw, langs, warnings, name):
    a = attrs_of(raw)
    key, budget = a['data-slot'], int(a['data-chars'])
    layouts = [[y for y in opt.split(',')] for opt in a['data-y'].split('|')]
    keep = re.sub(r'\s*data-[\w-]+="[^"]*"', '', raw).strip()
    x = a.get('x', '0')
    children = []
    order = [lang for lang in langs if lang != 'en'] + ['en', None]  # None = default child
    for lang in order:
        text = langs[lang or 'en'].get(key)
        if text is None:
            if lang == 'en':
                sys.exit(f'{name}: en.json has no "{key}"')
            continue
        if a.get('data-upper'):
            text = text.upper()
        lines = wrap(text, budget)
        too_long = len(lines) > len(layouts[-1]) or (len(lines) == 1 and len(text) > budget)
        if too_long and lang is not None:  # the default repeats en: warn once, still write it
            warnings.append(f'{name}: [{lang}] {key} needs {len(lines)} line(s) of max {budget} chars, '
                            f'slot has {len(layouts[-1])}: {text!r}')
        ys = next((opt for opt in layouts if len(opt) == len(lines)), layouts[-1])
        lang_attr = '' if lang is None else f' systemLanguage="{lang}"'
        if len(lines) == 1:
            body = escape(lines[0])
            y_attr = f' y="{ys[0]}"'
        else:
            # line step from the slot's own baselines, or 1.25 x font size for a one-baseline slot
            step = (float(ys[-1]) - float(ys[-2]) if len(ys) > 1
                    else float(a.get('font-size', '12')) * 1.25)
            ys = ys + [f'{float(ys[-1]) + step * i:g}' for i in range(1, len(lines) - len(ys) + 1)]
            body = ''.join(f'<tspan x="{x}" y="{y}">{escape(line)}</tspan>' for y, line in zip(ys, lines))
            y_attr = ''
        children.append(f'<text{lang_attr}{y_attr} {keep}>{body}</text>')
    return '<switch>' + ''.join(children) + '</switch>'


def build(template, langs, warnings):
    src = template.read_text(encoding='utf-8')

    def slot(m):
        if 'data-slot=' not in m.group(1):
            return m.group(0)
        return render_slot(m.group(1), langs, warnings, template.name)

    out = SLOT.sub(slot, src)
    out = FILL.sub(lambda m: escape(langs['en'][m.group(1)], {'"': '&quot;'}), out)
    target = HERE / template.name
    target.write_text(out, encoding='utf-8')
    return target


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if args and args[0] in ('-h', '--help'):
        print(__doc__.strip())
        return 0
    if args:
        print(f'unknown argument(s): {" ".join(args)}; this script takes none (see --help)', file=sys.stderr)
        return 2
    langs = load_catalogue()
    warnings = []
    for template in sorted(TEMPLATES.glob('*.svg')):
        print('wrote', build(template, langs, warnings))
    print('languages:', ', '.join(langs))
    for w in warnings:
        print('WARNING', w, file=sys.stderr)
    return 0


if __name__ == '__main__':
    sys.exit(main())
