"""Statement advising module (#56).

Heuristic, deterministic, server-side quality checks for draft Polis statements.
No external calls, no LLM, no privacy surface: the draft text never leaves the
process. Each check returns a :class:`Flag`; the module *advises* and never blocks
submission — callers decide what to do with the flags.

The checks intentionally favour precision over recall: a false positive (nagging a
fine statement) is more harmful to trust than a missed compound, so each heuristic
is conservative. See issue #56 for the principles (atomicity, neutrality,
concreteness, scope, statement form) and their literature basis.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum


class CheckId(str, Enum):
    ATOMICITY = "atomicity"
    NEUTRALITY = "neutrality"
    CONCRETENESS = "concreteness"
    SCOPE = "scope"
    FORM = "form"


class Severity(str, Enum):
    OK = "ok"
    WARN = "warn"


@dataclass(frozen=True)
class Flag:
    check: CheckId
    severity: Severity
    message: str

    def to_dict(self) -> dict:
        return {"check": self.check.value, "severity": self.severity.value, "message": self.message}


@dataclass(frozen=True)
class Advice:
    """Result of advising on one draft statement."""
    flags: tuple[Flag, ...]

    @property
    def warnings(self) -> list[Flag]:
        return [f for f in self.flags if f.severity is Severity.WARN]

    @property
    def ok(self) -> bool:
        return not self.warnings

    def to_dict(self) -> dict:
        return {"ok": self.ok, "flags": [f.to_dict() for f in self.flags]}


# ── Heuristic vocabularies ──────────────────────────────────────────────────
# Modal/verb cues that mark a clause as carrying a *claim* (used to tell a real
# compound apart from an innocuous noun-list "and").
_CLAIM_CUES = re.compile(
    r"\b(should|must|ought|shall|needs?\s+to|has\s+to|have\s+to|is|are|was|were|"
    r"will|won't|can|cannot|can't|requires?|disclose[sd]?|publish(?:es|ed)?|"
    r"allow[sed]*|ban[sned]*|provide[sd]?|ensure[sd]?)\b",
    re.IGNORECASE,
)
# Coordinating/subordinating cues that can join two independent claims.
_COMPOUND_SPLIT = re.compile(r"(\b(?:and|but|because|whereas|while)\b|;)", re.IGNORECASE)

# Loaded / evaluative language that biases toward an answer (neutrality).
_LOADED_TERMS = {
    "unjustly", "unfairly", "obviously", "clearly", "ridiculous", "absurd",
    "corrupt", "bureaucratic", "broken", "toxic", "outrageous", "shameful",
    "disgraceful", "silences", "silencing", "destroys", "destroying", "evil",
    "stupid", "idiotic", "blatant", "blatantly", "egregious",
}
# The same adjective can describe an observable defect or safety hazard.
_LITERAL_USE = re.compile(
    r"\b(?:broken\s+(?:links?|windows?|lights?)|corrupt\s+(?:files?|data)"
    r"|toxic\s+(?:waste|chemicals?|substances?))\b", re.IGNORECASE,
)
# Vague aspiration cues with no falsifiable content (concreteness).
_VAGUE_TERMS = {
    "better", "healthier", "healthy", "good", "great", "nicer", "improved",
    "improve", "inclusive", "welcoming", "stronger",
}
# Absolute quantifiers that usually over-broaden a claim (scope).
_ABSOLUTE_TERMS = {
    "all", "every", "everyone", "everybody", "always", "never", "none",
    "nobody", "no one", "any", "anything", "nothing",
}
_QUESTION_OPENERS = (
    "shouldn't", "should", "is", "are", "do", "does", "can", "could", "would",
    "why", "how", "what", "who", "when", "where", "isn't", "aren't", "don't",
    "doesn't", "wouldn't", "couldn't",
)


# Title signs for the paused English check (#712).
_TITLE_OPENERS = re.compile(
    r"^(?:the\s+(?:future|role|state|case|problem|question|issue|importance)\s+of"
    r"|(?:policy|policies|guidelines?|rules?|thoughts|notes|views?)\s+(?:on|for|about)"
    r"|about|regarding|concerning)\b",
    re.IGNORECASE,
)
# Small words a title leaves lower-case ("The Future of Pets").
_TITLE_SMALL_WORDS = {"a", "an", "the", "and", "or", "of", "on", "in", "for", "to", "at", "by", "with"}
# Some two-word labels are in sentence case: "Editor retention", "Dog
# personalities", "School lunches". Require a noun-like ending for these.
# Length alone also catches perfectly good claims such as "Dogs bark".
_NOUN_ENDING = re.compile(r"[a-z]{2,}(?:tions?|sions?|ments?|ness|ships?|ities|ity|ings?|ances?|ences?|ches)")
_PERSONAL_PRONOUNS = {"i", "you", "he", "she", "it", "we", "they"}


def _short_label(words: list[str]) -> bool:
    return len(words) == 2 and _NOUN_ENDING.fullmatch(words[1]) is not None


def _title_case(text: str) -> bool:
    words = re.findall(r"[^\W\d_][\w'’-]*", text)
    significant = [word for word in words if word.lower() not in _TITLE_SMALL_WORDS]
    return len(significant) >= 2 and all(word[0].isupper() for word in significant)


def looks_like_title(text: str, words: list[str] | None = None) -> bool:
    """Whether a draft reads as a topic or title rather than a claim (#712).

    Only consider unpunctuated texts with a positive title sign. A claim
    word outweighs each sign: "The future of work is remote" is a claim.
    """
    stripped = text.strip()
    if not stripped or not stripped[-1].isalnum() or _CLAIM_CUES.search(stripped):
        return False
    words = _words(stripped) if words is None else words
    return bool(words and words[0] not in _PERSONAL_PRONOUNS and (
        _title_case(stripped)
        or _TITLE_OPENERS.match(stripped)
        or _short_label(words)
    ))


def _words(text: str) -> list[str]:
    return re.findall(r"[A-Za-z']+", text.lower())


def _check_form(text: str, words: list[str]) -> Flag:
    stripped = text.strip()
    if stripped.endswith("?"):
        return Flag(CheckId.FORM, Severity.WARN,
                    "This reads as a question. Rewrite it as a claim participants can agree or disagree with.")
    # A topic or title rather than a claim (#712: title signs, not a word list).
    if looks_like_title(stripped, words):
        return Flag(CheckId.FORM, Severity.WARN,
                    "This looks like a topic or title rather than a claim. State a position.")
    return Flag(CheckId.FORM, Severity.OK, "Reads as a statement.")


def _check_atomicity(text: str) -> Flag:
    # Compound only when a joining word separates two claim-bearing clauses.
    parts = _COMPOUND_SPLIT.split(text)
    if len(parts) < 3:
        return Flag(CheckId.ATOMICITY, Severity.OK, "Single claim.")
    # parts alternates [segment, joiner, segment, joiner, ...]
    segments = parts[0::2]
    claim_segments = [s for s in segments if _CLAIM_CUES.search(s)]
    if len(claim_segments) >= 2:
        return Flag(CheckId.ATOMICITY, Severity.WARN,
                    "This may contain more than one claim. If so, split it into separate statements.")
    return Flag(CheckId.ATOMICITY, Severity.OK, "Single claim.")


def _check_neutrality(text: str, words: list[str]) -> Flag:
    if _LITERAL_USE.search(text):
        words = _words(_LITERAL_USE.sub(" ", text))
    hits = sorted(_LOADED_TERMS.intersection(words))
    if hits:
        return Flag(CheckId.NEUTRALITY, Severity.WARN,
                    f"Loaded phrasing ({', '.join(hits)}) may push toward an answer. Describe the situation neutrally.")
    return Flag(CheckId.NEUTRALITY, Severity.OK, "Phrasing reads neutral.")


def _check_concreteness(text: str, words: list[str]) -> Flag:
    # “We need more admins” identifies what to change. “We need more” does not.
    has_vague = bool(_VAGUE_TERMS.intersection(words) or (words and words[-1] in {"more", "less"}))
    has_concrete = bool(re.search(r"\d", text)) or len(words) >= 12
    if has_vague and not has_concrete:
        return Flag(CheckId.CONCRETENESS, Severity.WARN,
                    "This is fairly vague. Name a specific mechanism, action, or consequence.")
    return Flag(CheckId.CONCRETENESS, Severity.OK, "Specific enough.")


# First calibration (#314, docs/statement-advice.md). A choice of which
# implementation to build, a uniform rule, and a limiting condition can each
# be the point of a proposal. Exempt the matched word only, so a separate
# absolute in the same statement is still visible to the check.
_WHICHEVER = re.compile(r"^any (?=(?:[a-z']+ ){1,8}(?:should|must|ought to|shall)\b)")
_UNIFORM_RULE = re.compile(r"\b((?:same|uniform|identical) (?:[a-z']+ ){1,5}(?:to|for|on) )every\b")
_LIMITING_CASE = re.compile(r"\b(even (?:if|when) (?:[a-z']+ ){0,4})never\b")


def _check_scope(text: str, words: list[str]) -> Flag:
    sentence = _WHICHEVER.sub("", " ".join(words))
    sentence = _UNIFORM_RULE.sub(r"\1", sentence)
    joined = " " + _LIMITING_CASE.sub(r"\1", sentence) + " "
    hits = sorted({t for t in _ABSOLUTE_TERMS if f" {t} " in joined})
    if hits:
        return Flag(CheckId.SCOPE, Severity.WARN,
                    f"Absolute wording ({', '.join(hits)}) is often too broad. Consider narrowing the claim.")
    return Flag(CheckId.SCOPE, Severity.OK, "Scope looks reasonable.")


def warns(check: CheckId, text: str) -> bool:
    """Whether one check warns on a draft, for callers that run checks one at a time
    (the participant Check step, #559 part a)."""
    text = (text or "").strip()
    words = _words(text)
    if check is CheckId.FORM:
        flag = _check_form(text, words)
    elif check is CheckId.ATOMICITY:
        flag = _check_atomicity(text)
    elif check is CheckId.NEUTRALITY:
        flag = _check_neutrality(text, words)
    elif check is CheckId.CONCRETENESS:
        flag = _check_concreteness(text, words)
    else:
        flag = _check_scope(text, words)
    return flag.severity is Severity.WARN


def advise(text: str) -> Advice:
    """Run all quality checks on a draft statement and return structured advice."""
    text = (text or "").strip()
    words = _words(text)
    if not words:
        return Advice(flags=(Flag(CheckId.FORM, Severity.WARN, "Empty statement."),))
    flags = (
        _check_form(text, words),
        _check_atomicity(text),
        _check_neutrality(text, words),
        _check_concreteness(text, words),
        _check_scope(text, words),
    )
    return Advice(flags=flags)
