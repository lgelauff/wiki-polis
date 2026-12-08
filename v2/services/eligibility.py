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
- for someone who has joined (``keep_last``), a failed call or a call not yet due again
  keeps their last verdict; with no verdict at all they are not admitted (owner,
  2026-12-02, answer 3);
- ``ask=False`` answers from a fresh stored verdict only and never calls canivote, for
  reads by someone who has not joined (#406 part b: only participants and people trying
  to join are checked).

Only the policy id, the verdict, and the position and metric id of the rules not met or
not measured are kept. Never the username, the observed values or canivote's prose; the
log carries the participant id, not the username.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import requests
from flask import current_app
from sqlalchemy.exc import IntegrityError

from db import EligibilityVerdict, db

VERDICTS = ('eligible', 'not_eligible', 'indeterminate')
REFUSAL_REUSE = timedelta(hours=1)
RETRY_MIN = timedelta(seconds=60)
RETRY_MAX = timedelta(hours=1)
REFUSED_KEEP = timedelta(days=30)
TIMEOUT_SECONDS = 5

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
    # indeterminate: canivote could not measure a rule. It is not a "no"; the join API
    # keeps it on the could-not-check path until #529 gives it its own refusal copy.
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


def _log_failure(policy_id, *, status=None, exception_class=None, retry_after=None) -> None:
    """Log only diagnostics that cannot identify the Wikimedia account."""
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


def _log_indeterminate(policy_id: str, participant_id: int, unmeasured: list[dict]) -> None:
    metrics = []
    for rule in unmeasured:
        if rule['metric'] and rule['metric'] not in metrics:
            metrics.append(rule['metric'])
    current_app.logger.warning(
        'eligibility check indeterminate policy=%s participant_id=%s metrics=%s',
        policy_id, participant_id, ','.join(metrics) or 'unknown',
    )


def _ask_canivote(base_url, username, policy_id, user_agent, now):
    """Return (payload, None) on an answer, or (None, retry delay) on a failure."""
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
        return None, _retry_delay(retry_after, now)

    if response.status_code != 200:
        _log_failure(policy_id, status=response.status_code, retry_after=retry_after)
        return None, _retry_delay(retry_after, now)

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


def _prune_refused(now: datetime) -> None:
    """Delete refused or never-answered rows whose last attempt is over 30 days old."""
    cutoff = (now - REFUSED_KEEP).replace(tzinfo=None)
    EligibilityVerdict.query.filter(
        EligibilityVerdict.attempted_at < cutoff,
        db.or_(EligibilityVerdict.verdict.is_(None),
               EligibilityVerdict.verdict != 'eligible'),
    ).delete(synchronize_session=False)


def _save(row: EligibilityVerdict, now: datetime) -> None:
    db.session.add(row)
    _prune_refused(now)
    try:
        db.session.commit()
    except IntegrityError:
        # Another request stored this account's first row at the same moment; its row
        # stands, and this request's answer is still the one to act on.
        db.session.rollback()


def check_eligibility(participant, policy_id: str, *, base_url: str, user_agent: str,
                      now: datetime | None = None, keep_last: bool = False,
                      ask: bool = True) -> Decision:
    """Return the decision for ``participant`` under ``policy_id``, asking canivote if due.

    ``keep_last``: when canivote cannot answer now (a failed call, or ``retry_at`` not yet
    passed), return the stored verdict, however old, instead of "unavailable". Only for
    someone who has joined (answer 3); with no stored verdict the answer stays unavailable.
    ``ask=False``: never call canivote; a fresh stored verdict or "unavailable".
    """
    now = now or _now()
    row = EligibilityVerdict.query.filter_by(
        participant_id=participant.id, policy_id=policy_id,
    ).first()
    if row is not None and _is_fresh(row, now):
        return _decision(row)
    if not ask:
        return _unavailable()
    if row is not None and row.retry_at is not None and now < _utc(row.retry_at):
        return _last_or_unavailable(row, keep_last)

    if row is None:
        row = EligibilityVerdict(participant_id=participant.id, policy_id=policy_id,
                                 failed_rules=[], unmeasured_rules=[])
    payload, retry_delay = _ask_canivote(base_url, participant.mw_username, policy_id,
                                         user_agent, now)
    row.attempted_at = now
    if payload is None:
        # Keep whatever verdict the row holds; only the attempt and the wait move.
        row.retry_at = now + retry_delay
        _save(row, now)
        return _last_or_unavailable(row, keep_last)

    criteria = payload.get('criteria')
    row.verdict = payload['verdict']
    row.failed_rules = _rules(criteria, False)
    row.unmeasured_rules = _rules(criteria, None)
    row.checked_at = now
    row.retry_at = None
    decision = _decision(row)
    if row.verdict == 'indeterminate':
        _log_indeterminate(policy_id, participant.id, row.unmeasured_rules)
    _save(row, now)
    return decision


def _last_or_unavailable(row: EligibilityVerdict, keep_last: bool) -> Decision:
    """A joined person's last verdict while canivote cannot answer; else unavailable."""
    if keep_last and row.verdict is not None:
        return _decision(row)
    return _unavailable()
