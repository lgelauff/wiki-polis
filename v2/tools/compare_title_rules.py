"""Privately compare the paused English title check with its predecessor (#712).

From v2, pipe a local stream of JSON lines into `python -m tools.compare_title_rules`.
Each line describes one submitted statement. A synthetic example follows.

    {"language": "en", "text": "Dogs bark", "logged_title": true}

The submission log records check names, without the text needed to replay a rule.
For a historical review, match authorized stored statements with their log entries
locally using the conversation and statement IDs. Drop the IDs before piping the
records here. Set logged_title to whether would_notice contained the name "title",
or omit it when there is no log entry. Never use unsubmitted drafts.

Output contains only aggregate counts for English submissions. "Before" means
the four-word rule before #712 and "logged" means the actual logged decision.
A disagreement is a case for review, not proof either rule was correct.
This tool accesses no service, writes no files and cannot unpause a check.
"""

import json
import sys
from collections.abc import Iterable

from services import statement_checks
from statement_advisor import _CLAIM_CUES, _words


def _before_712(text: str) -> bool:
    # The word splitter and claim cues have not changed. Question marks have
    # their own check and did not trigger a title notice then either.
    return (not statement_checks.CRITERIA['question'].run(text).noticed
            and 1 <= len(_words(text)) <= 4 and not _CLAIM_CUES.search(text))


def compare(lines: Iterable[str]) -> dict[str, dict[str, int]]:
    """Compare one statement at a time without retaining any text or identifiers."""
    def counts():
        return {'both': 0, 'previous_only': 0, 'current_only': 0, 'neither': 0}

    def tally(result, previous, current):
        if previous:
            key = 'both' if current else 'previous_only'
        else:
            key = 'current_only' if current else 'neither'
        result[key] += 1

    before, logged = counts(), counts()
    title = statement_checks.CRITERIA['title']
    for line in lines:
        row = json.loads(line)
        if (not isinstance(row, dict) or set(row) - {'language', 'text', 'logged_title'}
                or not isinstance(row.get('language'), str)
                or not isinstance(row.get('text'), str) or not row['text'].strip()
                or ('logged_title' in row and not isinstance(row['logged_title'], bool))):
            raise ValueError('Invalid input')
        if not title.supports(row['language']):
            continue
        text = row['text'].strip()
        current = title.run(text).noticed
        tally(before, _before_712(text), current)
        if 'logged_title' in row:
            tally(logged, row['logged_title'], current)
    return {'before': before, 'logged': logged}


def main() -> int:
    if sys.stdin.isatty() or len(sys.argv) != 1:
        print('Pipe submitted statements as JSON lines on standard input.', file=sys.stderr)
        return 2
    try:
        counts = compare(sys.stdin)
    except (ValueError, RecursionError, OSError):
        # No exception details or partial counts when a record cannot be read.
        print('Invalid input. No comparison produced.', file=sys.stderr)
        return 1
    print(json.dumps(counts))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
