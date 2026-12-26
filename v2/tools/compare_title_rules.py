"""Privately compare decisions on submitted statements (#712 and #559).

From v2, pipe local JSON lines into `python -m tools.compare_title_rules`.
The original English title comparison accepts an optional logged_title.

    {"language": "en", "text": "Dogs bark", "logged_title": true}

Use --paused to compare every supported paused check against the log instead.
Each line must include the complete list of names, [] for a logged dash.

    {"language": "en", "text": "The trees need more water.", "would_notice": ["specific"]}

An operator with authorization to read both sources can match submissions to
their log entries locally using the conversation and statement IDs. Remove the
IDs before piping the records here. Never use unsubmitted drafts.

Only aggregate counts leave the tool. A disagreement calls for review and
does not establish which decision was correct. No service access or writes.
"""

import json
import re
import sys
from collections.abc import Iterable

from services import statement_checks
from statement_advisor import _CLAIM_CUES, _words


def _before_712(text: str) -> bool:
    # Preserve the old end-of-question test as well as the four-word rule.
    # Today a question can also end with closing quotation marks.
    return (not re.search(r'[?？؟;]$', text)
            and 1 <= len(_words(text)) <= 4 and not _CLAIM_CUES.search(text))


def _counts():
    return {'both': 0, 'previous_only': 0, 'current_only': 0, 'neither': 0}


def _tally(result, previous, current):
    if previous:
        key = 'both' if current else 'previous_only'
    else:
        key = 'current_only' if current else 'neither'
    result[key] += 1


def _record(line: str, decision: str) -> dict:
    row = json.loads(line)
    if (not isinstance(row, dict) or set(row) - {'language', 'text', decision}
            or not isinstance(row.get('language'), str)
            or not isinstance(row.get('text'), str) or not row['text'].strip()):
        raise ValueError('Invalid input')
    if decision == 'would_notice':
        names = row.get(decision)
        if (not isinstance(names, list)
                or any(not isinstance(n, str) or n not in statement_checks.PAUSED for n in names)
                or len(set(names)) != len(names)):
            raise ValueError('Invalid rule list')
    elif decision in row and not isinstance(row[decision], bool):
        raise ValueError('Invalid decision')
    return row


def compare(lines: Iterable[str]) -> dict[str, dict[str, int]]:
    """Compare the pre-#712 rule and optional logged decisions with today's rule."""
    before, logged = _counts(), _counts()
    title = statement_checks.CRITERIA['title']
    for line in lines:
        row = _record(line, 'logged_title')
        if not title.supports(row['language']):
            continue
        text = row['text'].strip()
        current = title.run(text, row['language']).noticed
        _tally(before, _before_712(text), current)
        if 'logged_title' in row:
            _tally(logged, row['logged_title'], current)
    return {'before': before, 'logged': logged}


def compare_paused(lines: Iterable[str]) -> dict[str, dict[str, int]]:
    """Skip unsupported rules instead of treating them as negative decisions."""
    totals = {name: _counts() for name in sorted(statement_checks.PAUSED)}
    for line in lines:
        row = _record(line, 'would_notice')
        current = statement_checks.would_notice(row['text'].strip(), row['language'])
        for name, result in totals.items():
            if statement_checks.CRITERIA[name].supports(row['language']):
                _tally(result, name in row['would_notice'], name in current)
    return totals


def main() -> int:
    if sys.stdin.isatty() or sys.argv[1:] not in ([], ['--paused']):
        print('Pipe submitted statements as JSON lines on standard input.', file=sys.stderr)
        return 2
    try:
        counts = compare_paused(sys.stdin) if sys.argv[1:] else compare(sys.stdin)
    except (ValueError, RecursionError, OSError):
        # No exception details or partial counts when a record cannot be read.
        print('Invalid input. No comparison produced.', file=sys.stderr)
        return 1
    print(json.dumps(counts))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
