"""A similar statement at the Check step (#561).

Compares a draft with the statements already in the consultation: a new statement with
every approved or waiting statement, a rewording with the other rewordings of the same
original. The best match at or above the threshold is returned with its text, marked when
it is still waiting for moderation. Showing waiting text is the owner's decision (B9-7,
2026-12-14), reversing D9-8; rejected statements are never compared. Thresholds are
site-wide settings, off (0) by default (B9-5); the scorer is the in-process character score,
so no text leaves the server.
"""

from collections.abc import Callable, Iterable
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


def closest(draft: str, candidates: Iterable[Candidate], threshold: float,
            scorer: Callable[[str, str], float]) -> Match | None:
    """The most similar candidate at or above the threshold; None when off or none is."""
    if not threshold:
        return None
    best: Match | None = None
    for candidate in candidates:
        score = scorer(draft, candidate.text)
        if score >= threshold and (best is None or score > best.score):
            best = Match(candidate.tid, candidate.text, candidate.waiting, score)
    return best
