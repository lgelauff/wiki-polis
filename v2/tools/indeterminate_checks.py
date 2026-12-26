"""Count inconclusive canivote answers in a local slice of the operator JSON logs.

From v2, run python -m tools.indeterminate_checks < operator-log.jsonl.
Use a bounded, non-overlapping time window. Keep both input and output private.
A check may have several unmeasured metrics. Each counts once for that check.
The output counts calls, not people or eligibility rates. Older events may have
no conversation ID. The triggering consultation need not be the only one using
a cached decision. No account IDs, source lines or exception messages are emitted.
"""

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable

# Parse only the two warning formats emitted by services.eligibility. Refuse
# unexpected text rather than copying arbitrary log messages into the report.
_EVENT = re.compile(
    r'eligibility (check indeterminate|re-check indeterminate, kept eligible) '
    r'policy=([a-zA-Z0-9._:-]{1,80}) participant_id=[0-9]+ '
    r'metrics=([a-zA-Z0-9._:-]+(?:,[a-zA-Z0-9._:-]+)*)'
)


def summarize(lines: Iterable[str]) -> dict:
    groups = {}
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
        match = _EVENT.fullmatch(message)
        if not match:
            if 'indeterminate' in message:
                malformed += 1
            continue
        action, policy, metrics = match.groups()
        conversation = event.get('conversation_id')
        if type(conversation) is not int:
            conversation = None
        row = groups.setdefault((policy, conversation), {
            'policy': policy, 'conversation_id': conversation,
            'checks': 0, 'kept_eligible': 0, 'metrics': Counter(),
        })
        row['checks'] += 1
        row['kept_eligible'] += int(action.startswith('re-check'))
        row['metrics'].update(set(metrics.split(',')))
    return {'unparsed': malformed, 'groups': list(groups.values())}


if __name__ == '__main__':
    argparse.ArgumentParser(description=__doc__).parse_args()
    print(json.dumps(summarize(sys.stdin), sort_keys=True, indent=2))
