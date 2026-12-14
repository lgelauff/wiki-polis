"""A similar statement at the Check step (#561).

Compares a draft with the statements already in the consultation: a new statement with
every approved or waiting statement, a rewording with the other rewordings of the same
original. The best match at or above the threshold is returned with its text, marked when
it is still waiting for moderation. Showing waiting text is the owner's decision (B9-7,
2026-12-14), reversing D9-8; rejected statements are never compared. Thresholds are
site-wide settings, off (0) by default (B9-5); the scorer is the in-process character score,
so no text leaves the server. A match needs most of the text already: the threshold is what
keeps this from being a way to read waiting statements by guessing.
"""

import difflib
from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class Candidate:
    tid: int
    text: str
    waiting: bool


@dataclass(frozen=True)
class Match:
    tid: int
    text: str
    waiting: bool
    score: float


# The newest statements a draft is compared with: a bound on the work one Check does.
MAX_CANDIDATES = 2000


def _normal(text: str) -> str:
    """Case and spacing do not make two statements different."""
    return ' '.join(text.casefold().split())


def closest(draft: str, candidates: Iterable[Candidate], threshold: float) -> Match | None:
    """The most similar candidate at or above the threshold; None when off or none is.

    Character similarity (difflib's ratio) on case- and space-normalised text. One matcher
    is reused for the draft, and the cheap upper bounds skip most candidates before the
    full ratio is computed.
    """
    if not threshold:
        return None
    matcher = difflib.SequenceMatcher(None)
    matcher.set_seq2(_normal(draft))
    best: Match | None = None
    newest = sorted(candidates, key=lambda candidate: candidate.tid, reverse=True)
    for candidate in newest[:MAX_CANDIDATES]:
        matcher.set_seq1(_normal(candidate.text))
        if matcher.real_quick_ratio() < threshold or matcher.quick_ratio() < threshold:
            continue
        score = round(matcher.ratio(), 4)
        if score >= threshold and (best is None or score > best.score):
            best = Match(candidate.tid, candidate.text, candidate.waiting, score)
    return best
