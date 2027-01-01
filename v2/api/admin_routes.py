"""Admin HTTP adapters for the versioned browser API.

This module registers admin routes on the API v1 blueprint. Application services,
authorization, and transaction ownership remain injected by the composition root.
"""

import unicodedata
from collections.abc import Callable
from datetime import date

from flask import Blueprint, Response, jsonify, request

from db import REMINDER_CHANNELS, SHORT_TITLE_MAX

from services.admin_audit import InvalidAuditFilter
from services.invites import (
    InvitationsClosed, InvitationsNotInEffect, InviteBatchSaveError,
)
from services.admin_lifecycle import (
    Phase6InitializationConflict, Phase6InitializationSaveFailed,
    Phase6InitializationUnavailable,
    PhasePreparationFailed, PhaseReadinessBlocked,
    PhaseReadinessUnconfirmed, PhaseTransitionConflict,
    PhaseTransitionSaveFailed, PhaseTransitionUnavailable,
    ConversationClosed, PublicationFeaturedUnconfirmed, PublicationPhase6Missing,
    InvalidAdvancedPhaseSet,
    PublicationReadinessUnconfirmed, PublicationRouteRefused, PublicationUnavailable,
    ScheduleInPast, ScheduleUnavailable,
)
from services.admin_termination import (
    DeletionBlockedByVotes, DeletionOutcomeUnknown, DeletionUpstreamFailed,
    DeletionVerificationUnavailable,
)
from services.admin_statements import (
    LastFeaturedStatementProtected, StatementModerationUpstreamFailed,
    ModerationPolicySaveFailed, ModerationPolicyUpstreamFailed,
    ModerationPolicyVerificationUnavailable,
    SeedImportUpstreamFailed, SeedImportValidationFailed,
    SeedImportVerificationUnavailable, SeedStatementParentNotFound,
    SeedStatementUpstreamFailed, SeedStatementValidationFailed,
    StatementMetaFeatured, StatementMetaNeedsAcknowledgement, StatementMetaNotSeed,
    StatementMetaUpstreamFailed,
)
from services.admin_featured import (
    ArgumentNotInFeaturedWorkspace,
    FeaturedCommandOutcomeUnknown, FeaturedRoundSyncFailed,
    FeaturedSourceUnavailable, FeaturedStatementIsMeta, FeaturedStatementNotFound,
    LastFeaturedSelectionProtected,
)
from services.admin_dashboard import LISTINGS
from services.arguments_version import OrganizerReasonsPresent
from services.beta_features import BETA_FEATURES, BetaFeatureLocked
from services.admin_labels import DuplicateLabel, InvalidLabel, SharingUnconfirmed, StaleLabelSelection, all_labels
from services.admin_catalog import (
    ConversationCreationSaveFailed, ConversationCreationUpstreamFailed,
    ConversationSlugConflict, DUPLICATE_STATEMENT_CHOICES, DuplicateSeedStatementsUnavailable,
    GlobalAdminParticipantNotFound,
    GlobalAdminAlreadyConfigured, GlobalAdminConfiguredProtected, GlobalAdminSelfRevoke,
)
from services.round_configuration import IncompatibleConfiguration, valid_round
from services.consultation_setup import SETUP_FIELDS, valid_setup
from services.admin_settings import (
    AccessSettingsLocked, DemoSwitchForbidden, InvalidAccessSettings,
)
from services.eligibility_policies import EligibilityPolicyRefused
from services.reminder_test import ReminderTestRefused
from services.reminder_batch import BatchBusy
from services.reminder_staff_run import (
    REFUSALS as STAFF_REFUSALS, CountsChanged, NoRecipients, NotDue, ReminderExists, RemindersPaused, SendUnavailable,
    UnknownWiki,
)
from services.reminder_participant_run import DayNotAllowed, NotYet, QueuedReminderNotFound
from services.reminders import PARTICIPANT_QUEUE_TYPES, REMINDER_CHANNEL_CHOICES, STAFF_RUN_TYPES
from services.results_report import ReportPublished
from services.featured_correction import (CorrectionClosed, CorrectionDuplicate,
                                          CorrectionNoOriginal)
from services.text_rules import clean_text, fits
from services.admin_participants import NotACodeAccount
from services.vouchers import (
    AccessCodeSaveFailed, BATCH_MAX_CODES, LABEL_MAX_LENGTH, is_too_short,
)
from services.updates_download import UnknownFile

# One line of an imported list: a code, or a line of the console's own CSV (code,url).
_CODE_LINE_MAX_LENGTH = 2048
_LABEL_JOINERS = '\u200c\u200d'


# Why a staff reminder run was refused; in each case nothing was recorded or sent.
_STAFF_REFUSAL_TEXT = {
    ReminderExists: ('reminder_exists', 'This message was already recorded for today.'),
    RemindersPaused: ('reminders_paused', 'Reminders are paused.'),
    UnknownWiki: ('unknown_wiki', "The bot does not know this consultation's wiki."),
    NotDue: ('not_due', 'This message is not due for this consultation now.'),
    NoRecipients: ('no_recipients', 'No staff member joined and ticked a channel.'),
    BatchBusy: ('batch_busy', 'Another reminder run is in progress.'),
    SendUnavailable: ('send_unavailable', 'Sending is not set up on this server.'),
    CountsChanged: ('counts_changed', 'The number of recipients changed; confirm again.'),
}


def _valid_counts(counts) -> bool:
    """Recipients per channel, as the confirm step showed them."""
    return (isinstance(counts, dict) and set(counts) == set(REMINDER_CHANNELS)
            and all(type(n) is int and n >= 0 for n in counts.values()))


def register_admin_routes(
    bp: Blueprint,
    *,
    no_store: Callable,
    error_response: Callable,
    limiter,
    resolve_admin_catalog: Callable[[], dict],
    require_admin_labels: Callable,
    set_dashboard_listing: Callable[[int, str], dict],
    resolve_admin_home: Callable[[], dict],
    resolve_site_tasks: Callable[[], dict],
    create_admin_conversation: Callable[[dict], dict],
    grant_global_admin: Callable[[dict], dict],
    set_global_admin: Callable[[int, dict], dict],
    resolve_reminder_test: Callable[[], dict],
    send_reminder_test: Callable[[dict], dict],
    resolve_staff_reminder: Callable[[int], dict],
    run_staff_reminder: Callable[[int, dict], dict],
    send_staff_reminder: Callable[[int, dict], dict],
    resolve_participant_reminders: Callable[[int], dict],
    queue_participant_reminder: Callable[[int, dict], dict],
    run_participant_reminder: Callable[[int, int], dict],
    resolve_updates_download: Callable[[int], dict],
    make_updates_download: Callable,
    resolve_admin_participants: Callable[[int], dict],
    set_admin_participant_access: Callable[[int, int, dict], dict],
    resolve_admin_flags: Callable[[int], dict],
    resolve_admin_flag: Callable[[int, int, dict], dict],
    resolve_admin_invites: Callable[[int], dict],
    add_admin_invites: Callable[[int, dict], dict],
    remove_admin_invite: Callable[[int, int], dict],
    resolve_admin_access_code_batches: Callable[[int], dict],
    generate_admin_access_codes: Callable[[int, dict], dict],
    import_admin_access_codes: Callable[[int, dict], dict],
    withdraw_admin_access_code_batch: Callable[[int, int], dict],
    withdraw_admin_access_code: Callable[[int, dict], dict],
    withdraw_admin_participant_access: Callable[[int, int], dict],
    resolve_admin_roles: Callable[[int], dict],
    replace_admin_roles: Callable[[int, int, dict], dict],
    resolve_admin_lifecycle: Callable[[int], dict],
    resolve_admin_activity: Callable[[int], dict],
    resolve_admin_configuration: Callable[[int], dict],
    resolve_admin_audit: Callable[[int, str | None, str | None, str | None], dict],
    resolve_admin_settings: Callable[[int], dict],
    update_admin_settings: Callable[[int, dict], dict],
    resolve_admin_eligibility_policies: Callable[[], dict],
    update_admin_recommendation_tier: Callable[[int, dict], dict],
    update_admin_reminder_channels: Callable[[int, dict], dict],
    update_admin_new_statements_closed: Callable[[int, dict], dict],
    update_admin_beta_feature: Callable[[int, str, dict], dict],
    resolve_admin_termination: Callable[[int], dict],
    delete_admin_conversation: Callable[[int], dict],
    resolve_admin_statements: Callable[[int], dict],
    set_admin_statement_policy: Callable[[int, dict], dict],
    moderate_admin_statement: Callable[[int, int, dict], dict],
    add_admin_seed_statement: Callable[[int, dict], dict],
    set_admin_statement_meta: Callable[[int, int, dict], dict],
    import_admin_seed_statements: Callable[[int, dict], dict],
    resolve_admin_featured: Callable[[int], dict],
    select_admin_featured: Callable[[int, int, dict], dict],
    remove_admin_featured: Callable[[int, int], dict],
    correct_admin_statement_text: Callable[..., dict],
    set_admin_featured_argument: Callable[[int, int, dict], dict],
    add_admin_reason: Callable[[int, int, dict], tuple[dict, int]],
    delete_admin_featured_argument: Callable[[int, int], dict],
    advance_admin_phase: Callable[[int, dict], dict],
    initialize_admin_phase6: Callable[[int], dict],
    set_admin_pause: Callable[[int, dict], dict],
    set_admin_archive: Callable[[int, dict], dict],
    set_admin_schedule: Callable[[int, dict], dict],
    set_admin_phases: Callable[[int, dict], dict],
    publish_admin_report: Callable[[int, dict], dict],
    end_admin_participation: Callable[[int, dict], dict],
    resolve_admin_report_preview: Callable[[int, str | None, str | None, str | None], dict],
) -> None:
    """Register admin-only HTTP adapters on the shared API blueprint."""
    _no_store = no_store

    def _staff_refusal(exc):
        code, text = _STAFF_REFUSAL_TEXT[type(exc)]
        return error_response(code, text, 409)

    def _policy_refused(exc: EligibilityPolicyRefused):
        return error_response(
            'validation_failed', 'Check the highlighted settings.', 400,
            # The code is what the console shows, in the reader's language (#454).
            details={'fields': {exc.field: [exc.message]}, 'codes': {exc.field: exc.code}},
        )

    def _already_configured_site_admin():
        return error_response(
            'already_configured_site_admin',
            'This person is already a site admin through the server configuration.', 409,
        )

    def _valid_duplicate(value) -> bool:
        return (isinstance(value, dict)
                and set(value) == {'sourceId', 'seedStatements', 'roles'}
                and isinstance(value['sourceId'], int) and not isinstance(value['sourceId'], bool)
                and value['sourceId'] > 0
                and value['seedStatements'] in DUPLICATE_STATEMENT_CHOICES
                and isinstance(value['roles'], bool))

    @bp.get('/admin')
    def get_admin_catalog():
        return _no_store(jsonify({'data': resolve_admin_catalog()}))

    @bp.get('/admin/labels')
    def get_admin_labels():
        require_admin_labels()
        return _no_store(jsonify({'data': {'labels': all_labels()}}))

    def _label_change(command, status=200):
        # Check the role before reading the body or looking up any label or conversation.
        commands = require_admin_labels()
        try:
            label_id = command(commands)
        except InvalidLabel:
            return error_response('validation_failed', 'Check the label fields.', 400)
        except DuplicateLabel:
            return error_response('duplicate_label', 'That name is already in use.', 409)
        except StaleLabelSelection:
            return error_response('stale_labels', 'Labels changed. Refresh and retry.', 409)
        except SharingUnconfirmed:
            return error_response('confirm_sharing', 'Confirm sharing this label.', 409)
        return _no_store(jsonify({'data': {'labelId': label_id, 'catalog': resolve_admin_catalog()}})), status

    @bp.post('/admin/labels')
    def post_admin_label():
        return _label_change(lambda commands: commands.save(request.get_json(silent=True)), 201)

    @bp.put('/admin/labels/<int:label_id>')
    def put_admin_label(label_id: int):
        return _label_change(lambda commands: commands.save(request.get_json(silent=True), label_id))

    @bp.delete('/admin/labels/<int:label_id>')
    def delete_admin_label(label_id: int):
        return _label_change(lambda commands: commands.delete(label_id))

    @bp.put('/admin/conversations/<int:conversation_id>/labels')
    def put_admin_conversation_labels(conversation_id: int):
        return _label_change(lambda commands: commands.replace(
            conversation_id, request.get_json(silent=True)))

    @bp.put('/admin/conversations/<int:conversation_id>/listing')
    def put_dashboard_listing(conversation_id: int):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict) or set(body) != {'listing'}
                or body['listing'] not in LISTINGS):
            return error_response('validation_failed', 'Choose how to list this consultation.', 400)
        return _no_store(jsonify({'data': set_dashboard_listing(conversation_id, body['listing'])}))

    @bp.get('/admin/tasks')
    @limiter.limit('30 per minute')
    def get_site_tasks():
        return _no_store(jsonify({'data': resolve_site_tasks()}))

    @bp.get('/admin/home')
    def get_admin_home():
        return _no_store(jsonify({'data': resolve_admin_home()}))

    @bp.post('/admin/conversations')
    def post_admin_conversation():
        body = request.get_json(silent=True)
        required = {
            'slug', 'title', 'introMarkdown', 'outroMarkdown', 'accessPolicy',
            'phaseRoute', 'eligibilityEventId', 'eligibilityLabel', 'polisId',
        }
        # ``duplicate`` (#408) is optional: present, the new consultation copies a source.
        if (not isinstance(body, dict)
                or not {'homeWiki', 'homeLanguage'} <= set(body)
                or set(body) - SETUP_FIELDS - {'duplicate', 'round', 'approval'} != required
                or ('approval' in body and (
                    not isinstance(body['approval'], dict)
                    or set(body['approval']) != {'requestId', 'grantOrganizer'}
                    or type(body['approval']['requestId']) is not int
                    or body['approval']['requestId'] < 1
                    or type(body['approval']['grantOrganizer']) is not bool
                    or 'round' in body or 'duplicate' in body or body.get('accessPolicy') == 'demo'
                ))
                or ('round' in body and ('duplicate' in body or not valid_round(body['round'])
                                         or not SETUP_FIELDS <= set(body)))
                or not valid_setup(body)
                or ('duplicate' in body and not _valid_duplicate(body['duplicate']))
                or not isinstance(body.get('slug'), str)
                or not isinstance(body.get('title'), str)
                or not body['title'].strip() or len(body['title'].strip()) > 255
                or any(not isinstance(body.get(key), str) for key in (
                    'introMarkdown', 'outroMarkdown', 'phaseRoute',
                    'eligibilityEventId', 'eligibilityLabel',
                ))
                or len(body['eligibilityEventId']) > 80
                or len(body['eligibilityLabel']) > 255
                or body.get('accessPolicy') not in ('public', 'invite_only', 'demo')
                or (body.get('polisId') is not None
                    and not isinstance(body['polisId'], str))):
            return error_response(
                'validation_failed', 'Check the conversation fields.', 400,
            )
        try:
            data = create_admin_conversation(body)
        except ConversationSlugConflict:
            return error_response(
                'slug_conflict', 'That conversation slug is already in use.', 409,
            )
        except DuplicateSeedStatementsUnavailable:
            return error_response(
                'seed_statements_unavailable',
                'The statements of the consultation could not be read. Nothing was created.',
                503,
            )
        except ConversationCreationUpstreamFailed:
            return error_response(
                'upstream_unavailable',
                'The voting conversation could not be created.', 502,
            )
        except ConversationCreationSaveFailed as exc:
            return error_response(
                'command_outcome_unknown' if exc.outcome_unknown else 'save_failed',
                ('A voting conversation may have been created. Do not retry until a site admin checks it.'
                 if exc.outcome_unknown else 'The conversation could not be saved.'),
                409 if exc.outcome_unknown else 503,
            )
        return _no_store(jsonify({'data': data})), 201

    @bp.post('/admin/global-admin-grants')
    def post_global_admin_grant():
        body = request.get_json(silent=True)
        if (not isinstance(body, dict) or set(body) != {'username'}
                or not isinstance(body.get('username'), str)
                or not body['username'].strip()):
            return error_response(
                'validation_failed', 'Provide a Wikimedia username.', 400,
            )
        try:
            data = grant_global_admin(body)
        except GlobalAdminParticipantNotFound:
            return error_response(
                'participant_not_found',
                'That account must sign in once before it can be granted access.', 404,
            )
        except GlobalAdminAlreadyConfigured:
            return _already_configured_site_admin()
        return _no_store(jsonify({'data': data})), 201 if data['changed'] else 200

    @bp.put('/admin/global-admins/<int:participant_id>')
    def put_global_admin(participant_id: int):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict) or set(body) != {'granted'}
                or not isinstance(body.get('granted'), bool)):
            return error_response(
                'validation_failed', 'Use granted true or false.', 400,
            )
        try:
            data = set_global_admin(participant_id, body)
        except GlobalAdminParticipantNotFound:
            return error_response(
                'participant_not_found', 'That participant does not exist.', 404,
            )
        except GlobalAdminAlreadyConfigured:
            return _already_configured_site_admin()
        except GlobalAdminConfiguredProtected:
            return error_response(
                'configured_site_admin_protected',
                'This site admin is set in the server configuration and cannot be removed here.',
                409,
            )
        except GlobalAdminSelfRevoke:
            return error_response(
                'own_site_admin_protected',
                'You cannot remove your own site admin access.', 409,
            )
        return _no_store(jsonify({'data': data}))

    @bp.get('/admin/reminder-test')
    def get_reminder_test():
        return _no_store(jsonify({'data': resolve_reminder_test()}))

    @bp.post('/admin/reminder-test-sends')
    @limiter.limit('6 per minute')
    def post_reminder_test_send():
        body = request.get_json(silent=True)
        if (not isinstance(body, dict) or set(body) != {'wiki', 'channel', 'recipient'}
                or any(not isinstance(body.get(key), str) or not body[key].strip()
                       or len(body[key]) > 255 for key in body)):
            return error_response(
                'validation_failed', 'Choose a wiki, a channel and a test account.', 400,
            )
        try:
            data = send_reminder_test(body)
        except ReminderTestRefused as exc:
            return error_response(
                exc.code,
                'Only the configured test accounts, and the wikis and channels the bot knows, can be used.', 400,
            )
        return _no_store(jsonify({'data': data}))

    @bp.get('/admin/conversations/<int:conversation_id>/reminder-dry-run')
    def get_staff_reminder(conversation_id: int):
        return _no_store(jsonify({'data': resolve_staff_reminder(conversation_id)}))

    @bp.post('/admin/conversations/<int:conversation_id>/reminder-dry-runs')
    @limiter.limit('6 per minute')
    def post_staff_reminder(conversation_id: int):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict) or set(body) != {'reminderType'}
                or body['reminderType'] not in STAFF_RUN_TYPES):
            return error_response('validation_failed', 'Choose a message type.', 400)
        try:
            data = run_staff_reminder(conversation_id, body)
        except STAFF_REFUSALS as exc:
            return _staff_refusal(exc)
        return _no_store(jsonify({'data': data}))

    @bp.post('/admin/conversations/<int:conversation_id>/reminder-staff-sends')
    @limiter.limit('6 per minute')
    def post_staff_reminder_send(conversation_id: int):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict) or set(body) != {'reminderType', 'confirmedCounts'}
                or body['reminderType'] not in STAFF_RUN_TYPES
                or not _valid_counts(body['confirmedCounts'])):
            return error_response(
                'validation_failed', 'Choose a message type and confirm the counts.', 400)
        try:
            data = send_staff_reminder(conversation_id, body)
        except STAFF_REFUSALS as exc:
            return _staff_refusal(exc)
        return _no_store(jsonify({'data': data}))

    @bp.get('/admin/conversations/<int:conversation_id>/participant-reminders')
    def get_participant_reminders(conversation_id: int):
        return _no_store(jsonify({'data': resolve_participant_reminders(conversation_id)}))

    @bp.post('/admin/conversations/<int:conversation_id>/participant-reminders')
    @limiter.limit('6 per minute')
    def post_participant_reminder(conversation_id: int):
        body = request.get_json(silent=True)
        send_day = None
        if (isinstance(body, dict) and set(body) == {'reminderType', 'sendDay'}
                and isinstance(body['sendDay'], str) and len(body['sendDay']) == 10):
            try:
                send_day = date.fromisoformat(body['sendDay'])
            except ValueError:
                send_day = None
        if send_day is None or body['reminderType'] not in PARTICIPANT_QUEUE_TYPES:
            return error_response('validation_failed', 'Choose a message type and a day.', 400)
        try:
            data = queue_participant_reminder(
                conversation_id, {'reminderType': body['reminderType'], 'sendDay': send_day})
        except ReminderExists:
            return error_response(
                'reminder_exists', 'This message is already recorded for that day.', 409)
        except RemindersPaused:
            return error_response('reminders_paused', 'Reminders are paused.', 409)
        except UnknownWiki:
            return error_response(
                'unknown_wiki', "The bot does not know this consultation's wiki.", 409)
        except NotDue:
            return error_response(
                'not_due', 'This message is not due for this consultation now.', 409)
        except DayNotAllowed:
            return error_response(
                'day_not_allowed', 'Choose today or a day in the coming weeks (UTC).', 409)
        return _no_store(jsonify({'data': data}))

    @bp.post('/admin/conversations/<int:conversation_id>/participant-reminders'
             '/<int:reminder_id>/runs')
    @limiter.limit('6 per minute')
    def post_participant_reminder_run(conversation_id: int, reminder_id: int):
        try:
            data = run_participant_reminder(conversation_id, reminder_id)
        except QueuedReminderNotFound:
            return error_response('not_found', 'No such reminder on this consultation.', 404)
        except RemindersPaused:
            return error_response('reminders_paused', 'Reminders are paused.', 409)
        except NotYet:
            return error_response('not_yet', "This reminder's day has not come yet.", 409)
        except UnknownWiki:
            return error_response(
                'unknown_wiki', "The bot does not know this consultation's wiki.", 409)
        except BatchBusy:
            return error_response('batch_busy', 'Another reminder run is in progress.', 409)
        return _no_store(jsonify({'data': data}))

    @bp.get('/admin/conversations/<int:conversation_id>/updates-download')
    def get_updates_download(conversation_id: int):
        return _no_store(jsonify({'data': resolve_updates_download(conversation_id)}))

    # A POST, so the CSRF check applies: another site cannot make a site admin's browser
    # fetch the list or write the audit row. The body is not checked here, unlike the
    # other writes: `make_updates_download` refuses the caller first and reads it after.
    @bp.post('/admin/conversations/<int:conversation_id>/updates-downloads')
    @limiter.limit('6 per minute')
    def post_updates_download(conversation_id: int):
        body = request.get_json(silent=True)
        file = body.get('file') if isinstance(body, dict) and set(body) == {'file'} else None
        try:
            download = make_updates_download(
                conversation_id, file if isinstance(file, str) else None)
        except UnknownFile:
            return error_response('validation_failed', 'Choose a file.', 400)
        response = Response(download.body, mimetype=download.mimetype)
        response.headers['Content-Disposition'] = (
            f'attachment; filename="{download.filename}"')
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return _no_store(response)

    @bp.get('/admin/conversations/<int:conversation_id>/participants')
    def get_admin_conversation_participants(conversation_id: int):
        return _no_store(jsonify({
            'data': resolve_admin_participants(conversation_id),
        }))

    @bp.put('/admin/conversations/<int:conversation_id>/participants/<int:participant_id>/access')
    def put_admin_participant_access(conversation_id: int, participant_id: int):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict)
                or set(body) - {'banned', 'summary'}
                or not isinstance(body.get('banned'), bool)
                or ('summary' in body and body['summary'] is not None
                    and not isinstance(body['summary'], str))):
            return error_response(
                'validation_failed', 'Check the participant access state.', 400,
                details={'fields': {
                    'banned': ['Use true or false.'],
                    'summary': ['Use text or null.'],
                }},
            )
        return _no_store(jsonify({
            'data': set_admin_participant_access(
                conversation_id, participant_id, body,
            ),
        }))

    @bp.get('/admin/conversations/<int:conversation_id>/flags')
    def get_admin_conversation_flags(conversation_id: int):
        return _no_store(jsonify({
            'data': resolve_admin_flags(conversation_id),
        }))

    @bp.put('/admin/conversations/<int:conversation_id>/flags/<int:flag_id>/resolution')
    def put_admin_flag_resolution(conversation_id: int, flag_id: int):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict)
                or set(body) - {'resolved', 'note'}
                or body.get('resolved') is not True
                or ('note' in body and body['note'] is not None
                    and not isinstance(body['note'], str))):
            return error_response(
                'validation_failed', 'Confirm this flag is resolved.', 400,
                details={'fields': {
                    'resolved': ['Set resolved to true.'],
                    'note': ['Use text or null.'],
                }},
            )
        return _no_store(jsonify({
            'data': resolve_admin_flag(conversation_id, flag_id, body),
        }))

    @bp.get('/admin/conversations/<int:conversation_id>/invitations')
    def get_admin_conversation_invites(conversation_id: int):
        return _no_store(jsonify({
            'data': resolve_admin_invites(conversation_id),
        }))

    @bp.put('/admin/conversations/<int:conversation_id>/invitations')
    def put_admin_conversation_invites(conversation_id: int):
        body = request.get_json(silent=True)
        usernames = body.get('usernames') if isinstance(body, dict) else None
        if (not isinstance(body, dict) or set(body) != {'usernames'}
                or not isinstance(usernames, list) or not usernames
                or any(not isinstance(value, str) or not value.strip()
                       or len(value.strip()) > 255 for value in usernames)):
            return error_response(
                'validation_failed', 'Provide one or more Wikimedia usernames.', 400,
                details={'fields': {'usernames': [
                    'Use a non-empty list of usernames up to 255 characters each.',
                ]}},
            )
        try:
            data = add_admin_invites(conversation_id, body)
        except InviteBatchSaveError:
            return error_response(
                'save_failed', 'The invitations could not be saved safely.', 503,
            )
        except InvitationsNotInEffect:
            # Says only what the access setting is not; nothing about the list (B5-6).
            return error_response(
                'invitations_not_in_effect',
                'Invitations can be added only under invite-only or wiki-based access.',
                409,
            )
        except InvitationsClosed:
            # The join refusal's code: an invitee added now could never join (Q135).
            return error_response(
                'join_closed',
                'Joining has closed: there are no more rounds to take part in.', 409,
            )
        return _no_store(jsonify({'data': data}))

    @bp.delete('/admin/conversations/<int:conversation_id>/invitations/<int:invite_id>')
    def delete_admin_conversation_invite(conversation_id: int, invite_id: int):
        return _no_store(jsonify({
            'data': remove_admin_invite(conversation_id, invite_id),
        }))

    @bp.get('/admin/conversations/<int:conversation_id>/access-code-batches')
    def get_admin_conversation_access_code_batches(conversation_id: int):
        return _no_store(jsonify({
            'data': resolve_admin_access_code_batches(conversation_id),
        }))

    def _valid_batch_label(body) -> bool:
        label = body.get('label')
        if not isinstance(label, str):
            return False
        label = label.strip()
        # The label is shown in a confirmation dialog and as the printed heading: no
        # control characters (line breaks, NUL) and no format characters (direction
        # overrides, invisible marks). The two joiners stay: scripts such as Persian
        # need the zero-width non-joiner inside ordinary words.
        return (bool(label) and len(label) <= LABEL_MAX_LENGTH
                and not any(unicodedata.category(char) in ('Cc', 'Cf')
                            and char not in _LABEL_JOINERS for char in label))

    @bp.post('/admin/conversations/<int:conversation_id>/access-code-batches')
    @limiter.limit('5 per minute')
    def post_admin_access_code_batch(conversation_id: int):
        body = request.get_json(silent=True)
        count = body.get('count') if isinstance(body, dict) else None
        if (not isinstance(body, dict) or set(body) != {'label', 'count'}
                or not _valid_batch_label(body)
                or not isinstance(count, int) or isinstance(count, bool)
                or not 1 <= count <= BATCH_MAX_CODES):
            return error_response(
                'validation_failed', 'Provide a label and a number of codes.', 400,
                details={'fields': {
                    'label': ['Use a label of 1 to 255 characters.'],
                    'count': [f'Use a whole number from 1 to {BATCH_MAX_CODES}.'],
                }},
            )
        try:
            data = generate_admin_access_codes(conversation_id, body)
        except AccessCodeSaveFailed:
            return error_response(
                'save_failed', 'The codes could not be saved; none were made.', 503,
            )
        # The only answer that ever holds these codes: never stored by a browser or proxy.
        return _no_store(jsonify({'data': data})), 201

    # A refusal of these routes never repeats what was sent: the body holds codes.
    @bp.post('/admin/conversations/<int:conversation_id>/access-code-imports')
    @limiter.limit('5 per minute')
    def post_admin_access_code_import(conversation_id: int):
        body = request.get_json(silent=True)
        codes = body.get('codes') if isinstance(body, dict) else None
        if (not isinstance(body, dict) or set(body) != {'label', 'codes'}
                or not _valid_batch_label(body)
                or not isinstance(codes, list) or not codes
                or len(codes) > BATCH_MAX_CODES
                or any(not isinstance(line, str)
                       or len(line) > _CODE_LINE_MAX_LENGTH
                       for line in codes)):
            return error_response(
                'validation_failed', 'Provide a label and a list of codes.', 400,
                details={'fields': {
                    'label': ['Use a label of 1 to 255 characters.'],
                    'codes': ['Use a non-empty list of lines, one code per line.'],
                }},
            )
        try:
            data = import_admin_access_codes(conversation_id, body)
        except AccessCodeSaveFailed:
            return error_response(
                'save_failed', 'The codes could not be saved; nothing was imported.', 503,
            )
        return _no_store(jsonify({'data': data}))

    @bp.post('/admin/conversations/<int:conversation_id>'
             '/access-code-batches/<int:batch_id>/withdrawal')
    @limiter.limit('10 per minute')
    def post_admin_access_code_batch_withdrawal(conversation_id: int, batch_id: int):
        return _no_store(jsonify({
            'data': withdraw_admin_access_code_batch(conversation_id, batch_id),
        }))

    @bp.post('/admin/conversations/<int:conversation_id>/access-code-withdrawals')
    @limiter.limit('10 per minute')
    def post_admin_access_code_withdrawal(conversation_id: int):
        body = request.get_json(silent=True)
        code = body.get('code') if isinstance(body, dict) else None
        # Refused only for what cannot be a code at all (nothing, or shorter than any
        # code). Everything else gets the one answer, whether or not such a code exists.
        if (not isinstance(body, dict) or set(body) != {'code'}
                or not isinstance(code, str) or len(code) > _CODE_LINE_MAX_LENGTH
                or is_too_short(code)):
            return error_response(
                'validation_failed', 'Provide the code to withdraw.', 400,
                details={'fields': {'code': ['Type the whole access code.']}},
            )
        return _no_store(jsonify({
            'data': withdraw_admin_access_code(conversation_id, body),
        }))

    @bp.post('/admin/conversations/<int:conversation_id>'
             '/participants/<int:participant_id>/access-withdrawal')
    @limiter.limit('30 per minute')
    def post_admin_participant_access_withdrawal(conversation_id: int, participant_id: int):
        try:
            data = withdraw_admin_participant_access(conversation_id, participant_id)
        except NotACodeAccount:
            return error_response(
                'not_a_code_account',
                'This participant did not join with an access code.', 409,
            )
        return _no_store(jsonify({'data': data}))

    @bp.get('/admin/conversations/<int:conversation_id>/roles')
    def get_admin_conversation_roles(conversation_id: int):
        return _no_store(jsonify({
            'data': resolve_admin_roles(conversation_id),
        }))

    @bp.get('/admin/conversations/<int:conversation_id>/audit')
    @limiter.limit('60 per minute')
    def get_admin_audit(conversation_id: int):
        try:
            data = resolve_admin_audit(
                conversation_id, request.args.get('category'), request.args.get('actor'),
                request.args.get('page'),
            )
        except InvalidAuditFilter:
            return error_response('invalid_filter', 'Invalid log filter or page.', 400)
        return _no_store(jsonify({'data': data}))

    @bp.get('/admin/conversations/<int:conversation_id>/activity')
    @limiter.limit('60 per minute')
    def get_admin_activity(conversation_id: int):
        return _no_store(jsonify({'data': resolve_admin_activity(conversation_id)}))

    @bp.get('/admin/conversations/<int:conversation_id>')
    def get_admin_conversation_lifecycle(conversation_id: int):
        return _no_store(jsonify({
            'data': resolve_admin_lifecycle(conversation_id),
        }))

    @bp.get('/admin/conversations/<int:conversation_id>/report-preview')
    @limiter.limit('60 per minute')
    def get_admin_conversation_report_preview(conversation_id: int):
        try:
            data = resolve_admin_report_preview(
                conversation_id, request.args.get('route'), request.args.get('mode'),
                request.args.get('view'),
            )
        except ReportPublished as exc:
            # The published report replaces the preview; the console page goes there.
            return error_response(
                'conversation_closed', 'The report is already published.', 409,
                details={'report': exc.report_link},
            )
        return _no_store(jsonify({'data': data}))

    @bp.get('/admin/conversations/<int:conversation_id>/configuration')
    def get_admin_configuration(conversation_id: int):
        try:
            data = resolve_admin_configuration(conversation_id)
        except IncompatibleConfiguration:
            return error_response(
                'incompatible_configuration',
                'The saved setup exceeds the limits of the portable format.', 422,
            )
        except DuplicateSeedStatementsUnavailable:
            return error_response(
                'seed_statements_unavailable',
                'The seed statements could not be verified.', 503,
            )
        return _no_store(jsonify({'data': data}))

    @bp.get('/admin/conversations/<int:conversation_id>/settings')
    def get_admin_conversation_settings(conversation_id: int):
        return _no_store(jsonify({
            'data': resolve_admin_settings(conversation_id),
        }))

    @bp.put('/admin/conversations/<int:conversation_id>/settings')
    def put_admin_conversation_settings(conversation_id: int):
        body = request.get_json(silent=True)
        legacy_expected = {
            'title', 'introMarkdown', 'outroMarkdown', 'accessPolicy',
            'eligibilityEventId', 'eligibilityLabel', 'recommendationTier',
        }
        access_expected = legacy_expected | {
            'gated', 'gatingType', 'announce', 'information',
            'resultsShared', 'showUsernames', 'accessRequestText',
        }
        access_without_legacy_alias = access_expected - {'accessPolicy'}
        fields = {}
        # ``shortTitle`` (#688) is optional, so a client from before it is not refused.
        if (not isinstance(body, dict)
                or not valid_setup(body)
                or set(body) - SETUP_FIELDS - {'shortTitle'} not in (
                    legacy_expected, access_expected, access_without_legacy_alias,
                )):
            return error_response(
                'validation_failed', 'Provide the complete settings representation.',
                400,
            )
        if (not isinstance(body['title'], str) or not body['title'].strip()
                or len(body['title'].strip()) > 255):
            fields['title'] = ['Write a title up to 255 characters.']
        if 'shortTitle' in body and (not isinstance(body['shortTitle'], str)
                                     or len(body['shortTitle'].strip()) > SHORT_TITLE_MAX):
            fields['shortTitle'] = [f'Write at most {SHORT_TITLE_MAX} characters.']
        for key in ('introMarkdown', 'outroMarkdown', 'eligibilityEventId', 'eligibilityLabel'):
            if not isinstance(body[key], str):
                fields[key] = ['Use text.']
        if isinstance(body['eligibilityEventId'], str) and len(body['eligibilityEventId']) > 80:
            fields['eligibilityEventId'] = ['Use at most 80 characters.']
        if isinstance(body['eligibilityLabel'], str) and len(body['eligibilityLabel']) > 255:
            fields['eligibilityLabel'] = ['Use at most 255 characters.']
        access_policy = body.get('accessPolicy')
        if access_policy is not None and access_policy not in {
            'public', 'invite_only', 'demo',
        }:
            fields['accessPolicy'] = ['Choose public, invite_only, or demo.']
        if 'gated' in body and not isinstance(body['gated'], bool):
            fields['gated'] = ['Use true or false.']
        if 'gatingType' in body and body['gatingType'] not in {
            None, 'invite_only', 'voucher', 'wiki_based',
        }:
            fields['gatingType'] = ['Choose invite_only, voucher, or wiki_based.']
        for key in ('announce', 'information', 'resultsShared', 'showUsernames'):
            if key in body and not isinstance(body[key], bool):
                fields[key] = ['Use true or false.']
        if ('accessRequestText' in body
                and body['accessRequestText'] is not None
                and not isinstance(body['accessRequestText'], str)):
            fields['accessRequestText'] = ['Use text or null.']
        if body['recommendationTier'] not in {'simple', 'medium', 'complex'}:
            fields['recommendationTier'] = ['Choose a supported scope tier.']
        if fields:
            return error_response(
                'validation_failed', 'Check the highlighted settings.', 400,
                details={'fields': fields},
            )
        if access_policy is None:
            # Resolved against the stored conversation (see the settings update in
            # app.py), so omitting the legacy alias never moves an item out of demo.
            body = {**body, 'accessPolicy': None}
        try:
            data = update_admin_settings(conversation_id, body)
        except AccessSettingsLocked as exc:
            return error_response(
                'access_settings_locked',
                'A consultation cannot move into or out of the Practice Environment after its round '
                'has started.',
                409,
                details={'field': exc.field},
            )
        except InvalidAccessSettings as exc:
            return error_response(
                'validation_failed', str(exc), 400,
            )
        except EligibilityPolicyRefused as exc:
            return _policy_refused(exc)
        except DemoSwitchForbidden:
            return error_response(
                'forbidden',
                'Only a site admin can switch a consultation to or from demo.',
                403,
            )
        return _no_store(jsonify({'data': data}))

    @bp.get('/admin/eligibility-policies')
    def get_admin_eligibility_policies():
        return _no_store(jsonify({'data': resolve_admin_eligibility_policies()}))

    @bp.put('/admin/conversations/<int:conversation_id>/recommendation-tier')
    def put_admin_conversation_recommendation_tier(conversation_id: int):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict) or set(body) != {'tier'}
                or body['tier'] not in {'simple', 'medium', 'complex'}):
            return error_response(
                'validation_failed', 'Choose a supported scope tier.', 400,
                details={'fields': {'tier': ['Choose simple, medium, or complex.']}},
            )
        return _no_store(jsonify({
            'data': update_admin_recommendation_tier(conversation_id, body),
        }))

    @bp.put('/admin/conversations/<int:conversation_id>/reminder-channels')
    def put_admin_conversation_reminder_channels(conversation_id: int):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict) or set(body) != {'channels'}
                or body['channels'] not in REMINDER_CHANNEL_CHOICES):
            return error_response(
                'validation_failed', 'Choose email, talk, or both.', 400,
                details={'fields': {'channels': ['Choose email, talk, or both.']}},
            )
        return _no_store(jsonify({
            'data': update_admin_reminder_channels(conversation_id, body),
        }))

    @bp.put('/admin/conversations/<int:conversation_id>/new-statements')
    def put_admin_conversation_new_statements(conversation_id: int):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict) or set(body) != {'closed'}
                or not isinstance(body['closed'], bool)):
            return error_response(
                'validation_failed', 'Send closed as true or false.', 400,
                details={'fields': {'closed': ['Send closed as true or false.']}},
            )
        return _no_store(jsonify({
            'data': update_admin_new_statements_closed(conversation_id, body),
        }))

    @bp.put('/admin/conversations/<int:conversation_id>/beta-features/<feature>')
    def put_admin_conversation_beta_feature(conversation_id: int, feature: str):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict) or set(body) != {'enabled'}
                or not isinstance(body['enabled'], bool) or feature not in BETA_FEATURES):
            return error_response(
                'validation_failed', 'Name a beta feature and send enabled as true or false.', 400,
            )
        try:
            data = update_admin_beta_feature(conversation_id, feature, body)
        except BetaFeatureLocked:
            return error_response(
                'beta_feature_locked', 'This beta feature can no longer change.', 409,
            )
        except OrganizerReasonsPresent:
            return error_response(
                'organizer_reasons_present',
                "Delete the organizers' reasons before switching the beta off.", 409,
            )
        return _no_store(jsonify({'data': data}))

    @bp.get('/admin/conversations/<int:conversation_id>/termination')
    def get_admin_conversation_termination(conversation_id: int):
        return _no_store(jsonify({
            'data': resolve_admin_termination(conversation_id),
        }))

    @bp.delete('/admin/conversations/<int:conversation_id>')
    def delete_admin_conversation_route(conversation_id: int):
        try:
            data = delete_admin_conversation(conversation_id)
        except DeletionVerificationUnavailable:
            return error_response(
                'deletion_verification_unavailable',
                'Voting data could not be verified; nothing was deleted.', 503,
            )
        except DeletionBlockedByVotes as exc:
            return error_response(
                'deletion_blocked_by_votes',
                'A conversation with votes must be retained or archived.', 409,
                details={'validVoteCount': exc.count},
            )
        except DeletionUpstreamFailed:
            return error_response(
                'upstream_unavailable',
                'The voting service could not be hidden; nothing was deleted.', 502,
            )
        except DeletionOutcomeUnknown:
            return error_response(
                'command_outcome_unknown',
                'The voting service was hidden, but local deletion failed. Do not retry.',
                409,
            )
        return _no_store(jsonify({'data': data}))

    @bp.get('/admin/conversations/<int:conversation_id>/statements')
    def get_admin_conversation_statements(conversation_id: int):
        return _no_store(jsonify({
            'data': resolve_admin_statements(conversation_id),
        }))

    @bp.put('/admin/conversations/<int:conversation_id>/statement-moderation-policy')
    def put_admin_statement_moderation_policy(conversation_id: int):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict) or set(body) != {'mode'}
                or body['mode'] not in {'moderate', 'auto_approve'}):
            return error_response(
                'validation_failed', 'Choose moderate or auto_approve.', 400,
            )
        try:
            data = set_admin_statement_policy(conversation_id, body)
        except ModerationPolicyVerificationUnavailable:
            return error_response(
                'verification_unavailable',
                'The current moderation state could not be verified; nothing was changed.', 503,
            )
        except ModerationPolicyUpstreamFailed:
            return error_response(
                'upstream_unavailable',
                'The moderation baseline could not be reconciled safely.', 502,
            )
        except ModerationPolicySaveFailed as exc:
            return error_response(
                'command_outcome_unknown' if exc.outcome_unknown else 'save_failed',
                ('The voting service may have changed. Do not retry until a site admin checks it.'
                 if exc.outcome_unknown else 'The moderation policy could not be saved.'),
                409 if exc.outcome_unknown else 503,
            )
        return _no_store(jsonify({'data': data}))

    @bp.put('/admin/conversations/<int:conversation_id>/statements/<int:statement_id>/moderation')
    def put_admin_statement_moderation(conversation_id: int, statement_id: int):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict) or set(body) != {'status'}
                or body['status'] not in {'approved', 'pending', 'hidden'}):
            return error_response(
                'validation_failed',
                'Choose approved, pending, or hidden.', 400,
            )
        try:
            data = moderate_admin_statement(conversation_id, statement_id, body)
        except LastFeaturedStatementProtected:
            return error_response(
                'last_featured_statement_protected',
                'Keep one featured statement while argument mapping is active.', 409,
            )
        except StatementModerationUpstreamFailed:
            return error_response(
                'upstream_unavailable',
                'Statement moderation is temporarily unavailable.', 502,
            )
        return _no_store(jsonify({'data': data}))

    @bp.post('/admin/conversations/<int:conversation_id>/statement-imports')
    @limiter.limit('10 per minute')
    def post_admin_statement_import(conversation_id: int):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict) or not {'statements'} <= set(body) <= {'statements', 'review'}
                or not isinstance(body.get('review', False), bool)
                or not isinstance(body['statements'], list)):
            return error_response(
                'validation_failed', 'Provide a statements array.', 400,
            )
        try:
            data = import_admin_seed_statements(conversation_id, body)
        except SeedImportValidationFailed as exc:
            return error_response('validation_failed', exc.message, 400)
        except SeedImportVerificationUnavailable:
            return error_response(
                'verification_unavailable',
                'Existing statements could not be verified; nothing was imported.',
                503,
            )
        except SeedImportUpstreamFailed as exc:
            return error_response('upstream_unavailable', exc.message, 502)
        return _no_store(jsonify({'data': data}))

    @bp.post('/admin/conversations/<int:conversation_id>/statements')
    @limiter.limit('30 per minute')
    def post_admin_seed_statement(conversation_id: int):
        body = request.get_json(silent=True)
        # isMeta is optional, so a page loaded before this release can still add seeds.
        if (not isinstance(body, dict)
                or not {'text', 'derivedFromId'} <= set(body) <= {'text', 'derivedFromId', 'isMeta', 'review'}
                or not isinstance(body.get('review', False), bool)
                or not isinstance(body.get('isMeta', False), bool)
                or not isinstance(body['text'], str)
                or (body['derivedFromId'] is not None
                    and (not isinstance(body['derivedFromId'], int)
                         or isinstance(body['derivedFromId'], bool)
                         or body['derivedFromId'] < 0))):
            return error_response(
                'validation_failed',
                'Provide statement text and an optional statement ID it corrects.', 400,
            )
        try:
            data = add_admin_seed_statement(conversation_id, body)
        except SeedStatementValidationFailed as exc:
            return error_response(
                'validation_failed', str(exc) or 'Provide 1 to 280 characters.', 400,
            )
        except SeedStatementParentNotFound as exc:
            return error_response(
                'derived_statement_not_found',
                f'Statement #{exc.statement_id} was not found in this conversation.', 404,
            )
        except SeedStatementUpstreamFailed as exc:
            return error_response('upstream_unavailable', exc.message, 502)
        return _no_store(jsonify({'data': data})), 200 if 'advice' in data else 201

    @bp.put('/admin/conversations/<int:conversation_id>/statements/<int:statement_id>/meta')
    def put_admin_statement_meta(conversation_id: int, statement_id: int):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict)
                or not {'meta'} <= set(body) <= {'meta', 'acknowledgeResponses'}
                or not isinstance(body['meta'], bool)
                or not isinstance(body.get('acknowledgeResponses', False), bool)):
            return error_response(
                'validation_failed',
                'Provide meta (true or false) and, optionally, acknowledgeResponses.', 400,
            )
        try:
            data = set_admin_statement_meta(conversation_id, statement_id, body)
        except StatementMetaNotSeed:
            return error_response(
                'meta_not_seed', 'Only seed statements can be meta statements.', 409,
            )
        except StatementMetaFeatured:
            return error_response(
                'meta_featured', 'A featured statement cannot be a meta statement.', 409,
            )
        except StatementMetaNeedsAcknowledgement:
            return error_response(
                'meta_has_responses',
                'This statement already has responses; confirm the change.', 409,
            )
        except StatementMetaUpstreamFailed:
            return error_response(
                'upstream_unavailable',
                'The meta mark could not be changed; nothing was changed.', 502,
            )
        return _no_store(jsonify({'data': data}))

    @bp.get('/admin/conversations/<int:conversation_id>/featured-statements')
    def get_admin_featured_statements(conversation_id: int):
        return _no_store(jsonify({
            'data': resolve_admin_featured(conversation_id),
        }))

    @bp.put('/admin/conversations/<int:conversation_id>/featured-statements/<int:statement_id>')
    def put_admin_featured_statement(conversation_id: int, statement_id: int):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict) or set(body) != {'source'}
                or body['source'] not in {'system', 'manual'}):
            return error_response(
                'validation_failed', 'Choose the system or manual source.', 400,
            )
        try:
            data = select_admin_featured(conversation_id, statement_id, body)
        except FeaturedSourceUnavailable:
            return error_response(
                'verification_unavailable',
                'The statement could not be verified; nothing was selected.', 503,
            )
        except FeaturedStatementNotFound:
            return error_response(
                'statement_not_found',
                'That statement does not belong to this conversation.', 404,
            )
        except FeaturedStatementIsMeta:
            return error_response(
                'meta_not_featurable', 'A meta statement cannot be featured.', 409,
            )
        except FeaturedRoundSyncFailed as exc:
            return error_response('round_sync_failed', exc.message, 502)
        except FeaturedCommandOutcomeUnknown:
            return error_response(
                'command_outcome_unknown',
                'The informed-voting round changed, but the local save failed. Do not retry.',
                409,
            )
        return _no_store(jsonify({'data': data}))

    @bp.delete('/admin/conversations/<int:conversation_id>/featured-selections/<int:featured_id>')
    def delete_admin_featured_selection(conversation_id: int, featured_id: int):
        try:
            data = remove_admin_featured(conversation_id, featured_id)
        except LastFeaturedSelectionProtected:
            return error_response(
                'last_featured_statement_protected',
                'Keep one featured statement while argument mapping is active.', 409,
            )
        except FeaturedRoundSyncFailed as exc:
            return error_response('round_sync_failed', exc.message, 502)
        except FeaturedCommandOutcomeUnknown:
            return error_response(
                'command_outcome_unknown',
                'The informed-voting round changed, but the local save failed. Do not retry.',
                409,
            )
        return _no_store(jsonify({'data': data}))

    @bp.put('/admin/conversations/<int:conversation_id>/featured-selections/<int:featured_id>/text')
    @bp.put('/admin/conversations/<int:conversation_id>/statements/<int:statement_id>/text')
    def put_admin_statement_text(conversation_id: int, featured_id: int | None = None,
                                 statement_id: int | None = None):
        # Both routes correct only an approved statement in this consultation (#757).
        body = request.get_json(silent=True)
        text = clean_text(body['text']) if (
            isinstance(body, dict) and set(body) == {'text'} and isinstance(body['text'], str)
        ) else None
        if text is None or not fits(text):
            return error_response(
                'validation_failed', 'Statement text must contain 1 to 280 characters.', 400,
            )
        try:
            data = correct_admin_statement_text(
                conversation_id, text, statement_id=statement_id, featured_id=featured_id,
            )
        except CorrectionClosed as exc:
            return error_response(
                'correction_closed',
                'Only approved statements can be corrected.', 409, details={'reason': exc.reason},
            )
        except CorrectionDuplicate:
            return error_response(
                'duplicate_statement',
                'Another statement already has this text.', 409,
            )
        except CorrectionNoOriginal:
            return error_response(
                'verification_unavailable',
                'The original statement could not be read; nothing was corrected.', 503,
            )
        return _no_store(jsonify({'data': data}))

    @bp.post('/admin/conversations/<int:conversation_id>/featured-selections/<int:featured_id>/reasons')
    def post_admin_reason(conversation_id: int, featured_id: int):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict) or set(body) != {'side', 'body'}
                or body['side'] not in ('pro', 'con')
                or not isinstance(body['body'], str) or not fits(clean_text(body['body']))):
            return error_response(
                'validation_failed', 'Check the side and the text of the reason.', 400,
            )
        data, status = add_admin_reason(conversation_id, featured_id, body)
        return _no_store(jsonify({'data': data})), status

    @bp.put('/admin/conversations/<int:conversation_id>/featured-arguments/<int:argument_id>')
    def put_admin_featured_argument(conversation_id: int, argument_id: int):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict) or set(body) - {'hidden', 'duplicateOf'}
                or not isinstance(body.get('hidden'), bool)):
            return error_response(
                'validation_failed', 'Provide the desired hidden state.', 400,
            )
        if 'duplicateOf' in body and not (
            body['hidden'] and type(body['duplicateOf']) is int
            and 0 < body['duplicateOf'] <= 2**31 - 1 and body['duplicateOf'] != argument_id
        ):
            return error_response(
                'validation_failed', 'A duplicate must name another argument to keep.', 400,
            )
        try:
            data = set_admin_featured_argument(
                conversation_id, argument_id, body,
            )
        except ArgumentNotInFeaturedWorkspace:
            return error_response(
                'argument_not_found',
                'That argument does not belong to this conversation.', 404,
            )
        return _no_store(jsonify({'data': data}))

    @bp.delete('/admin/conversations/<int:conversation_id>/featured-arguments/<int:argument_id>')
    def delete_admin_featured_argument_route(
        conversation_id: int, argument_id: int,
    ):
        try:
            data = delete_admin_featured_argument(conversation_id, argument_id)
        except ArgumentNotInFeaturedWorkspace:
            return error_response(
                'argument_not_found',
                'That argument does not belong to this conversation.', 404,
            )
        return _no_store(jsonify({'data': data}))

    @bp.put('/admin/conversations/<int:conversation_id>/phase')
    @limiter.limit('3 per minute')
    def put_admin_conversation_phase(conversation_id: int):
        body = request.get_json(silent=True)
        confirmed = body.get('confirmedPreconditionIds') if isinstance(body, dict) else None
        # ``sourcePhase`` (#346): the phase the page showed. Optional, so a tab opened
        # before the deploy keeps working as before (BC-1).
        if (not isinstance(body, dict)
                or set(body) - {'sourcePhase'} != {'confirmedPreconditionIds'}
                or ('sourcePhase' in body
                    and (not isinstance(body['sourcePhase'], str) or not body['sourcePhase']))
                or not isinstance(confirmed, list)
                or any(not isinstance(value, str) or not value for value in confirmed)
                or len(set(confirmed)) != len(confirmed)):
            return error_response(
                'validation_failed', 'Confirm the transition readiness checks.', 400,
            )
        try:
            data = advance_admin_phase(conversation_id, body)
        except PhaseTransitionUnavailable as exc:
            return error_response(
                'nonlinear_phase_state' if exc.nonlinear else 'final_phase',
                'The conversation does not have a guided next phase.', 409,
            )
        except PhaseReadinessUnconfirmed as exc:
            return error_response(
                'readiness_unconfirmed', 'Confirm every readiness check.', 409,
                details={'preconditionIds': exc.ids},
            )
        except PhaseReadinessBlocked as exc:
            return error_response(
                'readiness_blocked', 'A machine-checked condition is not met.', 409,
                details={'preconditionIds': exc.ids},
            )
        except PhasePreparationFailed:
            return error_response(
                'phase_preparation_failed',
                'The next phase could not be prepared safely.', 502,
            )
        except PhaseTransitionConflict:
            return error_response(
                'transition_conflict',
                'The conversation changed concurrently. Reload before retrying.', 409,
            )
        except PhaseTransitionSaveFailed as exc:
            return error_response(
                'command_outcome_unknown' if exc.outcome_unknown else 'save_failed',
                ('A linked voting round may have been created. Do not retry until a site admin checks it.'
                 if exc.outcome_unknown else 'The phase change could not be saved.'),
                409 if exc.outcome_unknown else 503,
            )
        return _no_store(jsonify({'data': data}))

    @bp.put('/admin/conversations/<int:conversation_id>/phases')
    def put_admin_conversation_phases(conversation_id: int):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict)
                or not {'activeKeys'} <= set(body) <= {'activeKeys', 'sourceActiveKeys'}
                or any(not isinstance(keys, list)
                       or any(not isinstance(value, str) or not value for value in keys)
                       or len(set(keys)) != len(keys) for keys in body.values())):
            return error_response(
                'validation_failed', 'Provide a unique phase-key set.', 400,
            )
        try:
            data = set_admin_phases(conversation_id, body)
        except InvalidAdvancedPhaseSet as exc:
            return error_response(
                'phase_not_in_route',
                'One or more phases are not part of this conversation route.', 400,
                details={'phaseKeys': exc.args[0]},
            )
        except PhaseTransitionConflict:
            return error_response('transition_conflict', 'The conversation changed concurrently. Reload before retrying.', 409)
        return _no_store(jsonify({'data': data}))

    @bp.post('/admin/conversations/<int:conversation_id>/phase6-initialization')
    @limiter.limit('3 per minute')
    def create_admin_phase6_initialization(conversation_id: int):
        try:
            data = initialize_admin_phase6(conversation_id)
        except Phase6InitializationUnavailable as exc:
            messages = {
                'inactive': ('conversation_inactive', 'A closed or paused conversation cannot initialize informed voting.'),
                'phase_disabled': ('phase_disabled', 'Enable informed voting before initializing its voting round.'),
                'already_initialized': ('already_initialized', 'The informed-voting round is already initialized.'),
            }
            code, message = messages[exc.reason]
            return error_response(code, message, 409)
        except PhasePreparationFailed:
            return error_response(
                'phase_preparation_failed',
                'The informed-voting round could not be prepared safely.', 502,
            )
        except Phase6InitializationConflict:
            return error_response(
                'initialization_conflict',
                'The round was initialized concurrently. Reload before retrying.', 409,
            )
        except Phase6InitializationSaveFailed:
            return error_response(
                'command_outcome_unknown',
                'A linked voting round may have been created. Do not retry until a site admin checks it.',
                409,
            )
        return _no_store(jsonify({'data': data})), 201

    @bp.put('/admin/conversations/<int:conversation_id>/pause')
    def put_admin_conversation_pause(conversation_id: int):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict) or set(body) != {'paused'}
                or not isinstance(body.get('paused'), bool)):
            return error_response('validation_failed', 'Use paused true or false.', 400)
        try:
            data = set_admin_pause(conversation_id, body)
        except ConversationClosed:
            return error_response('conversation_closed', 'A closed conversation cannot be paused.', 409)
        return _no_store(jsonify({'data': data}))

    @bp.put('/admin/conversations/<int:conversation_id>/archive')
    def put_admin_conversation_archive(conversation_id: int):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict) or set(body) != {'archived'}
                or not isinstance(body.get('archived'), bool)):
            return error_response(
                'validation_failed', 'Use archived true or false.', 400,
            )
        try:
            data = set_admin_archive(conversation_id, body)
        except ConversationClosed:
            return error_response(
                'conversation_closed',
                'A published conversation cannot be archived or reopened.', 409,
            )
        return _no_store(jsonify({'data': data}))

    @bp.put('/admin/conversations/<int:conversation_id>/schedule')
    def put_admin_conversation_schedule(conversation_id: int):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict)
                or not {'scheduledAt', 'frozen'} <= set(body) <= {
                    'scheduledAt', 'frozen', 'closeStatementsEarly'}
                or body['scheduledAt'] is not None and not isinstance(body['scheduledAt'], str)
                or not isinstance(body['frozen'], bool)
                or not isinstance(body.get('closeStatementsEarly', False), bool)
                or body['scheduledAt'] is None and (body['frozen'] or body.get('closeStatementsEarly'))):
            return error_response(
                'validation_failed',
                'Use a date-time and frozen state, or null to cancel.', 400,
            )
        try:
            data = set_admin_schedule(conversation_id, body)
        except ScheduleInPast:
            return error_response(
                'schedule_time_invalid',
                'Choose a valid future date and time.', 400,
            )
        except ScheduleUnavailable:
            return error_response(
                'schedule_unavailable',
                'Only an active-to-passive next phase can be scheduled.', 409,
            )
        return _no_store(jsonify({'data': data}))

    @bp.post('/admin/conversations/<int:conversation_id>/publication')
    def create_admin_conversation_publication(conversation_id: int):
        body = request.get_json(silent=True)
        confirmed = body.get('confirmedPreconditionIds') if isinstance(body, dict) else None
        source = body.get('sourcePhase') if isinstance(body, dict) else None
        # No phaseRoute: publishing happens only from the Report window (owner, 2026-12-24).
        if (not isinstance(body, dict)
                or not {'confirmedPreconditionIds'} <= set(body) <= {'confirmedPreconditionIds', 'sourcePhase'}
                or ('sourcePhase' in body and (not isinstance(source, str) or not source))
                or not isinstance(confirmed, list)
                or any(not isinstance(value, str) or not value for value in confirmed)
                or len(set(confirmed)) != len(confirmed)):
            return error_response('validation_failed', 'Confirm the publication readiness checks.', 400)
        try:
            data = publish_admin_report(conversation_id, body)
        except ConversationClosed:
            return error_response('conversation_closed', 'The report is already published.', 409)
        except PublicationUnavailable:
            return error_response('publication_unavailable', 'Enter the report cleanup window before publishing.', 409)
        except PublicationReadinessUnconfirmed as exc:
            return error_response('readiness_unconfirmed', 'Confirm every publication readiness check.', 409, details={'preconditionIds': exc.ids})
        except PublicationPhase6Missing:
            return error_response('phase6_missing', 'Initialize informed voting before publishing.', 409)
        except PhaseTransitionConflict:
            return error_response('transition_conflict', 'The conversation changed concurrently. Reload before retrying.', 409)
        return _no_store(jsonify({'data': data})), 201

    @bp.post('/admin/conversations/<int:conversation_id>/participation-end')
    def create_admin_conversation_participation_end(conversation_id: int):
        # End participation early (#770): the shorter route to the Report phase, no publication.
        body = request.get_json(silent=True)
        route = body.get('phaseRoute') if isinstance(body, dict) else None
        source = body.get('sourcePhase') if isinstance(body, dict) else None
        if (not isinstance(body, dict)
                or not {'phaseRoute'} <= set(body) <= {'phaseRoute', 'sourcePhase'}
                or not isinstance(route, str) or not route
                or ('sourcePhase' in body and (not isinstance(source, str) or not source))):
            return error_response('validation_failed', 'Name the shorter route to take.', 400)
        try:
            data = end_admin_participation(conversation_id, body)
        except ConversationClosed:
            return error_response('conversation_closed', 'The report is already published.', 409)
        except PhaseTransitionConflict:
            return error_response('transition_conflict', 'The conversation changed concurrently. Reload before retrying.', 409)
        except PublicationRouteRefused:
            return error_response('route_not_shorter', 'Ending participation early is possible only from Featured selection or Cleanup, towards a shorter route.', 409)
        except PublicationFeaturedUnconfirmed:
            return error_response('featured_unconfirmed', 'Confirm at least one featured statement before ending participation.', 409)
        return _no_store(jsonify({'data': data}))

    @bp.put('/admin/conversations/<int:conversation_id>/roles/<int:participant_id>')
    def put_admin_conversation_roles(conversation_id: int, participant_id: int):
        body = request.get_json(silent=True)
        roles = body.get('roles') if isinstance(body, dict) else None
        if (not isinstance(body, dict) or set(body) != {'roles'}
                or not isinstance(roles, list)
                or any(role not in {'moderator', 'organizer'} for role in roles)
                or len(set(roles)) != len(roles)):
            return error_response(
                'validation_failed', 'Choose a valid conversation role set.', 400,
                details={'fields': {'roles': [
                    'Use unique moderator and/or organizer values.',
                ]}},
            )
        return _no_store(jsonify({
            'data': replace_admin_roles(conversation_id, participant_id, body),
        }))
