"""Admin conversation lifecycle projection and guided transition command."""

from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from services.identity_reveal import mark_participation_ended


def _utc_iso(value) -> str | None:
    if value is None:
        return None
    aware = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return aware.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')


def build_admin_lifecycle(
    *, conversation, role_label: str, phase_sequence: list[dict],
    current_stage_index: int, active_phase_keys: set[str], linear: bool,
    transition: dict | None, schedule: dict, counts: dict,
    publication_readiness: dict, statistics: dict,
    identity_reveal: dict | None, phase6_setup: dict | None,
    can_organize: bool, can_administer: bool, links: dict,
) -> dict:
    if conversation.closed_at:
        status = 'closed'
    elif not conversation.active:
        status = 'archived'
    elif conversation.paused:
        status = 'paused'
    elif schedule['scheduled_at'] and not schedule['frozen']:
        status = 'scheduled'
    else:
        status = 'active'
    if conversation.closed_at:
        publication = 'published'
    elif not conversation.active:
        publication = 'not_applicable'
    elif 'public_results' in active_phase_keys:
        publication = 'pending'
    else:
        publication = 'not_applicable'

    steps = []
    for index, stage in enumerate(phase_sequence):
        if linear:
            state = ('current' if index == current_stage_index
                     else 'completed' if index < current_stage_index
                     else 'upcoming')
        else:
            state = 'current' if stage['key'] in active_phase_keys else 'available'
        steps.append({
            'key': stage['key'], 'label': stage['label'],
            'effect': stage['effect'], 'state': state,
        })

    transition_dto = None
    if transition:
        transition_dto = {
            'source': {
                'key': transition['source']['key'],
                'label': transition['source']['label'],
            },
            'target': {
                'key': transition['target']['key'],
                'label': transition['target']['label'],
            },
            'consequence': transition['consequence'],
            'preconditions': [{
                'id': row['id'], 'label': row['label'],
                'met': row['met'], 'note': row['note'],
            } for row in transition['preconditions']],
            'requiresPhase6Initialization': transition['runs_phase6_init'],
            'showPauseGuidance': transition['show_pause'],
        }

    return {
        'conversation': {
            'id': conversation.id,
            'slug': conversation.slug,
            'title': conversation.title,
            'accessPolicy': conversation.access_policy,
            'status': status,
            'publication': publication,
            'closedAt': _utc_iso(conversation.closed_at),
            'identityReveal': identity_reveal,
        },
        'operator': {'roleLabel': role_label},
        'phase': {
            'linear': linear,
            'currentIndex': current_stage_index,
            'activeKeys': sorted(active_phase_keys),
            'steps': steps,
            'transition': transition_dto,
            'phase6Setup': phase6_setup,
            'advancedControls': [{
                'key': stage['key'],
                'label': stage['label'],
                'effect': stage['effect'],
                'active': bool(getattr(conversation, stage['flag'])),
                'requiresInitialization': stage['key'] == 'informed_voting',
                'initialized': (
                    bool(conversation.phase6_polis_conversation_id)
                    if stage['key'] == 'informed_voting' else True
                ),
            } for stage in phase_sequence if stage['flag']],
        },
        'schedule': {
            'canSchedule': (
                bool(conversation.active)
                and schedule['can_schedule']
                and can_organize
            ),
            'scheduledAt': _utc_iso(schedule['scheduled_at']),
            'targetKey': schedule['scheduled_target'],
            'targetLabel': schedule['scheduled_label'],
            'frozen': schedule['frozen'],
        },
        'publicationReadiness': publication_readiness,
        'statistics': statistics,
        'counts': counts,
        'capabilities': {
            'advancePhase': (
                bool(conversation.active)
                and can_organize
                and transition is not None
            ),
            'pause': can_administer and bool(conversation.active),
            # Publishing, early or at the end, is the organizers' and site admins' (owner,
            # 2026-12-20); can_organize already includes site admins.
            'publish': (
                can_organize
                and (
                    (publication == 'pending' and publication_readiness['windowOpen'])
                    or publication_readiness['earlyClose'] is not None
                )
                and all(
                    row['met'] is not False
                    for row in publication_readiness['preconditions']
                )
            ),
            'editSettings': can_organize,
            'useAdvancedPhases': can_administer,
            'initializePhase6': (
                can_organize
                and bool(conversation.active)
                and not bool(conversation.paused)
                and bool(conversation.phase_informed_voting)
                and not bool(conversation.phase6_polis_conversation_id)
                and counts['featuredStatements'] > 0
            ),
            'archive': can_administer and conversation.closed_at is None,
            # Organizers and site admins can preview the report in any phase until it is
            # published; after that the published report itself is the thing to open.
            'previewReport': can_organize and conversation.closed_at is None,
        },
        'links': links,
    }


class PhaseTransitionUnavailable(RuntimeError):
    def __init__(self, *, nonlinear: bool):
        self.nonlinear = nonlinear


class PhaseReadinessUnconfirmed(ValueError):
    def __init__(self, ids: list[str]):
        self.ids = ids


class PhaseReadinessBlocked(RuntimeError):
    def __init__(self, ids: list[str]):
        self.ids = ids


class PhasePreparationFailed(RuntimeError):
    def __init__(self, message: str):
        self.message = message


class PhaseTransitionConflict(RuntimeError):
    def __init__(self, *, orphaned_phase6_id: str | None):
        self.orphaned_phase6_id = orphaned_phase6_id


class PhaseTransitionSaveFailed(RuntimeError):
    def __init__(self, *, outcome_unknown: bool, orphaned_phase6_id: str | None):
        self.outcome_unknown = outcome_unknown
        self.orphaned_phase6_id = orphaned_phase6_id


class Phase6InitializationUnavailable(RuntimeError):
    def __init__(self, reason: str):
        self.reason = reason


class Phase6InitializationConflict(RuntimeError):
    pass


class Phase6InitializationSaveFailed(RuntimeError):
    def __init__(self, *, orphaned_phase6_id: str):
        self.orphaned_phase6_id = orphaned_phase6_id


class ConversationClosed(RuntimeError):
    pass


class PublicationUnavailable(RuntimeError):
    pass


class PublicationReadinessUnconfirmed(ValueError):
    def __init__(self, ids: list[str]):
        self.ids = ids


class PublicationPhase6Missing(RuntimeError):
    pass


class PublicationRouteRefused(RuntimeError):
    pass


class PublicationFeaturedUnconfirmed(RuntimeError):
    pass


class ScheduleUnavailable(RuntimeError):
    pass


class ScheduleInPast(ValueError):
    pass


class InvalidAdvancedPhaseSet(ValueError):
    pass


@dataclass(frozen=True)
class PhaseTransitionResult:
    source_key: str
    target_key: str
    target_label: str
    phase6_created: bool
    sync_message: str | None
    visibility_synced: bool


@dataclass(frozen=True)
class Phase6InitializationResult:
    message: str


def initialize_phase6(
    *, conversation, session, initialize_upstream, audit, logger,
) -> Phase6InitializationResult:
    """Create and persist the informed-voting round behind one command boundary."""
    if not conversation.active or conversation.paused:
        raise Phase6InitializationUnavailable('inactive')
    if not conversation.phase_informed_voting:
        raise Phase6InitializationUnavailable('phase_disabled')
    if conversation.phase6_polis_conversation_id:
        raise Phase6InitializationUnavailable('already_initialized')

    ok, message = initialize_upstream(conversation)
    if not ok:
        session.rollback()
        raise PhasePreparationFailed(message)

    orphaned_phase6_id = conversation.phase6_polis_conversation_id
    slug = conversation.slug
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise Phase6InitializationConflict() from exc
    except SQLAlchemyError as exc:
        session.rollback()
        logger.error(
            'Phase 6 standalone init: DB error after Polis I/O — '
            'orphaned Polis conversation %s (conv %s)',
            orphaned_phase6_id, slug,
        )
        raise Phase6InitializationSaveFailed(
            orphaned_phase6_id=orphaned_phase6_id,
        ) from exc

    audit('phase6.init', conv_id=conversation.id)
    return Phase6InitializationResult(message=message)


def set_phase_schedule(
    *, conversation, transition: dict | None, schedulable: bool,
    scheduled_at: datetime | None, frozen: bool, now: datetime,
    clear_schedule, session, audit,
) -> bool:
    """Converge the pending transition schedule on one desired representation."""
    current_at = conversation.scheduled_transition_at
    current_at = (
        current_at if current_at is None or current_at.tzinfo
        else current_at.replace(tzinfo=timezone.utc)
    )
    if scheduled_at is None:
        changed = current_at is not None
        target = conversation.scheduled_transition_target
        if changed:
            clear_schedule(conversation)
            session.commit()
            audit(
                'phase.schedule.cancel', conv_id=conversation.id,
                target_type='phase', target_id=target,
            )
        else:
            session.commit()
        return changed
    # Nothing left to schedule is the more fundamental refusal: a stale page submits a
    # time that has also passed, and "choose a future time" would not help. An archived
    # consultation has no schedules (owner, 2026-11-19): setting or freezing one is refused,
    # and only the cancel above stays open (a no-op there).
    if not conversation.active or not schedulable or transition is None:
        raise ScheduleUnavailable()
    if scheduled_at <= now:
        raise ScheduleInPast()
    target = transition['target']['key']
    changed = (
        current_at != scheduled_at
        or conversation.scheduled_transition_target != target
        or bool(conversation.scheduled_transition_frozen) != frozen
    )
    if changed:
        conversation.scheduled_transition_at = scheduled_at
        conversation.scheduled_transition_target = target
        conversation.scheduled_transition_frozen = frozen
        session.commit()
        audit(
            'phase.schedule.set', conv_id=conversation.id,
            target_type='phase', target_id=target, frozen=frozen,
        )
    else:
        session.commit()
    return changed


@dataclass(frozen=True)
class AdvancedPhaseSetResult:
    changed: bool
    active_keys: list[str]
    visibility_synced: bool


def set_advanced_phases(
    *, conversation, phase_definitions: list[dict], active_keys: set[str],
    clear_schedule, session, audit, sync_visibility, invalidate_results,
) -> AdvancedPhaseSetResult:
    available = {stage['key']: stage for stage in phase_definitions if stage['flag']}
    unknown = active_keys - set(available)
    if unknown:
        raise InvalidAdvancedPhaseSet(sorted(unknown))
    current = {
        key for key, stage in available.items()
        if bool(getattr(conversation, stage['flag']))
    }
    changed = current != active_keys
    if changed:
        for key, stage in available.items():
            setattr(conversation, stage['flag'], key in active_keys)
        if 'public_results' in active_keys:
            # Report on: participation has ended and username linking opens (#770, D1).
            mark_participation_ended(conversation)
        clear_schedule(conversation)
        session.commit()
        audit(
            'phase.set', conv_id=conversation.id,
            active_keys=sorted(active_keys),
        )
    else:
        session.commit()
    visibility_synced = sync_visibility(conversation) if changed else True
    if changed:
        invalidate_results(conversation)
    return AdvancedPhaseSetResult(
        changed=changed,
        active_keys=sorted(active_keys),
        visibility_synced=visibility_synced,
    )


def advance_conversation_phase(
    *, conversation, transition: dict | None, linear: bool,
    confirmed_preconditions: set[str], session, init_phase6,
    sync_phase6, apply_transition, sync_visibility, invalidate_results,
    audit, logger, expected_source: str | None = None,
) -> PhaseTransitionResult:
    """Execute the guided transition without holding a lock over upstream I/O.

    ``expected_source`` is the phase the client's page showed when Move on was pressed
    (#346). When the conversation has moved since (a scheduled transition fired, or
    someone else moved it), that is a conflict, not a readiness problem: the page is out
    of date, and its ticks belong to a transition that no longer exists. ``None`` (a
    client from before the field) skips the check, as before (BC-1).
    """
    if expected_source is not None and (
            transition is None or transition['source']['key'] != expected_source):
        raise PhaseTransitionConflict(orphaned_phase6_id=None)
    if transition is None:
        raise PhaseTransitionUnavailable(nonlinear=not linear)
    required = [row['id'] for row in transition['preconditions']]
    missing = [key for key in required if key not in confirmed_preconditions]
    if missing:
        raise PhaseReadinessUnconfirmed(missing)
    blocked = [
        row['id'] for row in transition['preconditions']
        if row.get('met') is False
    ]
    if blocked:
        raise PhaseReadinessBlocked(blocked)

    created_phase6_id = None
    sync_message = None
    if transition['runs_phase6_init']:
        if not conversation.phase6_polis_conversation_id:
            ok, message = init_phase6(conversation)
            if not ok:
                session.rollback()
                raise PhasePreparationFailed(message)
            created_phase6_id = conversation.phase6_polis_conversation_id
        else:
            ok, sync_message = sync_phase6(conversation)
            if not ok:
                session.rollback()
                raise PhasePreparationFailed(sync_message)

    source_key, target_key = apply_transition(conversation, transition)
    slug = conversation.slug
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        if created_phase6_id:
            logger.error(
                'Phase advance lost a concurrent race after Phase 6 init — '
                'orphaned Polis conversation %s (conv %s)',
                created_phase6_id, slug,
            )
        raise PhaseTransitionConflict(
            orphaned_phase6_id=created_phase6_id,
        ) from exc
    except SQLAlchemyError as exc:
        session.rollback()
        if created_phase6_id:
            logger.error(
                'Phase advance commit failed after Phase 6 init — '
                'orphaned Polis conversation %s (conv %s)',
                created_phase6_id, slug,
            )
        raise PhaseTransitionSaveFailed(
            outcome_unknown=bool(created_phase6_id),
            orphaned_phase6_id=created_phase6_id,
        ) from exc

    audit(
        'phase.advance', conv_id=conversation.id,
        target_type='phase', target_id=target_key,
        from_phase=source_key, phase6_created=bool(created_phase6_id),
    )
    visibility_synced = sync_visibility(conversation)
    invalidate_results(conversation)
    return PhaseTransitionResult(
        source_key=source_key,
        target_key=target_key,
        target_label=transition['target']['label'],
        phase6_created=bool(created_phase6_id),
        sync_message=sync_message,
        visibility_synced=visibility_synced,
    )


def set_conversation_paused(
    *, conversation, paused: bool, session, audit,
) -> bool:
    if not conversation.active:
        raise ConversationClosed()
    changed = bool(conversation.paused) != paused
    if changed:
        conversation.paused = paused
        session.commit()
        audit('conversation.pause', conv_id=conversation.id, paused=paused)
    else:
        session.commit()
    return changed


def set_conversation_archived(
    *, conversation, archived: bool, clear_schedule, session, audit,
) -> bool:
    """Archive reversibly without report publication or identity-reveal effects.

    The results settings stay as they were, so participants keep the results they had
    (owner, 2026-10-17 and 2026-11-07, #258).

    An archived consultation has no schedules (owner, 2026-11-19): archiving cancels a
    pending scheduled transition in the same commit, audited as a cancel. Reopening clears
    one too, so a schedule left over from before that rule can never fire after a reopen.
    """
    if conversation.closed_at is not None:
        raise ConversationClosed()
    currently_archived = not bool(conversation.active)
    changed = currently_archived != archived
    if changed:
        had_schedule = conversation.scheduled_transition_at is not None
        cancelled_target = conversation.scheduled_transition_target
        conversation.active = not archived
        if archived:
            conversation.paused = False
        clear_schedule(conversation)
        session.commit()
        audit(
            'conversation.archive' if archived else 'conversation.reopen',
            conv_id=conversation.id,
        )
        if had_schedule:
            audit(
                'phase.schedule.cancel', conv_id=conversation.id,
                target_type='phase', target_id=cancelled_target,
            )
    else:
        session.commit()
    return changed


def end_participation_early(
    *, conversation, requested_route: str, early_route: str | None,
    featured_unconfirmed: bool, expected_source: str | None, current_source: str,
    shorten_route, session, invalidate_results, audit, sync_visibility,
) -> None:
    """End participation early (#770): the shorter route to its Report phase, unpublished.

    The same move publishing early makes before it publishes (#738), and refused where
    that would be: only towards ``early_route``, and from Featured selection only with a
    confirmed featured statement. The consultation stays active and unpublished, in the
    Report window, where the team reviews and then publishes (owner, 2026-12-23).
    """
    if not conversation.active:
        raise ConversationClosed()
    if expected_source is not None and expected_source != current_source:
        raise PhaseTransitionConflict(orphaned_phase6_id=None)
    if requested_route != early_route:
        raise PublicationRouteRefused()
    if featured_unconfirmed:
        raise PublicationFeaturedUnconfirmed()
    from_route, from_phase = shorten_route(conversation, requested_route)
    session.commit()
    audit(
        'phase.route.shorten', conv_id=conversation.id, target_type='route',
        target_id=requested_route, from_route=from_route, from_phase=from_phase,
    )
    audit(
        'phase.advance', conv_id=conversation.id, target_type='phase',
        target_id='public_results', from_phase=from_phase, phase6_created=False,
    )
    invalidate_results(conversation)
    sync_visibility(conversation)


def publish_final_report(
    *, conversation, in_cleanup_window: bool,
    required_precondition_ids: set[str], confirmed_precondition_ids: set[str],
    phase6_required: bool, publish, session, invalidate_results, audit,
    requested_route: str | None = None, early_route: str | None = None,
    shorten_route=None, sync_visibility=None, featured_unconfirmed: bool = False,
    expected_source: str | None = None, current_source: str | None = None,
) -> None:
    """Publish the final report; with ``requested_route``, publish early (#738).

    Publishing early is allowed only towards ``early_route``, the shorter route the
    caller computed for the current phase. It sets that route and moves to the Report
    phase as the guided move would, then publishes as at the end. ``featured_unconfirmed``
    is the caller's check that publishing early from Featured selection needs a confirmed
    featured statement, as the guided move out of that phase does (owner, 2026-12-21).

    ``expected_source`` is the phase the client's page showed when Publish was pressed,
    ``current_source`` the phase the caller read under the row lock (#762). When they
    differ the page is out of date (a schedule fired, someone else moved it): a conflict,
    as for Move on (#346). ``None`` (a client from before the field) skips the check.
    """
    if not conversation.active:
        raise ConversationClosed()
    if expected_source is not None and expected_source != current_source:
        raise PhaseTransitionConflict(orphaned_phase6_id=None)
    if requested_route is not None:
        # The cleanup window is not checked here: ``early_route`` is offered only in
        # Featured selection and Cleanup, never in the Report phase, so this is not a
        # second way to publish at the end. Keep it so if the early routes change.
        if requested_route != early_route:
            raise PublicationRouteRefused()
    elif not in_cleanup_window:
        raise PublicationUnavailable()
    missing = sorted(required_precondition_ids - confirmed_precondition_ids)
    if missing:
        raise PublicationReadinessUnconfirmed(missing)
    if requested_route is not None and featured_unconfirmed:
        raise PublicationFeaturedUnconfirmed()
    if (requested_route is None and phase6_required
            and not conversation.phase6_polis_conversation_id):
        raise PublicationPhase6Missing()
    shortened = shorten_route(conversation, requested_route) if requested_route else None
    try:
        result_filter = publish(conversation)
    except Exception:
        session.rollback()
        raise
    session.commit()
    if shortened:
        from_route, from_phase = shortened
        audit(
            'phase.route.shorten', conv_id=conversation.id, target_type='route',
            target_id=requested_route, from_route=from_route, from_phase=from_phase,
        )
        audit(
            'phase.advance', conv_id=conversation.id, target_type='phase',
            target_id='public_results', from_phase=from_phase, phase6_created=False,
        )
    invalidate_results(conversation)
    audit(
        'conversation.close', conv_id=conversation.id,
        excluded_tids=len(result_filter.excluded_tids),
        excluded_pids=len(result_filter.excluded_pids),
    )
    # The Polis visibility sync comes after every audit row, so a slow or failing worker
    # cannot leave a closed consultation without its close row.
    if shortened:
        sync_visibility(conversation)
