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


# Question marks of several scripts, including one inside closing quotes.
_QUESTION_END = re.compile(r"""[?？؟;][\s"”’'»\])}]*$""")


def _patterns(expressions: dict[str, str]) -> dict[str, re.Pattern]:
    return {language: re.compile(expression, re.IGNORECASE)
            for language, expression in expressions.items()}


# Only explicit wrappers and replies (#737). An experience or a sentence
# starting with a verb is insufficient evidence, even in a short draft.
_FRAMING = _patterns({
    'en': r"^\s*(?:i\s+(?:think(?!\s+about\b)|(?:do not |don['’]t )?agree|disagree)|agreed\s*[,!])(?=\W|$)",
    'nl': (r"^\s*(?:ik\s+(?:vind|denk|ben\s+het\s+(?:niet\s+)?(?:mee\s+)?eens)"
           r"|daar\s+ben\s+ik\s+het\s+(?:niet\s+)?mee\s+eens)\b"),
    'fr': r"^\s*je\s+(?:pense(?!\s+à\b)|(?:ne\s+)?suis\s+(?:pas\s+)?d['’]accord)\b",
})


def _framing(text: str, language: str) -> Finding:
    # Let the more specific question hint stand alone.
    return Finding(bool(_FRAMING[language].match(text) and not _QUESTION_END.search(text)))


# Contact information is language-independent. Names need a specific local
# introduction, e.g. “Dr Rivera” or “Je m’appelle …”. Avoid guessing from
# capitals alone, including pairs of capitalized words such as “North Street”.
_CONTACT = re.compile(
    r"[\w.+%’'-]+@[\w-]+(?:\.[\w-]+)+"
    r"|(?<![\w@])@[\w-]+(?:\.[\w-]+)*(?:@[\w-]+(?:\.[\w-]+)+)?"
    r"|(?<![\w+])(?:\+\d{1,3}[ .-]?)?(?:\(\d{2,4}\)[ .-]?)?(?:\d[ .-]?){6,14}\d(?!\w)")
_NAME_PART = r"(?:(?:de|van|der|den|du|la|von)\s+){0,3}[A-ZÀ-ÖØ-Þ][a-zà-öø-ÿĀ-žA-Z'’-]+"
_NAME = {
    # Titles can be stacked: “Prof. Dr. Rivera”.
    language: re.compile(
        rf"\b(?i:(?:{prefix})\s+){{1,5}}{_NAME_PART}(?:\s+{_NAME_PART}){{0,2}}\b")
    for language, prefix in {
        'en': r"(?:mr|mrs|ms|dr|prof)\.?|alderman|councill?or|my name is",
        'nl': r"(?:dhr|mevr|dr|prof)\.?|meneer|mevrouw|wethouder|ik heet|mijn naam is",
        'fr': r"(?:m\.|mme\.?|mlle\.?|dr\.?|monsieur|madame|je m['’]appelle)",
    }.items()
}

# Target clear personal judgments or attributed motives, not a critique of an
# idea, a bare adjective or a reference to a vote (#559).
_PERSONAL = _patterns({
    'en': (r"\b(?:(?:he|she|you|they)\s+(?:is|are)\s+(?:an?\s+)?"
           r"(?:liars?|dishonest|corrupt|lazy|selfish|idiots?)"
           r"|(?:only|just)\s+(?:wants?|cares? about)\s+(?:power|money|votes)"
           r"|(?:only|just)\s+to\s+(?:win votes|gain power|get elected))\b"),
    'nl': (r"\b(?:(?:hij|zij|ze|jij|jullie)\s+(?:is|zijn|bent)\s+(?:een\s+)?"
           r"(?:leugenaars?|oneerlijk|corrupt|lui|egoïstisch)"
           r"|(?:wil|willen)\s+alleen\s+(?:maar\s+)?(?:macht|geld|stemmen)"
           r"|alleen\s+om\s+stemmen\s+te\s+winnen)\b"),
    'fr': (r"\b(?:(?:il|elle|ils|elles|vous)\s+(?:est|sont|êtes)\s+(?:un[e]?\s+)?"
           r"(?:menteurs?|menteuses?|malhonnêtes?|corrompues?|corrompus?|égoïstes?)"
           r"|(?:veut|veulent)\s+seulement\s+(?:le pouvoir|de l['’]argent|des voix)"
           r"|seulement\s+pour\s+gagner\s+des voix)\b"),
})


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


def _details(text: str, language: str) -> tuple[bool, bool, str | None]:
    """Remove recognized details together, without returning the matches."""
    def mark(match: re.Match[str]) -> str:
        value = match.group()
        # Avoid common dates, years and short numeric quantities.
        return _MARK if '@' in value or sum(c.isdigit() for c in value) >= 9 else value

    without_contact = _CONTACT.sub(mark, text)
    names = _NAME.get(language)
    marked = names.sub(_MARK, without_contact) if names else without_contact
    contact, named = text != without_contact, without_contact != marked
    if not contact and not named:
        return False, False, None
    return contact, named, _without_details(marked)


def _contact(text: str, language: str) -> Finding:
    contact, _, suggestion = _details(text, language)
    return Finding(contact, suggestion if contact else None)


def _topic(text: str, language: str) -> Finding:
    contact, named, suggestion = _details(text, language)
    # When both criteria notice something, the contact check already offers
    # one combined suggestion. Never rewrite a judgment or guess a motive.
    return Finding(named or bool(_PERSONAL[language].search(text)),
                   suggestion if named and not contact else None)


# Keep the paused label check conservative. A colon can introduce the actual
# proposal and a bracket can carry a material condition, e.g. “(on Sundays)”.
_LABELS = {
    'en': ('my opinion', 'my view', 'suggested rewording', 'suggestion', 'i think',
           'rewording', 'just my two cents', 'my two cents'),
    'nl': ('mijn mening', 'mijn voorstel', 'suggestie', 'ik denk', 'ik vind',
           'dat is gewoon mijn mening'),
    'fr': ('mon avis', 'ma proposition', 'suggestion', 'je pense', "ce n'est que mon humble avis"),
}
_LEADING_LABEL = re.compile(r'^\s*(?P<tag>[^:\n]{1,40}):\s*(?P<rest>\S.*)$', re.DOTALL)
_TRAILING_REMARK = re.compile(
    r'^(?P<rest>.*\S)\s*(?P<tag>\([^()]{1,40}\)|\[[^\[\]]{1,40}\])\s*$',
    re.DOTALL)


def _question(text: str, _language: str) -> Finding:
    return Finding(bool(_QUESTION_END.search(text)))


def _label(text: str, language: str) -> Finding:
    for pattern in (_LEADING_LABEL, _TRAILING_REMARK):
        match = pattern.match(text)
        if match:
            tag = match.group('tag').strip('()[]')
            if ' '.join(tag.casefold().replace('’', "'").split()) in _LABELS[language]:
                return Finding(True, match.group('rest').strip())
    return Finding(False)


def _advisor(check: CheckId) -> Callable[[str, str], Finding]:
    def run(text: str, _language: str) -> Finding:
        return Finding(warns(check, text))
    return run


def _title(text: str, language: str) -> Finding:
    """Leave a question or explicit personal wrapper to its own hint (#737)."""
    if _QUESTION_END.search(text) or _FRAMING[language].match(text):
        return Finding(False)
    return Finding(warns(CheckId.FORM, text))


@dataclass(frozen=True)
class Criterion:
    check: Callable[[str, str], Finding]
    # Primary language subtags it supports; None for every language.
    languages: frozenset[str] | None

    def supports(self, language: str | None) -> bool:
        return self.languages is None or _primary(language) in self.languages

    def run(self, text: str, language: str | None = 'en') -> Finding:
        return self.check(text, _primary(language))


def _primary(language: str | None) -> str:
    return re.split(r'[-_]', language or '')[0].lower()


ENGLISH = frozenset({'en'})
# These remain paused pending review of errors on submitted statements. The
# server logs names only after submission, never the draft (owner, 2026-12-17).
PAUSED = frozenset({'label', 'one-claim', 'neutral', 'specific', 'title'})
CRITERIA: dict[str, Criterion] = {
    'question': Criterion(_question, None),
    'framing': Criterion(_framing, frozenset(_FRAMING)),
    'contact': Criterion(_contact, None),
    'topic': Criterion(_topic, frozenset(_PERSONAL)),
    'label': Criterion(_label, frozenset(_LABELS)),
    'one-claim': Criterion(_advisor(CheckId.ATOMICITY), ENGLISH),
    'neutral': Criterion(_advisor(CheckId.NEUTRALITY), ENGLISH),
    'specific': Criterion(_advisor(CheckId.CONCRETENESS), ENGLISH),
    'title': Criterion(_title, ENGLISH),
}


def available(language: str | None) -> list[str]:
    """The criteria that run for a consultation in this language, in display order."""
    return [name for name, criterion in CRITERIA.items()
            if name not in PAUSED and criterion.supports(language)]


def run(name: str, text: str, language: str | None) -> Finding | None:
    """One criterion's answer, or None when it does not run for this language."""
    if name not in available(language):
        return None
    return CRITERIA[name].run(text, language)


def would_notice(text: str, language: str | None) -> list[str]:
    """The paused checks that would have spoken on this text, for the server log only
    (names, never the text). Only checks that support the language are run."""
    names = []
    for name in sorted(PAUSED):
        criterion = CRITERIA[name]
        if criterion.supports(language) and criterion.run(text, language).noticed:
            names.append(name)
    return names
