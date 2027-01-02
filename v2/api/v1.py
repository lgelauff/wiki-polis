"""API v1 kernel and session contract.

The API is same-origin and uses the existing Flask session cookie. This module owns
HTTP serialization only; domain and persistence work belongs in application services.
"""

import json
from collections.abc import Callable
from pathlib import Path

from flask import (Blueprint, Flask, current_app, g, jsonify, redirect, request, session,
                   url_for)
from flask_wtf.csrf import CSRFError, generate_csrf
from werkzeug.exceptions import HTTPException

import i18n
import maintenance
from error_pages import render_error_page
from api.admin_routes import register_admin_routes
from db import ACCOUNT_KIND_VOUCHER, REMINDER_CHANNELS, Conversation, Participant, db
from services.participations import (EligibilityDenied, InvalidPseudonym,
                                     JoinClosed, PracticeConsentRequired,
                                     PseudonymSuggestionsUnavailable, PseudonymUnavailable)
from services.explore import ExploreUpstreamError, StatementAlreadyExists
from services.explore_packs import AnswerLocked
from services.idempotency import (CommandOutcomeUnknown, IdempotencyConflict,
                                  InvalidIdempotencyKey,
                                  validate_idempotency_key)
from services.statements import (DerivativeSimilarityTooLow,
                                 StatementPreparationUnavailable,
                                 MetaStatementNotRewordable,
                                 NewStatementsClosed,
                                 StatementQuotaExceeded,
                                 UnknownParentStatement)
from services.argument_commands import (
    ContributionGateClosed, ExistingArgumentConflict, HiddenArgument,
    InvalidArgument, PrioritizationUnavailable, PriorityBudgetExceeded,
)
from services.content_flags import InvalidFlag, valid_flag_category
from services.text_rules import clean_text, fits
from services.feature_preferences import DEFAULTS as FEATURE_DEFAULTS
from services.identity_reveal import RevealUnavailable
from services.reminders import REMINDER_TYPES
from services.access import AccessRequired
from services.vouchers import AccessCodeRefused

_OPENAPI_SPEC = json.loads(
    (Path(__file__).resolve().parents[1] / 'openapi.json').read_text(encoding='utf-8')
)


# How each refusal of an access code is answered. One answer covers every code that
# cannot be used, so a response never says whether a code exists.
_ACCESS_CODE_REFUSALS = {
    'empty': ('access_code_required', 'Enter an access code.', 400),
    'too-short': ('access_code_too_short', 'That is shorter than any access code.', 400),
    'invalid': ('access_code_invalid', 'That code is not valid for this consultation.', 403),
    'link-ended': ('access_code_link_ended',
                   'This link no longer signs you in. Type your access code.', 403),
    'already-joined': ('access_code_already_joined',
                       'This browser already takes part here with another access code.', 409),
    'switch-required': ('access_code_switch_required',
                        'Confirm that the account in this browser may be logged out.', 409),
}


def _no_store(response):
    response.headers['Cache-Control'] = 'no-store'
    response.headers['Vary'] = 'Cookie'
    return response


def _static_asset_cache(response):
    """Cache like a static asset, on the same ?v=<git-sha> contract.

    Static assets get ``public, max-age=604800`` because their URLs carry ``?v=<git-sha>``,
    so a deploy busts the cache (see ``_security_headers`` in app.py). The message catalogue
    is the same kind of payload — immutable for a given build, identical for every caller,
    no cookie dependence — so it gets the same treatment when the caller pins a version.
    An unversioned request is deliberately ``no-store``: a client that did not pin a build
    must not be handed a week-old catalogue.
    """
    if request.args.get('v'):
        response.headers['Cache-Control'] = 'public, max-age=604800'
    else:
        response.headers['Cache-Control'] = 'no-store'
    return response


def error_response(code: str, message: str, status: int, *, details=None):
    error = {'code': code, 'message': message}
    if details is not None:
        error['details'] = details
    return _no_store(jsonify({'error': error})), status


def _skip_similarity_limit() -> bool:
    # Stable callable across app factories: the limiter registers decorators
    # globally and would count a new lambda once per app instance.
    return (request.view_args or {}).get('criterion') != 'similar'


def create_api_v1_blueprint(
    *,
    resolve_participant: Callable[[], Participant | None],
    take_logout_notice: Callable[[], str | None],
    resolve_global_admin: Callable[[Participant | None], bool],
    resolve_developer_logins: Callable[[], list[dict]],
    resolve_git_version: Callable[[], str],
    submit_consultation_request: Callable[[dict], dict],
    review_consultation_request: Callable[[int, dict], dict],
    resolve_own_contributions: Callable[[], dict],
    resolve_recognition: Callable,
    resolve_conversation_lane: Callable[[bool], dict],
    resolve_conversation_workspace: Callable[[str], dict],
    resolve_conversation_about: Callable[[str], dict],
    resolve_moderation_log: Callable[[str], dict],
    resolve_conversation_output: Callable[[str, str], dict],
    resolve_identity_reveal: Callable[[str], dict],
    reveal_identity: Callable[[str], tuple[dict, int]],
    resolve_feature_preferences: Callable[[], dict],
    set_feature_preference: Callable[[str, bool], dict],
    resolve_reminder_settings: Callable[[], dict],
    set_reminder_settings: Callable[[str, dict], dict],
    check_reminder_mail: Callable[[], dict],
    resolve_participation_entry: Callable[[str], dict],
    join_conversation: Callable[[str, dict], tuple[dict, int]],
    record_practice_consent: Callable[[str], dict],
    resolve_access_code_page: Callable[[str], dict],
    enter_access_code: Callable[[str, dict], dict],
    access_code_page_limits: Callable[[Callable], Callable],
    access_code_entry_limits: Callable[[Callable], Callable],
    resolve_pseudonym_suggestions: Callable[[str], list[str]],
    resolve_explore_state: Callable[[str, bool], dict],
    open_explore_pack: Callable[[str, int, bool], dict],
    resolve_argument_mapping: Callable[[str], dict],
    resolve_reasons: Callable[[str], dict],
    resolve_informed_voting: Callable[[str], dict],
    submit_informed_vote: Callable[[str, int, str], dict],
    resolve_intermediate_results: Callable[[str], dict],
    resolve_results_report: Callable[[str, bool], dict],
    regenerate_results_report: Callable[[str], dict],
    withdraw_results_report_version: Callable[[str, int], dict],
    resolve_results_report_version: Callable[[str, int, bool], dict],
    resolve_results_report_pdf: Callable[[str, int], tuple[bytes, str]],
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
    correct_admin_statement_text: Callable[..., dict],
    resolve_admin_report_preview: Callable[[int, str | None, str | None, str | None], dict],
    submit_argument: Callable[[str, int, dict], tuple[dict, int]],
    skip_argument: Callable[[str, int, str], dict],
    set_argument_priority: Callable[[str, int, bool], dict],
    set_reason_tick: Callable[[str, int, bool], dict],
    finish_reasons: Callable[[str, int], dict],
    submit_content_flag: Callable[[str, dict], tuple[dict, int]],
    submit_explore_vote: Callable[[str, int, str, str | None], dict],
    submit_statement: Callable[[str, dict, str], tuple[dict, int]],
    check_statement: Callable[..., dict],
    limiter,
) -> Blueprint:
    """Build API v1 with explicit dependencies on the current auth context.

    ``limiter`` is the app's :class:`flask_limiter.Limiter`, injected rather than
    imported because ``app.py`` imports this module -- importing back would be
    circular. It follows the same dependency-injection contract as every other
    argument here.
    """
    bp = Blueprint('api_v1', __name__, url_prefix='/api/v1')

    @bp.get('/session')
    def get_session():
        participant = resolve_participant()
        username = session.get('username')

        if participant is not None and participant.is_demo:
            state = 'demo'
        elif participant is not None and participant.account_kind == ACCOUNT_KIND_VOUCHER:
            state = 'voucher'
        elif username:
            state = 'authenticated'
        else:
            state = 'anonymous'

        # The one consultation a voucher account belongs to (#368, #514): pages it is
        # refused on name it, so the visitor knows which account is logged in.
        voucher_consultation = None
        if state == 'voucher' and participant.conversation_id is not None:
            own = db.session.get(Conversation, participant.conversation_id)
            if own is not None:
                voucher_consultation = {'slug': own.slug, 'title': own.title}

        user = None
        if state == 'authenticated':
            user = {
                'username': username,
                'emailable': bool(session.get('emailable')),
            }

        response = jsonify({
            'data': {
                'state': state,
                'user': user,
                'voucherConsultation': voucher_consultation,
                # Once, on the page a logout landed on (#514): which note to show. Read
                # here, it is gone from the session for every later request.
                'logoutNotice': take_logout_notice(),
                'capabilities': {
                    'administerSite': bool(resolve_global_admin(participant)),
                },
                # Maintenance mode (#619): participation is paused. Site admins see a banner;
                # everyone else sees the notice where a page or a write is refused.
                'maintenance': maintenance.is_on(),
                'csrfToken': generate_csrf(),
                'developerLogins': [] if state == 'voucher' else resolve_developer_logins(),
                'gitVersion': resolve_git_version(),
                # What the language switcher offers. Server config, so the SPA cannot derive
                # it; `current` is what this request negotiated, which is also what the shell
                # was stamped with.
                'locales': {
                    'current': g.get('locale') or current_app.config['DEFAULT_LOCALE'],
                    'available': [
                        {'code': code, 'name': i18n.language_name(code)}
                        for code in current_app.config['ENABLED_LOCALES']
                    ],
                },
                'links': {
                    'login': url_for('login'),
                    'logout': url_for('logout'),
                },
            },
        })
        return _no_store(response)

    @bp.get('/openapi.json')
    def openapi_spec():
        return _no_store(jsonify(_OPENAPI_SPEC))

    @bp.get('/i18n/<locale>')
    @limiter.limit('120 per minute')
    def get_messages(locale):
        """Full UI message catalogue for ``locale``, in translatewiki.net banana format.

        A flat ``{key: text}`` map (not the ``{"data": ...}`` envelope) because that is
        exactly what ``banana-i18n`` takes as a message store. English-filled, so a partly
        translated locale is complete; ``@metadata`` is excluded.

        An unknown locale is not an error — it falls back to the English map, mirroring the
        resolver's ``locale -> en -> ⧼key⧽`` chain. ``qqx`` returns ``(key)``, or ``(key: $1, $2)`` for a message with parameters.

        Any locale is served, including one outside ``ENABLED_LOCALES``, because ``?uselang=``
        is honoured verbatim and the shell is stamped with it — this endpoint has to be able
        to answer for whatever the document says it is. That makes the setting a statement
        about the switcher rather than a lock, and forcing a locale by URL is the inspection
        door for a translation that is not switched on yet.
        Public and unauthenticated: the catalogue is the same for every caller.
        """
        return _static_asset_cache(jsonify(i18n.all_messages(locale)))

    register_admin_routes(
        bp,
        no_store=_no_store,
        error_response=error_response,
        limiter=limiter,
        resolve_admin_catalog=resolve_admin_catalog,
        require_admin_labels=require_admin_labels,
        set_dashboard_listing=set_dashboard_listing,
        resolve_admin_home=resolve_admin_home,
        resolve_site_tasks=resolve_site_tasks,
        create_admin_conversation=create_admin_conversation,
        grant_global_admin=grant_global_admin,
        set_global_admin=set_global_admin,
        resolve_reminder_test=resolve_reminder_test,
        send_reminder_test=send_reminder_test,
        resolve_staff_reminder=resolve_staff_reminder,
        run_staff_reminder=run_staff_reminder,
        send_staff_reminder=send_staff_reminder,
        resolve_participant_reminders=resolve_participant_reminders,
        queue_participant_reminder=queue_participant_reminder,
        run_participant_reminder=run_participant_reminder,
        resolve_updates_download=resolve_updates_download,
        make_updates_download=make_updates_download,
        resolve_admin_participants=resolve_admin_participants,
        set_admin_participant_access=set_admin_participant_access,
        resolve_admin_flags=resolve_admin_flags,
        resolve_admin_flag=resolve_admin_flag,
        resolve_admin_invites=resolve_admin_invites,
        add_admin_invites=add_admin_invites,
        remove_admin_invite=remove_admin_invite,
        resolve_admin_access_code_batches=resolve_admin_access_code_batches,
        generate_admin_access_codes=generate_admin_access_codes,
        import_admin_access_codes=import_admin_access_codes,
        withdraw_admin_access_code_batch=withdraw_admin_access_code_batch,
        withdraw_admin_access_code=withdraw_admin_access_code,
        withdraw_admin_participant_access=withdraw_admin_participant_access,
        resolve_admin_roles=resolve_admin_roles,
        replace_admin_roles=replace_admin_roles,
        resolve_admin_lifecycle=resolve_admin_lifecycle,
        resolve_admin_activity=resolve_admin_activity,
        resolve_admin_configuration=resolve_admin_configuration,
        resolve_admin_audit=resolve_admin_audit,
        resolve_admin_settings=resolve_admin_settings,
        update_admin_settings=update_admin_settings,
        resolve_admin_eligibility_policies=resolve_admin_eligibility_policies,
        update_admin_recommendation_tier=update_admin_recommendation_tier,
        update_admin_reminder_channels=update_admin_reminder_channels,
        update_admin_new_statements_closed=update_admin_new_statements_closed,
        update_admin_beta_feature=update_admin_beta_feature,
        resolve_admin_termination=resolve_admin_termination,
        delete_admin_conversation=delete_admin_conversation,
        resolve_admin_statements=resolve_admin_statements,
        set_admin_statement_policy=set_admin_statement_policy,
        moderate_admin_statement=moderate_admin_statement,
        add_admin_seed_statement=add_admin_seed_statement,
        set_admin_statement_meta=set_admin_statement_meta,
        import_admin_seed_statements=import_admin_seed_statements,
        resolve_admin_featured=resolve_admin_featured,
        select_admin_featured=select_admin_featured,
        remove_admin_featured=remove_admin_featured,
        set_admin_featured_argument=set_admin_featured_argument,
        add_admin_reason=add_admin_reason,
        delete_admin_featured_argument=delete_admin_featured_argument,
        advance_admin_phase=advance_admin_phase,
        initialize_admin_phase6=initialize_admin_phase6,
        set_admin_pause=set_admin_pause,
        set_admin_archive=set_admin_archive,
        set_admin_schedule=set_admin_schedule,
        set_admin_phases=set_admin_phases,
        publish_admin_report=publish_admin_report,
        end_admin_participation=end_admin_participation,
        correct_admin_statement_text=correct_admin_statement_text,
        resolve_admin_report_preview=resolve_admin_report_preview,
    )

    @bp.post('/consultation-requests')
    @limiter.limit('3 per hour')
    def post_consultation_request():
        data = submit_consultation_request(request.get_json(silent=True))
        return _no_store(jsonify({'data': data})), 201

    @bp.put('/admin/consultation-requests/<int:request_id>')
    @limiter.limit('60 per minute')
    def put_consultation_request(request_id):
        data = review_consultation_request(request_id, request.get_json(silent=True))
        return _no_store(jsonify({'data': data}))

    @bp.get('/contributions')
    @limiter.limit('30 per minute')
    def get_own_contributions():
        if request.args:
            return error_response('validation_failed', 'This view takes no parameters.', 400)
        return _no_store(jsonify({'data': resolve_own_contributions()}))

    @bp.get('/contributions/<slug>/recognition')
    @limiter.limit('30 per minute')
    def get_recognition(slug):
        return _no_store(jsonify({'data': resolve_recognition(slug)}))

    @bp.put('/contributions/<slug>/recognition')
    @limiter.limit('30 per minute')
    def change_recognition(slug):
        resolve_recognition(slug, write=True, body=request.get_json(silent=True))
        return _no_store(jsonify({'data': {'saved': True}}))

    @bp.get('/recognition')
    @limiter.limit('30 per minute')
    def view_recognition():
        # Keep the capability out of request URLs, referrers and access logs.
        content = resolve_recognition(token=request.headers.get('X-Recognition-Link'))
        return _no_store(jsonify({'data': content}))

    @bp.get('/conversations')
    @limiter.limit('120 per minute')
    def get_conversation_lane():
        space = request.args.get('space', 'real')
        if space not in {'real', 'demo'}:
            return error_response(
                'validation_failed',
                'The requested conversation space is invalid.',
                400,
                details={'fields': {'space': ['Choose real or demo.']}},
            )
        return _no_store(jsonify({
            'data': resolve_conversation_lane(space == 'demo'),
        }))

    @bp.get('/conversations/<slug>/about')
    @limiter.limit('120 per minute')
    def get_conversation_about(slug: str):
        return _no_store(jsonify({
            'data': resolve_conversation_about(slug),
        }))

    @bp.get('/conversations/<slug>/workspace')
    @limiter.limit('120 per minute')
    def get_conversation_workspace(slug: str):
        data = resolve_conversation_workspace(slug)
        return _no_store(jsonify({'data': data}))

    @bp.get('/conversations/<slug>/moderation-log')
    @limiter.limit('120 per minute')
    def get_moderation_log(slug: str):
        return _no_store(jsonify({
            'data': resolve_moderation_log(slug),
        }))

    @bp.get('/conversations/<slug>/outputs/<output_key>')
    @limiter.limit('120 per minute')
    def get_conversation_output(slug: str, output_key: str):
        return _no_store(jsonify({
            'data': resolve_conversation_output(slug, output_key),
        }))

    @bp.get('/conversations/<slug>/identity-reveal')
    def get_identity_reveal(slug: str):
        return _no_store(jsonify({
            'data': resolve_identity_reveal(slug),
        }))

    @bp.post('/conversations/<slug>/identity-reveal')
    @limiter.limit('5 per minute')
    def create_identity_reveal(slug: str):
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or len(body) != 1 or body.get('confirm') is not True:
            return error_response(
                'validation_failed',
                'Explicitly confirm the irreversible identity link.',
                400,
                details={'fields': {'confirm': [
                    'Set confirm to true after accepting the irreversible link.',
                ]}},
            )
        try:
            data, status = reveal_identity(slug)
        except RevealUnavailable as exc:
            return error_response(
                'identity_reveal_unavailable',
                'Identity reveal is not available in the current timeline state.',
                409,
                details={'state': exc.state},
            )
        return _no_store(jsonify({'data': data})), status

    @bp.get('/feature-preferences')
    @limiter.limit('120 per minute')
    def get_feature_preferences():
        return _no_store(jsonify({'data': resolve_feature_preferences()}))

    @bp.put('/feature-preferences')
    @limiter.limit('30 per minute')
    def put_feature_preferences():
        body = request.get_json(silent=True)
        if not (isinstance(body, dict) and set(body) == {'feature', 'enabled'}
                and isinstance(body['feature'], str) and body['feature'] in FEATURE_DEFAULTS
                and isinstance(body['enabled'], bool)):
            return error_response(
                'validation_failed', 'Give a known feature and true or false for enabled.', 400,
            )
        return _no_store(jsonify({'data': set_feature_preference(body['feature'], body['enabled'])}))

    # A person's own reminder settings (#576 part b). Not under /conversations/<slug>:
    # the page lists every consultation the caller joined, and both routes work on the
    # caller's own participations only.
    @bp.get('/reminder-settings')
    @limiter.limit('120 per minute')
    def get_reminder_settings():
        return _no_store(jsonify({'data': resolve_reminder_settings()}))

    @bp.put('/reminder-settings/<slug>')
    @limiter.limit('30 per minute')
    def put_reminder_settings(slug: str):
        body = request.get_json(silent=True)
        settings = body.get('settings') if isinstance(body, dict) else None
        # Every channel and every message type, each true or false: the stored choices
        # are replaced as a whole, so nothing is left to guess.
        valid = (
            isinstance(body, dict) and set(body) == {'settings'}
            and isinstance(settings, dict) and set(settings) == set(REMINDER_CHANNELS)
            and all(isinstance(types, dict) and set(types) == set(REMINDER_TYPES)
                    and all(isinstance(on, bool) for on in types.values())
                    for types in settings.values())
        )
        if not valid:
            return error_response(
                'validation_failed', 'Check the highlighted fields.', 400,
                details={'fields': {'settings': [
                    'Give true or false for every channel and message type.',
                ]}},
            )
        return _no_store(jsonify({'data': set_reminder_settings(slug, body)}))

    # "Check again" for the caller's own paused wiki-mail (#580). No id, no name and no
    # body: the person checked is the signed-in caller. It can ask two wikis, so the
    # limit is tight.
    @bp.post('/reminder-mail-check')
    @limiter.limit('3 per minute')
    def post_reminder_mail_check():
        return _no_store(jsonify({'data': check_reminder_mail()}))

    @bp.get('/conversations/<slug>/participation-entry')
    # It may ask canivote for a signed-in account that has not joined (#406 part b), so
    # it gets the pseudonym-suggestions budget; the key is the account.
    @limiter.limit('30 per minute')
    def get_participation_entry(slug: str):
        return _no_store(jsonify({'data': resolve_participation_entry(slug)}))

    @bp.get('/conversations/<slug>/pseudonym-suggestions')
    @limiter.limit('30 per minute')
    def get_pseudonym_suggestions(slug: str):
        return _no_store(jsonify({
            'data': {'pseudonyms': resolve_pseudonym_suggestions(slug)},
        }))

    @bp.post('/conversations/<slug>/participation')
    @limiter.limit('10 per minute')
    def create_participation(slug: str):
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return error_response(
                'validation_failed', 'A JSON request body is required.', 400,
            )
        fields = {}
        unknown = sorted(set(body) - {'pseudonym', 'notifyEmail', 'notifyTalkPage', 'consent'})
        if unknown:
            fields['_request'] = [
                f"Unknown field{'s' if len(unknown) > 1 else ''}: {', '.join(unknown)}.",
            ]
        pseudonym = body.get('pseudonym')
        if not isinstance(pseudonym, str):
            fields['pseudonym'] = ['Choose a pseudonym.']
        for key in ('notifyEmail', 'notifyTalkPage'):
            if key in body and not isinstance(body[key], bool):
                fields[key] = ['Use true or false.']
        # The join page's consent tick also grants the CC0 licence on everything the
        # participant writes, so the server checks it too; `required` in the form is
        # only a browser nudge (#341).
        if body.get('consent') is not True:
            fields['consent'] = ['Tick the box to agree before you join.']
        if fields:
            return error_response(
                'validation_failed', 'Check the highlighted fields.', 400,
                details={'fields': fields},
            )
        try:
            data, status = join_conversation(slug, body)
        except InvalidPseudonym:
            return error_response(
                'validation_failed', 'Check the highlighted fields.', 400,
                details={'fields': {'pseudonym': [
                    'Use two lowercase words separated by a hyphen.',
                ]}},
            )
        except PseudonymUnavailable:
            return error_response(
                'pseudonym_unavailable',
                'That pseudonym was just taken. Choose another.',
                409,
            )
        except JoinClosed:
            return error_response(
                'join_closed', 'Joining has closed: there are no more rounds to take part in.',
                409,
            )
        except EligibilityDenied as exc:
            code = ('eligibility_unavailable'
                    if exc.status == 'unavailable' else 'eligibility_denied')
            display_message = None
            if isinstance(exc.detail, dict):
                candidate = exc.detail.get('reason') or exc.detail.get('message')
                if isinstance(candidate, str) and candidate.strip():
                    display_message = candidate.strip()
            return error_response(
                code,
                'Eligibility could not be confirmed.' if exc.status == 'unavailable'
                else 'This account does not meet the participation criteria.',
                403,
                details={
                    'status': exc.status,
                    'displayMessage': display_message,
                },
            )
        return _no_store(jsonify({'data': data})), status

    @bp.post('/conversations/<slug>/practice-consent')
    @limiter.limit('10 per minute')
    def create_practice_consent(slug: str):
        body = request.get_json(silent=True)
        # The tick grants the CC0 licence, so only an explicit true counts (#341, #518).
        if not isinstance(body, dict) or set(body) != {'consent'} or body['consent'] is not True:
            return error_response(
                'validation_failed', 'Tick the box to agree.', 400,
                details={'fields': {'consent': ['Tick the box to agree.']}},
            )
        return _no_store(jsonify({'data': record_practice_consent(slug)}))

    # Public and open to anyone, so it also counts against the site-wide ceiling for
    # unauthenticated entry points: see access_code_page_limits.
    @bp.get('/conversations/<slug>/access-code')
    @access_code_page_limits
    def get_access_code_page(slug: str):
        return _no_store(jsonify({'data': resolve_access_code_page(slug)}))

    # The code travels in the body, never in the address, and no answer repeats it
    # (#663). The limits are the entry point's own: see access_code_entry_limits.
    @bp.post('/conversations/<slug>/access-code')
    @access_code_entry_limits
    def enter_access_code_route(slug: str):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict)
                or set(body) - {'code', 'confirm', 'linked'}
                or not isinstance(body.get('code'), str)
                or not isinstance(body.get('confirm', False), bool)
                or not isinstance(body.get('linked', False), bool)):
            return error_response(
                'validation_failed',
                'Send the access code as text; confirm and linked are true or false.',
                400,
            )
        try:
            data = enter_access_code(slug, body)
        except AccessCodeRefused as exc:
            code, message, status = _ACCESS_CODE_REFUSALS[exc.reason]
            return error_response(code, message, status, details=exc.details)
        return _no_store(jsonify({'data': data}))

    @bp.get('/conversations/<slug>/explore')
    @limiter.limit('180 per minute')
    def get_explore_state(slug: str):
        try:
            data = resolve_explore_state(slug, request.args.get('includeAnswers') == 'true')
        except ExploreUpstreamError:
            return error_response(
                'upstream_unavailable',
                'The voting service is temporarily unavailable.',
                502,
            )
        return _no_store(jsonify({'data': data}))

    @bp.post('/conversations/<slug>/explore/packs')
    @limiter.limit('60 per minute')
    def post_explore_pack(slug: str):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict) or set(body) != {'number', 'compare'}
                or type(body['number']) is not int or body['number'] < 1
                or type(body['compare']) is not bool):
            return error_response('validation_failed', 'Choose a pack and view.', 400)
        return _no_store(jsonify({'data': open_explore_pack(slug, body['number'], body['compare'])}))

    @bp.get('/conversations/<slug>/arguments')
    @limiter.limit('120 per minute')
    def get_argument_mapping(slug: str):
        return _no_store(jsonify({
            'data': resolve_argument_mapping(slug),
        }))

    # The Arguments beta (#400): an open list of reasons, in order, without any count.
    @bp.get('/conversations/<slug>/reasons')
    @limiter.limit('120 per minute')
    def get_reasons(slug: str):
        return _no_store(jsonify({'data': resolve_reasons(slug)}))

    @bp.put('/conversations/<slug>/reasons/<int:reason_id>')
    @limiter.limit('120 per minute')
    def put_reason(slug: str, reason_id: int):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict) or set(body) != {'selected'}
                or not isinstance(body['selected'], bool)):
            return error_response(
                'validation_failed', 'Use selected true or false.', 400,
            )
        try:
            data = set_reason_tick(slug, reason_id, body['selected'])
        except HiddenArgument:
            return error_response(
                'argument_unavailable', 'This reason is no longer available.', 404,
            )
        return _no_store(jsonify({'data': data}))

    @bp.put('/conversations/<slug>/featured-statements/<int:featured_statement_id>/reasons-done')
    @limiter.limit('120 per minute')
    def put_reasons_done(slug: str, featured_statement_id: int):
        return _no_store(jsonify({'data': finish_reasons(slug, featured_statement_id)}))

    @bp.get('/conversations/<slug>/informed-voting')
    @limiter.limit('120 per minute')
    def get_informed_voting(slug: str):
        try:
            data = resolve_informed_voting(slug)
        except ExploreUpstreamError:
            return error_response(
                'upstream_unavailable',
                'Informed-voting progress is temporarily unavailable.', 502,
            )
        return _no_store(jsonify({'data': data}))

    @bp.get('/conversations/<slug>/results')
    @limiter.limit('120 per minute')
    def get_results_report(slug: str):
        return _no_store(jsonify({
            'data': resolve_results_report(slug, request.args.get('anon') == '1'),
        }))

    @bp.post('/conversations/<slug>/results/regeneration')
    @limiter.limit('10 per minute')
    def create_results_report_regeneration(slug: str):
        # Site admins only (#759): rebuilds the stored published report from today's data.
        return _no_store(jsonify({
            'data': regenerate_results_report(slug),
        }))

    @bp.get('/conversations/<slug>/results/versions/<int:version_id>')
    @limiter.limit('60 per minute')
    def get_results_report_version(slug: str, version_id: int):
        # One dated version of a published report, without personal overlays (#766).
        return _no_store(jsonify({
            'data': resolve_results_report_version(slug, version_id, request.args.get('anon') == '1'),
        }))

    @bp.post('/conversations/<slug>/results/versions/<int:version_id>/withdrawal')
    @limiter.limit('10 per minute')
    def create_results_report_withdrawal(slug: str, version_id: int):
        # Site admins only: an earlier version stops being public, for good.
        return _no_store(jsonify({
            'data': withdraw_results_report_version(slug, version_id),
        }))

    @bp.get('/conversations/<slug>/results/versions/<int:version_id>/pdf')
    @limiter.limit('30 per minute')
    def get_results_report_pdf(slug: str, version_id: int):
        content, filename = resolve_results_report_pdf(slug, version_id)
        response = current_app.response_class(content, mimetype='application/pdf')
        response.headers.set('Content-Disposition', 'attachment', filename=filename)
        return _no_store(response)

    @bp.get('/conversations/<slug>/intermediate-results')
    @limiter.limit('120 per minute')
    def get_intermediate_results(slug: str):
        return _no_store(jsonify({
            'data': resolve_intermediate_results(slug),
        }))

    @bp.put('/conversations/<slug>/featured-statements/<int:featured_statement_id>/informed-vote')
    @limiter.limit('30 per minute')
    def put_informed_vote(slug: str, featured_statement_id: int):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict) or set(body) != {'choice'}
                or body.get('choice') not in {'agree', 'pass', 'disagree'}):
            return error_response(
                'validation_failed', 'Choose agree, pass, or disagree.', 400,
                details={'fields': {'choice': [
                    'Choose agree, pass, or disagree.',
                ]}},
            )
        try:
            data = submit_informed_vote(
                slug, featured_statement_id, body['choice'],
            )
        except ExploreUpstreamError:
            return error_response(
                'upstream_unavailable',
                'The informed vote could not reach the voting service.', 502,
            )
        return _no_store(jsonify({'data': data}))

    @bp.post('/conversations/<slug>/featured-statements/<int:featured_statement_id>/arguments')
    @limiter.limit('20 per minute')
    def create_argument(slug: str, featured_statement_id: int):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict)
                or set(body) - {'side', 'body'}
                or body.get('side') not in {'pro', 'con'}
                or not isinstance(body.get('body'), str)
                or not fits(clean_text(body['body']))):
            return error_response(
                'validation_failed', 'Check the argument side and text.', 400,
            )
        try:
            data, status = submit_argument(slug, featured_statement_id, body)
        except InvalidArgument:
            return error_response(
                'validation_failed', 'Check the argument side and text.', 400,
            )
        except ExistingArgumentConflict:
            return error_response(
                'argument_already_submitted',
                'You already submitted a different argument for this side.', 409,
            )
        return _no_store(jsonify({'data': data})), status

    @bp.put('/conversations/<slug>/featured-statements/<int:featured_statement_id>/contributions/<side>/skip')
    def put_argument_skip(slug: str, featured_statement_id: int, side: str):
        if side not in {'pro', 'con'}:
            return error_response(
                'validation_failed', 'Choose the for or against side.', 400,
            )
        try:
            data = skip_argument(slug, featured_statement_id, side)
        except InvalidArgument:
            return error_response(
                'validation_failed', 'Choose the for or against side.', 400,
            )
        except ExistingArgumentConflict:
            return error_response(
                'argument_already_submitted',
                'This side already has your argument and cannot be skipped.', 409,
            )
        return _no_store(jsonify({'data': data}))

    @bp.put('/conversations/<slug>/arguments/<int:argument_id>/priority')
    def put_argument_priority(slug: str, argument_id: int):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict) or set(body) != {'selected'}
                or not isinstance(body.get('selected'), bool)):
            return error_response(
                'validation_failed', 'Use selected true or false.', 400,
            )
        try:
            data = set_argument_priority(slug, argument_id, body['selected'])
        except ContributionGateClosed:
            return error_response(
                'contribution_gate_closed',
                'Add an argument or explicitly skip both sides first.', 409,
            )
        except PrioritizationUnavailable:
            return error_response(
                'prioritization_unavailable',
                'Prioritization opens when this side has enough arguments.', 409,
            )
        except PriorityBudgetExceeded:
            return error_response(
                'priority_budget_exceeded',
                'Unmark another argument before selecting this one.', 409,
            )
        except HiddenArgument:
            return error_response(
                'argument_unavailable',
                'This argument is no longer available.', 404,
            )
        return _no_store(jsonify({'data': data}))

    @bp.post('/conversations/<slug>/flags')
    @limiter.limit('10 per minute')
    def create_content_flag(slug: str):
        body = request.get_json(silent=True)
        allowed = {'contentType', 'targetId', 'category', 'detail'}
        if (not isinstance(body, dict) or set(body) - allowed
                or not valid_flag_category(body.get('contentType'), body.get('category'))
                or not isinstance(body.get('targetId'), int)
                or isinstance(body.get('targetId'), bool)
                or body.get('targetId', 0) < 0
                or ('detail' in body and body['detail'] is not None
                    and not isinstance(body['detail'], str))):
            return error_response(
                'validation_failed', 'Check the flag target and reason.', 400,
            )
        try:
            data, status = submit_content_flag(slug, body)
        except InvalidFlag:
            return error_response(
                'validation_failed', 'Explain the reason when choosing Other.', 400,
                details={'fields': {'detail': ['An explanation is required.']}},
            )
        except ExploreUpstreamError:
            return error_response(
                'upstream_unavailable',
                'The statement could not be validated right now.', 502,
            )
        return _no_store(jsonify({'data': data})), status

    @bp.put('/conversations/<slug>/statements/<int:statement_id>/vote')
    @limiter.limit('180 per minute')
    def put_explore_vote(slug: str, statement_id: int):
        body = request.get_json(silent=True)
        choice = body.get('choice') if isinstance(body, dict) else None
        pass_reason = body.get('passReason') if isinstance(body, dict) else None
        if (choice not in {'agree', 'pass', 'disagree'}
                or set(body or {}) - {'choice', 'passReason'}
                or pass_reason not in {None, 'unsure', 'confusing'}
                or (choice != 'pass' and pass_reason is not None)):
            return error_response(
                'validation_failed', 'Check the highlighted fields.', 400,
                details={'fields': {
                    'choice': ['Choose agree, pass, or disagree.'],
                    'passReason': ['Use unsure or confusing only with pass.'],
                }},
            )
        try:
            data = submit_explore_vote(slug, statement_id, choice, pass_reason)
        except AnswerLocked:
            return error_response(
                'answer_locked',
                'You opened the results of this pack, so this answer can no longer change.', 409,
            )
        except ExploreUpstreamError:
            return error_response(
                'upstream_unavailable',
                'The vote could not reach the voting service.',
                502,
            )
        return _no_store(jsonify({'data': data}))

    @bp.post('/conversations/<slug>/statement-checks/<criterion>')
    # One limit for every criterion together (one endpoint), per client identity: a Check runs
    # all of them at once, so a single Check cannot throttle itself (#559 part a).
    # Only the optional similarity comparison spends the second budget (#694).
    @limiter.limit('120 per minute')
    @limiter.limit('30 per minute', exempt_when=_skip_similarity_limit)
    def check_statement_draft(slug: str, criterion: str):
        body = request.get_json(silent=True)
        parent = body.get('derivedFromStatementId') if isinstance(body, dict) else None
        if (not isinstance(body, dict) or 'text' not in body
                or not set(body) <= {'text', 'derivedFromStatementId'}
                or not isinstance(body['text'], str)
                or (parent is not None
                    and (not isinstance(parent, int) or isinstance(parent, bool)))):
            return error_response(
                'validation_failed', 'Send the draft as {"text": "..."}.', 400,
            )
        return _no_store(jsonify({'data': check_statement(slug, criterion, body['text'], parent)}))

    @bp.post('/conversations/<slug>/statements')
    @limiter.limit('20 per minute')
    def create_statement(slug: str):
        body = request.get_json(silent=True)
        fields = {}
        if not isinstance(body, dict):
            return error_response(
                'validation_failed', 'A JSON request body is required.', 400,
            )
        unknown = sorted(set(body) - {'text', 'derivedFromStatementId', 'confirmedRewording'})
        if unknown:
            fields['_request'] = [
                f"Unknown field{'s' if len(unknown) > 1 else ''}: {', '.join(unknown)}.",
            ]
        text_value = body.get('text')
        if not isinstance(text_value, str):
            fields['text'] = ['Write a statement.']
        elif not fits(clean_text(text_value)):
            fields['text'] = ['Write between 1 and 280 characters.']
        parent = body.get('derivedFromStatementId')
        if parent is not None and (not isinstance(parent, int) or isinstance(parent, bool)):
            fields['derivedFromStatementId'] = ['Use a statement identifier.']
        if 'confirmedRewording' in body and not isinstance(body['confirmedRewording'], bool):
            fields['confirmedRewording'] = ['Use true or false.']
        if fields:
            return error_response(
                'validation_failed', 'Check the highlighted fields.', 400,
                details={'fields': fields},
            )
        idempotency_key = request.headers.get('Idempotency-Key', '')
        try:
            validate_idempotency_key(idempotency_key)
            data, status = submit_statement(slug, body, idempotency_key)
        except InvalidIdempotencyKey:
            return error_response(
                'invalid_idempotency_key',
                'Provide an Idempotency-Key of 8 to 128 safe characters.',
                400,
            )
        except IdempotencyConflict:
            return error_response(
                'idempotency_conflict',
                'That Idempotency-Key was already used for another request.',
                409,
            )
        except CommandOutcomeUnknown:
            return error_response(
                'command_outcome_unknown',
                'The original statement submission may still have succeeded. Do not retry with a new key.',
                409,
            )
        except NewStatementsClosed:
            return error_response(
                'new_statements_closed',
                'New statements are closed in this conversation. A rewording is still accepted.',
                409,
            )
        except StatementQuotaExceeded:
            return error_response(
                'statement_quota_exceeded',
                'Your new-statement quota is exhausted.',
                409,
            )
        except UnknownParentStatement:
            return error_response(
                'unknown_parent_statement',
                'The original statement is not available in this conversation.',
                400,
            )
        except MetaStatementNotRewordable:
            return error_response(
                'meta_not_rewordable',
                'A meta statement cannot be reworded.',
                409,
            )
        except DerivativeSimilarityTooLow as exc:
            return error_response(
                'derivative_similarity_too_low',
                'This looks like a different claim. Keep it closer to the original or submit a new statement.',
                409,
                details={
                    'model': exc.model,
                    'similarity': exc.similarity,
                    'threshold': exc.threshold,
                },
            )
        except StatementPreparationUnavailable:
            return error_response(
                'upstream_unavailable',
                'The voting service is temporarily unavailable. It is safe to retry with the same key.',
                502,
            )
        except StatementAlreadyExists:
            return error_response(
                'statement_exists',
                'A statement with this exact text already exists in this conversation. '
                'Nothing was added; retrying the same text will not help.',
                409,
            )
        except ExploreUpstreamError:
            return error_response(
                'command_outcome_unknown',
                'The statement may have reached the voting service. Do not retry with a new key.',
                502,
            )
        return _no_store(jsonify({'data': data})), status

    return bp


_HTTP_ERROR_CODES = {
    400: 'bad_request',
    401: 'unauthorized',
    403: 'forbidden',
    404: 'not_found',
    405: 'method_not_allowed',
    409: 'conflict',
    413: 'payload_too_large',
    429: 'rate_limited',
}


def is_api_request() -> bool:
    """Whether the current request must be answered as JSON rather than HTML.

    The single definition of the API/HTML boundary. The branded HTML error pages
    registered in ``app.py`` are per-status handlers, which Flask prefers over the
    generic ``HTTPException`` handler below, so they consult this to hand API paths
    back to :func:`http_exception_json`.
    """
    return request.path.startswith('/api/v1/')


def http_exception_json(exc: HTTPException):
    """Render an HTTPException as the API's machine-readable error envelope."""
    # A rate limit with its own answer (the access-code budget) already made the envelope.
    own = getattr(exc, 'response', None)
    if own is not None and own.is_json:
        return own
    return error_response(
        _HTTP_ERROR_CODES.get(exc.code, 'http_error'), exc.description, exc.code,
    )


def register_api_error_handlers(app: Flask) -> None:
    """Keep all API failures machine-readable, including routing and CSRF errors."""

    @app.errorhandler(CSRFError)
    def handle_csrf_error(exc):
        # A log-out form from an expired session carries a stale token. Refusing it with a
        # bare 400 is a dead end; going home without clearing anything is as safe against
        # a cross-site post and leaves the visitor somewhere they can act (#514).
        if request.method == 'POST' and request.path == url_for('logout'):
            return redirect('/')
        if is_api_request():
            return error_response('csrf_failed', exc.description, 400)
        # The branded page does not show the reason (#356), so keep it in the log: it
        # tells an expired session apart from a missing Referer.
        # %r: the path is percent-decoded, so a %0A in it must not start a new log line.
        current_app.logger.info('csrf refused %s %r: %s',
                                request.method, request.path, exc.description)
        return render_error_page(400), 400

    @app.errorhandler(AccessRequired)
    def handle_access_required(exc):
        if is_api_request():
            return error_response(
                'access_required',
                'Access to this consultation is required.',
                403,
                details=exc.details(),
            )
        return exc

    @app.errorhandler(PracticeConsentRequired)
    def handle_practice_consent_required(exc):
        # Every contribution write from a participation without a consent record (a
        # practice auto-join, or a row from before #517) lands here until the participant
        # ticks the consent; the SPA maps this code to the tick (#518, Q73).
        # Only API writes raise it.
        return error_response(
            'consent_required',
            'Tick the consent box before you take part.',
            409,
        )

    @app.errorhandler(PseudonymSuggestionsUnavailable)
    def handle_pseudonym_suggestions_unavailable(exc):
        # The join form and its reroll get five suggestions or this, never a short list
        # (#560). Only those two API reads raise it; the counts stay in the log.
        return error_response(
            'pseudonyms_unavailable',
            'Could not generate pseudonym suggestions. Try again.',
            503,
        )

    @app.errorhandler(HTTPException)
    def handle_http_error(exc):
        if not is_api_request():
            return exc
        return http_exception_json(exc)
