"""Checks on a participant's draft statement at the Check step (#559 part a).

One criterion per call, each with the languages it supports; a criterion that cannot run
for the consultation's language is not offered, so the page never mentions it (owner
B9-2). Every check is advice: it says whether something was noticed and, where it can,
offers a text. The draft stays on this server: no third party, no logging.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass

from statement_advisor import CheckId, warns


@dataclass(frozen=True)
class Finding:
    noticed: bool
    suggestion: str | None = None


# Question marks of several scripts: Latin, full-width, Arabic, Greek.
_QUESTION_END = re.compile(r'[?？؟;]\s*$')
# Only explicit wrappers and replies (#737). Reporting an experience in the first
# person, or starting a Dutch sentence with a verb, is not enough for this hint.
_FRAMING = re.compile(
    r"^\s*(?:i\s+(?:think|agree|disagree)|ik\s+(?:vind|ben\s+het\s+(?:niet\s+)?eens)"
    r"|je\s+(?:pense|(?:ne\s+)?suis\s+(?:pas\s+)?d['’]accord))\b", re.IGNORECASE)

# Best-effort advice, not a guarantee of anonymity (#562). Match explicit handles
# rather than guessing which capitalised words are people's names. A dotted domain
# distinguishes an email address from an @handle.
_CONTACT = re.compile(
    r"[\w.+%’'-]+@[\w-]+(?:\.[\w-]+)+"
    r"|(?<![\w@])@[\w-]+(?:\.[\w-]+)*(?:@[\w-]+(?:\.[\w-]+)+)?"
    r"|(?<![\w+])(?:\+\d{1,3}[ .-]?)?(?:\(\d{2,4}\)[ .-]?)?(?:\d[ .-]?){6,14}\d(?!\w)")


# Stands in for a removed detail while deciding whether the rest is still a sentence.
_MARK = '\0'


def _without_details(marked: str) -> str | None:
    """The draft without its marked details, or None where that could break a sentence.

    Cutting a word from the middle of a sentence leaves a fragment such as “Ask or mail”
    (#562). Offer a text only when each detail stands apart: alone in brackets, or closed
    off from the words around it by punctuation or a line break.
    """
    marked = re.sub(rf'{_MARK}(?:[ \t]*{_MARK})+', _MARK, marked)
    marked = re.sub(rf'[ \t]*(?:\({_MARK}\)|\[{_MARK}\]|<{_MARK}>)', '', marked)
    parts = [part.strip(' \t') for part in marked.split(_MARK)]
    for index, (before, after) in enumerate(zip(parts, parts[1:])):
        apart_before = before.endswith(('.', '!', '?', '\n')) or (index == 0 and not before)
        apart_after = (after.startswith(('.', ',', '!', '?', ';', ':', '\n'))
                       or (index == len(parts) - 2 and not after))
        if not (apart_before and apart_after):
            return None
    cleaned = ' '.join(part.lstrip('.,!?;: \t') if index else part
                       for index, part in enumerate(parts))
    cleaned = re.sub(r'[ \t]{2,}', ' ', cleaned).strip()
    return cleaned if any(c.isalnum() for c in cleaned) else None


def _contact(text: str) -> Finding:
    def mark(match: re.Match[str]) -> str:
        value = match.group()
        # Avoid common dates, years and short numeric quantities.
        return _MARK if '@' in value or sum(c.isdigit() for c in value) >= 9 else value

    marked = _CONTACT.sub(mark, text)
    return Finding(True, _without_details(marked)) if marked != text else Finding(False)


def _framing(text: str) -> Finding:
    # Let the more specific question hint stand alone.
    return Finding(bool(_FRAMING.match(text) and not _QUESTION_END.search(text)))


# A short label before the claim: "Suggested rewording: …", "My view: …". One to three
# words, then a colon and the claim.
_LEADING_LABEL = re.compile(r'^\s*(?:[^\W\d_][\w\'’-]*\s+){0,2}[^\W\d_][\w\'’-]*\s*:\s+(?P<rest>\S.*)$',
                            re.DOTALL)
# A short remark in brackets at the end: "… (I think)", "… [my opinion]". At most three
# words, so a bracket that carries part of the claim ("… (in city centres)") is left alone
# more often than not; it is advice either way.
_TRAILING_REMARK = re.compile(
    r'^(?P<rest>.*\S)\s*(?:\(\s*\S+(?:\s+\S+){0,2}\s*\)|\[\s*\S+(?:\s+\S+){0,2}\s*\])\s*$',
    re.DOTALL)


def _question(text: str) -> Finding:
    return Finding(bool(_QUESTION_END.search(text)))


def _label(text: str) -> Finding:
    """A label or a remark around the claim, with the text without it (#559)."""
    for pattern in (_LEADING_LABEL, _TRAILING_REMARK):
        match = pattern.match(text)
        if match:
            # The participant's own words, unchanged: no capital added (it would be wrong
            # for some scripts and spellings, and is theirs to decide).
            rest = match.group('rest').strip()
            return Finding(True, rest or None)
    return Finding(False)


def _advisor(check: CheckId) -> Callable[[str], Finding]:
    def run(text: str) -> Finding:
        return Finding(warns(check, text))
    return run


def _title(text: str) -> Finding:
    """A topic or title rather than a claim; a question is the question check's."""
    if _QUESTION_END.search(text):
        return Finding(False)
    return Finding(warns(CheckId.FORM, text))


@dataclass(frozen=True)
class Criterion:
    run: Callable[[str], Finding]
    # Primary language subtags it supports; None for every language.
    languages: frozenset[str] | None


ENGLISH = frozenset({'en'})
# Built but not offered for now (owner, 2026-12-17): these are word rules, and they are
# too blunt to advise participants ("Dogs have friendly personalities." was called a
# title; "We need more admins." was called vague). They run in the background instead,
# on submitted statements only, and the server logs which ones would have spoken
# (would_notice), so the rules can be improved before they come back.
PAUSED = frozenset({'label', 'one-claim', 'neutral', 'specific', 'title'})
CRITERIA: dict[str, Criterion] = {
    'question': Criterion(_question, None),
    'framing': Criterion(_framing, frozenset({'en', 'nl', 'fr'})),
    'contact': Criterion(_contact, None),
    'label': Criterion(_label, None),
    'one-claim': Criterion(_advisor(CheckId.ATOMICITY), ENGLISH),
    'neutral': Criterion(_advisor(CheckId.NEUTRALITY), ENGLISH),
    'specific': Criterion(_advisor(CheckId.CONCRETENESS), ENGLISH),
    'title': Criterion(_title, ENGLISH),
}


def _primary(language: str | None) -> str:
    return re.split(r'[-_]', language or '')[0].lower()


def available(language: str | None) -> list[str]:
    """The criteria that run for a consultation in this language, in display order."""
    primary = _primary(language)
    return [name for name, criterion in CRITERIA.items()
            if name not in PAUSED
            and (criterion.languages is None or primary in criterion.languages)]


def run(name: str, text: str, language: str | None) -> Finding | None:
    """One criterion's answer, or None when it does not run for this language."""
    if name not in available(language):
        return None
    return CRITERIA[name].run(text)


def would_notice(text: str, language: str | None) -> list[str]:
    """The paused checks that would have spoken on this text, for the server log only
    (names, never the text). Only checks that support the language are run."""
    primary = _primary(language)
    names = []
    for name in sorted(PAUSED):
        criterion = CRITERIA[name]
        if criterion.languages is not None and primary not in criterion.languages:
            continue
        if criterion.run(text).noticed:
            names.append(name)
    return names
