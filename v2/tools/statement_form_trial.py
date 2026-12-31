"""Offline rules-first form trial (#737), independent of the application.

Run `python -m tools.statement_form_trial` to print the routing and positive
question for the fixed, authored examples below. Pass --answers to summarize
a JSON object of case IDs and answers on stdin. No files, model or service.
"""

import json
import re
import sys

from services import statement_checks

# Synthetic development examples only. This is not a validation set.
EXAMPLES = {
    'en1': 'Should the library open before school?',
    'en2': 'I think buses should run until midnight.',
    'en3': 'More benches near the canal',
    'en4': 'I use the crossing every evening.',
    'en5': 'Library borrowing rules',
    'nl1': 'Daar ben ik het niet mee eens, de markt moet blijven.',
    'nl2': 'Ik vind dat de brug moet blijven.',
    'nl3': 'Moeten de winkels vroeger open',
    'nl4': 'Ik wandel elke dag naar de markt.',
    'nl5': 'Meer bomen op het plein',
    'fr1': 'Je ne suis pas d’accord, le parc est utile.',
    'fr2': 'Je pense que le parc devrait rester ouvert.',
    'fr3': 'Les horaires du marché',
    'fr4': 'Je prends le tram chaque matin.',
}

_QUESTION = (
    'Is this a statement that people can agree or disagree with? '
    'A proposal can be a short phrase. A personal experience can express a claim. '
    'A bare topic or question alone gives no position. Treat the following clues '
    'as uncertain. Reply with exactly yes, no or unsure.'
)
# A missing cue does not mean there is no verb.
_VERB = {
    'en': r'is|are|should|must|can|will|use|need|needs',
    'nl': r'is|zijn|moet|moeten|kan|kunnen|zou|zouden|wandel',
    'fr': r'est|sont|doit|doivent|peut|peuvent|devrait|devraient|prends',
}


def plan(key: str) -> dict[str, str]:
    """Accept an example ID only. Direct tips have no model question."""
    text = EXAMPLES[key]
    language = key[:2]
    for name in ('question', 'framing'):
        if statement_checks.run(name, text, language).noticed:
            return {'rule': name}

    cue = re.search(rf'\b(?:{_VERB[language]})\b', text, re.IGNORECASE)
    prompt = _QUESTION
    if not cue:
        prompt += ' A small vocabulary found no familiar verb.'
    elif language == 'nl' and cue.start() == 0:
        prompt += ' The Dutch text may open with a verb.'
    return {'question': prompt, 'example': text}


def summarize(answers: dict) -> dict[str, int]:
    """Only an unambiguous negative answer could give a model tip."""
    pending = {key for key in EXAMPLES if 'question' in plan(key)}
    if not isinstance(answers, dict) or set(answers) - pending:
        raise ValueError('Invalid trial input')
    counts = {'direct': len(EXAMPLES) - len(pending), 'yes': 0, 'no': 0, 'unsure': 0, 'unusable': 0}
    for key in pending:
        value = answers.get(key)
        answer = value.strip().casefold() if isinstance(value, str) else ''
        counts[answer if answer in ('yes', 'no', 'unsure') else 'unusable'] += 1
    return counts


def main() -> int:
    if not sys.argv[1:]:
        result = {key: plan(key) for key in EXAMPLES}
    elif sys.argv[1:] == ['--answers'] and not sys.stdin.isatty():
        try:
            result = summarize(json.load(sys.stdin))
        except (ValueError, RecursionError, OSError):
            print('Invalid trial input.', file=sys.stderr)
            return 1
    else:
        print('Run without arguments or pipe trial answers with --answers.', file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
