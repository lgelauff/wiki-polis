"""Privacy-safe statement administration projections and moderation commands."""

import html
import logging
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy.exc import SQLAlchemyError

from db import AuditEvent, db
from services.text_rules import clean_text, fits
from statement_advisor import advise


_MOD_BY_STATUS = {'hidden': -1, 'pending': 0, 'approved': 1}


def _waiting_since(conversation_id, pending):
    """The most recent return to waiting, or the statement's arrival.

    Only pending rows carry a time, rounded to the minute. Never use Polis
    modified, which does not reliably track moderation decisions.
    """
    if not pending:
        return {}
    returns = dict(db.session.query(AuditEvent.target_id, db.func.max(AuditEvent.ts))
                   .filter(AuditEvent.conversation_id == conversation_id,
                           AuditEvent.operation == 'statement.moderate',
                           AuditEvent.outcome == 'ok',
                           AuditEvent.detail['decision'].as_integer() == 0,
                           AuditEvent.target_id.in_([str(row['tid']) for row in pending]))
                   .group_by(AuditEvent.target_id).all())
    times = {}
    for row in pending:
        tid = int(row['tid'])
        start = returns.get(str(tid))
        if start is None:
            try:
                start = datetime.fromtimestamp(row['created'] / 1000, tz=timezone.utc)
            except (KeyError, TypeError, ValueError, OverflowError, OSError):
                continue
        times[tid] = start.strftime('%Y-%m-%dT%H:%M:00Z')
    return times


def build_statement_workspace(
    *, conversation, buckets: dict[str, list[dict]], featured_tids: set[int],
    provenance_by_tid: dict, moderation_policy: str | None,
    statements_available: bool, seed_lock_reason: str | None,
    max_import_rows: int, max_statement_characters: int,
    self_link: str, lifecycle_link: str, corrected: dict, can_correct: bool,
) -> dict:
    waiting = _waiting_since(conversation.id, buckets['pending'])

    def project(row: dict, status: str) -> dict:
        tid = int(row['tid'])
        provenance = provenance_by_tid.get(tid)
        return {
            'id': tid,
            'text': corrected[tid].latest if tid in corrected else str(row.get('txt') or ''),
            'moderation': status,
            **({'waitingSince': waiting[tid]} if status == 'pending' and tid in waiting else {}),
            'seed': bool(row.get('is_seed')),
            'meta': bool(row.get('is_meta')),
            # Someone other than its author has responded: a meta change then warns first.
            'hasResponses': bool(row.get('has_responses')),
            'featured': tid in featured_tids,
            # Exact at any count: the one named exception to the reporting floor, because
            # moderators need the raw counts (owner, 2026-10-30, D6; reporting_rules).
            'votes': {
                'agree': int(row.get('agree_count') or 0),
                'pass': int(row.get('pass_count') or 0),
                'disagree': int(row.get('disagree_count') or 0),
            },
            'provenance': None if provenance is None else {
                'derivedFromId': provenance.derived_from_tid,
                'scores': [
                    {'model': score.model, 'value': score.value}
                    for score in provenance.scores
                ],
            },
        }

    return {
        'conversation': {
            'id': conversation.id,
            'slug': conversation.slug,
            'title': conversation.title,
        },
        'statements': {
            status: [project(row, status) for row in buckets[status]]
            for status in ('pending', 'approved', 'hidden')
        },
        'moderationPolicy': {
            'mode': moderation_policy,
            'newStatements': (
                None if moderation_policy is None
                else 'pending' if moderation_policy == 'moderate'
                else 'approved'
            ),
            'available': moderation_policy is not None,
        },
        'dataAvailability': {'statements': statements_available},
        'seeding': {
            'allowed': seed_lock_reason is None,
            'lockReason': seed_lock_reason,
            'maxStatementsPerImport': max_import_rows,
            'maxCharactersPerStatement': max_statement_characters,
        },
        'capabilities': {
            'moderate': statements_available,
            'correctText': can_correct,
            'seed': seed_lock_reason is None,
        },
        'links': {'self': self_link, 'lifecycle': lifecycle_link},
    }


class LastFeaturedStatementProtected(RuntimeError):
    pass


class StatementModerationUpstreamFailed(RuntimeError):
    pass


class ModerationPolicyVerificationUnavailable(RuntimeError):
    pass


class ModerationPolicyUpstreamFailed(RuntimeError):
    pass


class ModerationPolicySaveFailed(RuntimeError):
    def __init__(self, *, outcome_unknown: bool):
        self.outcome_unknown = outcome_unknown


class SeedImportValidationFailed(ValueError):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class SeedImportVerificationUnavailable(RuntimeError):
    pass


class SeedImportUpstreamFailed(RuntimeError):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class SeedStatementValidationFailed(ValueError):
    pass


class SeedStatementParentNotFound(LookupError):
    def __init__(self, statement_id: int):
        self.statement_id = statement_id


class SeedStatementUpstreamFailed(RuntimeError):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class StatementMetaNotSeed(ValueError):
    """Only an organizer-written seed statement can be meta (owner, 2026-09-24)."""


class StatementMetaFeatured(ValueError):
    """A featured statement is an opinion the informed round asks about; it cannot be meta."""


class StatementMetaNeedsAcknowledgement(RuntimeError):
    """The statement already has responses; the change is allowed once warned (2026-11-07)."""


class StatementMetaUpstreamFailed(RuntimeError):
    pass


@dataclass(frozen=True)
class ModerationResult:
    statement_id: int
    status: str


@dataclass(frozen=True)
class MetaResult:
    statement_id: int
    meta: bool
    changed: bool


@dataclass(frozen=True)
class ModerationPolicyResult:
    policy: str
    changed: bool
    reconciled_statement_ids: tuple[int, ...]


def resolved_moderation_policy(
    *, conversation, upstream_strict: bool | None,
) -> str | None:
    if conversation.statement_moderation_policy is not None:
        return conversation.statement_moderation_policy
    if upstream_strict is None:
        return None
    return 'moderate' if upstream_strict else 'auto_approve'


def set_statement_moderation_policy(
    *, conversation, policy: str, upstream_strict: bool | None,
    pending_statements: list[dict] | None, moderate_upstream,
    set_upstream_strict, session, audit_policy, audit_reconciled,
    upstream_errors: tuple[type[Exception], ...],
) -> ModerationPolicyResult:
    """Converge Polis on explicit per-statement decisions, then store the default."""
    if policy not in {'moderate', 'auto_approve'}:
        raise ValueError('Unknown statement moderation policy.')
    if pending_statements is None:
        raise ModerationPolicyVerificationUnavailable()

    reconciled: list[int] = []
    upstream_changed = False
    if upstream_strict is not True:
        try:
            # An explicit non-strict state means all existing statements belong
            # to the pre-baseline pool. If settings are unavailable, preserve
            # pending statements unless the requested policy is auto-approval.
            if upstream_strict is False or policy == 'auto_approve':
                for row in pending_statements:
                    statement_id = int(row['tid'])
                    moderate_upstream(conversation.polis_id, statement_id, 1)
                    reconciled.append(statement_id)
            set_upstream_strict(conversation.polis_id, True)
            upstream_changed = True
        except upstream_errors as exc:
            raise ModerationPolicyUpstreamFailed() from exc

    changed = conversation.statement_moderation_policy != policy
    conversation.statement_moderation_policy = policy
    try:
        session.commit()
    except SQLAlchemyError as exc:
        session.rollback()
        raise ModerationPolicySaveFailed(
            outcome_unknown=upstream_changed,
        ) from exc

    for statement_id in reconciled:
        audit_reconciled(statement_id)
    if changed or upstream_changed:
        audit_policy(policy, len(reconciled))
    return ModerationPolicyResult(
        policy=policy,
        changed=changed or upstream_changed,
        reconciled_statement_ids=tuple(reconciled),
    )


@dataclass(frozen=True)
class SeedAdvice:
    """No write yet. The page can submit the same text without another review."""
    findings: list[dict]


def _seed_advice(language: str, rows: list[tuple[int, str]]) -> SeedAdvice | None:
    """Only rule names and submitted row numbers leave the local advisor."""
    if (language or '').lower().replace('_', '-').split('-')[0] != 'en':
        return None
    findings = []
    for row, text in rows:
        try:
            checks = [flag.check.value for flag in advise(text).warnings]
        except Exception as exc:
            # Advice must not prevent a write or put draft text in a log.
            logging.getLogger(__name__).warning('Seed advisor unavailable: %s', type(exc).__name__)
            continue
        if checks:
            findings.append({'row': row, 'checks': checks})
    return SeedAdvice(findings) if findings else None


@dataclass(frozen=True)
class SeedImportResult:
    imported: int
    skipped_existing: int
    skipped_duplicate_input: int
    failed_upstream: int


@dataclass(frozen=True)
class SeedStatementResult:
    statement_id: int | None
    derived_from_id: int | None
    provenance_recorded: bool | None
    # None: not asked to be meta. False: added, but the meta mark failed.
    meta_recorded: bool | None = None


def add_seed_statement(
    *, conversation, text: str, derived_from_id: int | None,
    statement_text_map, add_seed,
    record_provenance, audit, audit_approval, max_characters: int,
    upstream_errors: tuple[type[Exception], ...],
    is_meta: bool = False, set_meta=None, audit_meta=None, review: bool = False,
) -> SeedStatementResult | SeedAdvice:
    # Stored and sent to Polis as typed, not HTML-escaped, and counted the way the counter
    # beside the box counts it: characters as displayed (#558, #616).
    clean = clean_text(text)
    if not fits(clean, max_characters):
        raise SeedStatementValidationFailed()
    if review and (advice := _seed_advice(conversation.language, [(1, clean)])):
        return advice

    text_by_id: dict = {}
    try:
        if derived_from_id is None and not is_meta:
            statement_id, approved = add_seed(conversation.polis_id, clean)
            audit_approval(statement_id=statement_id, approved=approved)
            audit(statement_id=None, derived_from_id=None)
            return SeedStatementResult(
                statement_id=None,
                derived_from_id=None,
                provenance_recorded=None,
            )

        if derived_from_id is not None:
            text_by_id = statement_text_map(conversation.polis_id)
            if derived_from_id not in text_by_id:
                raise SeedStatementParentNotFound(derived_from_id)
        statement_id, approved = add_seed(conversation.polis_id, clean)
    except SeedStatementParentNotFound:
        raise
    except upstream_errors as exc:
        raise SeedStatementUpstreamFailed(
            getattr(exc, 'admin_message', 'The voting service is unavailable.'),
        ) from exc

    audit_approval(statement_id=statement_id, approved=approved)
    # Created, but Polis gave no id (#240): there is nothing to link the correction to.
    # The request still succeeds, since failing it would invite a duplicate on retry.
    provenance = None
    if derived_from_id is not None and statement_id is not None:
        provenance = record_provenance(
            conversation.id,
            statement_id,
            derived_from_id,
            parent_text=text_by_id[derived_from_id],
            new_text=clean,
        )
    audit(statement_id=statement_id, derived_from_id=derived_from_id)

    meta_recorded = None
    if is_meta and statement_id is None:
        # Created without a usable id (#240): there is no statement to mark.
        meta_recorded = False
    elif is_meta:
        # Polis takes is_meta only on its update call, so this is a second write. When it
        # fails the seed exists unmarked, and the receipt says so (no silent half-state).
        # It runs after the approval, and set_meta keeps the mod it reads back.
        try:
            set_meta(conversation.polis_id, statement_id, True)
            meta_recorded = True
            audit_meta(statement_id)
        except upstream_errors:
            meta_recorded = False
    return SeedStatementResult(
        statement_id=statement_id,
        derived_from_id=derived_from_id,
        provenance_recorded=None if derived_from_id is None else provenance is not None,
        meta_recorded=meta_recorded,
    )


def import_seed_statements(
    *, conversation, candidates: list[str], existing_buckets, corrected: dict,
    strip_formula_prefixes, bulk_add_seeds,
    max_rows: int, max_characters: int,
    upstream_errors: tuple[type[Exception], ...], audit, review: bool = False,
) -> SeedImportResult | SeedAdvice:
    if not candidates:
        raise SeedImportValidationFailed('Provide at least one statement.')
    if len(candidates) > max_rows:
        raise SeedImportValidationFailed(
            f'Import at most {max_rows} statements at a time.',
        )
    if existing_buckets is None:
        raise SeedImportVerificationUnavailable()

    normalized = []
    seen_input: set[str] = set()
    skipped_duplicate_input = 0
    for index, candidate in enumerate(candidates, start=1):
        if not isinstance(candidate, str):
            raise SeedImportValidationFailed(
                f'Statement {index} must be text.',
            )
        raw = clean_text(candidate)
        if not raw:
            continue
        if not fits(raw, max_characters):
            raise SeedImportValidationFailed(
                f'Statement {index} exceeds {max_characters} characters.',
            )
        clean = strip_formula_prefixes(raw).strip()
        if not clean:
            raise SeedImportValidationFailed(
                f'Statement {index} is empty after sanitization.',
            )
        key = clean.casefold()
        if key in seen_input:
            skipped_duplicate_input += 1
            continue
        seen_input.add(key)
        normalized.append((index, clean))
    if not normalized:
        raise SeedImportValidationFailed('Provide at least one non-empty statement.')

    # Seeds sent before #616 sit in Polis HTML-escaped ("Tom &amp; Jerry"); compare
    # their unescaped form as well, so the same statement typed again is a duplicate.
    existing = set()
    for bucket in existing_buckets:
        for row in bucket:
            # Test both the original held by the voting service and the wording
            # shown on the organizer’s Statements page.
            revision = corrected.get(row.get('tid'))
            if revision:
                existing.add(revision.latest.strip().casefold())
            text = str(row.get('txt') or '')
            existing.add(text.strip().casefold())
            existing.add(clean_text(html.unescape(text)).casefold())
    rows = [(index, text) for index, text in normalized if text.casefold() not in existing]
    if review and (advice := _seed_advice(conversation.language, rows)):
        return advice
    pending = [text for _, text in rows]
    skipped_existing = len(normalized) - len(pending)
    imported = failed = failed_approval = 0
    if pending:
        try:
            imported, failures, failed_approval = bulk_add_seeds(
                conversation.polis_id, pending,
            )
        except upstream_errors as exc:
            raise SeedImportUpstreamFailed(
                getattr(exc, 'admin_message', 'The voting service is unavailable.'),
            ) from exc
        failed = len(failures)
        if not imported and failures:
            first_error = failures[0][1]
            raise SeedImportUpstreamFailed(
                getattr(
                    first_error, 'admin_message',
                    'The voting service is unavailable.',
                ),
            ) from first_error
    if imported:
        audit(
            imported=imported,
            skipped_existing=skipped_existing,
            skipped_duplicate_input=skipped_duplicate_input,
            failed_upstream=failed,
            failed_approval=failed_approval,
        )
    return SeedImportResult(
        imported=imported,
        skipped_existing=skipped_existing,
        skipped_duplicate_input=skipped_duplicate_input,
        failed_upstream=failed,
    )


def moderate_statement(
    *, conversation, statement_id: int, status: str,
    is_featured: bool, featured_count: int, moderate_upstream,
    audit, upstream_errors: tuple[type[Exception], ...],
) -> ModerationResult:
    if (status == 'pending' and is_featured
            and conversation.phase_argument_mapping and featured_count <= 1):
        raise LastFeaturedStatementProtected()
    try:
        moderate_upstream(conversation.polis_id, statement_id, _MOD_BY_STATUS[status])
    except upstream_errors as exc:
        raise StatementModerationUpstreamFailed() from exc
    audit(statement_id, _MOD_BY_STATUS[status])
    return ModerationResult(statement_id=statement_id, status=status)


def set_statement_meta(
    *, conversation, statement_id: int, row: dict, is_meta: bool,
    is_featured: bool, acknowledge_responses: bool, set_meta_upstream,
    audit, upstream_errors: tuple[type[Exception], ...],
) -> MetaResult:
    """Mark or unmark a seed statement as meta (#415).

    Seeds only; never a featured statement; a statement others have responded to
    changes only once the caller has shown the warning (acknowledge_responses).
    """
    if not row.get('is_seed'):
        raise StatementMetaNotSeed()
    if bool(row.get('is_meta')) == is_meta:
        return MetaResult(statement_id=statement_id, meta=is_meta, changed=False)
    if is_meta and is_featured:
        raise StatementMetaFeatured()
    if row.get('has_responses') and not acknowledge_responses:
        raise StatementMetaNeedsAcknowledgement()
    try:
        set_meta_upstream(conversation.polis_id, statement_id, is_meta)
    except upstream_errors as exc:
        raise StatementMetaUpstreamFailed() from exc
    audit(statement_id, is_meta, bool(row.get('has_responses')))
    return MetaResult(statement_id=statement_id, meta=is_meta, changed=True)
