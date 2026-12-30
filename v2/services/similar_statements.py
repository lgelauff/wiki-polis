"""A similar statement at the Check step (#561).

Compares a draft with the statements already in the consultation: a new statement with
every approved or waiting statement, a rewording with the other rewordings of the same
original. The best match at or above the threshold is returned with its text only: the
participant is not told whether it is approved or waiting (owner, 2026-12-16). Showing
waiting text is the owner's decision (B9-7, 2026-12-14), reversing D9-8; rejected
statements are never compared. Thresholds are
site-wide settings, off (0) by default (B9-5); the scorer is the in-process character score,
so no text leaves the server. A match needs most of the text already: the threshold is what
keeps this from being a way to read waiting statements by guessing.
"""

import difflib
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import islice
from time import monotonic


@dataclass(frozen=True)
class Candidate:
    tid: int
    text: str


@dataclass(frozen=True)
class Match:
    tid: int
    text: str
    score: float


# The newest statements a draft is compared with: a bound on the work one Check does.
MAX_CANDIDATES = 2000
# A Check is optional. Give up instead of holding a worker to compare a large
# batch of nearly identical statements. See docs/ref_rate-limits.md (#694).
SCORING_TIMEOUT_MS = 150


def _normal(text: str) -> str:
    """Case and spacing do not make two statements different."""
    return ' '.join(text.casefold().split())


def closest(draft: str, candidates: Iterable[Candidate], threshold: float) -> Match | None:
    """Compare the newest eligible statements first, as the database returns them.

    Reuse the draft's character index. The cheap upper bounds rule out both
    candidates below threshold and those that cannot beat the current result.
    An equal score goes to the newer row. On timeout, drop this optional check
    rather than report a partial scan as the closest match.
    """
    if not threshold:
        return None
    deadline = monotonic() + SCORING_TIMEOUT_MS / 1000
    matcher = difflib.SequenceMatcher(None, autojunk=False)
    matcher.set_seq2(_normal(draft))
    best: Match | None = None
    for candidate in islice(candidates, MAX_CANDIDATES):
        if monotonic() >= deadline:
            return None
        matcher.set_seq1(_normal(candidate.text))
        if matcher.real_quick_ratio() < threshold:
            continue
        bound = matcher.quick_ratio()
        if bound < threshold or (best and round(bound, 4) <= best.score):
            continue
        score = round(matcher.ratio(), 4)
        if score >= threshold and (best is None or score > best.score):
            best = Match(candidate.tid, candidate.text, score)
            if score == 1:
                return best
    return best
