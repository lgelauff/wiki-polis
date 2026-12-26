"""Ask canivote whether an account meets a policy, and keep its verdict (#146, #406 part a).

The upstream contract is canivote JSON (its ``GET /openapi.json``):
``GET <ACCOUNT_ELIGIBILITY_URL>/check?user=<mw_username>&policy=<policy id>`` returning
``verdict`` as ``eligible``, ``not_eligible`` or ``indeterminate``, with a ``criteria`` list.

A verdict is stored per participant and policy (``EligibilityVerdict``) and reused, so a
consultation does not ask canivote again for every request (owner, 2026-12-02):

- ``eligible`` is reused until the next UTC day;
- ``not_eligible`` and ``indeterminate`` are reused for an hour, then asked again;
- a call that fails (network, HTTP status, body) keeps the stored verdict and moves only
  the attempt time; no call is made again before ``retry_at`` (60 s, or canivote's
  Retry-After up to an hour);
- refused rows older than 30 days are deleted on the next write;
- one call per account at a time: a request claims the row (moves ``attempted_at``)
  before it calls, and another request that finds the claim under ``CLAIM_HOLD`` old
  answers as if the call were not due yet;
- one shared wait after canivote is overloaded or down (HTTP 429 or 5xx, or no answer):
  no call for any account before canivote's Retry-After (60 s, up to an hour), answered
  as "not due yet" from the stored verdicts. The wait is kept per process;
- for someone who has joined (``keep_last``), a failed call or a call not yet due again
  keeps their last verdict; with no verdict at all they are not admitted (owner,
  2026-12-02, answer 3). An ``indeterminate`` answer for such a person whose stored
  verdict is ``eligible`` counts as a failed re-check: ``eligible`` stays and the next
  try is an hour later (owner, 2026-12-08, R10);
- a kept verdict counts for at most ``KEPT_VERDICT_CAP`` (7 days) after its last
  successful check (``checked_at``); after that, while canivote still fails, cannot
  measure a rule or is not due, a joined person is answered as with no verdict at all:
  not admitted, "could not confirm" (owner, 2026-12-09, R13). A successful check
  starts the 7 days again. Not for a closed consultation, which never asks again and
  answers from the last verdict (R11);
- ``ask=False`` never calls canivote: a fresh stored verdict, or with ``keep_last`` the
  last one, else unavailable. For reads by someone who has not joined (#406 part b: only
  participants and people trying to join are checked), and for a server with no
  canivote address.

Only the policy id, the verdict, and the position and metric id of the rules not met or
not measured are kept. Never the username, the observed values or canivote's prose; the
log carries the participant id, not the username.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import re

import requests
from flask import current_app
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from db import EligibilityVerdict, db
from logging_setup import ELIGIBILITY_CALLS

VERDICTS = ('eligible', 'not_eligible', 'indeterminate')
REFUSAL_REUSE = timedelta(hours=1)
RETRY_MIN = timedelta(seconds=60)
RETRY_MAX = timedelta(hours=1)
REFUSED_KEEP = timedelta(days=30)
# How long a joined person's kept verdict counts without a successful re-check (R13).
KEPT_VERDICT_CAP = timedelta(days=7)
TIMEOUT_SECONDS = 5
# How long a claimed row stays claimed: longer than one call can take (TIMEOUT_SECONDS).
CLAIM_HOLD = timedelta(seconds=15)
_BACKOFF_KEY = 'eligibility_backoff_until'

UNAVAILABLE_REASON = 'eligibility checker is unavailable'


@dataclass(frozen=True)
class Decision:
    """What the join gate needs: admitted or not, the status word, a safe detail."""
    allowed: bool
    status: str  # eligible | ineligible | unavailable
    detail: dict


def _now() -> datetime:
    """The current UTC time; a seam for tests that fix the clock."""
    return datetime.now(timezone.utc)


def _utc(value: datetime | None) -> datetime | None:
    """The database hands back naive datetimes; they are UTC."""
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _is_fresh(row: EligibilityVerdict, now: datetime) -> bool:
    checked_at = _utc(row.checked_at)
    if row.verdict is None or checked_at is None:
        return False
    if row.verdict == 'eligible':
        return checked_at.date() == now.date()
    return now - checked_at < REFUSAL_REUSE


def _decision(row: EligibilityVerdict) -> Decision:
    detail = {'policy': row.policy_id}
    if row.verdict == 'eligible':
        return Decision(True, 'eligible', detail)
    if row.verdict == 'not_eligible':
        return Decision(False, 'ineligible', detail)
    # indeterminate: canivote could not measure a rule. It is not a "no": it stays on the
    # could-not-check path, and the entry page says which rule (#529, refusal_detail).
    return Decision(False, 'unavailable', detail)


def _unavailable() -> Decision:
    return Decision(False, 'unavailable', {'reason': UNAVAILABLE_REASON})


def _rules(criteria, passed) -> list[dict]:
    """Position and metric id of each criterion whose ``passed`` is ``passed``.

    The position is canivote's own order, which #529 pairs with ``/policies/<id>``.
    """
    if not isinstance(criteria, list):
        return []
    rules = []
    for index, criterion in enumerate(criteria):
        if not isinstance(criterion, dict) or 'passed' not in criterion:
            continue
        if criterion['passed'] is not passed:
            continue
        metric = criterion.get('metric')
        rules.append({'index': index, 'metric': metric if isinstance(metric, str) else None})
    return rules


def _retry_delay(retry_after: str | None, now: datetime) -> timedelta:
    delay = RETRY_MIN
    if retry_after:
        value = retry_after.strip()
        try:
            if value.isdigit():
                delay = timedelta(seconds=int(value))
            else:
                delay = _utc(parsedate_to_datetime(value)) - now
        except (TypeError, ValueError, OverflowError):
            delay = RETRY_MIN
    return min(max(delay, RETRY_MIN), RETRY_MAX)


def _retry_after_header(response) -> str | None:
    headers = getattr(response, 'headers', None)
    if headers is None or not hasattr(headers, 'get'):
        return None
    value = headers.get('Retry-After')
    return value if isinstance(value, str) else None


def _log_id(value) -> str:
    """Only log bounded rule and policy identifiers, never upstream prose."""
    return value if isinstance(value, str) and re.fullmatch(r'[a-zA-Z0-9._:-]{1,80}', value) else 'unknown'


def _metric_ids(unmeasured: list[dict]) -> str:
    return ','.join(dict.fromkeys(_log_id(rule['metric']) for rule in unmeasured)) or 'unknown'


def _log_failure(policy_id, *, status=None, exception_class=None, retry_after=None) -> None:
    """Log only diagnostics that cannot identify the Wikimedia account."""
    policy_id = _log_id(policy_id)
    # Retry-After can be arbitrary upstream text. Only log numeric delays.
    if not (isinstance(retry_after, str) and re.fullmatch('[0-9]{1,10}', retry_after)):
        retry_after = None
    if status is not None:
        current_app.logger.error(
            'eligibility check failed policy=%s status=%s retry_after=%s',
            policy_id, status, retry_after,
        )
    else:
        current_app.logger.error(
            'eligibility check failed policy=%s exception=%s retry_after=%s',
            policy_id, exception_class, retry_after,
        )


def _log_indeterminate(policy_id: str, participant_id: int, unmeasured: list[dict],
                       *, conversation_id: int | None, kept: str | None = None) -> None:
    # The cache is shared across consultations. Only record the one that made
    # the live request. Reusing the verdict elsewhere is not another failure.
    action = f're-check indeterminate, kept {kept}' if kept else 'check indeterminate'
    current_app.logger.warning(
        'eligibility %s policy=%s participant_id=%s metrics=%s',
        action, _log_id(policy_id), participant_id, _metric_ids(unmeasured),
        extra={'conversation_id': conversation_id},
    )


def _ask_canivote(base_url, username, policy_id, user_agent, now):
    """Return (payload, None) on an answer, or (None, retry delay) on a failure.

    A failure that says canivote itself is overloaded or down (no answer, HTTP 429 or
    5xx) also starts the shared wait for every account (``_back_off``).
    """
    retry_after = None
    try:
        response = requests.get(
            f'{base_url.rstrip("/")}/check',
            params={'user': username, 'policy': policy_id},
            headers={'User-Agent': user_agent},
            timeout=TIMEOUT_SECONDS,
        )
        retry_after = _retry_after_header(response)
    except Exception as exc:
        _log_failure(policy_id, exception_class=type(exc).__name__, retry_after=retry_after)
        delay = _retry_delay(retry_after, now)
        _back_off(now + delay)
        return None, delay

    if response.status_code != 200:
        _log_failure(policy_id, status=response.status_code, retry_after=retry_after)
        delay = _retry_delay(retry_after, now)
        if response.status_code == 429 or response.status_code >= 500:
            _back_off(now + delay)
        return None, delay

    try:
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError('canivote response is not an object')
        if payload.get('verdict') not in VERDICTS:
            raise ValueError('canivote response has no valid verdict')
    except Exception as exc:
        _log_failure(policy_id, exception_class=type(exc).__name__, retry_after=retry_after)
        return None, _retry_delay(retry_after, now)
    return payload, None


def _backoff_until() -> datetime | None:
    return current_app.extensions.get(_BACKOFF_KEY)


def _back_off(until: datetime) -> None:
    """Hold every account's calls until ``until`` (per process; the later wait wins)."""
    current = _backoff_until()
    if current is None or until > current:
        current_app.extensions[_BACKOFF_KEY] = until


def _naive(value: datetime) -> datetime:
    """The database stores UTC without a zone; compare and write in that form."""
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _claim(participant_id: int, policy_id: str, now: datetime) -> EligibilityVerdict | None:
    """Mark this account's row as being asked now, and return it; None if another request
    holds it (claimed under ``CLAIM_HOLD`` ago).

    The claim is one conditional UPDATE (or the INSERT of the first row, which the unique
    constraint lets only one request win), committed before the call, so two requests for
    the same account cannot both pass it.
    """
    table = EligibilityVerdict.__table__
    claimed = db.session.execute(
        table.update()
        .where(table.c.participant_id == participant_id,
               table.c.policy_id == policy_id,
               table.c.attempted_at <= _naive(now - CLAIM_HOLD))
        .values(attempted_at=_naive(now))
    ).rowcount
    if claimed:
        db.session.commit()
        return EligibilityVerdict.query.filter_by(
            participant_id=participant_id, policy_id=policy_id,
        ).first()
    if EligibilityVerdict.query.filter_by(
        participant_id=participant_id, policy_id=policy_id,
    ).first() is not None:
        return None
    row = EligibilityVerdict(participant_id=participant_id, policy_id=policy_id,
                             failed_rules=[], unmeasured_rules=[], attempted_at=now)
    db.session.add(row)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return None
    # Load it again now: the commit expired it, and a row another request deletes during
    # the call could no longer be loaded then (the save handles that, see ``_save``).
    db.session.refresh(row)
    return row


def _prune_refused(now: datetime) -> None:
    """Delete refused or never-answered rows whose last attempt is over 30 days old."""
    cutoff = (now - REFUSED_KEEP).replace(tzinfo=None)
    EligibilityVerdict.query.filter(
        EligibilityVerdict.attempted_at < cutoff,
        db.or_(EligibilityVerdict.verdict.is_(None),
               EligibilityVerdict.verdict != 'eligible'),
    ).delete(synchronize_session=False)


def _save(row: EligibilityVerdict, now: datetime) -> None:
    """Store ``row`` and prune; a conflict with another request is not an error.

    The prune's DELETE flushes ``row`` first, so both are inside the ``try``. Another
    request may have stored this account's first row at the same moment
    (``IntegrityError``), or pruned the row this request is updating (``StaleDataError``);
    either way the stored state is theirs, and this request's answer, computed before the
    save, is still the one to act on.
    """
    try:
        db.session.add(row)
        _prune_refused(now)
        db.session.commit()
    except (IntegrityError, StaleDataError):
        db.session.rollback()


def check_eligibility(participant, policy_id: str, *, base_url: str, user_agent: str,
                      now: datetime | None = None, keep_last: bool = False,
                      ask: bool = True, cap_kept: bool = True,
                      admit_fresh: bool = True, conversation_id: int | None = None) -> Decision:
    """Return the decision for ``participant`` under ``policy_id``, asking canivote if due.

    ``keep_last``: when canivote cannot answer now (a failed call, ``retry_at`` or the
    shared wait not yet passed, another request's call in flight, or ``ask=False``),
    return the stored verdict, however old, instead of "unavailable". Only for someone
    who has joined (answer 3); with no stored verdict the answer stays unavailable.
    ``ask=False``: never call canivote; a fresh stored verdict, the last one under
    ``keep_last``, or "unavailable".
    ``cap_kept``: the kept verdict counts for at most ``KEPT_VERDICT_CAP`` (R13). False
    for a closed consultation, which never asks again and answers from the last verdict
    for good (R11).
    ``admit_fresh``: False for someone who never joined a consultation whose participation
    has ended (past its last participation phase, or closed; owner Q131, Q141):
    an eligible verdict from earlier the same day does not admit them; with ``ask=False``
    and no ``keep_last`` the answer is "unavailable", as for an older verdict. A fresh
    refusal is still returned as it is (its rules still show on the entry page).
    """
    now = now or _now()
    row = EligibilityVerdict.query.filter_by(
        participant_id=participant.id, policy_id=policy_id,
    ).first()
    if (row is not None and _is_fresh(row, now)
            and (admit_fresh or row.verdict != 'eligible')):
        return _decision(row)
    if not ask:
        return _last_or_unavailable(row, keep_last, now, cap_kept)
    if row is not None and row.retry_at is not None and now < _utc(row.retry_at):
        return _last_or_unavailable(row, keep_last, now, cap_kept)
    backoff = _backoff_until()
    if backoff is not None and now < backoff:
        return _last_or_unavailable(row, keep_last, now, cap_kept)

    last = _last_or_unavailable(row, keep_last, now, cap_kept)
    claimed = _claim(participant.id, policy_id, now)
    if claimed is None:
        # Another request is asking canivote for this account right now.
        return last
    row = claimed
    payload, retry_delay = _ask_canivote(base_url, participant.mw_username, policy_id,
                                         user_agent, now)
    # Exactly one anonymous record per actual upstream call, after all cache,
    # claim and backoff exits. Count both kinds of conclusive answer together.
    inconclusive = payload is not None and payload['verdict'] == 'indeterminate'
    kept = inconclusive and keep_last and row.verdict == 'eligible'
    criteria = payload.get('criteria') if payload is not None else None
    unmeasured = _rules(criteria, None)
    outcome = 'failed' if payload is None else 'indeterminate' if inconclusive else 'conclusive'
    ELIGIBILITY_CALLS.info(
        'eligibility live policy=%s outcome=%s kept=%d metrics=%s',
        _log_id(policy_id), outcome, kept, _metric_ids(unmeasured) if inconclusive else '-',
        extra={'conversation_id': conversation_id},
    )
    row.attempted_at = now
    if payload is None:
        # Keep whatever verdict the row holds; only the attempt and the wait move.
        row.retry_at = now + retry_delay
        decision = _last_or_unavailable(row, keep_last, now, cap_kept)
        _save(row, now)
        return decision

    if kept:
        # R10 (owner, 2026-12-08): for someone who has joined and was eligible,
        # "could not measure a rule" is a failed re-check, not a new verdict. The
        # eligible verdict stays; the next try is the hourly re-check.
        row.retry_at = now + REFUSAL_REUSE
        decision = _last_or_unavailable(row, keep_last, now, cap_kept)
        _log_indeterminate(policy_id, participant.id, unmeasured,
                           conversation_id=conversation_id, kept='eligible')
        _save(row, now)
        return decision
    row.verdict = payload['verdict']
    row.failed_rules = _rules(criteria, False)
    row.unmeasured_rules = unmeasured
    row.checked_at = now
    row.retry_at = None
    decision = _decision(row)
    if row.verdict == 'indeterminate':
        _log_indeterminate(policy_id, participant.id, row.unmeasured_rules,
                           conversation_id=conversation_id)
    _save(row, now)
    return decision


def _last_or_unavailable(row: EligibilityVerdict | None, keep_last: bool,
                         now: datetime, cap_kept: bool) -> Decision:
    """A joined person's last verdict while canivote cannot answer; else unavailable.

    With ``cap_kept``, the last verdict counts for at most ``KEPT_VERDICT_CAP`` after its
    last successful check (R13); older, it is answered as no verdict at all.
    """
    if keep_last and row is not None and row.verdict is not None:
        checked_at = _utc(row.checked_at)
        if not cap_kept or (checked_at is not None and now - checked_at <= KEPT_VERDICT_CAP):
            return _decision(row)
    return _unavailable()


def stored_verdicts(participant_ids, policy_id: str) -> dict[int, EligibilityVerdict]:
    """The stored rows for these participants under ``policy_id``, by participant id.

    A read of what is stored: never a canivote call (the participant list, #406 part e).
    """
    ids = list(participant_ids)
    if not ids or not policy_id:
        return {}
    rows = EligibilityVerdict.query.filter(
        EligibilityVerdict.policy_id == policy_id,
        EligibilityVerdict.participant_id.in_(ids),
    ).all()
    return {row.participant_id: row for row in rows}


def kept_decision(row: EligibilityVerdict | None, *, now: datetime | None = None,
                  cap_kept: bool = True) -> Decision:
    """What a stored row answers for someone who has joined, without asking canivote.

    The same answer ``check_eligibility(..., keep_last=True, ask=False)`` gives: the last
    verdict, for at most ``KEPT_VERDICT_CAP`` after its last successful check when
    ``cap_kept`` (R13; not for a closed consultation, R11); else "unavailable".
    """
    return _last_or_unavailable(row, True, now or _now(), cap_kept)


def recheck_failed_since(row: EligibilityVerdict) -> bool:
    """Whether a call was tried and not answered after the row's last successful check.

    A successful check writes ``attempted_at`` and ``checked_at`` as the same moment; a
    failed call, or a re-check that could not measure a rule for someone who was eligible
    (R10), moves only ``attempted_at``. So a later ``attempted_at`` says canivote was asked
    again since and gave no new verdict; equal times say nobody has asked since (the
    person has not been back).
    """
    checked_at = _utc(row.checked_at)
    attempted_at = _utc(row.attempted_at)
    return checked_at is not None and attempted_at is not None and attempted_at > checked_at


@dataclass(frozen=True)
class RefusalDetail:
    """What a refused person is told about their own check (#529).

    ``outcome``: ``not_eligible`` (with the rules not met), ``no_account`` (canivote found
    no account: not eligible with no criteria), ``indeterminate`` (with the rules that could
    not be measured) or ``unavailable`` (canivote did not answer). ``rule_refs`` are the
    stored ``{index, metric}`` entries, for pairing with the policy's rules. ``retry_at``
    is when the next call can happen, as the stored row and the shared wait already say;
    None when that is not later than now, or when no call can happen. ``checks_again`` is
    False when no later visit can ask canivote (no canivote address, or a closed
    consultation, R11).
    """
    outcome: str
    rule_refs: list[dict]
    retry_at: datetime | None
    checks_again: bool = True


def refusal_detail(participant, policy_id: str, *, reason: str | None, certainty: str,
                   can_call: bool = True,
                   now: datetime | None = None) -> RefusalDetail | None:
    """The refusal detail for ``participant``'s own refusal, from the stored row only.

    Never calls canivote. ``reason`` and ``certainty`` are the wiki-based provider's
    answer; None when it is not one this check gave (an access-code account, an account
    with no stored verdict) or the row no longer matches it. ``can_call`` is False when
    no later visit can ask canivote either (no canivote address, or a closed consultation,
    R11): the outcome and rules stay, but there is no time and no Try again.
    """
    detail = _refusal_detail(participant, policy_id, reason=reason, certainty=certainty,
                             now=now or _now())
    if detail is None or can_call:
        return detail
    return RefusalDetail(detail.outcome, detail.rule_refs, None, checks_again=False)


def _refusal_detail(participant, policy_id: str, *, reason: str | None, certainty: str,
                    now: datetime) -> RefusalDetail | None:
    row = EligibilityVerdict.query.filter_by(
        participant_id=participant.id, policy_id=policy_id,
    ).first()
    if reason == 'access-wiki-ineligible':
        if row is None or row.verdict != 'not_eligible':
            return None
        failed = list(row.failed_rules or [])
        # canivote answers "no such account" as not_eligible with no criteria at all
        # (owner, 2026-12-02, answer 5): nothing was not met, and nothing unmeasured.
        outcome = 'no_account' if not failed and not row.unmeasured_rules else 'not_eligible'
        return RefusalDetail(outcome, failed, _next_call(row, now))
    if reason == 'access-could-not-confirm' and certainty == 'inconclusive':
        if row is None or row.verdict != 'indeterminate':
            return None
        return RefusalDetail('indeterminate', list(row.unmeasured_rules or []),
                             _next_call(row, now))
    if reason == 'access-could-not-confirm' and certainty == 'temporary':
        return RefusalDetail('unavailable', [], _next_call(row, now))
    return None


def _next_call(row: EligibilityVerdict | None, now: datetime) -> datetime | None:
    """The earliest time ``check_eligibility`` would ask canivote again for this row:
    after the hour a refusal is reused, the row's own wait, and the shared wait."""
    times = []
    if row is not None:
        checked_at = _utc(row.checked_at)
        if row.verdict in ('not_eligible', 'indeterminate') and checked_at is not None:
            times.append(checked_at + REFUSAL_REUSE)
        if row.retry_at is not None:
            times.append(_utc(row.retry_at))
    backoff = _backoff_until()
    if backoff is not None:
        times.append(backoff)
    later = max(times) if times else None
    return later if later is not None and later > now else None
