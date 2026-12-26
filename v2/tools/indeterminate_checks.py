"""Count inconclusive canivote answers in a local slice of the operator JSON logs.

From v2, run python -m tools.indeterminate_checks < operator-log.jsonl.
Use a bounded, non-overlapping time window. Keep both input and output private.
A check may have several unmeasured metrics. Each counts once for that check.
The live rate divides inconclusive answers by valid replies. Failed attempts and
historical warnings are separate. No counts refer to people. Older events may have
no conversation ID. The triggering consultation need not be the only one using
a cached decision. No account IDs, source lines or exception messages are emitted.
"""

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable

# Parse only the call counter and warning formats from services.eligibility. Refuse
# unexpected text rather than copying arbitrary log messages into the report.
_LIVE = re.compile(
    r'eligibility live policy=([a-zA-Z0-9._:-]{1,80}) '
    r'outcome=(failed|conclusive|indeterminate) kept=([01]) '
    r'metrics=([a-zA-Z0-9._:-]{1,80}(?:,[a-zA-Z0-9._:-]{1,80})*)'
)
_EVENT = re.compile(
    r'eligibility (check indeterminate|re-check indeterminate, kept eligible) '
    r'policy=([a-zA-Z0-9._:-]{1,80}) participant_id=[0-9]+ '
    r'metrics=([a-zA-Z0-9._:-]+(?:,[a-zA-Z0-9._:-]+)*)'
)


def summarize(lines: Iterable[str]) -> dict:
    groups = {}
    live = {}
    malformed = 0
    for line in lines:
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            malformed += 1
            continue
        if not isinstance(event, dict) or event.get('service') != 'wiki-polis':
            continue
        message = event.get('message')
        if not isinstance(message, str) or not message.startswith('eligibility '):
            continue
        conversation = event.get('conversation_id')
        if type(conversation) is not int:
            conversation = None
        if message.startswith('eligibility live '):
            match = _LIVE.fullmatch(message)
            if not match or event.get('logger') != 'wiki-polis.eligibility.calls':
                malformed += 1
                continue
            policy, outcome, kept, metrics = match.groups()
            row = live.setdefault((policy, conversation), {
                'policy': policy, 'conversation_id': conversation, 'attempts': 0,
                'answered': 0, 'failed': 0, 'indeterminate': 0,
                'kept_eligible': 0, 'metrics': Counter(),
            })
            row['attempts'] += 1
            if outcome == 'failed':
                row['failed'] += 1
            else:
                row['answered'] += 1
            if outcome == 'indeterminate':
                row['indeterminate'] += 1
                row['kept_eligible'] += int(kept)
                row['metrics'].update(set(metrics.split(',')))
            continue
        match = _EVENT.fullmatch(message)
        if not match:
            if 'indeterminate' in message:
                malformed += 1
            continue
        action, policy, metrics = match.groups()
        row = groups.setdefault((policy, conversation), {
            'policy': policy, 'conversation_id': conversation,
            'checks': 0, 'kept_eligible': 0, 'metrics': Counter(),
        })
        row['checks'] += 1
        row['kept_eligible'] += int(action.startswith('re-check'))
        row['metrics'].update(set(metrics.split(',')))
    for row in live.values():
        row['indeterminate_rate'] = (
            row['indeterminate'] / row['answered'] if row['answered'] else None
        )
    # Keep the older warnings useful. They overlap with the new counter, and
    # cannot supply a denominator. Never add them to the live rates.
    return {'unparsed': malformed, 'groups': list(groups.values()), 'live': list(live.values())}


if __name__ == '__main__':
    argparse.ArgumentParser(description=__doc__).parse_args()
    print(json.dumps(summarize(sys.stdin), sort_keys=True, indent=2))
