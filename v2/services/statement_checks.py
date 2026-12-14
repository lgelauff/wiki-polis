"""Checks on a participant's draft statement at the Check step (#559 part a).

One criterion per call, each with the languages it supports; a criterion that cannot run
for the consultation's language is not offered, so the page never mentions it (owner
B9-2). Every check is advice: it says whether something was noticed and, where it can,
offers a text. The draft stays on this server: no third party, no logging.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass

from statement_advisor import (CheckId, Severity, _check_atomicity, _check_concreteness,
                               _check_form, _check_neutrality, _words)


@dataclass(frozen=True)
class Finding:
    noticed: bool
    suggestion: str | None = None


# Question marks of several scripts: Latin, full-width, Arabic, Greek.
_QUESTION_END = re.compile(r'[?？؟;]\s*$')
# A short label before the claim: "Suggested rewording: …", "My view: …". One to three
# words, then a colon and the claim.
_LEADING_LABEL = re.compile(r'^\s*(?:[^\W\d_][\w\'’-]*\s+){0,2}[^\W\d_][\w\'’-]*\s*:\s+(?P<rest>\S.*)$',
                            re.DOTALL)
# A remark in brackets at the end: "… (I think)", "… [my opinion]".
_TRAILING_REMARK = re.compile(r'^(?P<rest>.*\S)\s*(?:\([^()]*\)|\[[^\[\]]*\])\s*$', re.DOTALL)


def _question(text: str) -> Finding:
    return Finding(bool(_QUESTION_END.search(text)))


def _label(text: str) -> Finding:
    """A label or a remark around the claim, with the text without it (#559)."""
    for pattern in (_LEADING_LABEL, _TRAILING_REMARK):
        match = pattern.match(text)
        if match:
            rest = match.group('rest').strip()
            return Finding(True, rest[:1].upper() + rest[1:] if rest else None)
    return Finding(False)


def _advisor(check: Callable, *, with_words: bool) -> Callable[[str], Finding]:
    def run(text: str) -> Finding:
        flag = check(text, _words(text)) if with_words else check(text)
        return Finding(flag.severity is Severity.WARN)
    return run


def _title(text: str) -> Finding:
    """A topic or title rather than a claim; a question is the question check's."""
    if _QUESTION_END.search(text):
        return Finding(False)
    flag = _check_form(text, _words(text))
    return Finding(flag.check is CheckId.FORM and flag.severity is Severity.WARN)


@dataclass(frozen=True)
class Criterion:
    run: Callable[[str], Finding]
    # Primary language subtags it supports; None for every language.
    languages: frozenset[str] | None


ENGLISH = frozenset({'en'})
CRITERIA: dict[str, Criterion] = {
    'question': Criterion(_question, None),
    'label': Criterion(_label, None),
    'one-claim': Criterion(_advisor(_check_atomicity, with_words=False), ENGLISH),
    'neutral': Criterion(_advisor(_check_neutrality, with_words=True), ENGLISH),
    'specific': Criterion(_advisor(_check_concreteness, with_words=True), ENGLISH),
    'title': Criterion(_title, ENGLISH),
}


def _primary(language: str | None) -> str:
    return (language or '').split('-')[0].lower()


def available(language: str | None) -> list[str]:
    """The criteria that run for a consultation in this language, in display order."""
    primary = _primary(language)
    return [name for name, criterion in CRITERIA.items()
            if criterion.languages is None or primary in criterion.languages]


def run(name: str, text: str, language: str | None) -> Finding | None:
    """One criterion's answer, or None when it does not run for this language."""
    if name not in available(language):
        return None
    return CRITERIA[name].run(text)
