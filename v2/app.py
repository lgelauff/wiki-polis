"""
app.py — Flask application for wiki-polis v2.
"""

import base64
import copy
import click
import dataclasses
import functools
import hashlib
import hmac
import html
import json
import os
import random
import re
import secrets
import threading
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from typing import NoReturn
from urllib.parse import parse_qsl, quote, urlencode, urlparse, urljoin

from urllib.parse import unquote

import requests
from dotenv import load_dotenv
from flask import (Flask, abort, current_app, g, jsonify,
                   has_request_context, redirect, request, send_from_directory, session, url_for)
from flask_session import Session
from flask_limiter import Limiter
from flask_limiter.util import get_qualified_name, get_remote_address
from limits import RateLimitItem
from flask_wtf.csrf import CSRFProtect, generate_csrf
from sqlalchemy import text as _sa_text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm.attributes import set_committed_value
from werkzeug.exceptions import ServiceUnavailable

from db import (ACCOUNT_KIND_VOUCHER, ACCOUNT_KIND_WIKIMEDIA, AdminRole, Argument,
                ArgumentSideState, ArgumentVote, AuditEvent, CommandReceipt, ConsultationCounts,
                ConsultationRequest, ContentFlag, Conversation, ConversationLabel,
                ConversationBan, ConversationInvite, CopiedStatement, FeaturedStatement, Participant,
                Participation, PublishedReport, PublishedReportPDF, RecognitionLink, Reminder,
                ReminderDelivery, StatementPassSignal,
                ReminderOptIn, StatementProvenance,
                StatementRevision, StatementSimilarityScore, VoucherBatch, VoucherCode, db)
from polis_admin import (PolisParticipantClient, PolisParticipantError,
                         PolisServerClient, PolisServerError,
                         polis_server_config_error)
from http_pool import session as polis_http
from seed_csv import MAX_ROWS, MAX_TEXT_CHARS
from services import consultation_requests, explore_packs, similar_statements, statement_checks
from services import admin_dashboard, admin_labels, consultation_counts, moderation_log
from services.featured_visibility import verified_approved, visible_featured
from services.featured_correction import (
    CorrectionDuplicate, CorrectionNoOriginal, approved_texts, correct_statement, corrections,
    informed_seed_keys, match_key, with_latest,
)
from services.markdown_text import render_markdown
from services.statement_numbers import display_statement_number
from services.text_rules import clean_text, fits
from logging_setup import configure_logging
import i18n
import maintenance
from web_sessions import PublicReadSessions
from session_renewal import RenewableSessions, renew_session_id
from error_pages import maintenance_message, render_error_page
from api.v1 import (
    create_api_v1_blueprint, error_response, http_exception_json, is_api_request,
    register_api_error_handlers,
)
from services.identity import (
    create_voucher_participant, has_wikimedia_identity, reconcile_participant_login,
)
from services.access import (
    AccessRequired, check_access, conversation_gating_type, is_demo_conversation,
    is_gated_conversation,
)
from services.identity_reveal import (
    REVEAL_COOLDOWN_DAYS, REVEAL_WINDOW_DAYS, build_reveal_context as _reveal_context,
    reveal_identity as reveal_identity_command,
)
from services.informed_voting import build_informed_voting_state
from services import meta_report, opinion_results, report_pdf, reporting_rules
from services.phase_timeline import PHASE_OPERATIONS, build_phase_timeline
from services.phase_returns import build_phase_returns
from services import answer_views, statement_families
from services.results_report import (ReportPublished, build_results_report, mark_own_answers,
                                     mark_own_explore_answers, report_takes_own_explore_answers,
                                     stored_report_takes_own_answers, utc_iso)
from services.intermediate_results import build_intermediate_results
from services.invites import (
    InvitationNotInConversation, InvitationsClosed, InvitationsNotInEffect,
    add_conversation_invites, build_invitation_roster, claim_username_invites,
    invitations_in_effect, remove_conversation_invite,
)
from services.recognition import manage_links, read_link
from services.contributions import mark_report_contributions, own_contributions
from services.conversation_about import build_conversation_about
from services.conversation_lanes import (build_conversation_lane)
from services.conversation_workspace import build_conversation_workspace
from services.participations import (PseudonymSuggestionsUnavailable, join_conversation,
                                     practice_consent_key, practice_consent_needed,
                                     record_practice_consent, require_practice_consent)
from services.participation_entry import build_participation_entry
from services.explore import (ExploreGateway, ParticiapiSessionState,
                              ExploreUpstreamError, StatementAlreadyExists,
                              FAMILY_MIN_DISTANCE, build_explore_state,
                              normalise_statements)
from services.explore_votes import update_pass_signal
from services.vote_choices import POLIS_VALUES
from services.argument_mapping import build_argument_mapping_state
from services.arguments_version import organizer_reasons_open, uses_beta
from services.beta_features import switch_beta_feature
from services.reasons import (
    add_organizer_reason, build_reason_state, finish_statement, set_reason_tick,
)
from services.argument_commands import (
    set_argument_priority, skip_argument_contribution,
    submit_argument as submit_argument_command,
)
from services.content_flags import submit_content_flag
from services.vouchers import (
    BATCH_MAX_CODES, CODE_MAX_LENGTH, CODE_MIN_LENGTH, WEAK_CODE_LENGTH,
    AccessCodeRefused, AccessCodeSaveFailed, batch_summaries, classify_voucher,
    codes_from_lines,
    generate_voucher_codes, withdraw_code, withdraw_unused_codes,
    has_excluded_letters, import_voucher_codes, is_too_short, redeem_voucher_code,
    weak_codes,
)
from services.admin_participants import (
    ParticipantNotInConversation, build_admin_participant_roster,
    set_participant_access, withdraw_participant_access,
)
from services.admin_moderation import (
    FlagNotInConversation, build_admin_flag_queue, resolve_content_flag,
)
from services.admin_roles import (
    RoleParticipantNotFound, build_admin_role_roster,
    replace_conversation_roles,
)
from services.admin_settings import (
    apply_demo_access_settings, build_admin_settings,
    update_conversation_settings, update_new_statements_closed, update_recommendation_tier,
    update_reminder_channels,
)
from services import MW_USER_AGENT
from services.eligibility_policies import POLICY_CACHE, find_policy, public_policy, rules_at
from services.eligibility import refusal_detail as eligibility_refusal_detail
from services.admin_termination import (
    build_termination_state,
    delete_empty_conversation,
)
from services.admin_statements import (
    StatementModerationUpstreamFailed,
    ModerationPolicySaveFailed, ModerationPolicyUpstreamFailed,
    ModerationPolicyVerificationUnavailable,
    SeedAdvice, SeedImportValidationFailed, SeedStatementValidationFailed,
    StatementMetaUpstreamFailed,
    add_seed_statement, build_statement_workspace, import_seed_statements,
    moderate_statement, resolved_moderation_policy, set_statement_meta,
    set_statement_moderation_policy,
)
from services.admin_featured import (
    ArgumentNotInFeaturedWorkspace,
    FeaturedSourceUnavailable,
    build_featured_workspace, delete_featured_argument,
    remove_featured_statement, select_featured_statement,
    set_featured_argument_visibility,
)
from services.admin_catalog import (
    build_admin_catalog, build_admin_home,
    create_conversation as create_admin_conversation, set_global_admin,
    DuplicateSeedStatementsUnavailable, duplicate_fields, duplicate_statements,
)
from services.admin_activity import build_activity
from services.admin_audit import build_audit
from services.admin_tasks import build_tasks
from services.admin_lifecycle import (
    ScheduleInPast,
    advance_conversation_phase, build_admin_lifecycle, initialize_phase6,
    end_participation_early, publish_final_report, set_advanced_phases, set_conversation_archived,
    set_conversation_paused,
    set_phase_schedule,
)
from services.idempotency import (complete_command, release_reservation,
                                  request_digest, reserve_command)
from services.statements import (DerivativeSimilarityTooLow,
                                 StatementPreparationUnavailable,
                                 MetaStatementNotRewordable,
                                 NewStatementsClosed,
                                 StatementQuotaExceeded,
                                 UnknownParentStatement)
from services.reminder_test import (CHANNELS as REMINDER_CHANNELS, LOGIN_PREFIX,
                                    ReminderSettings, ReminderTestMessage,
                                    ReminderTestRefused, default_client_factory,
                                    login_settings, missing_login_parts, send_test_message)
from services.reminder_batch import (BatchBusy, ReminderNotFound, StaffRunReminder,
                                     UnknownReminderWiki, email_cap_from, home_wiki_locked)
from services.reminders import (can_send_reminders, over_unanswered_threshold,
                                unanswered_threshold_from)
from services import feature_preferences
from services import reminder_mail_check, reminder_mail_state, reminder_settings
from services.reminder_talk_check import (WINDOW_HOURS as TALK_CHECK_WINDOW_HOURS,
                                          default_client_for as talk_check_client_for,
                                          run_talk_check)
from services.reminder_messages import MessageSettings
from services.reminder_staff_run import (REFUSALS as STAFF_REMINDER_REFUSALS, run_staff_dry_run,
                                         run_staff_send,
                                         staff_state as staff_reminder_state)
from services import consultation_setup, reminder_participant_run, reminder_wikis, round_configuration
# The command's run: for participants, so in dry run (#576 part c). It takes no sender.
from services.reminder_participant_run import run as run_reminder_batch
from services import updates_download
from services.wiki_bot import WIKI_HOSTS

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env'))

_MW_USER_AGENT   = MW_USER_AGENT
_SPA_BUILD_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'spa')

# ── SPA shell: locale bootstrap ───────────────────────────────────────────────
# index.html is a build artifact served verbatim, which leaves two problems the SPA
# cannot fix from inside itself:
#
#   * `<html lang="en">` is wrong for every other locale, and MessageProvider can only
#     correct it after first paint — a screen reader that starts reading immediately has
#     already been told the document is English.
#   * The skip link and the loading fallback render BEFORE MessageProvider, which suspends
#     on the session query and then waits on the catalogue fetch. They cannot call msg(),
#     so they would stay English in a translated interface. The skip link in particular is
#     the first thing a keyboard or screen-reader user meets.
#
# The server already negotiates the locale for this request, so it stamps both onto the
# <html> tag: the attributes for the document, and the handful of pre-catalogue strings as
# data-* so the SPA can read them synchronously. Data attributes rather than an inline
# script deliberately — no CSP nonce to thread through, and nothing to execute.
# Messages the SPA needs before the catalogue exists, each with the English it falls back
# to. The fallback is not decoration: i18n.resolve() returns ⧼key⧽ for a message it cannot
# find, and stamping that marker would put it in the skip link — the first thing a keyboard
# or screen-reader user meets. Same discipline as error_pages._t.
_SPA_BOOTSTRAP_MESSAGES = {
    'skip': ('base-skip-to-content', 'Jump to content'),
    'loading': ('common-loading', 'Loading…'),
}
# Matched structurally, not as a literal: v2/static/spa is gitignored and built at deploy
# time, so a build tool that emits <html lang=en> or reorders attributes would silently turn
# this whole feature off. A miss is logged rather than passing quietly.
_HTML_OPEN_TAG_RE = re.compile(r'<html\b([^>]*)>', re.I)
# Attributes this stamp owns. Anything else on the tag — a build's class or
# data-build, a framework hook — is carried through untouched: replacing the whole
# tag would drop it silently, with count==1 reporting success.
_STAMPED_ATTR_RE = re.compile(r'\s*\b(?:lang|dir|data-msg-[a-z-]+)\s*=\s*(?:"[^"]*"|\'[^\']*\'|[^\s>]+)', re.I)
# A ?uselang value reaches banana-i18n on the client, which throws on anything that is not a
# well-formed language tag — inside the provider that wraps every route, with no error
# boundary above it, so the page goes blank. `en_US` is exactly what someone reaching for the
# inspection door types. Gate the shape here and identically on the client (USELANG_RE in
# i18n/messages.tsx), so both ends reject the same inputs; this is stricter than banana's own
# check, which makes the crash unreachable while leaving qqx, he and pt-br through.
_USELANG_RE = re.compile(r'^[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8}){0,3}$')

_spa_shell_cache: dict = {}


def _spa_shell_document() -> str:
    """index.html from disk, memoised on mtime so a deploy is picked up without a restart."""
    path = os.path.join(_SPA_BUILD_DIR, 'index.html')
    stamp = os.path.getmtime(path)
    if _spa_shell_cache.get('stamp') != stamp:
        with open(path, encoding='utf-8') as handle:
            _spa_shell_cache.update(stamp=stamp, body=handle.read())
    return _spa_shell_cache['body']


def _spa_bootstrap_text(key: str, english: str, locale: str) -> str:
    """The catalogue's text, or the English original if it cannot supply one."""
    text = i18n.resolve(key, locale)
    return english if text.startswith(i18n._MISSING_L) else text


def _spa_shell_response():
    """The built shell with this request's locale stamped into <html>."""
    try:
        document = _spa_shell_document()
    except (OSError, ValueError):
        # Missing, unreadable, or not valid UTF-8 (UnicodeDecodeError is a ValueError). Fall
        # back to the plain static send so the existing 404-to-error-page path still applies:
        # this hook must not be the reason a broken deploy stops answering.
        return send_from_directory(_SPA_BUILD_DIR, 'index.html')

    locale = g.get('locale') or current_app.config['DEFAULT_LOCALE']
    attrs = [
        f'lang="{html.escape(locale, quote=True)}"',
        f'dir="{html.escape(g.get("dir") or "ltr", quote=True)}"',
    ]
    for name, (key, english) in _SPA_BOOTSTRAP_MESSAGES.items():
        text = _spa_bootstrap_text(key, english, locale)
        attrs.append(f'data-msg-{name}="{html.escape(text, quote=True)}"')

    def _stamp(match):
        kept = _STAMPED_ATTR_RE.sub('', match.group(1)).strip()
        return f'<html {" ".join(attrs)}{" " + kept if kept else ""}>'

    stamped, count = _HTML_OPEN_TAG_RE.subn(_stamp, document, count=1)
    if not count:
        current_app.logger.warning(
            'SPA shell has no <html> tag to stamp; serving it unlocalised (locale=%s)', locale)
    document = stamped

    response = current_app.make_response(document)
    response.headers['Content-Type'] = 'text/html; charset=utf-8'
    # no-cache, not no-store: the body varies by locale so it must revalidate, but no-store
    # would also make the page bfcache-ineligible in Chrome, so every Back would cold-boot
    # React and re-announce the loading status. Vary covers the negotiation inputs, and the
    # ETag is computed over the stamped body so it is already locale-specific.
    response.headers['Cache-Control'] = 'private, no-cache'
    response.headers['Vary'] = 'Cookie'
    response.add_etag()
    return response.make_conditional(request)


class _FirstParagraph(HTMLParser):
    """Collects the text of the first paragraph of sanitised introduction HTML."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.done = False

    def handle_endtag(self, tag):
        if tag == 'p' and ''.join(self.parts).strip():
            self.done = True

    def handle_data(self, data):
        if not self.done:
            self.parts.append(data)


def _intro_excerpt(intro_html: str | None, limit: int = 300) -> str:
    """Plain text of the first paragraph of an introduction, cut at a word near *limit*.

    Unescaped: the caller escapes it for the page it goes into.
    """
    if not intro_html:
        return ''
    parser = _FirstParagraph()
    parser.feed(intro_html)
    parser.close()
    text = ' '.join(''.join(parser.parts).split())
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(' ', 1)[0] or text[:limit]
    return cut.rstrip(' ,.;:') + '…'


def _keep_other_params(path: str, **first) -> str:
    """*path* with *first*, then this request's query parameters except the code.

    Every voucher hop drops ``v`` and keeps the rest, so ``?uselang=`` and the
    like survive the redirects; a language that is not enabled has no cookie to
    fall back on.
    """
    pairs = list(first.items()) + [
        (key, value) for key, value in request.args.items(multi=True) if key != 'v'
    ]
    return f'{path}?{urlencode(pairs)}' if pairs else path


_CONVERSATION_PAGE_RE = re.compile(r'/c/([^/]+)')
_ACCESS_CODE_PAGE_RE = re.compile(r'/c/[^/]+/v')


def _linked_voucher_redirect():
    """Accept a voucher link on the conversation page itself: /c/<slug>?v=<code>.

    The code is handed to the code page (/c/<slug>/v), which takes it out of the
    address and sends it to the entry API, so rate limits, gating and the identity
    checks stay in one place. Nothing is redeemed here. On a conversation that takes no
    codes the parameter is dropped, so a stray code never lingers in the
    address bar. Returns None when the request carries no code.
    """
    code = request.args.get('v', '')
    match = _CONVERSATION_PAGE_RE.fullmatch(request.path)
    if not code.strip() or match is None:
        return None
    slug = match.group(1)
    conv = Conversation.query.filter_by(slug=slug).first()
    if conv is not None and _takes_access_codes(conv):
        return redirect(_keep_other_params(_path_conversation(slug, page='v'), v=code))
    return redirect(_keep_other_params(_path_conversation(slug)))


# Every logout leaves a one-time note for the page it lands on (#514): "You are logged
# out.", plus, for a single-consultation (voucher) account, how to come back to it, or
# that its code is no longer valid. The session keeps only which note to show, never a
# code or a consultation: the database holds only a code's HMAC, and neither the session,
# a log line nor a page carries the plaintext after redemption. The note is taken out of
# the session by the page that shows it: the SPA, through /api/v1/session.
LOGOUT_NOTICE_KEY = 'logout_notice'
LOGOUT_NOTICES = ('logged-out', 'voucher', 'revoked')


def _reset_session() -> None:
    """Empty the session for a new identity, with a new CSRF secret already in it.

    Flask-Session writes back every request's whole session, so requests that run side by
    side race: the last one to finish decides what is stored. A session left without a
    CSRF secret gets one from the SPA's GET /api/v1/session, and a request that read the
    session before that and finishes after it erases it again; every form then fails with
    csrf_failed until a reload (staging 2026-10-16, the join form after a Wikimedia login).
    With the secret written here, in the request that clears the session, every later
    copy of the session carries it. The session is never empty after this, so at logout
    Flask-Session keeps the stored session and its cookie instead of deleting them.

    The new identity also gets a new session id, so a request that began under the old
    one cannot write the old login back (session_renewal.py)."""
    session.clear()
    g.pop('participant', None)  # discard any identity resolved before logout or a switch
    renew_session_id(session)
    g.pop(current_app.config['WTF_CSRF_FIELD_NAME'], None)  # this request's signed token
    generate_csrf()


def _start_voucher_session(participant) -> None:
    """One identity per browser session (#368): nothing from a previous login,
    demo guest or voucher account survives into the voucher session."""
    _reset_session()
    session['xid'] = participant.xid
    session['emailable'] = False


def _signed_in_voucher_account():
    """The voucher account signed in in this browser now, or None."""
    current = _current_participant()
    if current is None or current.account_kind != ACCOUNT_KIND_VOUCHER or current.is_demo:
        return None
    if 'username' in session:
        return None
    return current


def _leave_logout_notice(kind: str) -> None:
    """Queue the one-time logout note. Call after the session is cleared or replaced."""
    session[LOGOUT_NOTICE_KEY] = kind


def take_logout_notice() -> str | None:
    """The queued logout note, removed from the session as it is read."""
    kind = session.pop(LOGOUT_NOTICE_KEY, None)
    return kind if kind in LOGOUT_NOTICES else None


def _without_voucher_code(path: str) -> str:
    """*path* without a ``v`` query parameter: a code never rides along to a next page."""
    parts = urlparse(path)
    if not parts.query:
        return path
    pairs = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != 'v']
    return parts._replace(query=urlencode(pairs)).geturl()


def _protect_voucher_account():
    """Require an explicit logout before using a different identity (#514).

    Run before dispatch, including on GETs that otherwise create a practice
    guest or start OAuth. The code-entry API has its own confirmation step.
    Unrelated public reads stay available on the same terms as signed out.
    """
    login = request.endpoint in {'login', 'oauth_callback', 'dev_login', 'dev_fake_login'}
    if not login and request.blueprint != 'api_v1':
        return None
    if not session.get('xid') or session.get('username') or _is_demo_session():
        return None
    if request.endpoint in {
        'api_v1.get_session', 'api_v1.openapi_spec', 'api_v1.get_messages',
        'api_v1.view_recognition',  # An unlisted public credit never changes identity.
        'api_v1.get_access_code_page', 'api_v1.enter_access_code_route',
        # Own-account options (#677) never select a different identity.
        'api_v1.get_feature_preferences', 'api_v1.put_feature_preferences',
    }:
        return None
    account = _signed_in_voucher_account()
    if account is None:
        return None
    if login:
        # Never pass OAuth parameters, login tokens or voucher codes along.
        target = _safe_redirect(request.args.get('next', ''), '/consultations')
        return redirect('/switch-account?' + urlencode({'next': _without_voucher_code(target)}))
    if request.endpoint == 'api_v1.get_conversation_lane' and request.args.get('space') != 'demo':
        return None
    slug = (request.view_args or {}).get('slug')
    if slug and request.path.startswith('/api/v1/conversations/') and request.endpoint not in {
        'api_v1.get_identity_reveal', 'api_v1.create_identity_reveal',
        'api_v1.create_results_report_regeneration',
        'api_v1.create_results_report_withdrawal',
    }:
        conversation = Conversation.query.filter_by(slug=slug).first_or_404()
        if conversation.id == account.conversation_id:
            return None
        if request.endpoint == 'api_v1.get_conversation_about' and (
                conversation.closed_at or not is_gated_conversation(conversation)):
            return None
        if conversation.closed_at and request.endpoint in {
            'api_v1.get_results_report', 'api_v1.get_results_report_version',
            'api_v1.get_results_report_pdf',
            'api_v1.get_moderation_log',
        }:
            return None
    return error_response(
        'logout_required', 'Log out of the single-consultation account to continue.', 403)


def _voucher_identity_conflict(conv, target) -> str | None:
    """How the identity already in this session relates to the voucher entry.

    ``None``: nothing to lose (no session, a demo guest, or the same account).
    ``'joined'``: this browser already takes part here with another voucher, and
    the code would mint a second account, which #368 refuses.
    ``'switch'``: another account would be logged out; ask first.
    """
    current = _current_participant()
    if 'username' in session:
        return 'switch'
    if current is None or current.is_demo:
        return None
    if target is not None and current.id == target.id:
        return None
    if (current.account_kind == ACCOUNT_KIND_VOUCHER
            and current.conversation_id == conv.id and target is None):
        return 'joined'
    return 'switch'


def _voucher_not_valid(code: str) -> AccessCodeRefused:
    """One answer for wrong, revoked, expired-unused and in-flight codes alike.

    Codes may be imported in any shape, so nothing is refused before the lookup.
    The only variation depends on what was sent, never on the code's state: a
    code with I, L, O or U gets a hint about 1 and 0.
    """
    g.voucher_attempt_failed = True  # spends the failed-attempt budget below
    return AccessCodeRefused('invalid', {'excludedLetters': has_excluded_letters(code)})


# Failed-attempt budget for voucher entry (#368): it locks out the guesser,
# never the consultation. Only misses are counted, so people entering valid
# codes never trip it. After 3 wrong codes in a minute a browser session (or
# signed-in account) waits until the minute is up, per consultation; the answer
# is access_code_throttled (429 + Retry-After), no code is locked or invalidated.
# It does not depend on the client address, which Toolforge may not pass (#411);
# an IP-based lockout is tracked in #458. Someone who discards their cookie can
# keep guessing, capped only by the site-wide unauthenticated limit.
_VOUCHER_SESSION_FAILURE_LIMIT = '3 per minute'


def _voucher_limit_setting(name: str, default: str) -> str:
    return current_app.config.get(name) or os.environ.get(name, '').strip() or default


def _voucher_session_failure_limit() -> str:
    return _voucher_limit_setting('VOUCHER_SESSION_FAILURE_LIMIT', _VOUCHER_SESSION_FAILURE_LIMIT)


def _voucher_slug() -> str:
    return (request.view_args or {}).get('slug', '')


def _voucher_session_budget_key() -> str:
    """This browser session (or signed-in account) on this process."""
    # The budget follows the browser session, so a browser that has none yet gets one
    # here: a CSRF token in the session makes it last beyond this request. The code
    # page already has one from /api/v1/session; the server-rendered form used to
    # start it the same way.
    generate_csrf()
    identity = _ratelimit_digest(_ratelimit_account_or_session_identity())
    return f'session:{_voucher_slug()}:{identity}'


def _voucher_attempt_failed(_response) -> bool:
    return bool(g.get('voucher_attempt_failed'))


def _voucher_throttled(request_limit):
    """The entry route's own 429: how long to wait, and nothing about the code."""
    wait = max(1, int(request_limit.reset_at - time.time()))
    response, status = error_response(
        'access_code_throttled', 'Too many wrong access codes. Wait and try again.', 429,
        details={'retryAfterSeconds': wait},
    )
    response.status_code = status
    response.headers['Retry-After'] = str(wait)
    return response


def _link_resume_ended(voucher) -> bool:
    """True once the code's batch no longer lets a link sign its holder back in (#412)."""
    until = voucher.batch.link_resume_until if voucher.batch is not None else None
    if until is None:
        return False
    if until.tzinfo is not None:
        until = until.astimezone(timezone.utc).replace(tzinfo=None)
    return datetime.now(timezone.utc).replace(tzinfo=None) >= until


def _voucher_switch_details(conv) -> dict:
    """What the switch question shows: which account would be logged out, and which
    consultation the code is for.

    A Wikimedia account stays logged in at Wikimedia itself. Another
    single-consultation account is named by its own consultation, which is also where
    Cancel goes.
    """
    current_voucher = _signed_in_voucher_account()
    own = (db.session.get(Conversation, current_voucher.conversation_id)
           if current_voucher is not None else None)
    return {
        'current': 'access-code' if own is not None else 'wikimedia',
        'currentConsultation': (
            {'title': own.title, 'href': _path_conversation(own.slug)}
            if own is not None else None),
        'consultation': {'title': conv.title, 'excerpt': _intro_excerpt(render_markdown(conv.intro_text))},
    }


def _access_code_page_limits(view):
    """The limits on the code page's read: its own, and the site-wide ceiling for
    unauthenticated entry points. The read's own limit is counted per browser session,
    so a visitor who drops the cookie starts afresh; the ceiling is one shared count."""
    return _unauthenticated_site_limit()(limiter.limit('120 per minute')(view))


def _access_code_entry_limits(view):
    """The limits on entering a code: the site-wide ceiling for unauthenticated entry
    points, and the failed-attempt budget."""
    budget = limiter.limit(
        _voucher_session_failure_limit, key_func=_voucher_session_budget_key,
        scope='voucher-failures-session', deduct_when=_voucher_attempt_failed,
        on_breach=_voucher_throttled)
    return _unauthenticated_site_limit()(budget(view))


def _asks_access_codes(conv) -> bool:
    """Whether new people get in with an access code."""
    return is_gated_conversation(conv) and conversation_gating_type(conv) == 'voucher'


def _takes_access_codes(conv) -> bool:
    """Whether the code page works here: codes are asked for, or people joined with one
    before access changed and sign back in with it (#556)."""
    return _asks_access_codes(conv) or (not is_demo_conversation(conv) and db.session.query(
        VoucherCode.query
        .join(VoucherBatch, VoucherCode.batch_id == VoucherBatch.id)
        .join(Participation, Participation.participant_id == VoucherCode.participant_id)
        .filter(VoucherBatch.conversation_id == conv.id,
                Participation.conversation_id == conv.id,
                VoucherCode.status == 'redeemed').exists()
    ).scalar())


def _voucher_conversation(slug: str):
    """The consultation behind *slug* if it takes access codes; 404 otherwise."""
    conv = Conversation.query.filter_by(slug=slug).first()
    if conv is None or not _takes_access_codes(conv):
        abort(404)
    return conv


def _access_code_page_api_payload(slug: str) -> dict:
    """What the code page shows before a code is entered: the consultation's title."""
    conv = _voucher_conversation(slug)
    return {
        'title': conv.title,
        'links': {'conversation': _path_conversation(conv.slug)},
    }


def _enter_access_code_api_payload(slug: str, body: dict) -> dict:
    conv = _voucher_conversation(slug)
    try:
        result = _voucher_submit(conv, body['code'], confirmed=body.get('confirm') is True,
                                 linked=body.get('linked') is True)
    except AccessCodeRefused as exc:
        # Valid codes awaiting a switch confirmation can spend the rate limit
        # without being wrong codes. Count only the generic invalid answer.
        if exc.reason == 'invalid':
            admin_dashboard.record_code_entry(conv.id, accepted=False)
        raise
    admin_dashboard.record_code_entry(conv.id, accepted=True)
    return result


def _voucher_submit(conv, code: str, *, confirmed: bool, linked: bool = False) -> dict:
    """Redeem or resume *code* on *conv* and start its session.

    Returns where the holder goes next. Raises :class:`AccessCodeRefused` when nobody
    is signed in; no refusal carries the code. *linked* is a code that arrived in an
    address (?v=); after its batch's link_resume_until it no longer resumes an
    account, it has to be typed (#412).
    """
    if not code.strip():
        raise AccessCodeRefused('empty')
    # Shorter than any code can be: say so, and don't count it as a guess.
    if is_too_short(code):
        raise AccessCodeRefused('too-short', {'minLength': CODE_MIN_LENGTH})

    entry = classify_voucher(code, conv.id)
    # Where codes are no longer asked for, a code only signs back in who joined with it.
    if entry.outcome == 'invalid' or not (
            _asks_access_codes(conv) or entry.participant is not None
            and Participation.query.filter_by(
                participant_id=entry.participant.id, conversation_id=conv.id).first()):
        raise _voucher_not_valid(code)

    # A link past its batch's resume date asks for the code to be typed, unless this
    # browser is already that account. The answer reveals that the code is valid, so
    # it spends the failed-attempt budget like a miss.
    if linked and entry.outcome == 'resume' and _link_resume_ended(entry.voucher):
        current = _current_participant()
        if current is None or current.id != entry.participant.id:
            g.voucher_attempt_failed = True
            raise AccessCodeRefused('link-ended')

    # Both answers below reveal that the code is valid without using it, so they
    # spend the failed-attempt budget like a miss: otherwise a signed-in browser
    # could test codes unthrottled.
    conflict = _voucher_identity_conflict(conv, entry.participant)
    if conflict == 'joined':
        g.voucher_attempt_failed = True
        raise AccessCodeRefused('already-joined')
    if conflict == 'switch' and not confirmed:
        g.voucher_attempt_failed = True
        raise AccessCodeRefused('switch-required', _voucher_switch_details(conv))

    # The account this switch logs out gets the logout note on the next page (#514).
    previous = _current_participant() if conflict == 'switch' else None
    previous_kind = 'voucher' if _signed_in_voucher_account() is not None else 'logged-out'
    participant = entry.participant
    if entry.outcome == 'redeem':
        participant = redeem_voucher_code(
            entry.voucher, conv.id,
            lambda: create_voucher_participant(
                conversation_id=conv.id,
                xid=_derive_xid(f'voucher:{secrets.token_urlsafe(16)}'),
            ),
        )
        if participant is None:
            raise _voucher_not_valid(code)

    _start_voucher_session(participant)
    if conflict == 'switch' and (previous is None or previous.xid != participant.xid):
        _leave_logout_notice(previous_kind)
    return {'links': {'conversation': _path_conversation(conv.slug)}}


_POLIS_ID_RE     = re.compile(r'^[A-Za-z0-9]{6,20}$')
_SLUG_RE         = re.compile(r'^[a-z0-9]+(?:-[a-z0-9]+)*$')
_REDIS_RATELIMIT_SCHEMES = ('redis://', 'rediss://')
_MIN_RATELIMIT_IDENTITY_SECRET_LEN = 32
_XID_HMAC_VERSION = 2
_MIN_STAGING_DEV_TOKEN_LEN = 32


def _read_secret(name: str) -> str:
    """Read from /run/secrets/wiki-polis/<name> (Kubernetes) or fall back to env var."""
    file_path = f'/run/secrets/wiki-polis/{name}'
    if os.path.exists(file_path):
        with open(file_path) as f:
            return f.read().strip()
    return os.environ.get(name.upper().replace('-', '_'), '')


def _split_csv(value: str) -> list[str]:
    return [v.strip() for v in (value or '').split(',') if v.strip()]


def _truthy(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or '').strip().lower() in ('1', 'true', 'yes', 'on')


def _claim_invites_at_login(participant) -> None:
    """Bind invitations made by user name before this account existed (see
    services.invites.claim_username_invites). Logged by participant id only."""
    claimed = claim_username_invites(db.session, mw_user_id=participant.mw_user_id,
                                     mw_username=participant.mw_username)
    if claimed:
        current_app.logger.info('login bound %d invitation(s) to participant %s',
                                claimed, participant.id)


def _derive_xid(subject: str) -> str:
    """Keyed participant xid derivation (#96).

    Version 1 used plain sha256(mw_user_id), which is enumerable because Wikimedia
    user ids are sequential. HMAC keeps the live Particiapi identifier stable within
    one deployment without making it recomputable from public user ids.
    """
    secret = current_app.config.get('XID_HASH_SECRET') or current_app.config['SECRET_KEY']
    return hmac.new(str(secret).encode(), str(subject).encode(), hashlib.sha256).hexdigest()


def _is_staging_toolforge_app(app: Flask) -> bool:
    tool_name = (
        os.environ.get('TOOL_NAME')
        or os.environ.get('TOOLFORGE_TOOL_NAME')
        or ''
    ).strip()
    if tool_name == 'wiki-polis-dev':
        return True
    if os.environ.get('WIKI_POLIS_ENV', '').strip().lower() == 'staging':
        return True
    hosts = app.config.get('TRUSTED_HOSTS') or []
    if isinstance(hosts, str):
        hosts = _split_csv(hosts)
    return 'wiki-polis-dev.toolforge.org' in hosts


def _staging_dev_login_token(username: str, secret: str) -> str:
    return hmac.new(secret.encode('utf-8'), username.encode('utf-8'), hashlib.sha256).hexdigest()


ADMIN_USERS = [u.strip() for u in _read_secret('admin-users').split(',') if u.strip()]

_REVEAL_COOLDOWN_DAYS = REVEAL_COOLDOWN_DAYS
_REVEAL_WINDOW_DAYS = REVEAL_WINDOW_DAYS
_DEMO_MW_ID_MIN = -2_000_000_000
_DEMO_MW_ID_MAX = -1_000_000_000
_LAST_ENGAGEMENT_THROTTLE = timedelta(minutes=5)

# ── Phase 6 results ───────────────────────────────────────────────────────────

class _UnsupportedReportCohort(ServiceUnavailable):
    description = 'Participant exclusions cannot be applied consistently.'


@dataclasses.dataclass(frozen=True)
class Phase6ResultsFilter:
    """Moderation exclusions applied uniformly across all Phase 6 result surfaces.

    excluded_tids: Phase 6 Polis statement tids to suppress (statements hidden via
      admin moderation after Phase 6 init, e.g. de-featured mid-round), plus
      the Phase 6 copies of hidden Explore statements. Each round numbers its
      own statements. Explore-only reports use the same structure with Explore ids.

    excluded_pids: reserved snapshot field. A ban stops future participation and
      retains every response. Polis ids are local to one round, and its opinion
      groups cannot be recalculated for an arbitrary subset of voters (#660).
    """
    excluded_tids: frozenset  # frozenset[int]
    excluded_pids: frozenset  # frozenset[int]

    def __post_init__(self):
        # A filter must be safe before any aggregate, cache or preview can use it.
        if self.excluded_pids:
            raise _UnsupportedReportCohort()

    @staticmethod
    def check_cohort(snapshot) -> None:
        """Check both rounds, including a round this viewer would not otherwise read."""
        if not reporting_rules.supports_snapshot_cohort(snapshot):
            raise _UnsupportedReportCohort()

    @classmethod
    def empty(cls) -> 'Phase6ResultsFilter':
        return cls(excluded_tids=frozenset(), excluded_pids=frozenset())

    def to_snapshot(self) -> dict:
        return {
            'excluded_tids': sorted(int(tid) for tid in self.excluded_tids),
            'excluded_pids': sorted(int(pid) for pid in self.excluded_pids),
        }

    @classmethod
    def from_snapshot(cls, data) -> 'Phase6ResultsFilter':
        if not isinstance(data, dict):
            return cls.empty()
        cls.check_cohort(data)
        return cls(
            excluded_tids=frozenset(int(tid) for tid in data.get('excluded_tids', [])),
            excluded_pids=frozenset(),
        )


# ── Phase 6 results aggregate cache ───────────────────────────────────────────
# The results / report surfaces recompute ~5 Postgres + Particiapi round trips per
# view, and the aggregate is identical for every viewer. Memoise the fetched
# aggregate (NOT the assembled result — the per-participant overlay stays
# per-request) for a short TTL so a Results-tab spike collapses to ~one fetch per
# TTL per conversation. In-process only (no Redis); a few duplicate fetches per pod
# per TTL are fine. Set PHASE6_RESULTS_CACHE_TTL=0 to disable (tests do this).
_PHASE6_AGG_TTL = float(os.environ.get('PHASE6_RESULTS_CACHE_TTL', '30'))
_phase6_agg_cache: dict = {}
_phase6_agg_lock = threading.Lock()

# Phase-6 vote-session bootstrap coordination (#275 thread-safety). Under threaded
# workers, two concurrent first-time Phase-6 votes from the SAME participant could
# each POST create=true and mint two different Polis uids — which the aggregate's
# COUNT(DISTINCT pid) would then count as two voters. We serialize the first bootstrap
# per (xid, conversation) within a worker and share the resulting session token via a
# process-local cache (each request holds its own Flask-session copy, so re-reading the
# session under the lock is not enough). Cross-process double-bootstrap predates the
# threading change (multi-process workers already allowed it); the complete cross-worker
# fix is to bind the Phase-6 session to the trusted-sub subject (idempotent uid).
_p6_bootstrap_locks: dict = {}
_p6_bootstrap_locks_guard = threading.Lock()
_p6_session_cache: dict = {}  # (xid, conv_id) -> ParticiapiSessionState.to_dict()


def _p6_bootstrap_lock(key):
    with _p6_bootstrap_locks_guard:
        lock = _p6_bootstrap_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _p6_bootstrap_locks[key] = lock
        return lock


def _phase6_agg_cached(key, producer, cacheable=None):
    """Return producer()'s value, memoised per key for _PHASE6_AGG_TTL seconds.

    TTL <= 0 disables caching. The producer runs outside the lock, so a burst may
    recompute a few times before the entry is warm — acceptable, and it keeps one
    slow fetch from blocking every other viewer.

    `cacheable`, if given, is called with the produced value; the value is cached
    only when it returns truthy. Used to avoid memoising a transient/degraded fetch
    (e.g. a momentary Postgres failure) for the full TTL.
    """
    ttl = _PHASE6_AGG_TTL
    if ttl <= 0:
        return producer()
    now = time.monotonic()
    with _phase6_agg_lock:
        hit = _phase6_agg_cache.get(key)
        if hit is not None and hit[0] > now:
            return hit[1]
    value = producer()
    if cacheable is None or cacheable(value):
        with _phase6_agg_lock:
            _phase6_agg_cache[key] = (now + ttl, value)
    return value


def _invalidate_phase6_results_cache(conv=None) -> None:
    """Drop cached Phase 6 aggregates — all, or just one conversation's.

    Called on transitions that change what results should show (phase toggles,
    close). The short TTL bounds staleness even without an explicit call; keys are
    (p6_zinvite, ...), so a per-conversation drop matches on the first element.
    """
    with _phase6_agg_lock:
        if conv is None:
            _phase6_agg_cache.clear()
            _answer_read_failures.clear()
            return
        z = conv.phase6_polis_conversation_id
        if z:
            for cache in (_phase6_agg_cache, _answer_read_failures):
                for k in [k for k in cache if k and k[0] == z]:
                    cache.pop(k, None)


def _sort_by_shift(statements: list[dict]) -> None:
    """Order report rows by the size of their cross-round shift, largest first."""
    statements.sort(
        key=lambda s: abs(s['shift']) if s['shift'] is not None else -1,
        reverse=True,
    )


def _build_phase6_results(
    conv,
    participation,
    results_filter: 'Phase6ResultsFilter | None' = None,
    *,
    include_initial: bool = True,
) -> dict | None:
    """Build the unified Phase 6 results object used by all result surfaces.

    Returns None if Phase 6 is not initialised or has no confirmed statements.

    The returned dict has shape:
      {
        'statements': [{
          'text', 'fs_id',
          'p2': {n_agree, n_disagree, n_pass, n_voters} | None,   # exact counts, unfloored:
          'p6': {n_agree, n_disagree, n_pass, n_voters},          #   never serve them as they are;
                                     #   services.results_report applies the reporting rules
          'shift': int | None,       # aggregate: P6 minus P2 agree share in whole points, None
                                     #   below the floor in either round (population comparison,
                                     #   rather than individual-level change)
          'my_p2_vote': int | None,  # raw Polis vote; None if participation absent or PG unavail
          'my_p6_vote': int | None,
        }],
        'p6_participants': int | None,
        'p2_participants': int | None,
        'filter': Phase6ResultsFilter,
        'source_divergence': float | None,  # abs diff between PG count and Particiapi count
        'is_preliminary': bool,   # True while conversation is still active
        'clusters': list | None,  # from Particiapi get_results on the Phase 6 zinvite
        'pg_available': bool,
      }

    Data sources:
      - Primary: PolisServerClient Postgres queries (votes_latest_unique).
      - Comparison/clusters: ParticiAPIClient.get_results(phase6_zinvite).
    Moderation is applied via results_filter before any aggregation.
    If Postgres is unavailable, vote counts fall back to None (surfaces degrade
    gracefully) but cluster data from Particiapi is still returned.
    """
    if not conv.phase6_polis_conversation_id:
        return None

    filt = results_filter or Phase6ResultsFilter.empty()

    # Confirmed featured statements, excluding any whose Phase 6 tid is suppressed.
    confirmed = [
        fs for fs in FeaturedStatement.query.filter_by(
            conversation_id=conv.id, confirmed_by_admin=True
        ).all()
        if fs.phase6_polis_statement_id is not None
        and fs.phase6_polis_statement_id not in filt.excluded_tids
        and fs.statement_text
    ]
    if not confirmed:
        return None

    p6_zinvite = conv.phase6_polis_conversation_id
    p2_zinvite = conv.polis_id
    excluded_pids = list(filt.excluded_pids)
    allowed_p6_tids = [fs.phase6_polis_statement_id for fs in confirmed]

    client = _polis_server_client()

    # Phase 2 counts keyed by polis_statement_id (Phase 2 tid).
    p2_tids = (
        [fs.polis_statement_id for fs in confirmed if fs.polis_statement_id is not None]
        if include_initial else []
    )

    # ── Aggregate fetches (cached) ────────────────────────────────────────────
    # ~5 Postgres/Particiapi round trips, identical for every viewer. Memoise them
    # for a short TTL (see _phase6_agg_cached). The per-participant overlay below
    # stays per-request, outside the cache.
    def _fetch_phase6_aggregate():
        p6c = client.get_round_vote_counts(p6_zinvite, allowed_p6_tids, excluded_pids)
        p6t = client.get_round_participant_count(p6_zinvite, excluded_pids)
        pg_ok = p6c is not None
        p2c = p2t = None
        if p2_tids and pg_ok:
            p2c = client.get_round_vote_counts(p2_zinvite, p2_tids, excluded_pids)
            p2t = client.get_round_participant_count(p2_zinvite, excluded_pids)
        pa = None
        try:
            pa = PolisParticipantClient(
                current_app.config['PARTICIAPI_BASE']).get_results(p6_zinvite)
        except Exception:
            current_app.logger.exception(
                'Particiapi get_results failed for Phase 6 zinvite %s', p6_zinvite)
        return {'p6_counts': p6c, 'p6_total': p6t, 'pg_available': pg_ok,
                'p2_counts_raw': p2c, 'p2_total': p2t, 'pa_results': pa}

    _agg = _phase6_agg_cached(
        (p6_zinvite, p2_zinvite, tuple(sorted(allowed_p6_tids)),
         tuple(sorted(p2_tids)), tuple(sorted(excluded_pids))),
        _fetch_phase6_aggregate,
        # Don't memoise a degraded fetch (transient Postgres failure) for the full TTL.
        cacheable=lambda v: v['pg_available'],
    )
    p6_counts             = _agg['p6_counts']
    corrected_by_tid      = corrections(db.session, conv.id)
    p6_total_participants = _agg['p6_total']
    pg_available          = _agg['pg_available']
    p2_counts_raw         = _agg['p2_counts_raw']
    p2_total_participants = _agg['p2_total']
    pa_results            = _agg['pa_results']

    # No own answers here: this builder serves every viewer and the report preview.
    # The participant results route adds the requesting participant's own answers to
    # its own copy of the rows (_with_own_answers, #229). Opinion groups stay out of the
    # personal view: nothing here reads group membership.
    my_p2_votes: dict[int, int] = {}
    my_p6_votes: dict[int, int] = {}
    personal_lens_available = False

    clusters = None
    source_divergence = None
    if pa_results:
        clusters = pa_results.get('groups') or None
        # Sanity-check: compare Particiapi participant count vs Postgres count.
        pa_n = None
        if pa_results.get('majority'):
            # Particiapi doesn't expose a participant count directly in majority.
            # Use groups n_members sum as a proxy when available.
            groups = pa_results.get('groups') or []
            if groups:
                pa_n = sum(g.get('n_members', 0) for g in groups)
        if pa_n and p6_total_participants:
            # Particiapi's groups can still hold the Polis system account, which the
            # Postgres count leaves out (Q173): allow for that one participant.
            excess = pa_n - p6_total_participants
            source_divergence = min(abs(excess), abs(excess - 1)) / max(p6_total_participants, 1)
            if source_divergence > 0.05:
                current_app.logger.warning(
                    'Phase 6 source divergence %.1f%% for conv %s '
                    '(PG=%d, Particiapi=%d) — may indicate moderation sync lag',
                    source_divergence * 100, conv.slug, p6_total_participants, pa_n,
                )

    # ── Build per-statement rows ──────────────────────────────────────────────
    statements = []
    for fs in confirmed:
        p6_tid = fs.phase6_polis_statement_id
        p2_tid = fs.polis_statement_id

        p6_row = (p6_counts or {}).get(p6_tid, {'n_agree': 0, 'n_disagree': 0, 'n_pass': 0, 'n_voters': 0})
        p2_row = (p2_counts_raw or {}).get(p2_tid, None) if p2_tid is not None else None

        # From the exact shares, rounded once; withheld unless both rounds pass the floor.
        shift = (
            reporting_rules.shift(
                p2_row['n_agree'], p2_row['n_voters'], p6_row['n_agree'], p6_row['n_voters'],
            ) if p2_row else None
        )

        corrected = corrected_by_tid.get(p2_tid)
        statements.append({
            'text':        corrected.latest if corrected else fs.statement_text,
            # A corrected statement's round-1 text (#600), for the report's diff.
            'original_text': corrected.original if corrected else None,
            'fs_id':       fs.id,
            # The row's identity in the report (#760): the Explore round's statement id.
            'statement_id': p2_tid,
            'number':      p2_tid,
            'p6': dict(p6_row),
            'p2': dict(p2_row) if p2_row else None,
            'shift':       shift,
            'my_p2_vote':  my_p2_votes.get(p2_tid),
            'my_p6_vote': my_p6_votes.get(p6_tid),
            'my_group_votes': None,  # withheld until the #233 privacy gate is defined
        })

    if conv.closed_at:
        # The final Report may rank statements by its cross-round comparison.
        _sort_by_shift(statements)
    else:
        # Preliminary output is single-round; its order must not encode P2-to-P6 deltas.
        statements.sort(key=lambda s: s['fs_id'])

    return {
        'statements':            statements,
        'p6_participants':       p6_total_participants,
        'p2_participants':       p2_total_participants,
        'initial_round':         include_initial,
        'personal_lens_available': personal_lens_available,
        'filter':                filt,
        'source_divergence':     source_divergence,
        'is_preliminary':        bool(conv.active),
        'clusters':              clusters,
        'pg_available':          pg_available,
    }


def _build_explore_results(
    conv, results_filter: 'Phase6ResultsFilter | None' = None,
    listed_tids: 'list[int] | None' = None, *, all_approved: bool = False,
) -> dict | None:
    """The report's results from the Explore round alone (#598).

    Same shape as ``_build_phase6_results``, with Explore counts ('p2', exact and
    unfloored, like the Phase 6 builder's; services.results_report applies the reporting
    rules) and no 'p6'. ``results_filter`` holds the Explore round's exclusions.

    Which statements: on a route with an informed vote, the confirmed featured statements
    (a preview before that round). Without one or when all selections are hidden
    (all_approved in the preview, listed_tids after publication), every approved Explore
    statement except the meta statements (#760, owner decision), or ``listed_tids``, the
    list saved when the report was published. A row that is also a confirmed featured
    statement keeps its ``fs_id``, so its arguments go with it; the others have ``fs_id``
    None. Returns None without statements, or when the Explore statements cannot be read.
    """
    filt = results_filter or Phase6ResultsFilter.empty()
    confirmed = [
        fs for fs in FeaturedStatement.query.filter_by(
            conversation_id=conv.id, confirmed_by_admin=True,
        ).order_by(FeaturedStatement.id).all()
        if fs.polis_statement_id is not None
        and fs.polis_statement_id not in filt.excluded_tids
        and fs.statement_text
    ]
    zinvite = conv.polis_id
    excluded_pids = list(filt.excluded_pids)
    client = _polis_server_client()
    if all_approved or listed_tids is not None or not _route_has_phase(conv, 'informed_voting'):
        if not zinvite:
            return None
        texts = _explore_statement_texts(conv)
        if texts is None:
            return None
        if listed_tids is None:
            listed = sorted(_listed_explore_tids(texts, filt))
        else:
            # Published: the saved list, with the texts the voting service has for them.
            listed = sorted(tid for tid in listed_tids if texts['all'].get(tid))
        featured_by_tid = {fs.polis_statement_id: fs for fs in confirmed}
        # Explore order: the statement number.
        rows = [(tid, featured_by_tid.get(tid), texts['all'][tid]) for tid in listed]
    else:
        rows = [(fs.polis_statement_id, fs, fs.statement_text) for fs in confirmed]
    if not rows:
        return None
    tids = [tid for tid, _fs, _text in rows]

    def _fetch_explore_aggregate():
        counts = client.get_round_vote_counts(zinvite, tids, excluded_pids)
        total = (client.get_round_participant_count(zinvite, excluded_pids)
                 if counts is not None else None)
        return {'counts': counts, 'total': total}

    agg = _phase6_agg_cached(
        ('explore', zinvite, tuple(sorted(tids)), tuple(sorted(excluded_pids))),
        _fetch_explore_aggregate,
        cacheable=lambda v: v['counts'] is not None,
    )
    counts = agg['counts']
    empty = {'n_agree': 0, 'n_disagree': 0, 'n_pass': 0, 'n_voters': 0}
    corrected_by_tid = corrections(db.session, conv.id)
    return {
        'statements': [{
            'text': corrected_by_tid[tid].latest if tid in corrected_by_tid else text,
            'original_text': corrected_by_tid[tid].original if tid in corrected_by_tid else None,
            'fs_id': fs.id if fs is not None else None,
            'statement_id': tid,
            'number': tid,
            'p2': dict(counts.get(tid, empty)) if counts is not None else None,
            'p6': None,
            'shift': None,
            'my_p2_vote': None,
            'my_p6_vote': None,
            'my_group_votes': None,
        } for tid, fs, text in rows],
        'p6_participants': None,
        'p2_participants': agg['total'],
        'personal_lens_available': False,
        'filter': filt,
        'source_divergence': None,
        'is_preliminary': bool(conv.active),
        'clusters': None,
        'pg_available': counts is not None,
        'informed_round': False,
    }


def _explore_statement_texts(conv, *, cached: bool = True) -> dict | None:
    """The Explore round's non-meta statements, for a report without an informed vote
    (#760): {'approved': set of tids, 'all': tid to the voting service's text, every
    moderation state}. None when the statements cannot be read.

    Read through the aggregate cache, as the report's other Polis reads are, unless
    ``cached`` is False (publication reads it fresh). The cache holds the voting service's
    text only; the caller applies corrections.
    """
    def _read():
        try:
            rows = _polis_server_client().get_statements(conv.polis_id)
        except Exception as exc:
            # The class name only: an exception text is not ours to vouch for.
            current_app.logger.warning(
                'explore statements unavailable: conversation_id=%s error=%s',
                conv.id, type(exc).__name__,
            )
            return None
        if not (isinstance(rows, tuple) and len(rows) == 3):
            return None
        pending, approved, hidden = rows
        texts = {
            int(row['tid']): row.get('txt') or ''
            for row in [*pending, *approved, *hidden]
            if row.get('tid') is not None and not row.get('is_meta')
        }
        return {
            'approved': {int(row['tid']) for row in approved
                         if row.get('tid') is not None and not row.get('is_meta')},
            'all': texts,
        }

    if not cached:
        return _read()
    return _phase6_agg_cached(
        ('explore-statements', conv.id, conv.polis_id), _read,
        cacheable=lambda value: value is not None,
    )


def _listed_explore_tids(texts: dict, filt: 'Phase6ResultsFilter') -> set[int]:
    """The statements a report without an informed vote lists (#760): approved, not meta,
    not excluded by the filter, with a text."""
    return {tid for tid in texts['approved']
            if tid not in filt.excluded_tids and texts['all'].get(tid)}


_REPORT_ARGUMENTS_PER_SIDE = 3


def _attach_report_arguments(
    results: dict | None, *, per_side: int | None = _REPORT_ARGUMENTS_PER_SIDE,
    beta: bool = False, details: bool = False,
) -> None:
    """Add each report row's arguments: the visible ones with the most support per side,
    at most ``per_side`` of them (None: all, for the full final report, #729).

    Ranked as the informed opinion cards rank them: support, then the oldest first, or in
    the Arguments beta (#400) the newest first. Only the text leaves here: no author, and no
    support counts. ``details`` (the final report of a beta) adds them beside the texts, in
    the same order: how many people ticked each reason, held to the floor on the number of
    people who ticked any reason on that statement, and which reasons the organizers added.
    A count below ``MIN_CELL`` (5) leaves only as ``few``, never as its number.
    """
    if not results or not results.get('statements'):
        return
    # A row without a featured statement (#760) has no arguments.
    fs_ids = [row['fs_id'] for row in results['statements'] if row.get('fs_id') is not None]
    arguments = (
        Argument.query
        .filter(Argument.featured_statement_id.in_(fs_ids), Argument.hidden.is_(False))
        .options(joinedload(Argument.votes))
        .all()
    )
    ranked = sorted(arguments, key=lambda argument: (
        -len(argument.votes), -argument.id if beta else argument.id))
    for row in results['statements']:
        sides = {'pro': [], 'con': []}
        for argument in ranked:
            side = sides.get(argument.side)
            if (argument.featured_statement_id == row['fs_id'] and side is not None
                    and (per_side is None or len(side) < per_side)):
                side.append(argument)
        row['arguments'] = {name: [item.body for item in side] for name, side in sides.items()}
        if details:
            people = len({vote.participant_id for side in sides.values()
                          for item in side for vote in item.votes})
            shown = people >= reporting_rules.min_total()

            def detail(item):
                few = shown and len(item.votes) < reporting_rules.min_cell()
                return {'ticks': len(item.votes) if shown and not few else None, 'few': few,
                        'byOrganizers': item.proposer_pseudonym is None}

            row['argument_details'] = {
                'tickedBy': people if shown else None,
                'for': [detail(item) for item in sides['pro']],
                'against': [detail(item) for item in sides['con']],
            }


def _build_preview_results(conv, phases, initial_filter, informed_filter, all_hidden) -> dict | None:
    """Preview using the same exclusions as the opinion group descriptions."""
    results = None
    if informed_filter is not None:
        results = _build_phase6_results(
            conv, participation=None, results_filter=informed_filter,
            include_initial=initial_filter is not None,
        )
    if results is None and initial_filter is not None:
        results = _build_explore_results(conv, initial_filter, all_approved=all_hidden)
    if not all_hidden and _round_finished(conv, phases, 'argument_mapping'):
        _attach_report_arguments(results, beta=uses_beta(conv))
    return results


def _read_hidden_statements_filter(conv, zinvite: str | None) -> Phase6ResultsFilter | None:
    """Read hidden statements for one Polis round, distinguishing an unavailable read."""
    if not zinvite:
        return None
    try:
        rows = _polis_server_client().get_statements(zinvite)
    except Exception:
        current_app.logger.exception('Could not build the report filter for %s', conv.slug)
        return None
    if not (isinstance(rows, tuple) and len(rows) == 3):
        return None
    return _hidden_filter_from_statement_rows(rows)


def _hidden_filter_from_statement_rows(rows) -> Phase6ResultsFilter:
    """Build the moderation filter from one get_statements result."""
    _, _, hidden = rows
    return Phase6ResultsFilter(
        excluded_tids=frozenset(int(row['tid']) for row in hidden if row.get('tid') is not None),
        excluded_pids=frozenset(),
    )


def _hidden_statements_filter(conv, zinvite: str | None) -> Phase6ResultsFilter:
    """Live reads keep the local preview in setups without a moderation database."""
    filt = _read_hidden_statements_filter(conv, zinvite)
    if filt is None and zinvite and current_app.config.get('POLIS_DATABASE_URL'):
        abort(503, description='Statement moderation data is temporarily unavailable. Try again.')
    return filt or Phase6ResultsFilter.empty()


def _all_featured_hidden(conv, explore: Phase6ResultsFilter | None) -> bool:
    """Distinguish a hidden selection from no selection yet."""
    if not explore or not explore.excluded_tids:
        return False
    selected = FeaturedStatement.query.filter_by(conversation_id=conv.id, confirmed_by_admin=True)
    tids = {tid for tid, in selected.with_entities(FeaturedStatement.polis_statement_id)}
    return bool(tids) and tids <= explore.excluded_tids


def _combined_phase6_filter(conv, explore, informed) -> Phase6ResultsFilter:
    """Carry Explore moderation over by the saved mapping, never by id equality or text.

    Removing a selection deletes its mapping, so that one is read from the removal's audit
    row: a statement hidden before or after its removal stays out of the report as well."""
    if not explore.excluded_tids:
        return informed
    mappings = db.session.query(FeaturedStatement.phase6_polis_statement_id).filter(
        FeaturedStatement.conversation_id == conv.id,
        FeaturedStatement.polis_statement_id.in_(explore.excluded_tids),
        FeaturedStatement.phase6_polis_statement_id.isnot(None),
    )
    removed = [detail for detail, in db.session.query(AuditEvent.detail).filter(
        AuditEvent.conversation_id == conv.id, AuditEvent.operation == 'featured.remove',
    )]
    return dataclasses.replace(informed, excluded_tids=informed.excluded_tids.union(
        (tid for tid, in mappings),
        (detail['informed_statement_id'] for detail in removed
         if detail.get('informed_statement_id') is not None
         and detail.get('statement_id') in explore.excluded_tids),
    ))


def _current_phase6_results_filter(conv, explore=None) -> Phase6ResultsFilter:
    if not conv.phase6_polis_conversation_id:
        return Phase6ResultsFilter.empty()
    return _combined_phase6_filter(
        conv, explore or _hidden_statements_filter(conv, conv.polis_id),
        _hidden_statements_filter(conv, conv.phase6_polis_conversation_id),
    )


def _snapshot_report_filter(conv) -> Phase6ResultsFilter:
    explore = _read_hidden_statements_filter(conv, conv.polis_id)
    if explore is None:
        abort(503, description='Explore moderation data is temporarily unavailable. Try publishing again.')
    all_hidden = _all_featured_hidden(conv, explore)
    if all_hidden or not _route_has_phase(conv, 'informed_voting'):
        texts = _explore_statement_texts(conv, cached=False)
        if texts is None:
            abort(503, description='Explore statements are temporarily unavailable. Try publishing again.')
        # Save the report's source, not a change to the consultation's phase route.
        conv.report_filter_snapshot = {
            'round': 'submission', **explore.to_snapshot(),
            'listed_tids': sorted(_listed_explore_tids(texts, explore)),
            **({'all_featured_hidden': True} if all_hidden else {}),
        }
        return explore
    informed = _read_hidden_statements_filter(conv, conv.phase6_polis_conversation_id)
    if informed is None:
        abort(503, description='Informed vote moderation data is temporarily unavailable. Try publishing again.')
    filt = _combined_phase6_filter(conv, explore, informed)
    conv.report_filter_snapshot = {**filt.to_snapshot(), 'explore_filter': explore.to_snapshot()}
    return filt


def _published_explore_results(conv) -> dict | None:
    snapshot = conv.report_filter_snapshot
    if isinstance(snapshot, dict) and snapshot.get('round') == 'submission':
        filt = Phase6ResultsFilter.from_snapshot(snapshot)
    else:
        # Older publications saved only a Phase 6 filter. Recover with the current
        # Explore moderation decisions and keep the published record read-only.
        filt = _read_hidden_statements_filter(conv, conv.polis_id)
    if filt is None:
        return None
    # Published before the list was saved (#760): the approved statements as they are now.
    listed = snapshot.get('listed_tids') if isinstance(snapshot, dict) else None
    return _build_explore_results(
        conv, filt, [int(tid) for tid in listed] if isinstance(listed, list) else None,
    )


def _load_intermediate_results(conv) -> tuple[dict | None, dict | None]:
    """Read the Phase 2 snapshot and its participation statistics."""
    client = _polis_server_client()
    math = client.get_round_opinion_math(conv.polis_id)
    polis_stats = client.get_polis_stats(conv.polis_id)
    results = None
    if math is not None:
        # Statements a moderator hid stay out of the consensus and group lists. One
        # statement read gives both the texts and the hidden tids.
        rows = client.get_statements(conv.polis_id)
        hidden = (_hidden_filter_from_statement_rows(rows) if rows is not None
                  else Phase6ResultsFilter.empty())
        texts = opinion_results.statement_texts(rows, excluded_tids=hidden.excluded_tids)
        texts = with_latest(texts, corrections(db.session, conv.id))
        consensus = opinion_results.consensus(math, texts)
        groups, differences = opinion_results.intermediate_groups(math, texts)
        if consensus or groups:
            results = {
                'consensus': consensus,
                'groups': groups,
                'breakingPoints': differences,
                'smallSample': math.participant_count < reporting_rules.MIN_INTERMEDIATE_PARTICIPANTS,
            }
    return results, polis_stats


# Canonical consultation phase sequence. One flag per stage; preparation = all off.
# Simple mode advances through this list (forward-only, exclusive). The existing
# independent toggles remain available in advanced mode.
PHASE_SEQUENCE = [
    {'key': 'preparation',        'label': 'Preparation',        'flag': None,
     'effect': i18n.resolve('adminconv-effect-preparation')},
    {'key': 'submission',         'label': 'Explore',            'flag': 'phase_submission',
     'effect': i18n.resolve('adminconv-effect-submission')},
    {'key': 'featured_selection', 'label': 'Featured selection', 'flag': 'phase_personal_results',
     'effect': i18n.resolve('adminconv-effect-featured_selection')},
    {'key': 'argument_mapping',   'label': 'Arguments',          'flag': 'phase_argument_mapping',
     'effect': i18n.resolve('adminconv-effect-argument_mapping')},
    {'key': 'cleanup',            'label': 'Cleanup',            'flag': 'phase_cleanup',
     'effect': i18n.resolve('adminconv-effect-cleanup')},
    {'key': 'informed_voting',    'label': 'Informed vote',      'flag': 'phase_informed_voting',
     'effect': i18n.resolve('adminconv-effect-informed_voting')},
    {'key': 'public_results',     'label': 'Report',             'flag': 'phase_public_results',
     'effect': i18n.resolve('adminconv-effect-public_results')},
]
_PHASE_BY_KEY = {stage['key']: stage for stage in PHASE_SEQUENCE}

PHASE_ROUTES = {
    'default_7': {
        'label': 'Default 7-step path',
        'description': 'Explore, featured selection, arguments, cleanup, informed vote, report.',
        'keys': [
            'preparation', 'submission', 'featured_selection', 'argument_mapping',
            'cleanup', 'informed_voting', 'public_results',
        ],
    },
    'no_informed_vote': {
        'label': 'Arguments, no informed vote',
        'description': 'Explore, feature statements, map arguments, then publish a report.',
        'keys': [
            'preparation', 'submission', 'featured_selection', 'argument_mapping',
            'cleanup', 'public_results',
        ],
    },
    'short_results': {
        'label': 'Short path to report',
        'description': 'Explore, curate featured statements, then publish results.',
        'keys': ['preparation', 'submission', 'featured_selection', 'public_results'],
    },
}
_DEFAULT_PHASE_ROUTE = 'default_7'
_PHASE_FLAGS = [s['flag'] for s in PHASE_SEQUENCE if s['flag']]
_ACTIVE_PHASE_KEYS = {'submission', 'argument_mapping', 'informed_voting'}


def _valid_phase_route(value: str | None) -> str:
    value = (value or _DEFAULT_PHASE_ROUTE).strip()
    return value if value in PHASE_ROUTES else _DEFAULT_PHASE_ROUTE


def _phase_sequence_for(conv) -> list[dict]:
    route = _valid_phase_route(getattr(conv, 'phase_route', _DEFAULT_PHASE_ROUTE))
    return [_PHASE_BY_KEY[key] for key in PHASE_ROUTES[route]['keys']]


def _phase_flags_for(conv) -> list[str]:
    return [s['flag'] for s in _phase_sequence_for(conv) if s['flag']]


def _route_has_phase(conv, key: str) -> bool:
    return any(stage['key'] == key for stage in _phase_sequence_for(conv))


def _in_cleanup_window(conv) -> bool:
    return (
        bool(conv.active)
        # Advanced mode can leave participation open alongside Report.
        and not (conv.phase_submission or conv.phase_argument_mapping or conv.phase_informed_voting)
        and bool(conv.phase_public_results)
        and conv.closed_at is None
    )


# Ending participation early takes a shorter route (#738, #770): from Featured selection the
# short route, from Cleanup the route without an informed vote. Never a longer one.
_EARLY_CLOSE_ROUTES = {'featured_selection': 'short_results', 'cleanup': 'no_informed_vote'}


def _early_close_route(conv) -> str | None:
    """The shorter route that End participation would set now, or None where it is not offered."""
    if not conv.active or conv.closed_at or not _is_linear_phase_state(conv):
        return None
    stage = _phase_sequence_for(conv)[_current_stage_index(conv)]
    target = _EARLY_CLOSE_ROUTES.get(stage['key'])
    current = PHASE_ROUTES[_valid_phase_route(conv.phase_route)]['keys']
    if target is None or not set(PHASE_ROUTES[target]['keys']) < set(current):
        return None
    return target


def _shorten_route_to_report(conv, route: str) -> tuple[str, str]:
    """Take the shorter route and move to its Report phase, as the guided move would."""
    source = _phase_sequence_for(conv)[_current_stage_index(conv)]
    from_route = _valid_phase_route(conv.phase_route)
    conv.phase_route = route
    _apply_phase_transition(conv, {'source': source, 'target': _PHASE_BY_KEY['public_results']})
    return from_route, source['key']


def _current_stage_index(conv) -> int:
    """Furthest-along stage whose flag is on; 0 (preparation) if none on."""
    idx = 0
    for i, stage in enumerate(_phase_sequence_for(conv)):
        if stage['flag'] and getattr(conv, stage['flag']):
            idx = i
    return idx


def _active_phases(conv) -> set:
    """Return the set of currently-active phase keys for a conversation.

    Uses route flag names as keys. Also adds 'cleanup_window' (inferred:
    final report pending after participant activity ends) and 'closed'. Multiple keys are possible
    when the conversation is in advanced/non-linear mode.
    """
    phases = {s['key'] for s in _phase_sequence_for(conv) if s['flag'] and getattr(conv, s['flag'])}
    if not phases and not conv.closed_at:
        phases.add('preparation')
    if _in_cleanup_window(conv):
        phases.add('cleanup_window')
    if conv.closed_at:
        phases.add('closed')
    return phases


# Stages in which a participant takes part: voting in Explore or the informed vote, and
# adding or rating arguments (owner, 2026-10-31).
_PARTICIPATION_STAGES = frozenset({'submission', 'argument_mapping', 'informed_voting'})


def _joining_open(conv) -> bool:
    """Whether someone new may still join (owner, 2026-10-31).

    Open while the route still has a stage at or after the current one in which people take
    part; closed once the last such stage is over, and always after close. Joining later would
    give nothing to do and only the participants' full report (#233). In advanced mode the
    current stage is the furthest-along phase that is on, so this errs towards closing early.
    """
    if conv.closed_at is not None:
        return False
    sequence = _phase_sequence_for(conv)
    return any(
        stage['key'] in _PARTICIPATION_STAGES
        for stage in sequence[_current_stage_index(conv):]
    )


def _is_linear_phase_state(conv) -> bool:
    """True if at most one phase flag is on — the simple-mode invariant."""
    return sum(1 for f in _phase_flags_for(conv) if getattr(conv, f)) <= 1


def _advance_target_index(conv) -> int | None:
    """Index simple-mode advance would move to, or None if no forward move.

    Active conversation: one step forward. Closed conversation: jump straight
    to the final stage (public results) — closed consultations skip the
    intermediate steps. Returns None when already at/after the target.
    """
    sequence = _phase_sequence_for(conv)
    i = _current_stage_index(conv)
    last = len(sequence) - 1
    target = last if not conv.active else i + 1
    return target if target > i and target <= last else None


# Guided phase transitions (#156). Keyed by the TARGET stage. Each transition lists
# the preconditions the organizer must affirm (one checkbox each) before the "Move on"
# button enables. `check` (optional) names a machine-verifiable predicate, shown met/
# unmet and enforced server-side. Behavioural flags: runs_phase6_init, show_pause.
PHASE_TRANSITIONS = {
    'submission': {'preconditions': [
        {'id': 'seeds',       'label': i18n.resolve('precond-seeds'),
         'recommendation': 'seed_statements'},
        {'id': 'intro',       'label': i18n.resolve('precond-intro')},
        {'id': 'access',      'label': i18n.resolve('precond-access')},
        {'id': 'modpolicy',   'label': i18n.resolve('precond-modpolicy')},
        {'id': 'mods',        'label': i18n.resolve('precond-mods')},
        {'id': 'live',        'label': i18n.resolve('precond-live')},
    ]},
    'featured_selection': {'preconditions': [
        {'id': 'no_submit',   'label': i18n.resolve('precond-no_submit')},
        {'id': 'no_agree',    'label': i18n.resolve('precond-no_agree')},
        {'id': 'spectrum',    'label': i18n.resolve('precond-spectrum')},
        {'id': 'ready_curate', 'label': i18n.resolve('precond-ready_curate')},
    ]},
    'argument_mapping': {'preconditions': [
        {'id': 'all_featured', 'label': i18n.resolve('precond-all_featured'),
         'check': 'has_confirmed_featured'},
        {'id': 'no_more_feat', 'label': i18n.resolve('precond-no_more_feat')},
        {'id': 'no_more_stmt', 'label': i18n.resolve('precond-no_more_stmt')},
        {'id': 'args_visible', 'label': i18n.resolve('precond-args_visible')},
    ]},
    'cleanup': {'preconditions': [
        {'id': 'args_collected', 'label': i18n.resolve('precond-args_collected')},
        {'id': 'args_close',     'label': i18n.resolve('precond-args_close')},
        {'id': 'ready_moderate', 'label': i18n.resolve('precond-ready_moderate')},
    ]},
    'informed_voting': {'runs_phase6_init': True, 'show_pause': True, 'preconditions': [
        {'id': 'args_modded', 'label': i18n.resolve('precond-args_modded'),
         'recommendation': 'arguments_per_featured'},
        {'id': 'reinvite',    'label': i18n.resolve('precond-reinvite')},
        {'id': 'newcomers',   'label': i18n.resolve('precond-newcomers')},
    ]},
    'public_results': {'preconditions': [
        {'id': 'ran_long',    'label': i18n.resolve('precond-ran_long')},
        {'id': 'public',      'label': i18n.resolve('precond-public')},
        {'id': 'no_identity', 'label': i18n.resolve('precond-no_identity')},
        {'id': 'disclosure',  'label': i18n.resolve('precond-disclosure')},
        {'id': 'inform',      'label': i18n.resolve('precond-inform')},
        {'id': 'final',       'label': i18n.resolve('precond-final')},
    ]},
}

# Recommended quantities are tool-owned guidance unless a transition has a separate
# machine check. Organizers characterize scope with a tier; they do not override the
# guidance values individually (#278).
_RECOMMENDATION_TIERS = {
    'simple': {
        'label': 'Simple topic',
        'seed_statements': 5,
        'featured_statements': 8,
        'arguments_per_featured': 2,
        'votes_per_statement': 25,
    },
    'medium': {
        'label': 'Medium topic',
        'seed_statements': 8,
        'featured_statements': 15,
        'arguments_per_featured': 3,
        'votes_per_statement': 50,
    },
    'complex': {
        'label': 'Complex topic',
        'seed_statements': 12,
        'featured_statements': 24,
        'arguments_per_featured': 4,
        'votes_per_statement': 75,
    },
}
_DEFAULT_RECOMMENDATION_TIER = 'medium'
_RECOMMENDATION_LABELS = {
    'seed_statements': 'seed statements before Explore opens',
    'featured_statements': 'featured statements for argument mapping',
    'arguments_per_featured': 'arguments per featured statement',
    'votes_per_statement': 'votes per statement before advancing',
}
def _recommendation_profile(conv) -> dict:
    raw = getattr(conv, 'recommended_quantities', None) or {}
    tier = raw.get('tier', _DEFAULT_RECOMMENDATION_TIER)
    if tier not in _RECOMMENDATION_TIERS:
        tier = _DEFAULT_RECOMMENDATION_TIER
    profile = dict(_RECOMMENDATION_TIERS[tier])
    profile['tier'] = tier
    if 'argument_target' in raw:
        profile['arguments_per_featured'] = raw['argument_target']
    return profile


def _recommended_quantity(conv, key: str) -> int:
    return int(_recommendation_profile(conv).get(key, 0))


def _recommendation_note(conv, key: str) -> str | None:
    value = _recommended_quantity(conv, key)
    label = _RECOMMENDATION_LABELS.get(key)
    return f'{value} recommended {label}' if value and label else None


def _check_confirmed_featured(conv):
    """Machine check for the featured-statement precondition. Returns (met, note):
    met is True when at least one is confirmed (the hard requirement); note shows the
    selected count against the recommended target so the organizer can judge coverage."""
    n = (FeaturedStatement.query
         .filter_by(conversation_id=conv.id, confirmed_by_admin=True).count())
    recommended = _recommended_quantity(conv, 'featured_statements')
    note = f'{n} selected, {recommended} recommended' if n > 0 else None
    return n > 0, note


# Machine-verifiable preconditions: name → check(conv) -> (met: bool, note: str|None).
_PRECONDITION_CHECKS = {
    'has_confirmed_featured': _check_confirmed_featured,
}


def _transition_context(conv):
    """Context for the guided 'Move on' box and the route. Returns None when there is
    no forward move (non-linear state or already final). Otherwise a dict with the
    target stage, the source stage, the consequence text, and the preconditions with
    each machine `check` evaluated (met/unmet)."""
    if not _is_linear_phase_state(conv):
        return None
    target = _advance_target_index(conv)
    if target is None:
        return None
    sequence = _phase_sequence_for(conv)
    cur = sequence[_current_stage_index(conv)]
    nxt = sequence[target]
    cfg = PHASE_TRANSITIONS.get(nxt['key'], {})
    preconds = []
    for p in cfg.get('preconditions', []):
        met, note = None, None
        if p.get('check'):
            met, note = _PRECONDITION_CHECKS[p['check']](conv)
        elif p.get('recommendation'):
            note = _recommendation_note(conv, p['recommendation'])
        preconds.append({**p, 'met': met, 'note': note})
    # Consequence text — what opens, what closes, irreversibility.
    consequence = {
        'opens':  nxt['effect'],
        'closes': cur['effect'] if cur['flag'] else None,
    }
    return {
        'target': nxt,
        'source': cur,
        'preconditions': preconds,
        'consequence': consequence,
        'runs_phase6_init': bool(cfg.get('runs_phase6_init')),
        'show_pause': bool(cfg.get('show_pause')),
    }


def _is_schedulable_transition(ctx: dict | None) -> bool:
    if not ctx:
        return False
    source = ctx['source']['key']
    target = ctx['target']['key']
    return source in _ACTIVE_PHASE_KEYS and target not in _ACTIVE_PHASE_KEYS


def _clear_scheduled_transition(conv) -> None:
    conv.scheduled_transition_at = None
    conv.scheduled_transition_target = None
    conv.scheduled_transition_frozen = False
    conv.scheduled_close_statements = False


def _normalise_utc(value: datetime | None) -> datetime | None:
    if not value:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _parse_utc_timestamp(value: str) -> datetime | None:
    raw = (value or '').strip()
    if not raw:
        return None
    if raw.endswith('Z'):
        raw = raw[:-1] + '+00:00'
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _format_countdown(target: datetime | None) -> str | None:
    target = _normalise_utc(target)
    if target is None:
        return None
    delta = target - datetime.now(timezone.utc)
    if delta.total_seconds() <= 0:
        return 'due now'
    days = delta.days
    hours, rem = divmod(delta.seconds, 3600)
    minutes = rem // 60
    if days:
        return f'{days}d {hours}h'
    if hours:
        return f'{hours}h {minutes}m'
    return f'{minutes}m'


def _schedule_context(conv) -> dict:
    ctx = _transition_context(conv)
    scheduled_at = _normalise_utc(conv.scheduled_transition_at)
    return {
        'transition': ctx,
        'can_schedule': _is_schedulable_transition(ctx),
        'scheduled_at': scheduled_at,
        'scheduled_target': conv.scheduled_transition_target,
        'scheduled_label': next(
            (stage['label'] for stage in _phase_sequence_for(conv)
             if stage['key'] == conv.scheduled_transition_target),
            conv.scheduled_transition_target,
        ),
        'frozen': bool(conv.scheduled_transition_frozen),
        'countdown': _format_countdown(scheduled_at),
    }


def _apply_phase_transition(conv, ctx: dict) -> tuple[str, str]:
    cur, nxt = ctx['source'], ctx['target']
    if cur['flag']:
        setattr(conv, cur['flag'], False)
    setattr(conv, nxt['flag'], True)
    _clear_scheduled_transition(conv)
    return cur['key'], nxt['key']


def _publish_final_report(conv) -> Phase6ResultsFilter:
    result_filter = _snapshot_report_filter(conv)
    _snapshot_meta_report(conv)
    conv.phase_public_results = True
    conv.active = False
    conv.paused = False
    conv.closed_at = datetime.now(timezone.utc)
    _clear_scheduled_transition(conv)
    return result_filter


def _process_due_scheduled_transitions(now: datetime | None = None) -> dict:
    """Fire every due scheduled phase transition, each exactly once even if runs overlap.

    jobs.yaml runs this every five minutes, and a run can overlap another (a manual re-run,
    ``toolforge jobs restart``, a second pod). The phase change is idempotent, but the
    append-only ``phase.schedule.fire`` / ``.abort`` audit rows are not. So the candidate
    list is read without a lock, and each conversation is then handled in its own transaction:
    locked with a plain ``SELECT … FOR UPDATE`` (any MariaDB version), re-checked, acted on and
    committed. A second run that reaches the same row waits for the first to commit, then finds
    the schedule cleared or frozen and skips it. A crash leaves nothing half-claimed: an
    uncommitted lock is simply released. One conversation that raises is rolled back, logged and
    counted as failed; the others still run.
    """
    now = now or datetime.now(timezone.utc)
    candidate_ids = [cid for (cid,) in db.session.query(Conversation.id).filter(
        Conversation.active.is_(True),
        Conversation.scheduled_transition_at.isnot(None),
        Conversation.scheduled_transition_frozen.is_(False),
    ).order_by(Conversation.id).all()]
    db.session.rollback()                     # end the read; no row is held while we work
    counts = {'fired': 0, 'statements_closed': 0, 'aborted': 0, 'skipped': 0, 'failed': 0}
    for conv_id in candidate_ids:
        try:
            counts[_process_one_scheduled_transition(conv_id, now)] += 1
        except Exception:                      # noqa: BLE001 — one bad row must not block the rest
            db.session.rollback()
            current_app.logger.exception('Scheduled transition failed for conversation %s', conv_id)
            counts['failed'] += 1
    return counts


def _process_one_scheduled_transition(conv_id: int, now: datetime) -> str:
    """Lock one conversation, re-check that its schedule is still due, act, and commit.

    Returns 'fired', 'statements_closed', 'aborted' or 'skipped'.
    The re-check is what makes an overlapping run
    harmless: by the time it holds the lock, the first run has cleared or frozen the schedule.
    """
    conv = (Conversation.query.filter_by(id=conv_id)
            .with_for_update().populate_existing().first())
    scheduled_at = _normalise_utc(conv.scheduled_transition_at) if conv else None
    if (conv is None or not conv.active or conv.scheduled_transition_frozen
            or scheduled_at is None):
        db.session.rollback()                 # release the lock; nothing to do
        return 'skipped'
    if scheduled_at > now:
        # Keep the transition itself scheduled. Consume this option in the same commit
        # as the closure, so an organizer can then reopen without the next run undoing it.
        if conv.scheduled_close_statements and scheduled_at - now <= timedelta(hours=24):
            ctx = _transition_context(conv)
            if (_is_schedulable_transition(ctx) and ctx['source']['key'] == 'submission'
                    and ctx['target']['key'] == conv.scheduled_transition_target):
                conv.scheduled_close_statements = False
                changed = update_new_statements_closed(
                    conversation=conv, closed=True, session=db.session, audit=record_audit,
                )
                return 'statements_closed' if changed else 'skipped'
        db.session.rollback()
        return 'skipped'
    ctx = _transition_context(conv)
    if (
        not _is_schedulable_transition(ctx)
        or conv.scheduled_transition_target != ctx['target']['key']
        or any(p.get('met') is False for p in ctx['preconditions'])
    ):
        conv.scheduled_transition_frozen = True
        db.session.commit()
        record_audit('phase.schedule.abort', conv_id=conv.id,
                     target_type='phase',
                     target_id=conv.scheduled_transition_target,
                     outcome='blocked')
        return 'aborted'
    source, target = _apply_phase_transition(conv, ctx)
    # Count refreshes run in one bounded batch after all due moves, never in the
    # loop that opens and closes phases for other consultations.
    consultation_counts.invalidate(conv.id)
    db.session.commit()
    record_audit('phase.schedule.fire', conv_id=conv.id,
                 target_type='phase', target_id=target,
                 from_phase=source)
    if not _sync_vis_type(conv):
        current_app.logger.warning(
            'Scheduled phase transition fired for %s but vis_type sync failed',
            conv.slug)
    _invalidate_phase6_results_cache(conv)
    return 'fired'


OUTPUT_DEFINITIONS = [
    {
        'key': 'initial-clustering',
        'label': 'Initial clustering',
        'short_label': 'Clusters',
        'phase': 'Explore',
        'tooltip': 'After Explore phase: topic and participant clustering',
        'method': (
            'Votes from the Explore phase are grouped with Polis clustering. '
            'The page focuses first on consensus statements and breaking points; '
            'cluster details are shown only when the data is stable enough.'
        ),
        'status': 'provisional',
        'symbol': 'initial-clustering',
        'pending': (
            'Initial clustering becomes available after Explore closes. It will show '
            'which statements mostly united participants and which statements split them.'
        ),
    },
    {
        'key': 'argument-map',
        'label': 'Argument map',
        'short_label': 'Arguments',
        'phase': 'Arguments',
        'tooltip': 'After Arguments phase: argument mapping',
        'method': (
            'Featured statements are paired with pro and con arguments submitted by '
            'participants, then ordered by participant argument votes.'
        ),
        'status': 'provisional',
        'symbol': 'argument-map',
        'pending': (
            'The argument map opens when featured statements are visible for argument '
            'mapping. It will collect the strongest pro and con reasoning for each featured statement.'
        ),
    },
    {
        'key': 'preliminary-results',
        'label': 'Preliminary results',
        'short_label': 'Prelim',
        'phase': 'Informed vote',
        'tooltip': 'After Informed Vote and closing: preliminary results',
        'method': (
            'Informed-voting tallies are computed from the Phase 6 Polis round and '
            'shown as a live, lighter-weight preview before the final report is published.'
        ),
        'status': 'provisional',
        'symbol': 'preliminary-results',
        'pending': (
            'Preliminary results become available once informed voting is running. '
            'They are useful for orientation but can still change before publication.'
        ),
    },
    {
        'key': 'report',
        'label': 'Report',
        'short_label': 'Report',
        'phase': 'Publish',
        'tooltip': 'After closing and organizer confirmation: report',
        'method': (
            'The report uses the informed-voting tallies frozen at publication time, '
            'with moderation exclusions snapshotted so later cleanup cannot silently alter it.'
        ),
        'status': 'final',
        'symbol': 'report',
        'pending': (
            'The final report is published after the organizer completes cleanup. '
            'Publication freezes the report filter and starts the identity-reveal window.'
        ),
    },
    {
        'key': 'dataset',
        'label': 'Dataset',
        'short_label': 'Dataset',
        'phase': 'Opt-in identity window',
        'tooltip': 'After the opt-in identity window: download of the raw pseudonymous dataset',
        'method': (
            'The dataset is the raw pseudonymous results export for external analysis. '
            'It never exposes xid or Wikimedia user IDs.'
        ),
        'status': 'provisional',
        'symbol': 'dataset',
        'pending': (
            'The dataset finalizes after the opt-in identity window and post-close processing settle. '
            'Until then, re-exports may differ.'
        ),
    },
]


def _output_ready(conv, key: str, *, joined: bool, phases: list[dict]) -> bool:
    if key == 'initial-clustering':
        return joined and _intermediate_results_available(conv, phases)
    if key == 'argument-map':
        return bool(_active_phases(conv) & {'argument_mapping', 'cleanup', 'informed_voting',
                                            'public_results', 'cleanup_window', 'closed'})
    if key == 'preliminary-results':
        return joined and _preliminary_results_available(conv, phases)
    if key == 'report':
        return bool(conv.closed_at)
    if key == 'dataset':
        reveal = _reveal_context(conv, participation=None)
        return bool(reveal and reveal['state'] == 'expired')
    return False


def _output_href(conv, key: str) -> str:
    if key == 'report':
        return _path_conversation(conv.slug, page='report')
    return _path_conversation_output(conv.slug, key)


def _output_items(conv, *, joined: bool = True) -> list[dict]:
    phases = _report_phase_timeline(conv) if joined and not conv.closed_at else []
    items = []
    for definition in OUTPUT_DEFINITIONS:
        ready = _output_ready(conv, definition['key'], joined=joined, phases=phases)
        status = definition['status']
        if definition['key'] == 'dataset' and ready:
            status = 'final'
        item = {
            **definition,
            'ready': ready,
            'status': status,
            'state': 'ready' if ready else 'pending',
            'href': _output_href(conv, definition['key']),
        }
        if definition['key'] == 'report' and not _route_has_phase(conv, 'informed_voting'):
            item['method'] = 'This report uses the tallies and moderation exclusions from the Explore round.'
        items.append(item)
    return items


def _output_definition(output_key: str) -> dict | None:
    return next((item for item in OUTPUT_DEFINITIONS if item['key'] == output_key), None)


def _featured_counts(conv):
    """(confirmed, total) featured statements for one conversation."""
    base = FeaturedStatement.query.filter_by(conversation_id=conv.id)
    return (base.filter_by(confirmed_by_admin=True).count(), base.count())


def _argument_stats(conv):
    """Argument-phase aggregates for one conversation (Flask DB only).

    Counts human-authored, visible arguments — seeds (NULL proposer_pseudonym) and
    hidden/moderated arguments are excluded — plus the distinct participants
    who contributed or rated arguments.
    """
    visible = (db.session.query(Argument)
               .join(FeaturedStatement, Argument.featured_statement_id == FeaturedStatement.id)
               .filter(FeaturedStatement.conversation_id == conv.id,
                       Argument.hidden.is_(False),
                       Argument.proposer_pseudonym.isnot(None)))
    by_side = dict(visible.with_entities(Argument.side, db.func.count(Argument.id))
                          .group_by(Argument.side).all())
    n_contributors = (visible.with_entities(db.func.count(db.distinct(Argument.proposer_pseudonym)))
                             .scalar() or 0)
    n_raters = (db.session.query(db.func.count(db.distinct(ArgumentVote.participant_id)))
                .join(Argument, ArgumentVote.argument_id == Argument.id)
                .join(FeaturedStatement, Argument.featured_statement_id == FeaturedStatement.id)
                .filter(FeaturedStatement.conversation_id == conv.id,
                        Argument.hidden.is_(False)).scalar() or 0)
    return {
        'n_pro':          int(by_side.get('pro', 0)),
        'n_con':          int(by_side.get('con', 0)),
        'n_contributors': int(n_contributors),
        'n_raters':       int(n_raters),
    }


def _phase_tiles(conv, key, polis_stats, phase6_stats=None,
                 get_featured_counts=None, get_argument_stats=None):
    """Stat tiles for a single phase `key` (#165). Each tile is
    {key, value, params, label, note?, noteParams?}.

    `key` names the tile and `params` are the numbers its message needs (#454): the SPA
    translates the tile from those (server-labels.ts, TILE_LABEL_MESSAGES). `label` and
    `note` are the same text in English, kept only as the fallback for an identifier the
    SPA does not know.

    Polis-derived tiles (vote/participant counts) are omitted when polis_stats is
    None; the payload signals that separately as `statistics.upstreamUnavailable`,
    so a missing tile is never mistaken for a zero. Flask-derived tiles (featured
    statements, arguments) are always present, since they don't depend on Polis PG.

    `get_featured_counts` / `get_argument_stats` are optional accessors so a multi-phase
    caller can memoize those DB aggregates across phases (several active phases reuse the
    same featured/argument counts); they default to a fresh per-call query.
    """
    get_featured_counts = get_featured_counts or (lambda: _featured_counts(conv))
    get_argument_stats  = get_argument_stats  or (lambda: _argument_stats(conv))

    def tile(tile_key, value, label, params=None, note=None, note_params=None):
        return {'key': tile_key, 'value': value, 'label': label,
                'params': [value] if params is None else params,
                'note': note, 'noteParams': note_params}

    def polis_basic():
        if not polis_stats:
            return []
        # n_participants counts people with at least one response (Pass included) in
        # the Explore round, not everyone who joined: the page header counts those.
        return [
            tile('responded',  polis_stats['n_participants'], 'people who responded'),
            tile('votes_cast', polis_stats['n_votes'],        'votes cast'),
            tile('statements', polis_stats['n_statements'],
                 'statements ({} seed)'.format(polis_stats['n_seed']),
                 params=[polis_stats['n_statements'], polis_stats['n_seed']]),
        ]

    tiles = []

    if key == 'submission':
        tiles = polis_basic()
        if polis_stats:
            tiles.append(tile('avg_votes',    polis_stats['avg_votes'],    'avg votes / person'))
            tiles.append(tile('median_votes', polis_stats['median_votes'], 'median votes / person'))

    elif key == 'featured_selection':
        confirmed, _ = get_featured_counts()
        recommended = _recommended_quantity(conv, 'featured_statements')
        tiles.append(tile('featured_selected', confirmed, 'featured selected',
                          note='{} recommended'.format(recommended), note_params=[recommended]))
        if polis_stats:
            tiles.append(tile('candidate_statements', polis_stats['n_statements'],   'candidate statements'))
            tiles.append(tile('responded_explore',    polis_stats['n_participants'], 'responded in Explore'))

    elif key in ('argument_mapping', 'cleanup'):
        confirmed, _ = get_featured_counts()
        a = get_argument_stats()
        tiles.append(tile('featured_statements', confirmed,           'featured statements'))
        tiles.append(tile('pro_arguments',       a['n_pro'],          'pro arguments'))
        tiles.append(tile('con_arguments',       a['n_con'],          'con arguments'))
        tiles.append(tile('contributors',        a['n_contributors'], 'contributors'))
        if key == 'argument_mapping':
            tiles.append(tile('rating_arguments', a['n_raters'],      'rating arguments'))

    elif key == 'informed_voting':
        confirmed, _ = get_featured_counts()
        seeded = (FeaturedStatement.query
                  .filter(FeaturedStatement.conversation_id == conv.id,
                          FeaturedStatement.confirmed_by_admin.is_(True),
                          FeaturedStatement.phase6_polis_statement_id.isnot(None))
                  .count())
        tiles.append(tile('statements_seeded', '{}/{}'.format(seeded, confirmed), 'statements seeded',
                          params=[seeded, confirmed]))
        if phase6_stats:
            tiles.append(tile('voted_this_round', phase6_stats['n_participants'], 'voted this round'))
            tiles.append(tile('informed_votes',   phase6_stats['n_votes'],        'informed votes'))
        if polis_stats:
            tiles.append(tile('responded_explore', polis_stats['n_participants'], 'responded in Explore'))

    else:  # preparation, public_results — show the headline totals
        tiles = polis_basic()

    return tiles


def _phase_stat_groups(conv, polis_stats, phase6_stats=None):
    """One stat group per *active* phase, in sequence order; each is
    {key, label, tiles}. In simple/linear mode that is a single group. In advanced mode
    several phases can be on at once, so the caller gets a group per phase — its name
    plus the tiles relevant to it — rather than only the furthest-along phase.

    Groups with no tiles are kept rather than dropped: this builds the
    `statistics.groups` array of a JSON payload, and the set of active phases is part
    of what that payload reports. Presenting an empty group is the client's decision,
    not ours.

    The featured/argument DB aggregates are memoized across phases here: in advanced
    mode several active phases (e.g. argument_mapping + cleanup + informed_voting) each
    want the featured count, and they'd otherwise re-run the same COUNT/aggregate query
    per phase on every admin page load.
    """
    cache = {}

    def featured_counts():
        if 'featured' not in cache:
            cache['featured'] = _featured_counts(conv)
        return cache['featured']

    def argument_stats():
        if 'arguments' not in cache:
            cache['arguments'] = _argument_stats(conv)
        return cache['arguments']

    return [
        {'key':   _phase_sequence_for(conv)[i]['key'],
         'label': _phase_sequence_for(conv)[i]['label'],
         'tiles': _phase_tiles(conv, _phase_sequence_for(conv)[i]['key'], polis_stats, phase6_stats,
                               featured_counts, argument_stats)}
        for i in [j for j, s in enumerate(_phase_sequence_for(conv)) if s['key'] in _active_phases(conv)]
    ]


csrf    = CSRFProtect()
# No global default — limits applied per endpoint only.
# Toolforge provides TOOL_REDIS_URI; production startup validates Redis isolation.
_UNAUTHENTICATED_SITE_RATE_LIMIT = '600 per minute'
_UNAUTHENTICATED_SITE_RATE_SCOPE = 'unauthenticated-site'


def _unauthenticated_site_key() -> str:
    """Return the shared bucket key for unauthenticated entry points."""
    return 'unauthenticated-site'


def _unauthenticated_site_rate_limit_value() -> str:
    """Return the event-sized shared budget, allowing a test/deployment override."""
    return (
        current_app.config.get('UNAUTHENTICATED_SITE_RATE_LIMIT')
        or _UNAUTHENTICATED_SITE_RATE_LIMIT
    )


def _unauthenticated_site_limit():
    """Decorate an unauthenticated entry point with the shared site ceiling.

    Use ``shared_limit`` so /login, /oauth-callback, and the access-code page
    read and entry API spend the same budget even though they are different Flask endpoints.
    """
    return limiter.shared_limit(
        _unauthenticated_site_rate_limit_value,
        scope=_UNAUTHENTICATED_SITE_RATE_SCOPE,
        key_func=_unauthenticated_site_key,
    )


def _ratelimit_account_or_session_identity() -> str:
    """Return an account key, or a stable anonymous browser-session key.

    Toolforge's forwarding headers are not a trustworthy per-visitor identity.
    Account xids cover Wikimedia and voucher sessions alike; before login, the
    browser's CSRF secret (or a session ID as a fallback) isolates
    anonymous browsers without using an address.
    """
    xid = session.get('xid')
    if xid:
        return f'account:xid:{xid}'

    # Old sessions may predate the xid field. Keep their limits account-scoped
    # until they are refreshed rather than falling back to a proxy address.
    username = session.get('username')
    if username:
        return f'account:username:{username}'

    # A signed-out visitor has a signed browser cookie but no persistent
    # server-side ID (#709). Hash its random secret as we do any other key.
    session_id = (session.get(current_app.config['WTF_CSRF_FIELD_NAME'])
                  or getattr(session, 'sid', None))
    if not session_id:
        session_id = session.get('_ratelimit_session_id')
    if not session_id:
        session_id = secrets.token_urlsafe(24)
        session['_ratelimit_session_id'] = session_id
    return f'session:{session_id}'


def _ratelimit_identity_key() -> str:
    """Return a stable, non-reversible client identity for Flask-Limiter."""
    on_toolforge = bool(os.environ.get('TOOL_TOOLFORGE_API_URL'))
    if on_toolforge:
        client_identity = _ratelimit_account_or_session_identity()
        identity_kind, separator, identity_value = client_identity.partition(':')
        if not separator or identity_kind not in {'account', 'session'}:
            identity_kind, identity_value = 'session', client_identity
    elif _truthy(current_app.config.get('TRUST_PROXY_HEADERS')):
        access_route = [addr.strip() for addr in request.access_route if addr.strip()]
        client_identity = access_route[0] if access_route else get_remote_address()
        identity_kind, identity_value = 'ip', client_identity
    else:
        client_identity = get_remote_address()
        identity_kind, identity_value = 'ip', client_identity

    return f'{identity_kind}:{_ratelimit_digest(identity_value)}'


def _ratelimit_digest(value: str) -> str:
    """Keyed hash of a limiter identity.

    Production startup requires RATELIMIT_IDENTITY_SECRET. Local and staging
    configurations may omit it, but must still hash the value: a durable xid
    must never land verbatim in limiter storage or limiter-side logs.
    """
    identity_secret = (
        current_app.config.get('RATELIMIT_IDENTITY_SECRET')
        or current_app.config.get('SECRET_KEY')
        or 'wiki-polis-dev-ratelimit-fallback'
    )
    return hmac.new(str(identity_secret).encode('utf-8'), value.encode('utf-8'),
                    hashlib.sha256).hexdigest()


limiter = Limiter(key_func=_ratelimit_identity_key, default_limits=[])


def declared_rate_limits(app: Flask) -> dict[tuple[str, str], list[RateLimitItem]]:
    """The per-route limits declared on ``/api/v1``, keyed by (method, rule).

    One entry per method and URL rule under ``/api/v1`` (HEAD and OPTIONS left out:
    Flask answers them without a view of their own), listing the limits that
    ``@limiter.limit`` put on that view; an empty list means no limit. This is the one
    place that reads the limits back from Flask-Limiter, so the guard test in
    ``tests/test_api_rate_limits.py`` checks ``docs/ref_rate-limits.md`` against it
    rather than against the library's internals (#350 part b).

    It reads only the limits a ``@limiter.limit`` or ``@limiter.shared_limit``
    decorator put on the view itself. A blueprint-wide limit (``limiter.limit`` on a
    blueprint) would not show here, nor would a decorator's ``key_func``, ``scope``,
    ``deduct_when`` or ``methods``. On ``/api/v1`` only the access-code entry route
    uses those for its failed-attempt budget and the shared site-wide ceiling.
    The similarity-only limit has an exemption for the other draft checks. It calls
    ``limit_manager.decorated_limits``, which is not a documented API: on a
    Flask-Limiter upgrade, this is the one place to check and fix.
    """
    declared: dict[tuple[str, str], list[RateLimitItem]] = {}
    for rule in app.url_map.iter_rules():
        if not rule.rule.startswith('/api/v1'):
            continue
        view = app.view_functions[rule.endpoint]
        items = [lim.limit for lim in
                 limiter.limit_manager.decorated_limits(get_qualified_name(view))]
        for method in sorted((rule.methods or set()) - {'HEAD', 'OPTIONS'}):
            declared[(method, rule.rule)] = list(items)
    return declared


def _short_title(text: str, max_len: int = 80) -> str:
    if len(text) <= max_len:
        return text
    truncated = text[:max_len]
    last_space = truncated.rfind(' ')
    return (truncated[:last_space] if last_space > 0 else truncated) + '…'


def _safe_redirect(target: str, fallback: str) -> str:
    """Return target if it is a same-host relative URL, otherwise fallback."""
    if not target:
        return fallback
    # Only a plain path on this site. Browsers read a backslash as a slash and drop
    # tabs and newlines, so "/\evil.example" would pass the host check below and still
    # leave the site; "//host" is protocol-relative. (#432 feeds ?next= in here.)
    if (not target.startswith('/') or target.startswith('//')
            or any(ch in target for ch in '\\\t\r\n')):
        return fallback
    # Dot segments: a browser resolves "/.//evil.example" and "/..//evil.example" (also
    # spelled with %2e) to the path "//evil.example", which reads as protocol-relative
    # wherever the path is reused on its own. Our own links never contain them.
    path = target.split('?', 1)[0].split('#', 1)[0]
    if any(seg.lower().replace('%2e', '.') in ('.', '..') for seg in path.split('/')):
        return fallback
    ref  = urlparse(request.host_url)
    test = urlparse(urljoin(request.host_url, target))
    if test.scheme in ('http', 'https') and test.netloc == ref.netloc:
        return target
    return fallback


def _touch_last_engagement(participation: 'Participation | None', *, commit: bool = False) -> bool:
    """Update meaningful-action recency, throttled and best-effort."""
    if participation is None:
        return False
    now = datetime.now(timezone.utc)
    last = participation.last_engagement
    if last is not None and last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    if last is not None and now - last < _LAST_ENGAGEMENT_THROTTLE:
        return False
    participation.last_engagement = now
    if commit:
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            current_app.logger.exception('last_engagement update failed')
            return False
    return True


def _valid_polis_id(v: str) -> bool:
    return bool(_POLIS_ID_RE.match(v or ''))


def _valid_slug(v: str) -> bool:
    return bool(_SLUG_RE.match(v or ''))


def _current_participant() -> 'Participant | None':
    if 'participant' in g:
        return g.participant
    xid = session.get('xid')
    if xid:
        g.participant = Participant.query.filter_by(xid=xid).first()
        return g.participant
    username = session.get('username')
    if not username:
        g.participant = None
        return None
    # Temporary compatibility for old server-side sessions created before xid
    # was stored. New sessions resolve by the stable Wikimedia user-id hash.
    g.participant = Participant.query.filter_by(mw_username=username).first()
    return g.participant


def _is_demo_session() -> bool:
    return bool(session.get('demo_conversation_id') and session.get('xid'))


def _demo_bound_conversation_id() -> int | None:
    value = session.get('demo_conversation_id')
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _exit_demo_session() -> None:
    """Drop the demo binding so the session can enter a real consultation (#293).

    Demo is a try-it-out space, not a cage: leaving it for a real conversation
    shouldn't 403. Clears the synthetic identity; the caller then follows the
    normal (login-required) flow for the real conversation.
    """
    session.pop('demo_conversation_id', None)
    session.pop('xid', None)
    session.pop('emailable', None)


def _demo_pseudonym() -> str:
    for _ in range(50):
        name = f"demo-{secrets.token_hex(4)}"
        if Participation.query.filter_by(pseudonym=name).first() is None:
            return name
    return f"demo-{secrets.token_hex(8)}"


def _ensure_demo_participation(conversation) -> 'Participation':
    """Return a participation for a demo conversation.

    A demo is a genuine demonstration conversation that records as usual (#293),
    so a **logged-in** user participates as themselves and stays logged in — only
    a **logged-out** visitor gets an anonymous, session-scoped synthetic guest.
    """
    if conversation.access_policy != 'demo':
        abort(404)

    # Logged-in real user: don't log them out — participate under their real
    # identity, auto-joining (no accept/pseudonym gate) so "try it" stays frictionless.
    participant = _current_participant()
    if 'username' in session and participant and not participant.is_demo:
        part = Participation.query.filter_by(
            participant_id=participant.id,
            conversation_id=conversation.id,
        ).first()
        if part is None:
            part = Participation(
                participant_id=participant.id,
                conversation_id=conversation.id,
                pseudonym=_demo_pseudonym(),
            )
            db.session.add(part)
            db.session.commit()
        return part

    # A demo session may move freely between demo conversations (#293): reuse the
    # SAME synthetic guest and rebind the session to this demo rather than forbidding
    # it or minting a fresh guest per hop. The conversation-scoped proxy (#246) stays
    # safe because this rebinds `demo_conversation_id` to `conversation` before any
    # proxied call for it is made.
    if participant and participant.is_demo:
        part = Participation.query.filter_by(
            participant_id=participant.id,
            conversation_id=conversation.id,
        ).first()
        if part is None:
            part = Participation(
                participant_id=participant.id,
                conversation_id=conversation.id,
                pseudonym=_demo_pseudonym(),
            )
            db.session.add(part)
            db.session.commit()
        session['demo_conversation_id'] = conversation.id   # rebind; same guest xid
        session.pop('username', None)
        return part

    # Brand-new visitor with no identity yet: mint the synthetic guest.
    for _ in range(20):
        token = secrets.token_hex(4)
        participant = Participant(
            mw_user_id=random.randint(_DEMO_MW_ID_MIN, _DEMO_MW_ID_MAX),
            mw_username=f'Demo-guest-{token}',
            xid=secrets.token_hex(32),
            xid_key_version=_XID_HMAC_VERSION,
            is_demo=True,
        )
        db.session.add(participant)
        try:
            db.session.flush()
        except IntegrityError:
            db.session.rollback()
            continue
        part = Participation(
            participant_id=participant.id,
            conversation_id=conversation.id,
            pseudonym=_demo_pseudonym(),
        )
        db.session.add(part)
        db.session.commit()
        session['xid'] = participant.xid
        session['demo_conversation_id'] = conversation.id
        session.pop('username', None)
        session['emailable'] = False
        return part
    abort(503)


def _is_emailable(username: str) -> bool:
    try:
        resp = requests.get(
            'https://meta.wikimedia.org/w/api.php',
            params={'action': 'query', 'list': 'users', 'ususers': username,
                    'usprop': 'emailable', 'format': 'json'},
            headers={'User-Agent': _MW_USER_AGENT},
            timeout=2,
        )
        resp.raise_for_status()
        user = resp.json()['query']['users'][0]
        return 'emailable' in user
    except Exception:
        return False


def _check_join_eligibility(conversation, participant) -> tuple[bool, str, dict]:
    """Return (allowed, status, detail) for the join-time gate (#146, #406 part b).

    Only a wiki-based consultation checks a policy (owner, 2026-12-02, answer 2b): an open
    one never sends a username to canivote, whatever its stored policy. On a wiki-based
    one the shared access check is the one gate; it has already run in this request (the
    join route asks it first), and asking it again reuses the verdict it stored, so the
    join makes no second canivote call. An invited account is admitted by the provider
    without one.
    """
    if conversation_gating_type(conversation) != 'wiki_based':
        return True, 'not_required', {}
    decision = _conversation_access_decision(conversation, participant)
    if decision.allowed:
        return True, 'eligible', {}
    status = 'ineligible' if decision.reason == 'access-wiki-ineligible' else 'unavailable'
    return False, status, {}


# How many names one call may draw before it gives up, and how many it looks up at once.
_PSEUDONYM_TRY_LIMIT = 200
_PSEUDONYM_BATCH_FACTOR = 4


def _generate_pseudonyms(count: int = 5) -> list[str]:
    """``count`` coolname pseudonyms that no Participation uses, or no list at all (#560).

    Names are drawn in batches and each batch's used names are read in one query. When
    the try limit is reached with fewer than ``count`` free names, this raises
    ``PseudonymSuggestionsUnavailable`` instead of returning a short list; the log line
    carries counts only.
    """
    import coolname  # Load the name dictionaries only when a join needs them.

    free: list[str] = []
    drawn: set[str] = set()
    tries = 0
    while len(free) < count and tries < _PSEUDONYM_TRY_LIMIT:
        batch: list[str] = []
        for _ in range(min(count * _PSEUDONYM_BATCH_FACTOR, _PSEUDONYM_TRY_LIMIT - tries)):
            tries += 1
            name = coolname.generate_slug(2)
            if name not in drawn:
                drawn.add(name)
                batch.append(name)
        if not batch:
            continue
        used = {
            pseudonym for (pseudonym,) in
            db.session.query(Participation.pseudonym)
            .filter(Participation.pseudonym.in_(batch))
        }
        free.extend(name for name in batch if name not in used)
    if len(free) < count:
        current_app.logger.warning(
            'pseudonym suggestions unavailable: %d of %d free after %d tries',
            len(free), count, tries)
        raise PseudonymSuggestionsUnavailable(wanted=count, found=len(free), tried=tries)
    return free[:count]


# ── Auth helpers ──────────────────────────────────────────────────────────────

def login_required(f):
    @functools.wraps(f)
    def wrapper(*args, **kwargs):
        if 'username' not in session:
            session['next'] = request.path
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return wrapper


def _is_global_admin(participant: 'Participant | None' = None) -> bool:
    if session.get('username') in ADMIN_USERS:
        return True
    if participant is None:
        participant = _current_participant()
    if participant is None:
        return False
    return bool(participant.is_global_admin)


def _can_moderate(conversation, participant: 'Participant | None' = None) -> bool:
    if _is_global_admin(participant):
        return True
    if participant is None:
        participant = _current_participant()
    return _holds_conversation_role(conversation, participant)


def _holds_conversation_role(conversation, participant: 'Participant | None', *, role=None) -> bool:
    """An AdminRole on this consultation, without a site-admin shortcut."""
    if participant is None:
        return False
    roles = AdminRole.query.filter_by(
        participant_id=participant.id, conversation_id=conversation.id,
    )
    if role:
        roles = roles.filter_by(role=role)
    return roles.first() is not None


def _can_organize(conversation, participant: 'Participant | None' = None) -> bool:
    if _is_global_admin(participant):
        return True
    if participant is None:
        participant = _current_participant()
    return _holds_conversation_role(conversation, participant, role='organizer')


def _conversation_role_label(conversation, participant: 'Participant | None' = None) -> str:
    if _is_global_admin(participant):
        return 'Global admin'
    if _can_organize(conversation, participant):
        return 'Organizer'
    return 'Moderator'


def admin_required(f):
    @functools.wraps(f)
    def wrapper(*args, **kwargs):
        if not _is_global_admin():
            abort(403)
        return f(*args, **kwargs)
    return wrapper


def _polis_server_client() -> PolisServerClient:
    """Return a PolisServerClient from config.

    Always returns a client — DB-only methods (get_polis_stats,
    get_featured_candidates) work with db_url alone.  HTTP admin methods
    (moderate, add_seed, etc.) will raise PolisServerError at login if
    POLIS_SERVER_URL / POLIS_ADMIN_EMAIL / POLIS_ADMIN_PASSWORD are absent.
    """
    return PolisServerClient(
        current_app.config.get('POLIS_SERVER_URL', ''),
        current_app.config.get('POLIS_ADMIN_EMAIL', ''),
        current_app.config.get('POLIS_ADMIN_PASSWORD', ''),
        db_url=current_app.config.get('POLIS_DATABASE_URL', ''),
    )


# ── Public URL paths ──────────────────────────────────────────────────────────
# These paths are the SPA's, not Flask's: no view function answers them by name,
# the before-request SPA handler serves the shell for anything in
# _SPA_ROUTE_PATTERNS below. url_for() therefore cannot build them, so the API's
# link payloads build them literally here. Keep the two lists in step — the
# drift test in test_spa_canonical_routes.py checks them against app.tsx.

def _url_segment(value) -> str:
    return quote(str(value), safe='')


def _path_conversation(slug, *, page: str | None = None) -> str:
    base = f'/c/{_url_segment(slug)}'
    return f'{base}/{page}' if page else base


def _path_conversation_output(slug, output_key) -> str:
    return f'/c/{_url_segment(slug)}/outputs/{_url_segment(output_key)}'


def _path_accept(slug) -> str:
    return f'/accept/{_url_segment(slug)}'


def _path_site_admin() -> str:
    return '/site-admin'


def _path_admin_conversation(conv_id, *, page: str | None = None) -> str:
    base = f'/admin/conversations/{int(conv_id)}'
    return f'{base}/{page}' if page else base


def _conversation_client_link(slug: str, *, tab: str | None = None) -> str:
    path = _path_conversation(slug)
    return f'{path}#tab-{tab}' if tab else path


def _admin_client_link(conversation_id: int, page: str | None = None) -> str:
    base = _path_admin_conversation(conversation_id)
    return f'{base}/{page}' if page else base


# ── SPA route table ───────────────────────────────────────────────────────────
# The React bundle owns every HTML route, so the server has to decide which paths
# it answers with the SPA shell. Two designs were weighed:
#
#   (a) A catch-all — serve index.html for any non-API, non-static GET. Rejected:
#       nothing would ever 404, so the branded 404 page becomes unreachable for
#       HTML (test_error_pages.py asserts /no-such-page renders it), every typo
#       and stale inbound link returns 200 with an empty shell, and uptime
#       monitoring loses the one signal that says a path is wrong.
#
#   (b) An explicit allowlist — kept. Its real cost was drift: #310 shipped three
#       React routes with no server counterpart because this table and the React
#       router were maintained by hand, independently of each other. The fix is
#       not to abandon the allowlist but to stop it drifting — the table below is
#       the single declaration, and test_spa_canonical_routes.py parses every
#       <Route path=…> out of frontend/src/app.tsx and asserts this table covers
#       it. Adding a React route without a server counterpart now fails the suite
#       instead of 404ing in production.
#
# Paths are anchored (fullmatch). /app and /app/<path:spa_path> are served by
# their own route and deliberately stay out of this table.
_SPA_ROUTE_PATTERNS: tuple[str, ...] = (
    r'/',
    r'/demo',
    r'/consultations',
    r'/switch-account',
    r'/help/statements',
    r'/help/arguments',
    r'/help',
    r'/help/(?:participation|phases|reports|organizing|moderating)',
    r'/privacy',
    r'/recognition',
    r'/reminders',
    r'/accept/[^/]+',
    r'/c/[^/]+',
    r'/c/[^/]+/about',
    r'/c/[^/]+/v',
    r'/c/[^/]+/moderation-log',
    r'/c/[^/]+/log',
    r'/c/[^/]+/outputs/[^/]+',
    r'/c/[^/]+/report',
    r'/c/[^/]+/reveal',
    r'/admin',
    r'/site-admin',
    r'/admin/conversations/\d+',
    r'/admin/conversations/\d+/log',
    r'/admin/conversations/\d+/settings',
    r'/admin/conversations/\d+/settings/basics',
    r'/admin/conversations/\d+/settings/access',
    r'/admin/conversations/\d+/settings/invitations',
    r'/admin/conversations/\d+/settings/vouchers',
    r'/admin/conversations/\d+/settings/roles',
    r'/admin/conversations/\d+/settings/beta',
    r'/admin/conversations/\d+/termination',
    r'/admin/conversations/\d+/report-preview',
    r'/admin/conversations/\d+/statements',
    r'/admin/conversations/\d+/featured',
    r'/admin/conversations/\d+/participants',
    r'/admin/conversations/\d+/content',
    r'/admin/conversations/\d+/content/statements',
    r'/admin/conversations/\d+/content/arguments',
    r'/admin/conversations/\d+/content/participants',
    r'/admin/conversations/\d+/flags',
    r'/admin/conversations/\d+/moderation',
    r'/admin/conversations/\d+/moderation/queue',
    r'/admin/conversations/\d+/moderation/flags',
    r'/admin/conversations/\d+/moderation/featured',
    r'/admin/conversations/\d+/moderation/people',
    r'/admin/conversations/\d+/invites',
    r'/admin/conversations/\d+/roles',
)

_SPA_ROUTE_RE = re.compile('|'.join(f'(?:{pattern})' for pattern in _SPA_ROUTE_PATTERNS))


def _is_canonical_spa_path(path: str) -> bool:
    """Whether this path is owned by the React router (and so gets the SPA shell)."""
    return _SPA_ROUTE_RE.fullmatch(path) is not None


def _contribution_actor() -> Participant:
    participant = _current_participant()
    if participant is None:
        abort(401)
    if not has_wikimedia_identity(participant) or participant.conversation_id is not None:
        abort(403)
    return participant


def _recognition_api_payload(slug=None, *, write=False, body=None, token=None):
    checks = dict(polis=_polis_server_client(), subject=_progress_subject,
                  secret=current_app.config['SECRET_KEY'].encode())
    if slug is None:
        return read_link(token, **checks)
    return manage_links(_contribution_actor(), slug, write=write, body=body, **checks)


def _own_contributions_api_payload() -> dict:
    return own_contributions(
        _contribution_actor(), polis=_polis_server_client(), subject=_progress_subject,
        phases=_active_phases, link=_conversation_client_link,
    )


def _conversation_lane_api_payload(demo: bool) -> dict:
    """Build the privacy-safe browser projection for one conversation space."""
    session['space'] = 'demo' if demo else 'real'
    participant = _current_participant()
    lane = build_conversation_lane(
        demo=demo,
        username=session.get('username'),
        participant=participant,
        global_admin=_is_global_admin(participant),
        active_phases=_active_phases,
        output_items=_output_items,
        reveal_context=_viewer_reveal_context,
        polis_client=_polis_server_client(),
        participant_subject=_progress_subject,
        joining_open=_joining_open,
    )
    payload = lane.to_api(
        conversation_link=_conversation_client_link,
        about_link=lambda slug: _path_conversation(slug, page='about'),
        explore_link=_conversation_client_link,
        arguments_link=lambda slug: _conversation_client_link(slug, tab='arguments'),
        informed_voting_link=lambda slug: _conversation_client_link(slug, tab='informed-voting'),
        results_link=lambda slug: _path_conversation(slug, page='report'),
        reveal_link=lambda slug: _path_conversation(slug, page='reveal'),
        admin_link=_admin_client_link,
    )
    if not demo and participant and has_wikimedia_identity(participant):
        payload['ownRequest'] = consultation_requests.latest(participant)
    return payload


def _conversation_workspace_api_payload(slug: str) -> dict:
    """Return the page-composition state previously owned by the Jinja route."""
    conv = Conversation.query.filter_by(slug=slug).first()
    if conv is None:
        if _current_participant() is None:
            abort(401)
        abort(404)

    if conv.access_policy == 'demo':
        participation = _ensure_demo_participation(conv)
        participant = participation.participant
    else:
        if _is_demo_session():
            _exit_demo_session()
            g.pop('participant', None)
        # A Wikimedia login and a voucher account are both signed-in identities;
        # the session's xid, not its username, is what says who this is.
        participant = _current_participant()
        if participant is None:
            if is_gated_conversation(conv):
                _check_conversation_access(conv, None)
            abort(401)
        participation = None

    access = _check_conversation_access(conv, participant, allow_access_lost_read=True)
    access_lost = not access.allowed
    if participation is None and participant is not None:
        participation = Participation.query.filter_by(
            participant_id=participant.id,
            conversation_id=conv.id,
        ).first()

    can_moderate = _can_moderate(conv, participant)
    conv_space = 'demo' if conv.access_policy == 'demo' else 'real'
    has_admin_access = _is_global_admin(participant) or bool(
        participant and AdminRole.query.filter_by(
            participant_id=participant.id,
        ).first()
    )
    space_warning = conv_space if (
        participation is not None
        and not has_admin_access
        and session.get('space') != conv_space
    ) else None
    if participation is not None:
        session['space'] = conv_space

    phases = _report_phase_timeline(conv) if participation and not conv.closed_at else []
    links = {
        'self': url_for('api_v1.get_conversation_workspace', slug=slug),
        'conversation': _path_conversation(slug),
        'about': _path_conversation(slug, page='about'),
        'join': _path_accept(slug),
    }
    if conv.phase_submission:
        links['explore'] = url_for('api_v1.get_explore_state', slug=slug)
    if conv.phase_argument_mapping:
        links['arguments'] = url_for(
            'api_v1.get_reasons' if uses_beta(conv) else 'api_v1.get_argument_mapping', slug=slug)
    if conv.phase_informed_voting and conv.phase6_polis_conversation_id:
        links['informedVoting'] = url_for(
            'api_v1.get_informed_voting', slug=slug,
        )
    if participation and _intermediate_results_available(conv, phases):
        links['intermediateResults'] = url_for('api_v1.get_intermediate_results', slug=slug)
    if conv.closed_at or (participation and _preliminary_results_available(conv, phases)):
        links['results'] = url_for('api_v1.get_results_report', slug=slug)
    if can_moderate:
        links['manage'] = _path_admin_conversation(conv.id)

    reveal = _viewer_reveal_context(conv, participation) if participation else None
    return build_conversation_workspace(
        conversation=conv,
        participation=participation,
        can_moderate=can_moderate,
        space_warning=space_warning,
        reveal=reveal,
        links=links,
        # The tick cannot be saved while access is lost, so it is not asked for.
        practice_consent_key=(
            practice_consent_key(participant)
            if not access_lost and practice_consent_needed(conv, participation) else None
        ),
        access_lost=(
            {
                'gatingType': access.gating_type,
                'reason': access.reason,
                'requestText': getattr(conv, 'access_request_text', None),
            }
            if access_lost else None
        ),
    )


def _practice_consent_api_payload(slug: str) -> dict:
    """Record the consent tick of a participation without one, once (#518, Q73)."""
    conv = Conversation.query.filter_by(slug=slug).first_or_404()
    participant = _current_participant()
    if participant is None:
        abort(401)
    _check_conversation_access(conv, participant)
    participation = Participation.query.filter_by(
        participant_id=participant.id, conversation_id=conv.id,
    ).first()
    if participation is None:
        abort(409, description='Open this conversation first.')
    recorded = record_practice_consent(
        conversation=conv, participation=participation, consent=True,
    )
    return {
        'slug': conv.slug,
        'recorded': recorded,
        'links': {'conversation': _path_conversation(slug)},
    }


def _conversation_about_model(conv: Conversation, participant: Participant | None):
    participation = _results_participation(conv, participant)
    phase_labels = {stage['key']: stage['label'] for stage in PHASE_SEQUENCE}
    phase_labels.update({'cleanup_window': 'Cleanup', 'closed': 'Closed'})
    return build_conversation_about(
        conversation=conv,
        participant=participant,
        participation=participation,
        active_phases=_active_phases,
        phase_labels=phase_labels,
        output_items=lambda conv: _output_items(conv, joined=participation is not None),
        polis_client=_polis_server_client(),
        participant_subject=_progress_subject,
        can_moderate=_can_moderate(conv, participant),
        moderation_log_staff=_holds_conversation_role(conv, participant),
    )


def _conversation_about_api_payload(slug: str) -> dict:
    conv = Conversation.query.filter_by(slug=slug).first_or_404()
    participant = _current_participant()
    # Read another consultation's public introduction exactly as a visitor.
    if (participant is not None and participant.account_kind == ACCOUNT_KIND_VOUCHER
            and participant.conversation_id != conv.id):
        participant = None
    access = _conversation_access_decision(conv, participant)
    # A participant who lost access reads the introduction, phase and dates (#405 part c).
    readable = access.allowed or _access_lost_read_allowed(access, participant)
    # Before close, the consultation's own moderators and organizers (an AdminRole on it)
    # open About even when the entry rule would not admit them (owner Q130); a site admin
    # without such a role does not (Q110). After close About is open to everyone anyway.
    staff = _holds_conversation_role(conv, participant)
    if not conv.closed_at and not readable and not staff:
        raise AccessRequired(conv, access)
    return _conversation_about_model(conv, participant).to_api(
        self_link=url_for('api_v1.get_conversation_about', slug=slug),
        conversation_link=_path_conversation(slug),
        moderation_log_link=_path_conversation(slug, page='moderation-log'),
        # The description and closing text go to people the access rule admits and to the
        # consultation's own moderators and organizers (owner Q140); not to a site admin
        # without a role here, nor to anyone else after close.
        show_description=readable or staff,
    )


def _moderation_log_api_payload(slug: str) -> dict:
    conv = Conversation.query.filter_by(slug=slug).first_or_404()
    participant = _current_participant()
    # Staff of this consultation (its own moderators and organizers) always read the
    # full log, without joining (owner Q83, Q98). A site admin counts only with an
    # AdminRole on this consultation (owner Q110). Everyone else follows the access policy
    # and must have joined before close, and gets the log without pseudonyms or times after.
    staff = _holds_conversation_role(conv, participant)
    anonymized = conv.closed_at is not None and not staff
    if conv.closed_at is None and not staff:
        _check_conversation_access(conv, participant, allow_access_lost_read=True)
        _require_results_participation(conv, participant)

    def utc_iso(value):
        if value is None:
            return None
        aware = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return aware.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')

    return {
        'slug': conv.slug,
        'title': conv.title,
        'anonymized': anonymized,
        'events': [
            {
                'occurredAt': None if anonymized else utc_iso(row['ts']),
                'action': row['action'],
                'pseudonym': None if anonymized else row['pseudonym'],
                'statementId': row['statement_id'],
                'statementText': row['statement_text'],
                'statementCount': row['statement_count'],
                **row.get('argument', {}),
                'scope': row['scope'],
                'actor': row['actor'],
                'actorKind': row['actor_kind'],
            }
            for row in _moderation_log_rows(conv, staff=staff)
        ],
        'links': {
            'self': url_for('api_v1.get_moderation_log', slug=slug),
            'conversation': _path_conversation(slug),
            'about': _path_conversation(slug, page='about'),
        },
    }


def _ranked_argument_output(conv: Conversation) -> dict:
    """For a joined reader only. While rating, keep the personal shuffled deck.
    Once published, link to the immutable report instead of rebuilding a live result.
    """
    if conv.closed_at:
        return {'argumentReport': _path_conversation(conv.slug, page='report')}
    if not _round_finished(conv, _report_phase_timeline(conv), 'argument_mapping'):
        return {}
    rounds = [conv.polis_id]
    if conv.phase6_polis_conversation_id:
        rounds.append(conv.phase6_polis_conversation_id)
    hidden = _polis_server_client().get_hidden_statement_ids(rounds)
    if hidden is None:
        abort(503, description='Statement moderation data is temporarily unavailable.')
    excluded = hidden.get(conv.phase6_polis_conversation_id, set())
    selections = visible_featured(conv.id, hidden.get(conv.polis_id, set()))
    changed = corrections(db.session, conv.id)
    rows = []
    for item in selections.order_by(FeaturedStatement.polis_statement_id):
        if item.phase6_polis_statement_id in excluded:
            continue
        corrected = changed.get(item.polis_statement_id)
        wording = corrected.latest if corrected else item.statement_text
        if not wording:
            wording = f'#{display_statement_number(item.polis_statement_id)}'
        rows.append({'fs_id': item.id, 'statement': wording})
    _attach_report_arguments({'statements': rows}, per_side=None, beta=uses_beta(conv))
    return {'argumentMap': [
        {'statement': row['statement'], 'for': row['arguments']['pro'],
         'against': row['arguments']['con']}
        for row in rows if any(row['arguments'].values())
    ]}


def _conversation_output_api_payload(slug: str, output_key: str) -> dict:
    conv = Conversation.query.filter_by(slug=slug).first_or_404()
    participant = _current_participant()
    if participant is None:
        abort(401)
    _check_conversation_access(conv, participant, allow_access_lost_read=True)
    participation = Participation.query.filter_by(
        participant_id=participant.id,
        conversation_id=conv.id,
    ).first()
    if participation is None:
        abort(409, description='Join this conversation before viewing its outputs.')
    if _output_definition(output_key) is None:
        abort(404)
    output = next(
        item for item in _output_items(conv) if item['key'] == output_key
    )
    detail = {key: output[key] for key in (
        'key', 'label', 'phase', 'status', 'ready', 'method', 'pending',
    )}
    if output_key == 'argument-map':
        detail.update(_ranked_argument_output(conv))
    return {
        'slug': conv.slug,
        'title': conv.title,
        'output': detail,
        'links': {
            'self': url_for(
                'api_v1.get_conversation_output', slug=slug, output_key=output_key,
            ),
            'conversation': _path_conversation(slug),
            'about': _path_conversation(slug, page='about'),
        },
    }


def _viewer_reveal_context(conv, participation):
    """Keep the general dates, but offer no reveal to guests or code accounts."""
    if participation is not None and not has_wikimedia_identity(participation.participant):
        return None
    return _reveal_context(conv, participation)


def _identity_reveal_api_context(slug: str, *, allow_access_lost_read: bool = False):
    conv = Conversation.query.filter_by(slug=slug).first_or_404()
    participant = _current_participant()
    if participant is None:
        abort(401)
    _check_conversation_access(conv, participant,
                               allow_access_lost_read=allow_access_lost_read)
    participation = Participation.query.filter_by(
        participant_id=participant.id,
        conversation_id=conv.id,
    ).first()
    if participation is None:
        abort(409, description='Join this conversation before managing identity reveal.')
    if not has_wikimedia_identity(participant):
        abort(409, description='Identity reveal requires a Wikimedia account.')
    if not conv.closed_at:
        abort(409, description='Identity reveal is available only after closure.')
    return conv, participant, participation


def _identity_reveal_dto(conv, participant, participation) -> dict:
    reveal = _viewer_reveal_context(conv, participation)

    def utc_iso(value):
        aware = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return aware.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')

    return {
        'slug': conv.slug,
        'title': conv.title,
        'state': reveal['state'],
        'pseudonym': participation.pseudonym,
        'wikimediaUsername': participant.mw_username,
        'publicUsername': participation.public_username,
        'timeline': {
            'closedAt': utc_iso(reveal['closed_at']),
            'opensAt': utc_iso(reveal['opens_at']),
            'closesAt': utc_iso(reveal['closes_at']),
            'nextBoundaryAt': (
                utc_iso(reveal['opens_at']) if reveal['state'] == 'pending'
                else utc_iso(reveal['closes_at']) if reveal['state'] == 'open'
                else None
            ),
            'daysRemaining': reveal['days_left'],
        },
        'capabilities': {'revealIdentity': reveal['state'] == 'open'},
        'links': {
            'self': url_for('api_v1.get_identity_reveal', slug=conv.slug),
            'conversation': _path_conversation(conv.slug),
            'about': _path_conversation(conv.slug, page='about'),
        },
    }


def _identity_reveal_api_payload(slug: str) -> dict:
    # Reading the reveal page is allowed after lost access; revealing is not (#405 part c).
    return _identity_reveal_dto(
        *_identity_reveal_api_context(slug, allow_access_lost_read=True),
    )


def _feature_preferences_actor() -> Participant:
    """Any account, including an access code or practice guest, may set its own UI choices."""
    participant = _current_participant()
    if participant is None:
        abort(401)
    return participant


def _feature_preferences_api_payload() -> dict:
    return feature_preferences.read(_feature_preferences_actor())


def _set_feature_preference_api_payload(feature: str, enabled: bool) -> dict:
    return feature_preferences.set_preference(_feature_preferences_actor(), feature, enabled)


# ── A person's own reminder settings (#576 part b) ────────────────────────────
# Both routes work on the caller's own participations only: no route takes a
# participant or participation id, and nothing is recorded about who changed what.
# Nobody but the person sees their choices, except that the super-admin staff dry run
# shows staff members' own choices for the message type it is run for (as it did before,
# per channel).

def _reminder_settings_actor() -> 'Participant':
    """The signed-in Wikimedia account behind a reminder settings call. An access-code
    or practice account gets no reminders, so it has no settings (403)."""
    participant = _current_participant()
    if participant is None:
        abort(401)
    if not reminder_settings.can_get_reminders(participant):
        abort(403, description='This account does not get reminders.')
    return participant


def _reminder_settings_dto(conversation, settings: dict) -> dict:
    return {'slug': conversation.slug, 'title': conversation.title, 'settings': settings}


def _reminder_settings_api_payload() -> dict:
    participant = _reminder_settings_actor()
    return {
        'consultations': [
            _reminder_settings_dto(conversation, settings)
            for conversation, settings in reminder_settings.own_settings(participant)
        ],
        # Whether the caller's own wiki-mail is paused (#580). Not the only place the
        # pause shows: a super admin's staff run result names each staff member with
        # their row's reason, and a paused wiki-mail is recorded there as not_emailable
        # (staff_run_rows). That stays visible to the super admin on purpose (owner,
        # 2026-12-10, P56(d)).
        'mailPaused': reminder_mail_state.is_paused(participant.id),
        # The site-wide number in "more than N unanswered items" (#602), so the page can
        # say what that reminder tells. The same for everyone; nothing about the caller.
        'unansweredThreshold': current_app.config['REMINDERS_UNANSWERED_THRESHOLD'],
    }


def _set_reminder_settings_api_payload(slug: str, body: dict) -> dict:
    participant = _reminder_settings_actor()
    # The ownership check: only the caller's own participation is ever found. A
    # consultation that does not exist and one the caller did not join answer alike.
    participation = reminder_settings.own_participation(participant, slug)
    if participation is None:
        abort(404)
    settings = reminder_settings.replace(participation, body['settings'])
    return _reminder_settings_dto(participation.conversation, settings)


def _reminder_mail_check_api_payload() -> dict:
    """ "Check again" for the caller's own paused wiki-mail (#580).

    The person checked is the signed-in caller: the route takes no id, no name and no
    body. The answer is one word: not paused, resumed, still paused, or could not check.
    """
    participant = _reminder_settings_actor()
    settings = _reminder_settings()
    outcome = reminder_mail_check.check_again(
        participant, credentials=settings.credentials_for('email'),
        client_factory=default_client_factory(settings),
    )
    if outcome == reminder_mail_check.RESUMED:
        # A wiki just said this account can receive wiki-mail, so the caller's own
        # session says so too: the page's other warning reads it (#576 part b).
        session['emailable'] = True
    return {'outcome': outcome}


def _reveal_identity_api_payload(slug: str) -> tuple[dict, int]:
    conv, participant, participation = _identity_reveal_api_context(slug)
    result = reveal_identity_command(
        conversation=conv,
        participation=participation,
    )
    return (
        _identity_reveal_dto(conv, participant, result.participation),
        201 if result.created else 200,
    )


def _participation_entry_read_model(slug: str, *, with_pseudonyms: bool = True):
    conv = Conversation.query.filter_by(slug=slug).first_or_404()
    participant = _current_participant()
    if participant is None:
        abort(401)
    _allow_live_eligibility_check()
    access = _conversation_access_decision(conv, participant)
    entry = build_participation_entry(
        conversation=conv,
        participant=participant,
        access=access,
        can_moderate=_can_moderate(conv, participant),
        emailable=bool(session.get('emailable')),
        pseudonyms=[],
        reveal_cooldown_days=_REVEAL_COOLDOWN_DAYS,
        reveal_window_end_days=_REVEAL_COOLDOWN_DAYS + _REVEAL_WINDOW_DAYS,
    )
    # Only the join form shows suggestions. A redirect or a refusal draws none, so a
    # shortage of free names (#560) never fails a page that has no use for them.
    if with_pseudonyms and entry.state == 'join':
        entry = dataclasses.replace(entry, pseudonyms=_generate_pseudonyms(5))
    return entry


def _entry_eligibility(entry) -> dict | None:
    """Why a wiki-based check refused this person, and when it can run again (#529).

    Only on a refusal, only to the person refused, and only from what is already stored:
    the verdict row says which positions were not met or not measured, and canivote's
    cached policy list (``GET /policies/<id>``) turns those into rules. Never a new
    ``/check`` call, never an observed value. ``rules`` is null when the rules cannot be
    paired (list unavailable, or a rule's metric at that position changed since the
    check; a changed threshold on the same metric is not detected).
    """
    access = entry.access
    if access.allowed or access.gating_type != 'wiki_based':
        return None
    policy_id = (entry.conversation.eligibility_event_id or '').strip()
    if not policy_id:
        return None
    # No call can happen again without a canivote address, once the consultation is closed
    # (R11), or once participation has ended for someone who never joined (Q141, the
    # provider's ``shut_out``): the rules still show, but no time and no "try again" (#529).
    can_call = (_eligibility_configured()
                and getattr(entry.conversation, 'closed_at', None) is None
                and (entry.participation is not None or _joining_open(entry.conversation)))
    detail = eligibility_refusal_detail(entry.participant, policy_id,
                                        reason=access.reason, certainty=access.certainty,
                                        can_call=can_call)
    if detail is None:
        return None
    rules = None
    if detail.rule_refs:
        rules = rules_at(find_policy(_cached_eligibility_policies(), policy_id),
                         detail.rule_refs)
    retry_at = detail.retry_at
    return {
        'outcome': detail.outcome,
        'rules': rules,
        'retryAt': (retry_at.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
                    if retry_at is not None else None),
        'checksAgain': detail.checks_again,
    }


def _participation_entry_api_payload(slug: str) -> dict:
    entry = _participation_entry_read_model(slug)
    return entry.to_api(
        conversation_link=_path_conversation(slug),
        home_link='/',
        manage_invites_link=_path_admin_conversation(entry.conversation.id, page='invites'),
        eligibility=_entry_eligibility(entry),
    )


def _pseudonym_suggestions_api_payload(slug: str) -> list[str]:
    entry = _participation_entry_read_model(slug, with_pseudonyms=False)
    if entry.state != 'join':
        abort(409, description='This conversation cannot be joined from this route.')
    return _generate_pseudonyms(5)


def _join_conversation_api_payload(slug: str, body: dict) -> tuple[dict, int]:
    conv = Conversation.query.filter_by(slug=slug).first_or_404()
    participant = _current_participant()
    if participant is None:
        abort(401)
    _allow_live_eligibility_check()
    _check_conversation_access(conv, participant)
    if conv.access_policy == 'demo':
        abort(409, description='Demo conversations are joined automatically.')
    result = join_conversation(
        conversation=conv,
        participant=participant,
        pseudonym=body['pseudonym'],
        notify_email=body.get('notifyEmail', False),
        # A voucher account has no Wikimedia talk page to notify (#368).
        notify_talk_page=(body.get('notifyTalkPage', False)
                          and participant.account_kind != ACCOUNT_KIND_VOUCHER),
        emailable=bool(session.get('emailable')),
        check_eligibility=_check_join_eligibility,
        joining_open=_joining_open(conv),
        # The API adapter has already refused a join without the tick (#341).
        consent=body.get('consent') is True,
    )
    participation = result.participation
    # A channel reads as on when any message type is on for it (#576 part b).
    reminders_on = reminder_settings.settings_of(participation)
    return ({
        'pseudonym': participation.pseudonym,
        'notifications': {
            'email': any(reminders_on['email'].values()),
            'talkPage': any(reminders_on['talk'].values()),
        },
        'links': {
            'conversation': _path_conversation(slug),
            'about': _path_conversation(slug, page='about'),
        },
    }, 201 if result.created else 200)


def _require_explore_api_context(slug: str, *, allow_banned_read: bool = False,
                                 allow_access_lost_read: bool = False):
    conv = Conversation.query.filter_by(slug=slug).first_or_404()
    participant = _current_participant()
    if participant is None:
        abort(401)
    _check_conversation_access(
        conv, participant, allow_access_lost_read=allow_access_lost_read,
    )
    participation = Participation.query.filter_by(
        participant_id=participant.id,
        conversation_id=conv.id,
    ).first()
    if participation is None:
        abort(409, description='Join this conversation before participating.')
    if not conv.active or conv.paused or not conv.phase_submission:
        abort(409, description='Explore voting is not open.')
    if not allow_banned_read:
        _abort_if_banned(conv, participant)
    return conv, participant, participation


def _explore_gateway(conv: Conversation, participant: Participant):
    states = dict(session.get('particiapi_api_sessions') or {})
    state = ParticiapiSessionState.from_dict(states.get(str(conv.id)))
    subject_secret = current_app.config.get('PARTICIAPI_SUB_SECRET')
    gateway = ExploreGateway(
        base_url=current_app.config['PARTICIAPI_BASE'],
        transport=polis_http,
        state=state,
        subject=_conversation_subject(participant.xid, conv) if subject_secret else None,
        subject_secret=subject_secret,
        owner=participant.xid,
        log_context=f'phase=explore conversation_id={conv.id}',
    )
    return gateway, states


def _save_explore_gateway_state(
    conv: Conversation, gateway: ExploreGateway, states: dict,
) -> None:
    states[str(conv.id)] = gateway.state.to_dict()
    session['particiapi_api_sessions'] = states


_EXPLORE_RECENT_ANSWERS_KEY = 'explore_recent_answers'


def _explore_recent_answers(conv: Conversation) -> list[int]:
    """The statements answered last in this browser session, oldest first (p526-1)."""
    recent = (session.get(_EXPLORE_RECENT_ANSWERS_KEY) or {}).get(str(conv.id)) or []
    return [int(value) for value in recent if isinstance(value, int)]


def _remember_explore_answer(conv: Conversation, statement_id: int) -> None:
    """Record an answered statement, so family spacing starts from it on the next read.

    Only the last `FAMILY_MIN_DISTANCE` are kept: that is all the spacing window needs.
    """
    stored = dict(session.get(_EXPLORE_RECENT_ANSWERS_KEY) or {})
    recent = [value for value in _explore_recent_answers(conv) if value != statement_id]
    stored[str(conv.id)] = [*recent, statement_id][-FAMILY_MIN_DISTANCE:]
    session[_EXPLORE_RECENT_ANSWERS_KEY] = stored


def _explore_state_payload(conv: Conversation, participant: Participant,
                           participation: Participation, gateway: ExploreGateway,
                           *, include_answers: bool = False) -> dict:
    statements, upstream_participant = gateway.read(conv.polis_id)
    config = conv.argument_vote_data or {}
    grouped = feature_preferences.is_enabled(participant, feature_preferences.GROUP_REWORDINGS)
    projection = build_explore_state(
        statements_payload=statements,
        corrected=corrections(db.session, conv.id),
        participant_payload=upstream_participant,
        ordering_key=f'{participant.xid}:{conv.id}',
        new_statement_unlock_at=int(config.get('new_stmt_unlock_at', 10)),
        new_statement_max=int(config.get('new_stmt_max', 3)),
        new_statements_used=len(participation.new_stmt_ids or []),
        families=_statement_family_roots(conv.id, in_creation_order=grouped),
        group_rewordings=grouped,
        recent_answers=_explore_recent_answers(conv),
        read_own_votes=(
            (lambda tids: _own_explore_votes(conv, participant, tids)) if include_answers else None
        ),
        new_statements_closed=bool(conv.new_statements_closed),
    )
    pack = None
    if explore_packs.shows_pack_results(conv) and _pack_review_available():
        known_ids = {item['id'] for item in normalise_statements(statements)}
        voted, authored = _explore_answers(upstream_participant, participation)
        pack = explore_packs.pause(
            participation, answered=len(voted - authored),
            remaining=len(known_ids - voted - authored),
        )
        if include_answers:
            # Left out when they cannot be read: the vote itself is refused anyway.
            locked = explore_packs.locked_statement_ids(
                participation, lambda: _own_explore_order(conv, participant)) or set()
            for row in projection['answers']:
                if row['statement']['id'] in locked:
                    row['locked'] = True
    links = {
        'self': url_for('api_v1.get_explore_state', slug=conv.slug),
        'about': _path_conversation(conv.slug, page='about'),
        'conversation': _path_conversation(conv.slug),
    }
    if conv.phase_argument_mapping:
        links['arguments'] = _conversation_client_link(conv.slug, tab='arguments')
    return {
        'slug': conv.slug,
        'title': conv.title,
        'pseudonym': participation.pseudonym,
        **projection,
        **({'pack': pack} if pack else {}),
        # The checks the Check step runs for this consultation's language (#559 part a).
        'statementChecks': _statement_checks_available(conv),
        'capabilities': {
            'vote': True,
            # A meta statement is the organizer's wording: no improvements (#415).
            'suggestWording': (
                projection['currentStatement'] is not None
                and not projection['currentStatement'].get('isMeta')
            ),
            'submitNewStatement': projection['newStatement']['unlocked'],
        },
        'links': links,
    }


def _explore_api_payload(slug: str, include_answers: bool = False) -> dict:
    conv, participant, participation = _require_explore_api_context(
        slug, allow_banned_read=True, allow_access_lost_read=True,
    )
    gateway, states = _explore_gateway(conv, participant)
    try:
        return _explore_state_payload(
            conv, participant, participation, gateway, include_answers=include_answers,
        )
    finally:
        _save_explore_gateway_state(conv, gateway, states)


def _pack_review_available() -> bool:
    # Without a trusted binding there is no safe way to read a person's answers.
    return bool(current_app.config.get('PARTICIAPI_SUB_SECRET')
                and current_app.config.get('POLIS_DATABASE_URL'))


def _explore_answers(upstream: dict, participation: Participation) -> tuple[set[int], set[int]]:
    """Statements this person has a vote on, and the ones they wrote (voted on automatically)."""
    voted = {int(tid) for tid in upstream.get('votes', [])}
    authored = ({int(tid) for tid in upstream.get('statements', [])}
                | explore_packs.own_statement_ids(participation))
    return voted, authored


def _own_explore_order(conv: Conversation, participant: Participant) -> list[int] | None:
    return _polis_server_client().get_own_explore_order(
        conv.polis_id, _progress_subject(participant, conv))


def _explore_vote_api_payload(
    slug: str, statement_id: int, choice: str, pass_reason: str | None,
) -> dict:
    conv, participant, participation = _require_explore_api_context(slug)
    require_practice_consent(conv, participation)
    gateway, states = _explore_gateway(conv, participant)
    try:
        # Serialize this participant's votes before reading the upstream count.
        # Otherwise two tabs can both see eight answers and miss the tenth.
        Participation.query.filter_by(id=participation.id).with_for_update().one()
        statements, upstream = gateway.read(conv.polis_id)
        known_ids = {item['id'] for item in normalise_statements(statements)}
        voted, authored = _explore_answers(upstream, participation)
        first_answer = statement_id not in voted | authored
        if statement_id not in known_ids:
            abort(404, description='Statement not found in this conversation.')
        pack_results = explore_packs.shows_pack_results(conv)
        if pack_results and not first_answer:
            locked = explore_packs.locked_statement_ids(
                participation, lambda: _own_explore_order(conv, participant), for_update=True)
            if locked is None:
                abort(503, description='Your earlier answers are temporarily unavailable.')
            if statement_id in locked:
                raise explore_packs.AnswerLocked()
        gateway.vote(conv.polis_id, statement_id, POLIS_VALUES[choice])
        stored_pass_reason = update_pass_signal(
            participant_id=participant.id,
            conversation_id=conv.id,
            statement_id=statement_id,
            choice=choice,
            pass_reason=pass_reason,
        )
        pack = None
        if first_answer:
            pack = explore_packs.complete(
                participation, previous=len(voted - authored),
                remaining=len(known_ids - voted - authored - {statement_id}),
            )
        _touch_last_engagement(participation)
        db.session.commit()
        if first_answer:
            _remember_explore_answer(conv, statement_id)
        return {
            # With results during Explore, the pause comes with the next read instead.
            **({'pack': {**pack, 'reviewable': _pack_review_available()}}
               if pack and not pack_results else {}),
            'statementId': statement_id,
            'choice': choice,
            'passReason': stored_pass_reason,
            'links': {
                'explore': url_for('api_v1.get_explore_state', slug=conv.slug),
            },
        }
    finally:
        _save_explore_gateway_state(conv, gateway, states)


def _require_informed_voting_api_context(
    slug: str, *, allow_banned_read: bool = False, allow_access_lost_read: bool = False,
):
    conv = Conversation.query.filter_by(slug=slug).first_or_404()
    participant = _current_participant()
    if participant is None:
        abort(401)
    _check_conversation_access(
        conv, participant, allow_access_lost_read=allow_access_lost_read,
    )
    participation = Participation.query.filter_by(
        participant_id=participant.id,
        conversation_id=conv.id,
    ).first()
    if participation is None:
        abort(409, description='Join this conversation before informed voting.')
    if (not conv.active or conv.paused or not conv.phase_informed_voting
            or not conv.phase6_polis_conversation_id):
        abort(409, description='Informed voting is not open.')
    if not allow_banned_read:
        _abort_if_banned(conv, participant)
    return conv, participant, participation


_PHASE6_SESSION_KEY = 'phase6_api_sessions'
# The pre-fix global Phase 6 session scalars. Dropped on sight, never migrated: a stored
# value is either unbound or bound to a DIFFERENT conversation's subject, so carrying it
# forward under a per-conversation key would preserve exactly the bug below. Dropping it
# costs one extra session bootstrap and re-binds the participant correctly.
_PHASE6_LEGACY_SESSION_KEYS = ('_p6_pa', '_p6_csrf')


def _phase6_session_states() -> dict:
    """Per-conversation Phase 6 Particiapi sessions, keyed by ``str(conv.id)``.

    Mirrors Phase 2's ``particiapi_api_sessions``, but as its OWN dict: the two rounds are
    separate Polis conversations (``conv.polis_id`` vs ``conv.phase6_polis_conversation_id``)
    and must never hand each other a session. A separate dict makes that structurally
    impossible instead of resting on a key-naming convention one round could get wrong.

    Phase 6 previously stored ONE cookie per browser session in ``_p6_pa``/``_p6_csrf``.
    Both write paths bootstrap only when that cookie is missing, and ``ensure_session`` is
    the only place ``X-Particiapi-Sub`` is sent — so the first Phase 6 round a participant
    entered minted and bound the session, and every later round reused it, never binding
    its own subject. Those votes went to an unbound uid, and a single Polis uid spanned
    every Phase 6 round that participant entered: the cross-conversation linkage chain
    ``_conversation_subject`` is keyed on ``conv.id`` to prevent (#246). The process-local
    ``_p6_session_cache`` beside it was already keyed ``(xid, conv.id)``, which is the tell
    that the global scalars were an oversight rather than a decision.
    """
    for legacy_key in _PHASE6_LEGACY_SESSION_KEYS:
        session.pop(legacy_key, None)
    return dict(session.get(_PHASE6_SESSION_KEY) or {})


def _phase6_gateway(conv: Conversation, participant: Participant):
    key = (participant.xid, conv.id)
    states = _phase6_session_states()
    state = ParticiapiSessionState.from_dict(states.get(str(conv.id)))
    # Bind the participant's identity, exactly as _explore_gateway does. The subject is
    # keyed on conv.id, so Phase 2 and Phase 6 resolve to the SAME Polis uid for one
    # person — which is what _conversation_subject was written for and says it does.
    # Leaving this as None minted a throwaway anonymous uid per Phase 6 session, so the
    # two rounds could not be joined per participant and no before/after comparison was
    # possible. Confirmed on staging 2026-09-03: of 8 Phase 6 voters, 0 had a bound
    # subject, against 3 of 14 in the same conversation's Phase 2 round.
    subject_secret = current_app.config.get('PARTICIAPI_SUB_SECRET')
    gateway = ExploreGateway(
        base_url=current_app.config['PARTICIAPI_BASE'],
        transport=polis_http,
        state=state,
        subject=_conversation_subject(participant.xid, conv) if subject_secret else None,
        subject_secret=subject_secret,
        owner=participant.xid,
        log_context=f'phase=informed_voting conversation_id={conv.id}',
    )
    if gateway.rebind_reason() is not None:
        with _p6_bootstrap_lock(key):
            # Another request in this worker may have just bound: share its session only
            # if it passes the same re-bind rule (fresh, dated), else bind here.
            gateway.state = ParticiapiSessionState.from_dict(_p6_session_cache.get(key))
            if gateway.rebind_reason() is not None:
                gateway.state = state
                gateway.ensure_session()
            _p6_session_cache[key] = gateway.state.to_dict()
    return gateway, key, states


def _save_phase6_gateway(
    conv: Conversation, gateway: ExploreGateway, key, states: dict,
) -> None:
    states[str(conv.id)] = gateway.state.to_dict()
    session[_PHASE6_SESSION_KEY] = states
    _p6_session_cache[key] = gateway.state.to_dict()


def _own_informed_votes(
    conv: Conversation, participant: Participant, tids: list[int],
) -> dict[int, int] | None:
    """The requesting participant's own informed-round votes, read for this request only.

    Keyed by the participant's own subject in this consultation: the participant comes
    from the session and the consultation from the checked URL, never from a request
    parameter. The result must reach the response body and nothing else: not the session,
    not a cache, not a log line. Without a bound subject, or when the Polis database
    fails or is slow, this is None and the deck shows no earlier answer.
    """
    subject = _progress_subject(participant, conv)
    if subject is None:
        return None
    try:
        return _polis_server_client().get_own_votes(
            conv.phase6_polis_conversation_id, subject, tids,
        )
    except Exception as exc:
        # The class name only, as get_own_votes itself logs a failed query: an error
        # text can quote the subject, or anything else a driver puts in it.
        current_app.logger.warning(
            'own informed answers unavailable: conversation_id=%s error=%s',
            conv.id, type(exc).__name__,
        )
        return None


def _featured_hidden_tids(conv):
    """Never serve or change featured cards on a failed moderation lookup."""
    hidden = _polis_server_client().get_hidden_statement_ids([conv.polis_id])
    if hidden is None:
        abort(503, description='Statement moderation data is temporarily unavailable. Try again.')
    return hidden.get(conv.polis_id, set())


def _informed_voting_api_payload(slug: str) -> dict:
    conv, participant, participation = _require_informed_voting_api_context(
        slug, allow_banned_read=True, allow_access_lost_read=True,
    )
    gateway, key, states = _phase6_gateway(conv, participant)
    try:
        participant_payload = gateway.read_participant(
            conv.phase6_polis_conversation_id,
        )
        projection = build_informed_voting_state(
            conversation_id=conv.id,
            participation=participation,
            participant_payload=participant_payload,
            hidden_tids=_featured_hidden_tids(conv),
            read_own_votes=lambda tids: _own_informed_votes(conv, participant, tids),
            newest_first=uses_beta(conv),
            withhold_helpful_votes=uses_beta(conv) and bool(conv.phase_argument_mapping),
        )
        links = {
            'self': url_for('api_v1.get_informed_voting', slug=slug),
            'about': _path_conversation(slug, page='about'),
            'conversation': _path_conversation(slug),
        }
        if conv.phase_submission:
            links['explore'] = _conversation_client_link(slug)
        if conv.phase_argument_mapping:
            links['arguments'] = _conversation_client_link(slug, tab='arguments')
        if conv.phase_public_results or conv.phase_personal_results:
            links['results'] = _path_conversation(slug, page='report')
        return {
            'slug': conv.slug,
            'title': conv.title,
            'pseudonym': participation.pseudonym,
            **projection,
            'capabilities': {'vote': True},
            'links': links,
        }
    finally:
        _save_phase6_gateway(conv, gateway, key, states)


def _informed_vote_api_payload(
    slug: str, featured_statement_id: int, choice: str,
) -> dict:
    conv, participant, participation = _require_informed_voting_api_context(slug)
    require_practice_consent(conv, participation)
    featured = visible_featured(conv.id, _featured_hidden_tids(conv)).filter_by(
        id=featured_statement_id,
    ).first()
    if featured is None or featured.phase6_polis_statement_id is None:
        abort(404, description='Featured statement is not available in this round.')
    gateway, key, states = _phase6_gateway(conv, participant)
    try:
        gateway.vote(
            conv.phase6_polis_conversation_id,
            featured.phase6_polis_statement_id,
            POLIS_VALUES[choice],
        )
        _touch_last_engagement(participation)
        db.session.commit()
        return {
            'featuredStatementId': featured.id,
            'choice': choice,
            'links': {
                'informedVoting': url_for(
                    'api_v1.get_informed_voting', slug=slug,
                ),
            },
        }
    finally:
        _save_phase6_gateway(conv, gateway, key, states)


def _report_phase_timeline(conv: Conversation, extra_events=(), *, include_schedule=False) -> list[dict]:
    """The report's Process timeline (#599): each route phase's dates, from the audit log.

    ``extra_events`` are ``(ts, operation, target_id, detail)`` rows replayed after the
    logged ones: the final report preview passes the rows publishing would write.
    """
    events = (
        db.session.query(
            AuditEvent.ts, AuditEvent.operation, AuditEvent.target_id, AuditEvent.detail,
        )
        .filter(
            AuditEvent.conversation_id == conv.id,
            AuditEvent.operation.in_(PHASE_OPERATIONS),
            AuditEvent.outcome == 'ok',
        )
        .order_by(AuditEvent.ts, AuditEvent.id)
        .all()
    )
    return build_phase_timeline(
        conversation=conv, route=_phase_sequence_for(conv), events=[*events, *extra_events],
        include_schedule=include_schedule,
    )


def _results_participation(conv, participant):
    if participant is None:
        return None
    return Participation.query.filter_by(
        participant_id=participant.id, conversation_id=conv.id,
    ).first()


def _require_results_participation(conv, participant):
    if participant is None:
        abort(401)
    participation = _results_participation(conv, participant)
    if participation is None:
        abort(403, description='Join this conversation to see its results.')
    return participation


def _round_finished(conv, phases, key):
    # A reversible archive can mark a running round ended in the display timeline.
    if not conv.closed_at and getattr(conv, _PHASE_BY_KEY[key]['flag']):
        return False
    return any(phase['key'] == key and phase['state'] == 'ended' for phase in phases)


def _intermediate_results_available(conv, phases):
    return not conv.closed_at and _round_finished(conv, phases, 'submission')


def _preliminary_results_available(conv, phases):
    return (not conv.closed_at and bool(conv.phase6_polis_conversation_id)
            and _round_finished(conv, phases, 'informed_voting'))


def _report_opinion_groups(conv, zinvite, *, preview=False, filt=None):
    if not zinvite or (filt and filt.excluded_pids):
        return []
    client = _polis_server_client()
    math = client.get_round_opinion_math(zinvite)
    if math is None:
        return []
    texts = opinion_results.visible_statement_texts(
        client, zinvite, excluded_tids=filt.excluded_tids if filt else (),
    )
    corrected = corrections(db.session, conv.id)
    if corrected and zinvite == conv.phase6_polis_conversation_id:
        # The two rounds use independent statement ids.
        corrected = {
            row.phase6_polis_statement_id: corrected[row.polis_statement_id]
            for row in FeaturedStatement.query.filter_by(conversation_id=conv.id)
            if row.polis_statement_id in corrected and row.phase6_polis_statement_id is not None
        }
    return opinion_results.opinion_groups(math, with_latest(texts, corrected), preview=preview)


# A failed or slow read of an answer table is remembered for a short time, so that with
# a slow Polis database not every results request waits for the same timeout again.
# Keyed like the aggregate cache, without the viewer. In-process only.
_ANSWER_READ_RETRY_SECONDS = 10.0
_answer_read_failures: dict = {}


def _answer_counts_cached(key, producer):
    """An answer table's counts through the shared aggregate cache, or None.

    After a failed read (None) the same key is not read again for
    ``_ANSWER_READ_RETRY_SECONDS``; requests in that time get None at once. Only these
    viewer-independent aggregate reads go through here, never a viewer's own answers.
    """
    now = time.monotonic()
    with _phase6_agg_lock:
        retry_at = _answer_read_failures.get(key)
        if retry_at is not None and retry_at > now:
            return None
        _answer_read_failures.pop(key, None)
    counts = _phase6_agg_cached(key, producer, cacheable=lambda value: value is not None)
    if counts is None:
        with _phase6_agg_lock:
            _answer_read_failures[key] = now + _ANSWER_READ_RETRY_SECONDS
    return counts


def _informed_tids_by_featured(conv, results: dict) -> dict[int, int]:
    """Featured statement id -> informed-round statement id, for the rows of a result."""
    return dict(
        db.session.query(FeaturedStatement.id, FeaturedStatement.phase6_polis_statement_id)
        .filter(
            FeaturedStatement.conversation_id == conv.id,
            FeaturedStatement.id.in_([row['fs_id'] for row in results.get('statements', [])]),
            FeaturedStatement.phase6_polis_statement_id.isnot(None),
        ).all()
    )


def _answer_pairs(conv, results: dict, results_filter: Phase6ResultsFilter) -> dict | None:
    """How the answers to two featured statements combine in the informed round (#229).

    Aggregate counts, the same for every viewer, so they may sit in the shared aggregate
    cache. The pair the view opens on depends on which statements the viewer answered;
    that choice is made per request, after the cache, from this request's rows.
    Returns None when the Polis database cannot give the counts.
    """
    zinvite = conv.phase6_polis_conversation_id
    tid_by_featured = _informed_tids_by_featured(conv, results)
    featured = [
        (row['fs_id'], tid_by_featured[row['fs_id']])
        for row in results['statements'] if row['fs_id'] in tid_by_featured
    ]
    tids = sorted(tid for _fs_id, tid in featured)
    excluded = sorted(results_filter.excluded_pids)
    counts = _answer_counts_cached(
        (zinvite, 'answer-pairs', tuple(tids), tuple(excluded)),
        lambda: _polis_server_client().get_answer_pair_counts(zinvite, tids, excluded),
    )
    answered = {
        row['fs_id'] for row in results['statements'] if row.get('my_p6_vote') is not None
    } if results.get('personal_lens_available') else set()
    # This route is never a preview, so after close is the final report: whole percents
    # and counts there, bands of ten points before (services.reporting_rules).
    return answer_views.build_answer_pairs(
        counts, featured, answered=answered, exact=bool(conv.closed_at),
    )


def _round_tids_by_featured(conv, results: dict) -> dict[int, tuple[int, int]]:
    """Featured statement id -> (Explore tid, informed tid), where it has both."""
    return {
        fs_id: (explore_tid, informed_tid)
        for fs_id, explore_tid, informed_tid in db.session.query(
            FeaturedStatement.id, FeaturedStatement.polis_statement_id,
            FeaturedStatement.phase6_polis_statement_id,
        ).filter(
            FeaturedStatement.conversation_id == conv.id,
            FeaturedStatement.id.in_([row['fs_id'] for row in results.get('statements', [])]),
            FeaturedStatement.polis_statement_id.isnot(None),
            FeaturedStatement.phase6_polis_statement_id.isnot(None),
        ).all()
    }


def _answer_change_counts(conv, results: dict, results_filter: Phase6ResultsFilter) -> tuple:
    """Per featured statement, the Explore answer against the informed answer (#229).

    Counts people who answered the statement in both rounds, matched in the Polis
    database by the uid the two rounds share. Aggregate and the same for every viewer,
    so it may sit in the shared aggregate cache. Returns (featured, counts): featured is
    [(featured statement id, informed tid)] in report order; counts is None when they
    cannot be read.
    """
    tids = _round_tids_by_featured(conv, results)
    featured = [
        (row['fs_id'], tids[row['fs_id']][1])
        for row in results['statements'] if row['fs_id'] in tids
    ]
    tid_pairs = sorted(tids.values())
    excluded = sorted(results_filter.excluded_pids)
    counts = _answer_counts_cached(
        (conv.phase6_polis_conversation_id, 'answer-changes', conv.polis_id,
         tuple(tid_pairs), tuple(excluded)),
        lambda: _polis_server_client().get_answer_change_counts(
            conv.polis_id, conv.phase6_polis_conversation_id, tid_pairs,
            p6_excluded_pids=excluded,
        ),
    )
    return featured, counts


def _report_contributions(conv) -> dict:
    """The final report timeline's counts (#728): Explore statements published and
    hidden by moderation (meta statements left out; a pending statement counts as
    published, as everywhere else in the report), visible arguments, and the responses
    in each round. Responses count the latest response of each included participant to
    each published, non-meta statement of that round, as the report's other figures do.
    Aggregate and the same for every viewer. A count that cannot be read is None.
    """
    snapshot = conv.report_filter_snapshot if isinstance(conv.report_filter_snapshot, dict) else {}
    saved = Phase6ResultsFilter.from_snapshot(snapshot)
    # The saved filter numbers the Explore round when it was saved for that round, and
    # the informed round otherwise.
    explore_round = snapshot.get('round') == 'submission'
    explore = _explore_report_filter(snapshot) or Phase6ResultsFilter.empty()
    informed = Phase6ResultsFilter.empty() if explore_round else saved
    client = _polis_server_client()

    def _statement_rows(zinvite):
        rows = client.get_statements(zinvite) if zinvite else None
        return rows if isinstance(rows, tuple) and len(rows) == 3 else None

    def _published_tids(rows, excluded_tids=frozenset()):
        pending, approved, _ = rows
        return [int(row['tid']) for row in [*approved, *pending]
                if not row.get('is_meta') and row.get('tid') is not None
                and int(row['tid']) not in excluded_tids]

    def _responses(zinvite, tids, excluded_pids):
        counts = client.get_round_vote_counts(zinvite, tids, sorted(excluded_pids))
        return sum(row['n_voters'] for row in counts.values()) if isinstance(counts, dict) else None

    def _read():
        rows = _statement_rows(conv.polis_id)
        statements = None
        initial = None
        if rows is not None:
            pending, approved, hidden = rows
            statements = {
                'published': sum(1 for row in [*approved, *pending] if not row.get('is_meta')),
                'unpublished': sum(1 for row in hidden if not row.get('is_meta')),
            }
            initial = _responses(conv.polis_id, _published_tids(rows, explore.excluded_tids),
                                 explore.excluded_pids)
        p6 = None if explore_round else conv.phase6_polis_conversation_id
        p6_rows = _statement_rows(p6)
        arguments = (
            db.session.query(db.func.count(Argument.id))
            .join(FeaturedStatement, Argument.featured_statement_id == FeaturedStatement.id)
            .filter(FeaturedStatement.conversation_id == conv.id, Argument.hidden.is_(False),
                    FeaturedStatement.polis_statement_id.notin_(explore.excluded_tids))
            .scalar()
        )
        return {
            'statements': statements,
            'arguments': int(arguments or 0),
            'responses': {
                'initial': initial,
                'informed': (_responses(p6, _published_tids(p6_rows, informed.excluded_tids),
                                        informed.excluded_pids)
                             if p6_rows is not None else None),
            },
        }
    return _phase6_agg_cached(
        ('contributions', conv.id, conv.polis_id, conv.phase6_polis_conversation_id,
         explore, informed, explore_round), _read,
        cacheable=lambda value: value['statements'] is not None,
    )


def _report_statement_families(conv, *, excluded_tids=frozenset(), excluded_pids=frozenset()):
    """The final report's statement families (#729): the published Explore statements, the
    "based on" links between them, their Explore tallies and, for each edit and the wording
    it came from, how the people who responded to both answered. None when the statements
    cannot be read. Aggregate and the same for every viewer of the full report.
    """
    if not conv.polis_id:
        return None

    def _read():
        client = _polis_server_client()
        rows = client.get_statements(conv.polis_id)
        if not (isinstance(rows, tuple) and len(rows) == 3):
            return None
        published = {
            row['tid']: row for row in rows[1]
            if not row.get('is_meta') and row['tid'] not in excluded_tids
        }
        parents = _parent_map(conv.id)
        pids = sorted(excluded_pids)
        tids = sorted(published)
        counts = client.get_round_vote_counts(conv.polis_id, tids, pids) if tids else {}
        # Pairs are read only among statements that have a published edit or parent.
        linked = sorted({tid for tid in tids if parents.get(tid) is not None}
                        | {parent for parent in parents.values() if parent in published})
        pairs = (client.get_answer_pair_counts(conv.polis_id, linked, pids)
                 if len(linked) > 1 else {})
        return statement_families.build_families(published, parents, counts, pairs)

    block = _phase6_agg_cached(
        ('families', conv.id, conv.polis_id, tuple(sorted(excluded_tids)), tuple(sorted(excluded_pids))),
        _read, cacheable=lambda value: value is not None,
    )
    # A corrected statement (#600) shows its latest wording, as on its card (owner Q57).
    # Applied after the cache, so the cache holds the voting service's text only.
    return statement_families.with_corrections(block, corrections(db.session, conv.id))


def _own_explore_votes(
    conv: Conversation, participant: Participant, tids: list[int],
) -> dict[int, int] | None:
    """The requesting participant's own Explore votes, read for this request only.

    The same read and the same rules as ``_own_informed_votes``, on the Explore round:
    the subject is the same in both rounds of a consultation.
    """
    subject = _progress_subject(participant, conv)
    if subject is None:
        return None
    try:
        return _polis_server_client().get_own_votes(conv.polis_id, subject, tids)
    except Exception as exc:
        # The class name only: an exception text is not ours to vouch for.
        current_app.logger.warning(
            'own explore answers unavailable: conversation_id=%s error=%s',
            conv.id, type(exc).__name__,
        )
        return None


def _mark_own_explore_answers(conv: Conversation, participant: Participant, payload: dict) -> None:
    """Mark the reader's own Explore answers on a final report without an informed round.

    ``payload`` is this response's own copy. When the answers cannot be read it stays as it is.
    """
    if not report_takes_own_explore_answers(payload):
        return
    own = _own_explore_votes(
        conv, participant, [item['statementId'] for item in payload['statements']])
    if own is not None:
        mark_own_explore_answers(payload, own)


def _gave_enough_responses_for_tables(conv: Conversation, participant: Participant) -> bool:
    """Whether the requesting participant gave at least ``MIN_OWN_RESPONSES`` responses
    in this consultation, over all its rounds, passes included (#229, B3-P30).

    The count is read for this request only, by the participant's own subject, and only
    this yes or no leaves here: the count goes into no session, cache, log line or audit
    row. Without a bound subject, or when the Polis database fails or is slow, the
    answer is no: the tables are left out rather than shown unchecked.
    """
    subject = _progress_subject(participant, conv)
    if subject is None:
        return False
    try:
        count = _polis_server_client().get_own_response_count(
            [conv.polis_id, conv.phase6_polis_conversation_id], subject,
        )
    except Exception as exc:
        # A second layer: the client already returns None on a database failure, so this
        # catches only an unexpected error in the client itself. The class name only: an
        # exception text is not ours to vouch for.
        current_app.logger.warning(
            'own response count unavailable: conversation_id=%s error=%s',
            conv.id, type(exc).__name__,
        )
        return False
    return count is not None and count >= reporting_rules.min_own_responses()


def _with_own_answers(
    conv, participant: Participant, results: dict, *, with_explore: bool = False,
) -> dict:
    """This request's results with the requesting participant's own answers marked (#229).

    Returns a copy for this one response: the marks never go into the rows a builder or
    a cache may hold, the session, a log line or an audit row. The participant comes from
    the session and the consultation from the checked URL. Without a bound subject, or
    when the Polis database fails or is slow, the results come back unmarked.
    ``with_explore`` also reads the own Explore answers, for the "You: X, then Y." line
    under the flows of the final report; it is asked for only where the flows are shown.
    """
    rows = [dict(row) for row in results.get('statements', [])]
    tid_by_featured = _informed_tids_by_featured(conv, results)
    if not tid_by_featured:
        return results
    own = _own_informed_votes(conv, participant, sorted(tid_by_featured.values()))
    if own is None:
        return results
    for row in rows:
        row['my_p6_vote'] = own.get(tid_by_featured.get(row['fs_id']))
    if with_explore:
        explore_tids = {
            fs_id: pair[0] for fs_id, pair in _round_tids_by_featured(conv, results).items()
        }
        own_explore = _own_explore_votes(conv, participant, sorted(explore_tids.values()))
        for row in rows:
            row['my_p2_vote'] = (own_explore or {}).get(explore_tids.get(row['fs_id']))
    return {**results, 'statements': rows, 'personal_lens_available': True}


def _read_meta_inputs(conv, *, excluded_pids, with_groups: bool,
                      frozen_excluded_tids=None) -> dict | None:
    """Read from Polis what the report's meta statements are built from (#322).

    The app stores no list of meta statements, so their texts and marks are read from
    Polis. ``frozen_excluded_tids`` is the Explore moderation filter saved at publication,
    when there is one; it then decides which statements are left out, not today's
    moderation.

    Returns {'statements', 'counts', 'math', 'math_failed'}, or None when the statements or
    their counts cannot be read. 'math' is read only ``with_groups`` and is None when the
    opinion groups cannot be read: the overall answers do not depend on it. 'math_failed'
    tells a failed read (worth trying again) from Polis having no groups.
    """
    zinvite = conv.polis_id
    if not zinvite:
        return None
    client = _polis_server_client()
    try:
        rows = client.get_statements(zinvite)
        if rows is None:
            return None
        statements = meta_report.meta_statements(rows, frozen_excluded_tids=frozen_excluded_tids)
        corrected = corrections(db.session, conv.id)
        for item in statements:
            revision = corrected.get(item['tid'])
            if revision:
                item.update(text=revision.latest, originalStatement=revision.original)
        if not statements:
            return {'statements': statements, 'counts': {}, 'math': None, 'math_failed': False}
        counts = client.get_round_vote_counts(
            zinvite, [item['tid'] for item in statements], sorted(excluded_pids),
        )
        if counts is None:
            return None
    except Exception:
        current_app.logger.exception('Could not read the meta statements for %s', conv.slug)
        return None
    math, math_failed = None, False
    if with_groups:
        try:
            math = client.get_round_opinion_math(zinvite)
        except Exception:
            current_app.logger.exception('Could not read the opinion groups for %s', conv.slug)
            math_failed = True
    return {'statements': statements, 'counts': counts, 'math': math, 'math_failed': math_failed}


def _meta_report_from_inputs(inputs, *, participants_excluded: bool, by_group: bool,
                             banded: bool) -> tuple:
    """(overall, per group) from read or saved inputs; (None, None) without inputs.

    The per-group table is built only when ``by_group`` is set. The callers set it for
    organizers and site admins only. Nothing here is cached: the result differs by audience.
    """
    if inputs is None:
        return None, None
    statements = inputs['statements']
    if not statements:
        return statements, None
    overall = meta_report.overall(statements, inputs['counts'], banded=banded)
    if not by_group:
        return overall, None
    return overall, meta_report.by_group(
        statements, inputs['math'], inputs['counts'],
        participants_excluded=participants_excluded, banded=banded,
    )


def _report_meta_statements(conv, *, excluded_pids, by_group: bool, banded: bool,
                            frozen_excluded_tids=None) -> tuple:
    """The Explore round's meta statements, read live from Polis: (overall, per group).

    For the preview, and for reports published before the inputs were saved at publication.
    Both are None when the statements or their counts cannot be read.
    """
    inputs = _read_meta_inputs(
        conv, excluded_pids=excluded_pids, with_groups=by_group,
        frozen_excluded_tids=frozen_excluded_tids,
    )
    return _meta_report_from_inputs(
        inputs, participants_excluded=bool(excluded_pids), by_group=by_group, banded=banded,
    )


def _explore_report_filter(snapshot) -> Phase6ResultsFilter | None:
    """Explore and informed statement and participant ids belong to distinct rounds.
    Older informed snapshots did not save the Explore filter.
    """
    if not isinstance(snapshot, dict):
        return None
    if snapshot.get('round') == 'submission':
        return Phase6ResultsFilter.from_snapshot(snapshot)
    if 'explore_filter' in snapshot:
        return Phase6ResultsFilter.from_snapshot(snapshot['explore_filter'])
    return None


def _snapshot_meta_report(conv) -> None:
    """Save the meta statements' inputs with the report at publication (B3-P20 a).

    The published report then no longer moves when a meta statement is moderated or Polis
    regroups the Explore round later. The answers per group are saved for the meta
    statements only, and only as counts per group, as the table is built from them.
    A failed read saves nothing, the groups' included: the report then reads Polis live, as
    reports published before this did, and a later view tries again. Polis having no groups
    is saved as such. Nothing here blocks publication.
    """
    snapshot = conv.report_filter_snapshot
    explore_filter = _explore_report_filter(snapshot)
    inputs = _read_meta_inputs(
        conv,
        excluded_pids=explore_filter.excluded_pids if explore_filter else frozenset(),
        with_groups=True,
        frozen_excluded_tids=explore_filter.excluded_tids if explore_filter else None,
    )
    if inputs is None or inputs['math_failed']:
        return
    try:
        saved = meta_report.to_snapshot(inputs['statements'], inputs['counts'], inputs['math'])
    except Exception:
        current_app.logger.exception('Could not save the meta statements for %s', conv.slug)
        return
    # A new dict: the JSON column notices a reassignment, not a change inside it.
    conv.report_filter_snapshot = {
        **(snapshot if isinstance(snapshot, dict) else {}),
        'explore_meta': saved,
    }


def _results_report_api_payload(slug: str, anonymous: bool = False) -> dict:
    conv = Conversation.query.filter_by(slug=slug).first_or_404()
    if anonymous and not conv.closed_at:
        abort(409, description='The anonymous report is available after publication.')
    participant = None if anonymous else _current_participant()
    # Staff checks fall back to the signed-in user for None. Resolve the audience
    # once so the anonymous download cannot inherit staff links or extra counts.
    can_organize = not anonymous and _can_organize(conv, participant)
    site_admin = not anonymous and _is_global_admin()
    if conv.closed_at:
        Phase6ResultsFilter.check_cohort(conv.report_filter_snapshot)
        participation = _results_participation(conv, participant)
        # The report as stored at publication or at the last regeneration (#759); a report
        # published before reports were stored, or whose copy could not be made, is
        # computed live as before.
        stored = _current_published_report(conv)
        if stored is not None:
            return _stored_report_payload(
                conv, stored, participant, participation,
                can_organize=can_organize, site_admin=site_admin, anonymous=anonymous,
            )
    phases = _report_phase_timeline(conv)
    if not conv.closed_at:
        _check_conversation_access(conv, participant, allow_access_lost_read=True)
        participation = _require_results_participation(conv, participant)
        if not _preliminary_results_available(conv, phases):
            abort(409, description='Results are available after informed voting ends.')
    reveal = _viewer_reveal_context(conv, participation)
    payload = _build_results_report_payload(
        conv, participant=participant, participation=participation,
        can_organize=can_organize, phases=phases,
        self_link=url_for('api_v1.get_results_report', slug=slug, anon=1 if anonymous else None),
        conversation_link=_path_conversation(slug),
        identity_reveal_link=_path_conversation(slug, page='reveal') if reveal else None,
    )
    if conv.closed_at:
        # Computed live: published before reports were stored, or the copy failed (#759).
        payload['frozen'] = False
        if participation is not None:
            mark_report_contributions(payload, participation)
            _mark_own_explore_answers(conv, participant, payload)
        # Organizers and site admins are told so on the page (owner, #759).
        if can_organize:
            payload['organizes'] = True
        if site_admin:
            payload['links']['regenerate'] = url_for(
                'api_v1.create_results_report_regeneration', slug=slug)
    return payload


def _build_published_report_copies(conv) -> tuple[dict, dict]:
    """The published report's two stored copies (#759): (organizers', public).

    Both are built as the published report is served to a reader who did not join, so
    neither holds anyone's own answers, pseudonym or reveal state; those are added per
    request. A JSON round trip gives plain copies, never rows a builder or cache holds.
    """
    common = {
        'participant': None, 'participation': None,
        'phases': _report_phase_timeline(conv),
        'self_link': url_for('api_v1.get_results_report', slug=conv.slug),
        'conversation_link': _path_conversation(conv.slug),
        'identity_reveal_link': None,
    }
    full = _build_results_report_payload(conv, can_organize=True, **common)
    public = _build_results_report_payload(conv, can_organize=False, **common)
    return json.loads(json.dumps(full)), json.loads(json.dumps(public))


def _published_report_versions(conv):
    """Stored versions for this consultation, newest first."""
    return (PublishedReport.query.filter_by(conversation_id=conv.id)
            .order_by(PublishedReport.id.desc()))


def _current_published_report(conv):
    """The newest stored version: the published report (#759); None when none is stored."""
    return _published_report_versions(conv).first()


def _drop_report_reads_cache(conv) -> None:
    """Drop this consultation's cached report reads, Explore ones included (#759).

    ``_invalidate_phase6_results_cache`` drops the entries keyed by the Phase 6
    conversation; the Explore round's reads (#598, #760) and the report's other per-
    consultation reads are keyed by the consultation or its Explore conversation.
    """
    _invalidate_phase6_results_cache(conv)
    with _phase6_agg_lock:
        for cache in (_phase6_agg_cache, _answer_read_failures):
            for key in [key for key in cache if isinstance(key, tuple) and len(key) > 1 and (
                    (key[0] == 'explore' and key[1] == conv.polis_id)
                    or (key[0] in ('explore-statements', 'contributions', 'families')
                        and key[1] == conv.id))]:
                cache.pop(key, None)


def _store_published_report(conv, *, regenerated: bool) -> None:
    """Build the published report and store it as a new version (#759).

    The earlier versions stay, as an archive (owner, #759). Commits the session, and with it
    whatever the caller changed on ``conv`` (the regeneration's new moderation snapshot), so
    the version and its inputs land together.
    """
    # Built from fresh reads (#759 with #760): the stored copy is never computed again, so
    # a cached read up to the cache's TTL old would be frozen into it. On a route without
    # an informed vote the copy must list exactly the statements saved in
    # ``report_filter_snapshot['listed_tids']`` a moment ago, each with its text.
    _drop_report_reads_cache(conv)
    full, public = _build_published_report_copies(conv)
    now = datetime.now(timezone.utc)
    stored = PublishedReport(
        conversation_id=conv.id, full_payload=full, public_payload=public, built_at=now,
        # A regeneration shows its date as the publication date (owner, #759).
        regenerated_at=now if regenerated else None,
    )
    db.session.add(stored)
    db.session.flush()
    version_id = stored.id
    db.session.commit()
    # Rendering is optional. Its failure must never roll back a publication or
    # regeneration, or cause a second version to be created on retry.
    if current_app.config['REPORT_PDF_MODE'] == 'inline':
        _try_store_report_pdf(version_id)


def _check_stored_cohort(stored: PublishedReport) -> int:
    """Check both copies of this version before serving either (#660).

    Older public copies withheld the count. Read only that number from the
    corresponding full copy, without changing either stored document.
    """
    if (not isinstance(stored.full_payload, dict) or not isinstance(stored.public_payload, dict)
            or not reporting_rules.supports_stored_cohort(
                stored.full_payload.get('moderation'), stored.public_payload.get('moderation'))):
        raise _UnsupportedReportCohort()
    return 0


def _stored_report_copy(stored: PublishedReport, *, full_view: bool) -> dict:
    removed = _check_stored_cohort(stored)
    payload = copy.deepcopy(stored.full_payload if full_view else stored.public_payload)
    payload['moderation']['excludedParticipants'] = removed
    return payload


# A periodic run leaves a failed version alone this long, so one that cannot be rendered
# does not fail (and mail) every run.
_PDF_RETRY_AFTER = timedelta(hours=6)


def _report_pdfs_enabled() -> bool:
    return current_app.config['REPORT_PDF_MODE'] in ('inline', 'job')


def _has_report_pdf(version_id: int) -> bool:
    return db.session.query(PublishedReportPDF.report_id).filter_by(
        report_id=version_id).first() is not None


def _try_store_report_pdf(version_id: int) -> bool:
    """Insert once. A failed or interrupted attempt leaves the version eligible for retry."""
    try:
        if _has_report_pdf(version_id):
            return True
        stored = db.session.get(PublishedReport, version_id)
        conv = db.session.get(Conversation, stored.conversation_id)
        origin = _public_base_url()
        if not origin or not conv.closed_at or stored.withdrawn_at:
            raise ValueError('A public HTTPS origin and a public version are required')
        Phase6ResultsFilter.check_cohort(conv.report_filter_snapshot)
        public = _stored_report_copy(stored, full_view=False)
        # Older snapshots can carry the reveal window's public state. The file
        # has no viewer and its only external link is the canonical version URL.
        public['viewer'] = {'participating': False, 'pseudonym': None, 'revealState': None}
        public['links'] = {}
        if stored.regenerated_at:
            public['regeneratedAt'] = utc_iso(stored.regenerated_at)
        locale = conv.language if i18n.has_locale(conv.language) else i18n.SOURCE_LOCALE
        online = f"{origin}{_path_conversation(conv.slug, page='report')}?version={version_id}&anon=1"
        built_at = utc_iso(stored.built_at)
        # Release the connection during the potentially slow render.
        db.session.rollback()
        content = report_pdf.render(
            public, built_at=built_at, online=online, locale=locale,
            catalogue=i18n.all_messages(locale), python=current_app.config['REPORT_PDF_PYTHON'],
            node=current_app.config['REPORT_PDF_NODE'])
        db.session.add(PublishedReportPDF(report_id=version_id, content=content))
        db.session.commit()
        return True
    except IntegrityError:
        # A concurrent worker may have won the unique insert. Never replace its bytes.
        db.session.rollback()
        if _has_report_pdf(version_id):
            return True
        reason = 'IntegrityError'
    except Exception as exc:
        db.session.rollback()
        # Errors may contain report text or binary SQL parameters. Log neither.
        reason = type(exc).__name__
    current_app.logger.error('PDF unavailable for report version %s (%s)', version_id, reason)
    return False


def _add_report_pdf_link(links: dict, slug: str, version_id: int):
    if _report_pdfs_enabled() and _has_report_pdf(version_id):
        links['pdf'] = url_for('api_v1.get_results_report_pdf', slug=slug, version_id=version_id)


def _stored_report_payload(
    conv, stored: PublishedReport, participant, participation, *,
    can_organize: bool, site_admin: bool, anonymous: bool,
) -> dict:
    """The stored final report (#759) for this reader.

    Organizers and site admins read the organizers' copy, participants the same copy
    without the per-group meta table, everyone else the public copy, as
    ``_build_results_report_payload`` decides for a live report. What belongs to this
    reader is added per request, by the live report's rules: their own answers, the
    answer-pair tables' own-responses floor (B3-P30), pseudonym, reveal state and links.
    """
    slug = conv.slug
    full_view = participation is not None or can_organize
    payload = _stored_report_copy(stored, full_view=full_view)
    if not can_organize:
        payload.pop('metaStatementsByGroup', None)
    if participation is not None:
        mark_report_contributions(payload, participation, built_at=stored.built_at)
        if 'answerPairs' in payload and not _gave_enough_responses_for_tables(conv, participant):
            del payload['answerPairs']
        if stored_report_takes_own_answers(payload):
            marked = _with_own_answers(
                conv, participant,
                {'statements': [{'fs_id': item['featuredStatementId']}
                                for item in payload['statements']]},
                with_explore='answerChanges' in payload,
            )
            if marked.get('personal_lens_available'):
                mark_own_answers(payload, {row['fs_id']: row for row in marked['statements']})
        _mark_own_explore_answers(conv, participant, payload)
    reveal = _viewer_reveal_context(conv, participation)
    payload['viewer'] = {
        'participating': participation is not None,
        'pseudonym': participation.pseudonym if participation else None,
        'revealState': reveal['state'] if reveal else None,
    }
    links = {
        'self': url_for('api_v1.get_results_report', slug=slug, anon=1 if anonymous else None),
        'conversation': _path_conversation(slug),
        'about': _path_conversation(slug, page='about'),
    }
    if reveal:
        links['identityReveal'] = _path_conversation(slug, page='reveal')
    if site_admin:
        links['regenerate'] = url_for('api_v1.create_results_report_regeneration', slug=slug)
    # Every reader can open earlier versions (#766), except those a site admin withdrew.
    # Don't load their report bodies.
    earlier = (_published_report_versions(conv)
               .with_entities(PublishedReport.id, PublishedReport.built_at,
                              PublishedReport.withdrawn_at)
               .filter(PublishedReport.id < stored.id))
    if not site_admin:
        earlier = earlier.filter(PublishedReport.withdrawn_at.is_(None))
    report_path = _path_conversation(slug, page='report')
    suffix = '&anon=1' if anonymous else ''
    payload['earlierVersions'] = [
        {'id': row.id, 'builtAt': utc_iso(row.built_at),
         'link': f"{report_path}?version={row.id}{suffix}",
         **({} if not site_admin else {'withdrawn': True} if row.withdrawn_at else {
             'withdraw': url_for('api_v1.create_results_report_withdrawal',
                                 slug=slug, version_id=row.id)})}
        for row in earlier
    ]
    _add_report_pdf_link(links, slug, stored.id)
    payload['links'] = links
    payload['frozen'] = True
    if stored.regenerated_at is not None:
        payload['regeneratedAt'] = utc_iso(stored.regenerated_at)
    return payload


def _published_version(slug: str, version_id: int):
    conv = Conversation.query.filter_by(slug=slug).first_or_404()
    if not conv.closed_at or version_id > 2**63 - 1:
        abort(404)
    Phase6ResultsFilter.check_cohort(conv.report_filter_snapshot)
    versions = _published_report_versions(conv).filter_by(id=version_id)
    if not _is_global_admin():
        # A withdrawn version answers exactly as an unknown one.
        versions = versions.filter(PublishedReport.withdrawn_at.is_(None))
    return conv, versions.first_or_404()


def _results_report_pdf(slug: str, version_id: int) -> tuple[bytes, str]:
    """A read never generates files, and no role can select another audience's copy."""
    if not _report_pdfs_enabled():
        abort(404)
    _, stored = _published_version(slug, version_id)
    _check_stored_cohort(stored)
    pdf = PublishedReportPDF.query.filter_by(report_id=stored.id).first_or_404()
    return pdf.content, f'report-{stored.built_at:%Y-%m-%d}-v{stored.id}.pdf'


def _results_report_version_api_payload(slug: str, version_id: int, anonymous: bool = False) -> dict:
    """Read a dated snapshot without adding any of the reader's own data (#766).

    Participants, including moderators, see the public snapshot here. Only organizers
    of this consultation and site admins may open its organizers' copy.
    """
    conv, row = _published_version(slug, version_id)
    current_id = _published_report_versions(conv).with_entities(PublishedReport.id).limit(1).scalar()
    payload = _stored_report_copy(row, full_view=not anonymous and _can_organize(conv))
    payload['viewer'] = {'participating': False, 'pseudonym': None, 'revealState': None}
    payload['links'] = {
        'self': url_for('api_v1.get_results_report_version', slug=slug, version_id=row.id,
                        anon=1 if anonymous else None),
        'conversation': _path_conversation(slug, page='report') + ('?anon=1' if anonymous else ''),
        'about': _path_conversation(slug, page='about'),
    }
    _add_report_pdf_link(payload['links'], slug, row.id)
    payload['frozen'] = True
    if row.regenerated_at is not None:
        payload['regeneratedAt'] = utc_iso(row.regenerated_at)
    payload['version'] = {'builtAt': utc_iso(row.built_at), 'current': row.id == current_id}
    return payload


def _regenerate_results_report_api_payload(slug: str) -> dict:
    """Rebuild a published report from today's data and store it (#759): site admins only.

    The moderation snapshot and the meta statements are taken again as at publication,
    from the current moderation, and the stored copy is replaced; the closing date stays,
    the report shows the regeneration's date as its publication date. Logged in the
    moderation log as who and when. Also gives a report published before reports were
    stored its first stored copy.
    """
    if not _is_global_admin():
        _refuse_admin()
    conv = Conversation.query.filter_by(slug=slug).first_or_404()
    if not conv.closed_at:
        abort(409, description='The report is not published.')
    Phase6ResultsFilter.check_cohort(conv.report_filter_snapshot)
    _invalidate_phase6_results_cache(conv)
    try:
        _snapshot_report_filter(conv)
        _snapshot_meta_report(conv)
        _store_published_report(conv, regenerated=True)
    except Exception:
        db.session.rollback()
        raise
    _invalidate_phase6_results_cache(conv)
    # Ids only (record_audit's privacy contract).
    record_audit('report.regenerate', conv_id=conv.id,
                 target_type='conversation', target_id=conv.id)
    return _results_report_api_payload(slug)


def _withdraw_results_report_version_api_payload(slug: str, version_id: int) -> dict:
    """Withdraw an earlier version of a published report: site admins only, no undo.

    The row stays, and only site admins can read it from now on. Repeating it changes
    nothing. The published version itself can't be withdrawn: regenerate it first.
    """
    if not _is_global_admin():
        _refuse_admin()
    conv, row = _published_version(slug, version_id)
    if row.id == _current_published_report(conv).id:
        abort(409, description='The current version cannot be withdrawn. Regenerate the report first.')
    # Conditional, so that two requests at once leave one date and one audit row.
    withdrawn = PublishedReport.query.filter_by(id=row.id, withdrawn_at=None).update(
        {'withdrawn_at': datetime.now(timezone.utc)}, synchronize_session=False)
    db.session.commit()
    if withdrawn:
        # Ids only (record_audit's privacy contract).
        record_audit('report.version.withdraw', conv_id=conv.id,
                     target_type='conversation', target_id=conv.id, version_id=version_id)
    return _results_report_api_payload(slug)


def _build_results_report_payload(
    conv, *, participant, participation, can_organize: bool, phases: list[dict],
    self_link: str, conversation_link: str, identity_reveal_link: str | None,
    participant_view: bool = False,
) -> dict:
    """The results report as ``_results_report_api_payload`` serves it, access checked.

    The final report preview (#738) builds it too, on the conversation as publishing
    would leave it, with no participation and as an organizer.
    """
    slug = conv.slug
    snapshot = conv.report_filter_snapshot
    all_hidden = bool(conv.closed_at and isinstance(snapshot, dict) and snapshot.get('all_featured_hidden'))
    informed_in_route = not all_hidden and _route_has_phase(conv, 'informed_voting')
    full_view = participation is not None or can_organize
    matched_rounds = None
    groups = []
    answer_pairs = None
    answer_changes = None
    paired_shifts = None
    if conv.closed_at and not informed_in_route:
        results = _published_explore_results(conv)
    else:
        result_filter = (
            Phase6ResultsFilter.from_snapshot(conv.report_filter_snapshot)
            if conv.closed_at else _current_phase6_results_filter(conv)
        )
        results = _build_phase6_results(
            conv, participation=participation, results_filter=result_filter,
        )
        if conv.closed_at and full_view and conv.phase6_polis_conversation_id:
            matched_rounds = _polis_server_client().get_matched_round_participant_count(
                conv.polis_id, conv.phase6_polis_conversation_id,
                p6_excluded_pids=sorted(result_filter.excluded_pids),
            )
            groups = _report_opinion_groups(conv, conv.phase6_polis_conversation_id, filt=result_filter)
        # The cross table of two statements: full view only, and only in a consultation
        # large enough for breakdowns (spec_results-access.md). Otherwise it is not read.
        pairs_offered = bool(
            results and full_view and results.get('pg_available')
            and results.get('informed_round', True)
            and answer_views.breakdown_offered(results.get('p6_participants'))
        )
        # A participant sees the pair table only after giving enough responses themself
        # (B3-P30); a reader who did not join (an organizer or site admin after close) is
        # not held to it. Read only where the table is offered at all.
        if (participation is not None and pairs_offered
                and not _gave_enough_responses_for_tables(conv, participant)):
            pairs_offered = False
        # The paired shift and the flows of who changed their response (#728) go to every
        # reader of the final report, signed in or not (owner, 2026-12-19): aggregate
        # counts, the same for everyone, each statement held to the floor on its own; the
        # counts are exact (the report shows a move of 1 to 4 as "fewer than 5", a display
        # choice, owner 2026-12-20).
        if (conv.closed_at and results and results.get('pg_available')
                and results.get('informed_round', True)):
            featured, change_counts = _answer_change_counts(conv, results, result_filter)
            if change_counts is not None:
                paired_shifts = reporting_rules.measured_shifts(
                    {fs_id: change_counts.get(tid, {}) for fs_id, tid in featured},
                )
                answer_changes = answer_views.build_answer_changes(change_counts, featured)
        # Own answers are for someone who joined, whatever other role they hold (#229).
        # While the report leaves any participant out, nobody gets marks: the app cannot
        # tell whether this viewer is one of them without reading their Polis pid, and a
        # mark would sit on figures and tables that do not count them.
        if (results and participation is not None and results.get('pg_available')
                and results.get('informed_round', True)
                and not result_filter.excluded_pids):
            results = _with_own_answers(
                conv, participant, results, with_explore=answer_changes is not None,
            )
        if pairs_offered:
            answer_pairs = _answer_pairs(conv, results, result_filter)
    # Every visible argument, for the full final report only (#729): participant text, so
    # not in the public report. A copy of the rows, never the ones a builder may cache.
    if (conv.closed_at and full_view and results and not all_hidden
            and _route_has_phase(conv, 'argument_mapping')):
        results = {**results, 'statements': [dict(row) for row in results.get('statements', [])]}
        _attach_report_arguments(
            results, per_side=None, beta=uses_beta(conv), details=uses_beta(conv))
    meta_statements = meta_by_group = families = None
    if conv.closed_at and full_view:
        # Overall answers: the full view. Per opinion group: organizers and site admins
        # only, and only after close (#322, owner 2026-12-10).
        explore_filter = _explore_report_filter(snapshot)
        excluded_pids = explore_filter.excluded_pids if explore_filter else frozenset()
        by_group = can_organize and not participant_view
        saved = snapshot.get('explore_meta') if isinstance(snapshot, dict) else None
        inputs = None
        if saved is not None:
            try:
                inputs = meta_report.from_snapshot(saved)
            except (KeyError, TypeError, ValueError, AttributeError):
                current_app.logger.exception(
                    'The saved meta statements of %s cannot be read; reading Polis', conv.slug)
        if inputs is not None:
            # Saved at publication: later moderation and regrouping in Polis leave it as
            # published.
            meta_statements, meta_by_group = _meta_report_from_inputs(
                inputs, participants_excluded=bool(excluded_pids),
                by_group=by_group, banded=False,
            )
        else:
            # Published before the inputs were saved, their read failed at publication, or
            # the saved copy cannot be read.
            meta_statements, meta_by_group = _report_meta_statements(
                conv, excluded_pids=excluded_pids, by_group=by_group, banded=False,
                frozen_excluded_tids=explore_filter.excluded_tids if explore_filter else None,
            )
        # Statement families (#729): Explore statements are participant text, so the full
        # report only, like the arguments.
        families = _report_statement_families(
            conv,
            excluded_tids=explore_filter.excluded_tids if explore_filter else frozenset(),
            excluded_pids=excluded_pids,
        )
    output_key = 'report' if conv.closed_at else 'preliminary-results'
    output_context = next(
        item for item in _output_items(conv) if item['key'] == output_key
    )
    reveal = _viewer_reveal_context(conv, participation)
    return build_results_report(
        conversation=conv,
        phase6_results=results,
        output_context=output_context,
        participation=participation,
        reveal_state=reveal['state'] if reveal else None,
        self_link=self_link,
        conversation_link=conversation_link,
        about_link=_path_conversation(slug, page='about'),
        identity_reveal_link=identity_reveal_link,
        full_view=full_view,
        opinion_groups=groups,
        matched_rounds=matched_rounds,
        answer_pairs=answer_pairs,
        answer_changes=answer_changes,
        paired_shifts=paired_shifts,
        contributions=_report_contributions(conv) if conv.closed_at else None,
        phases=_report_visible_phases(phases, all_hidden),
        informed_in_route=informed_in_route,
        meta_statements=meta_statements,
        meta_statements_by_group=meta_by_group,
        statement_families=families,
        arguments_beta=uses_beta(conv),
    )


def _require_intermediate_results_context(slug: str):
    conv = Conversation.query.filter_by(slug=slug).first_or_404()
    participant = _current_participant()
    _check_conversation_access(conv, participant, allow_access_lost_read=True)
    participation = _require_results_participation(conv, participant)
    if not _intermediate_results_available(conv, _report_phase_timeline(conv)):
        abort(409, description='Intermediate results are available from the end of Explore until close.')
    return conv, participant, participation


def _pack_results_during_explore(slug: str) -> bool:
    conv = Conversation.query.filter_by(slug=slug).first_or_404()
    return bool(conv.active and not conv.paused and conv.phase_submission
                and explore_packs.shows_pack_results(conv))


def _explore_pack_api_payload(slug: str, number: int, compare: bool) -> dict:
    # A tally needs the same ended round and joined reader as Intermediate results (#568),
    # except in the beta (#505): there it also opens during Explore, for the reader's own
    # completed pack, and fixes their answers in it.
    live = compare and _pack_results_during_explore(slug)
    if compare and not live:
        conv, participant, participation = _require_intermediate_results_context(slug)
    else:
        conv, participant, participation = _require_explore_api_context(
            slug, allow_banned_read=True, allow_access_lost_read=True,
        )
    pack = explore_packs.completed_pack(participation, number)
    if pack is None:
        abort(404, description='Pack not found.')
    if live:
        # A vote takes this lock too, so no answer changes between this read and the record.
        Participation.query.filter_by(id=participation.id).with_for_update().one()
    client = _polis_server_client()
    rows = client.get_own_explore_pack(
        conv.polis_id, _progress_subject(participant, conv), **pack,
    )
    if rows is None:
        abort(503, description='Your answers are temporarily unavailable.')
    counts = None
    if compare:
        tids = [row['tid'] for row in rows if not row['is_meta']]
        counts = client.get_round_vote_counts(conv.polis_id, tids)
        if counts is None:
            abort(503, description='Results are temporarily unavailable.')
    review = explore_packs.review(rows, corrections(db.session, conv.id), counts=counts)
    if live:
        if rows:
            explore_packs.lock(participation, number)
    else:
        explore_packs.opened(participation, number, compare=compare)
    return review


def _intermediate_results_api_payload(slug: str) -> dict:
    conv, _, participation = _require_intermediate_results_context(slug)
    results, polis_stats = _load_intermediate_results(conv)
    data = build_intermediate_results(
        conversation=conv,
        results=results,
        polis_stats=polis_stats,
        self_link=url_for('api_v1.get_intermediate_results', slug=slug),
        conversation_link=_path_conversation(slug),
        about_link=_path_conversation(slug, page='about'),
    )
    if _pack_review_available():
        data['packs'] = explore_packs.completed_numbers(participation)
    return data


def _argument_mapping_api_payload(slug: str) -> dict:
    conv, _participant, participation = _require_argument_api_context(
        slug, allow_banned_read=True, allow_access_lost_read=True,
    )
    _require_arguments_version(conv, beta=False)
    can_moderate = _can_moderate(conv)
    links = {
        'self': url_for('api_v1.get_argument_mapping', slug=slug),
        'about': _path_conversation(slug, page='about'),
        'conversation': _path_conversation(slug),
    }
    if conv.phase_submission:
        links['explore'] = _conversation_client_link(slug)
    return build_argument_mapping_state(
        conversation=conv,
        participation=participation,
        featured_data=_build_featured_data(
            conv, participation, can_mod=can_moderate,
        ),
        links=links,
        can_moderate=can_moderate,
    )


def _require_arguments_version(conv: Conversation, *, beta: bool) -> None:
    """The two versions of Arguments (#400) have their own read and commands, and only the
    one in use answers: the current version's read carries counts the beta withholds."""
    if uses_beta(conv) != beta:
        abort(409, description='This consultation uses another version of Arguments.')


def _reasons_api_payload(slug: str) -> dict:
    conv, _participant, participation = _require_argument_api_context(
        slug, allow_banned_read=True, allow_access_lost_read=True,
    )
    _require_arguments_version(conv, beta=True)
    featured = (visible_featured(conv.id, _featured_hidden_tids(conv))
                .order_by(FeaturedStatement.created_at, FeaturedStatement.id).all())
    return build_reason_state(
        conversation=conv, participation=participation, featured=featured,
        texts=_featured_texts(conv, featured), can_moderate=_can_moderate(conv),
        links={
            'self': url_for('api_v1.get_reasons', slug=slug),
            'about': _path_conversation(slug, page='about'),
            'conversation': _path_conversation(slug),
        },
    )


def _set_reason_tick_api_payload(slug: str, reason_id: int, selected: bool) -> dict:
    conv, _participant, participation = _require_argument_api_context(slug)
    _require_arguments_version(conv, beta=True)
    require_practice_consent(conv, participation)
    complete = set_reason_tick(
        conversation=conv, participation=participation,
        hidden_tids=_featured_hidden_tids(conv), argument_id=reason_id, selected=selected,
        touch=_touch_last_engagement,
    )
    return {'reasonId': reason_id, 'selected': selected, 'statementComplete': complete}


def _finish_reasons_api_payload(slug: str, featured_statement_id: int) -> dict:
    conv, _participant, participation = _require_argument_api_context(slug)
    _require_arguments_version(conv, beta=True)
    require_practice_consent(conv, participation)
    finish_statement(
        conversation=conv, participation=participation,
        hidden_tids=_featured_hidden_tids(conv),
        featured_statement_id=featured_statement_id, touch=_touch_last_engagement,
    )
    return {'featuredStatementId': featured_statement_id, 'statementComplete': True}


def _require_argument_api_context(slug: str, *, allow_banned_read: bool = False,
                                  allow_access_lost_read: bool = False):
    conv = Conversation.query.filter_by(slug=slug).first_or_404()
    participant = _current_participant()
    if participant is None:
        abort(401)
    _check_conversation_access(
        conv, participant, allow_access_lost_read=allow_access_lost_read,
    )
    participation = Participation.query.filter_by(
        participant_id=participant.id,
        conversation_id=conv.id,
    ).first()
    if participation is None:
        abort(409, description='Join this conversation before participating.')
    if not conv.active or conv.paused or not conv.phase_argument_mapping:
        abort(409, description='Argument mapping is not open.')
    if not allow_banned_read:
        _abort_if_banned(conv, participant)
    return conv, participant, participation


def _argument_links(slug: str, *, beta: bool = False) -> dict:
    return {
        'arguments': url_for(
            'api_v1.get_reasons' if beta else 'api_v1.get_argument_mapping', slug=slug),
    }


def _submit_argument_api_payload(
    slug: str, featured_statement_id: int, body: dict,
) -> tuple[dict, int]:
    conv, _participant, participation = _require_argument_api_context(slug)
    require_practice_consent(conv, participation)
    result = submit_argument_command(
        hidden_tids=_featured_hidden_tids(conv),
        conversation=conv,
        participation=participation,
        featured_statement_id=featured_statement_id,
        side=body['side'],
        body=body['body'],
        touch=_touch_last_engagement,
    )
    argument = result.argument
    return ({
        'featuredStatementId': featured_statement_id,
        'side': argument.side,
        'status': 'submitted',
        'argument': {
            'id': argument.id,
            'body': argument.body,
            'own': True,
            'selected': False,
            'capabilities': {'prioritize': False, 'flag': False},
        },
        'links': _argument_links(slug, beta=uses_beta(conv)),
    }, 201 if result.created else 200)


def _skip_argument_api_payload(
    slug: str, featured_statement_id: int, side: str,
) -> dict:
    conv, _participant, participation = _require_argument_api_context(slug)
    _require_arguments_version(conv, beta=False)
    require_practice_consent(conv, participation)
    skip_argument_contribution(
        hidden_tids=_featured_hidden_tids(conv),
        conversation=conv,
        participation=participation,
        featured_statement_id=featured_statement_id,
        side=side,
        touch=_touch_last_engagement,
    )
    return {
        'featuredStatementId': featured_statement_id,
        'side': side,
        'status': 'skipped',
        'links': _argument_links(slug),
    }


def _set_argument_priority_api_payload(
    slug: str, argument_id: int, selected: bool,
) -> dict:
    conv, _participant, participation = _require_argument_api_context(slug)
    _require_arguments_version(conv, beta=False)
    require_practice_consent(conv, participation)
    _vote, selected_count, budget = set_argument_priority(
        hidden_tids=_featured_hidden_tids(conv),
        conversation=conv,
        participation=participation,
        argument_id=argument_id,
        selected=selected,
        touch=_touch_last_engagement,
    )
    return {
        'argumentId': argument_id,
        'selected': selected,
        'selectedCount': selected_count,
        'selectionBudget': budget,
        'links': _argument_links(slug),
    }


def _submit_content_flag_api_payload(slug: str, body: dict) -> tuple[dict, int]:
    conv = Conversation.query.filter_by(slug=slug).first_or_404()
    participant = _current_participant()
    if participant is None:
        abort(401)
    _check_conversation_access(conv, participant)
    participation = Participation.query.filter_by(
        participant_id=participant.id, conversation_id=conv.id,
    ).first()
    if participation is None:
        abort(409, description='Join this conversation before flagging content.')
    if not conv.active or conv.paused:
        abort(409, description='Content flags are not open.')
    _abort_if_banned(conv, participant)
    require_practice_consent(conv, participation)
    content_type = body['contentType']
    target_id = body['targetId']
    if content_type == 'argument':
        argument = (
            Argument.query.join(FeaturedStatement)
            .filter(
                Argument.id == target_id,
                FeaturedStatement.conversation_id == conv.id,
                Argument.hidden.is_(False),
            ).first_or_404()
        )
        # The workspace offers no flag on your own argument (#347); refuse it here too,
        # so the rule does not rest on the interface alone.
        if (argument.proposer_pseudonym is not None
                and argument.proposer_pseudonym == participation.pseudonym):
            abort(409, description='You cannot flag your own argument.')
    else:
        try:
            statement_exists = target_id in _statement_text_map(conv.polis_id)
        except PolisParticipantError as exc:
            raise ExploreUpstreamError('Could not validate the statement.') from exc
        if not statement_exists:
            abort(404, description='Statement not found in this conversation.')
    result = submit_content_flag(
        conversation=conv,
        participation=participation,
        content_type=content_type,
        target_id=target_id,
        category=body['category'],
        detail=body.get('detail'),
        audit=record_audit,
    )
    return ({
        'contentType': content_type,
        'targetId': target_id,
        'category': result.flag.category,
        'status': 'open',
        'created': result.created,
        'links': {
            'conversation': _path_conversation(slug),
        },
    }, 201 if result.created else 200)


def _statement_check_api_payload(slug: str, criterion: str, text: str,
                                 derived_from: int | None = None) -> dict:
    """One check on a draft at the Check step (#559 part a). Advice only: nothing is
    stored, and the draft is neither logged nor sent anywhere. A criterion that does not
    run for this consultation's language is not found, like an unknown one."""
    conv, _participant, participation = _require_explore_api_context(slug)
    require_practice_consent(conv, participation)
    text_value = clean_text(text)
    if not fits(text_value):
        abort(400, description='Statement text must contain 1 to 280 characters.')
    if criterion == 'similar':
        if criterion not in _statement_checks_available(conv):
            abort(404)
        match = _similar_statement(conv, text_value, derived_from)
        return {
            'criterion': criterion,
            'noticed': match is not None,
            'suggestion': None,
            'existing': None if match is None else {'text': match.text},
        }
    try:
        finding = statement_checks.run(criterion, text_value, conv.language)
    except Exception as exc:  # noqa: BLE001 - optional advice, never log exception text
        current_app.logger.warning('statement check unavailable: %s', type(exc).__name__)
        finding = statement_checks.Finding(False)
    if finding is None:
        abort(404)
    return {
        'criterion': criterion,
        'noticed': finding.noticed,
        'suggestion': finding.suggestion if finding.noticed else None,
        'existing': None,
    }


def _similarity_setting(name: str) -> float:
    try:
        return max(0.0, min(1.0, float(current_app.config.get(name, 0) or 0)))
    except (TypeError, ValueError):
        return 0.0


def _statement_checks_available(conv: Conversation) -> list[str]:
    """The Check step's checks for this consultation: the text checks for its language,
    plus the similar-statement check while a site-wide threshold is set (#561, B9-5)."""
    names = statement_checks.available(conv.language)
    if (_similarity_setting('STATEMENT_DUPLICATE_MIN_SIMILARITY')
            or _similarity_setting('STATEMENT_SIBLING_MIN_SIMILARITY')):
        names.append('similar')
    return names


def _similar_statement(conv: Conversation, text: str,
                       derived_from: int | None) -> similar_statements.Match | None:
    """The closest existing statement to a draft (#561), or None. Best effort: anything
    that fails answers "nothing noticed", never an error, so Submit is never held up."""
    try:
        threshold = _similarity_setting(
            'STATEMENT_DUPLICATE_MIN_SIMILARITY' if derived_from is None
            else 'STATEMENT_SIBLING_MIN_SIMILARITY',
        )
        if not threshold:
            return None
        sibling_tids = None
        if derived_from is not None:
            # Only the newest IDs are needed. Do not load provenance objects
            # or send an unbounded list to the statistics database (#694).
            sibling_tids = [
                tid for (tid,) in db.session.query(StatementProvenance.polis_statement_id)
                .filter_by(conversation_id=conv.id, derived_from_tid=derived_from)
                .order_by(StatementProvenance.polis_statement_id.desc())
                .limit(similar_statements.MAX_CANDIDATES)
            ]
            if not sibling_tids:
                return None
        # The stats database only: the Particiapi fallback has no moderation
        # and could show a rejected statement here.
        candidates = _polis_server_client().get_similarity_candidates(conv.polis_id, sibling_tids)
        if not candidates:
            return None
        # Resolve one latest revision per eligible id (#757). Keep the moderation filter,
        # sibling scope, cap and newest-first ordering from the stats query (#694).
        candidates = candidates[:similar_statements.MAX_CANDIDATES]
        latest = db.session.query(db.func.max(StatementRevision.id)).filter(
            StatementRevision.conversation_id == conv.id,
            StatementRevision.polis_statement_id.in_([item.tid for item in candidates]),
        ).group_by(StatementRevision.polis_statement_id)
        corrected = dict(db.session.query(
            StatementRevision.polis_statement_id, StatementRevision.new_text,
        ).filter(StatementRevision.id.in_(latest)).all())
        return similar_statements.closest(text, (
            similar_statements.Candidate(item.tid, corrected.get(item.tid, item.text))
            for item in candidates
        ), threshold)
    except Exception as exc:  # noqa: BLE001 - advice only
        # The error's type only: a traceback could carry the draft or statement text.
        current_app.logger.warning('similar-statement check unavailable: %s', type(exc).__name__)
        return None


def _statement_api_payload(
    slug: str, body: dict, idempotency_key: str,
) -> tuple[dict, int]:
    conv, participant, participation = _require_explore_api_context(slug)
    require_practice_consent(conv, participation)
    text_value = clean_text(body['text'])
    if not fits(text_value):
        abort(400, description='Statement text must contain 1 to 280 characters.')
    derived_from = body.get('derivedFromStatementId')
    # Closed by hand (#304 part a): a new statement is refused; a rewording is not.
    if derived_from is None and conv.new_statements_closed:
        raise NewStatementsClosed()
    config = conv.argument_vote_data or {}
    new_statement_max = int(config.get('new_stmt_max', 3))
    if derived_from is None and len(participation.new_stmt_ids or []) >= new_statement_max:
        raise StatementQuotaExceeded()

    parent_text = None
    scores = None
    below_threshold = False
    if derived_from is not None:
        try:
            text_by_id, meta_ids = _statement_text_and_meta(conv.polis_id)
        except PolisParticipantError as exc:
            raise StatementPreparationUnavailable() from exc
        parent_text = with_latest(text_by_id, corrections(db.session, conv.id)).get(derived_from)
        if parent_text is None:
            raise UnknownParentStatement(derived_from)
        if derived_from in meta_ids:
            raise MetaStatementNotRewordable()
        scores = _statement_similarity_scores(text_value, parent_text)
        model, score = _preferred_similarity_score(scores)
        threshold = _derivative_similarity_threshold()
        below_threshold = bool(threshold and score is not None and score < threshold)
        # A rewording far from its original is asked about, never refused (#469): the
        # participant confirms, and the statement goes to moderation like any other. The
        # question comes back before anything is reserved, so the confirmation is a clean
        # resend with the same key.
        if below_threshold and body.get('confirmedRewording') is not True:
            raise DerivativeSimilarityTooLow(
                model=model, similarity=score, threshold=threshold,
            )

    try:
        policy = _ensure_statement_moderation_policy(conv)
    except (
        ModerationPolicyVerificationUnavailable,
        ModerationPolicyUpstreamFailed,
        ModerationPolicySaveFailed,
    ) as exc:
        raise StatementPreparationUnavailable() from exc

    canonical_request = {
        'text': text_value,
        'derivedFromStatementId': derived_from,
    }
    reservation = reserve_command(
        participant_id=participant.id,
        conversation_id=conv.id,
        command='statement.create',
        idempotency_key=idempotency_key,
        request_hash=request_digest(canonical_request),
    )
    if reservation.replay is not None:
        return reservation.replay, 200

    gateway, states = _explore_gateway(conv, participant)
    try:
        gateway.ensure_session()
    except ExploreUpstreamError as exc:
        # No statement POST has occurred, so a retry with the same key is safe.
        release_reservation(reservation.receipt)
        _save_explore_gateway_state(conv, gateway, states)
        raise StatementPreparationUnavailable() from exc
    try:
        # Bootstrap outside the participation-row lock: only the non-idempotent
        # POST and its local bookkeeping need serialization.
        participation = Participation.query.filter_by(
            participant_id=participant.id,
            conversation_id=conv.id,
        ).populate_existing().with_for_update().one()
        if (derived_from is None
                and len(participation.new_stmt_ids or []) >= new_statement_max):
            release_reservation(reservation.receipt)
            raise StatementQuotaExceeded()

        try:
            statement_id = gateway.submit_statement(conv.polis_id, text_value)
        except ExploreUpstreamError as exc:
            _log_statement_post_failure(conv, exc, derivative=derived_from is not None)
            raise
        decision = 1 if policy == 'auto_approve' else 0
        if decision == 1:
            try:
                _polis_server_client().moderate(conv.polis_id, statement_id, decision)
            except PolisServerError as exc:
                raise ExploreUpstreamError(
                    'The statement was created but its moderation decision is unknown.',
                    outcome_unknown=True,
                ) from exc
        if derived_from is None:
            ids = list(participation.new_stmt_ids or [])
            ids.append(statement_id)
            participation.new_stmt_ids = ids
            kind = 'new'
        else:
            provenance = StatementProvenance(
                conversation_id=conv.id,
                polis_statement_id=statement_id,
                derived_from_tid=derived_from,
                provenance_type='derivative',
                link_method='declared',
            )
            db.session.add(provenance)
            db.session.flush()
            for name, value in (scores or {}).items():
                db.session.add(StatementSimilarityScore(
                    provenance_id=provenance.id,
                    model=name,
                    value=value,
                ))
            kind = 'derivative'
        response = {
            'statementId': statement_id,
            'kind': kind,
            'derivedFromStatementId': derived_from,
            'newStatementQuotaRemaining': max(
                0,
                new_statement_max - len(participation.new_stmt_ids or []),
            ),
            'links': {
                'explore': url_for('api_v1.get_explore_state', slug=conv.slug),
            },
        }
        _touch_last_engagement(participation)
        complete_command(reservation.receipt, response)
        db.session.commit()
        record_audit(
            'statement.creation_moderation', conv_id=conv.id,
            target_type='statement', target_id=statement_id,
            decision=decision, policy=policy,
            # Recorded from the score, not from the flag: a client that always sends the
            # flag skips the question, never the record (#469).
            **({'confirmed_below_threshold': True} if below_threshold else {}),
        )
        _log_paused_statement_checks(conv, statement_id, text_value)
        return response, 201
    except ExploreUpstreamError as exc:
        db.session.rollback()
        if exc.outcome_unknown:
            # The committed pending receipt survives the rollback and blocks a
            # blind retry after an ambiguous upstream POST.
            raise
        # A definite refusal: nothing was created upstream, so the key is free again.
        release_reservation(reservation.receipt)
        if isinstance(exc, StatementAlreadyExists):
            # Identical text is already in the conversation; a retry can never succeed.
            # Known gap: after an earlier submission ended outcome-unknown (timeout; its
            # receipt stays pending), the same text under a new key lands here although the
            # existing statement may be the participant's own, so it is reported as a
            # duplicate and its provenance/new_stmt_ids are not recorded. Follow-up issue.
            raise
        raise StatementPreparationUnavailable() from exc
    finally:
        _save_explore_gateway_state(conv, gateway, states)


def _log_paused_statement_checks(conv: 'Conversation', statement_id: int, text: str) -> None:
    """Log which paused word-rule checks would have spoken on a submitted statement, so
    they can be judged against the stored statements before they are offered again.

    Names only: no statement text and no participant identifier. A failure here never
    touches the submission, which is already committed."""
    try:
        names = statement_checks.would_notice(text, conv.language)
    except Exception:  # noqa: BLE001 - advice only; the statement is already saved
        # Exception messages can contain the text a rule was inspecting.
        current_app.logger.warning('paused statement checks failed: conversation_id=%s', conv.id)
        return
    current_app.logger.info(
        'paused statement checks: conversation_id=%s statement_id=%s would_notice=%s',
        conv.id, statement_id, ','.join(names) or '-',
    )


def _log_statement_post_failure(
    conv: 'Conversation', exc: ExploreUpstreamError, *, derivative: bool,
) -> None:
    """Record why Particiapi refused or failed a statement submission.

    ``upstream_status`` is None when the gateway failed before a POST was answered (a
    transport error, or a session refresh that failed).

    Deliberately carries no statement text and no participant identifier (xid, subject,
    username, pid): only what an operator needs to tell a duplicate from an outage.
    """
    # Upstream-controlled text: keep it short, and log it quoted (%r) so neither a line break
    # nor spaces in it can fake a second line or extra key=value fields.
    problem_type = exc.problem_type[:200] if exc.problem_type else None
    current_app.logger.warning(
        'statement submission to Particiapi failed: conversation_id=%s upstream_status=%s '
        'problem_type=%r derivative=%s outcome_unknown=%s',
        conv.id, exc.status_code, problem_type, derivative, exc.outcome_unknown,
    )


def _admin_caller_signed_out() -> bool:
    """Whether the admin console should treat the caller as signed out: no session username,
    and no participant or only a practice session's demo participant. A practice session is
    not a sign-in, here as on Admin home (`_admin_home_api_payload`) and in the workspace."""
    if session.get('username') is not None:
        return False
    participant = _current_participant()
    return participant is None or participant.is_demo


def _refuse_admin() -> NoReturn:
    """Refuse an admin API call: 401 when the caller is signed out, 403 otherwise.

    The console's access boundary sends a 401 to the login and back (`?next=`), and shows
    its access page for a 403, so a signed-out visitor who opens any admin page is asked to
    log in instead of being told "Not allowed". Signed out includes a practice session
    (`_admin_caller_signed_out`). A signed-in Wikimedia or single-consultation account
    without the role gets 403.
    """
    if _admin_caller_signed_out():
        abort(401)
    abort(403)


def _require_mod_for_conv(conv_id: int) -> 'Conversation':
    """Return conversation, or refuse (`_refuse_admin`) if the current user can't moderate it."""
    conv = Conversation.query.get_or_404(conv_id)
    if not _can_moderate(conv):
        _refuse_admin()
    return conv


def _require_organizer_for_conv(conv_id: int) -> 'Conversation':
    """Return conversation, or refuse (`_refuse_admin`) if the current user can't organize it."""
    conv = Conversation.query.get_or_404(conv_id)
    if not _can_organize(conv):
        _refuse_admin()
    return conv


def _admin_participant_roster_model(conv: Conversation, *, eligibility_labels: bool = False):
    """``eligibility_labels``: also work out the wiki-based labels (#406 part e). Only for
    a viewer who may see them. This page makes no request to canivote at all: nobody is
    checked, and a rule not met is put into words only when the policy list is already
    in this process's cache (otherwise it is not named; the label and the day stay)."""
    policy_id = (conv.eligibility_event_id or '').strip()
    return build_admin_participant_roster(
        conversation=conv,
        polis_client=_polis_server_client(),
        polis_pg_configured=bool(current_app.config.get('POLIS_DATABASE_URL')),
        participant_subject=lambda participant: _progress_subject(participant, conv),
        rules_at=(
            (lambda refs: rules_at(
                find_policy(_peek_eligibility_policies(), policy_id), refs))
            if eligibility_labels else None
        ),
    )


def _admin_participant_roster_api_payload(conv_id: int) -> dict:
    conv = _require_mod_for_conv(conv_id)
    # A moderator who does not also organize sees pseudonyms only, and no eligibility
    # labels (owner, 2026-12-09, B5-10): those are for organizers and site admins.
    organizes = _can_organize(conv)
    roster = _admin_participant_roster_model(conv, eligibility_labels=organizes)
    return roster.to_api(
        self_link=url_for(
            'api_v1.get_admin_conversation_participants',
            conversation_id=conv.id,
        ),
        conversation_link=_admin_client_link(conv.id),
        include_usernames=organizes,
        # Withdrawing access is the organizers', as everything about access codes.
        can_withdraw_access=organizes,
    )


def _withdraw_admin_participant_access_api_payload(conv_id: int, participant_id: int) -> dict:
    """Withdraw the access code one participant joined with, by pseudonym (#544).

    The other half of withdrawing a code by typing it. This one knows the participant
    and never says anything about the code: not the code, not its batch, not when it
    was made or used, and not whether it had been withdrawn already. Together the two
    answers give nobody a way to tell which code belongs to which pseudonym.
    """
    conv = _require_organizer_for_conv(conv_id)
    try:
        withdraw_participant_access(
            conversation=conv, participant_id=participant_id, audit=record_audit)
    except ParticipantNotInConversation:
        abort(404, description='Participant not found in this conversation.')
    return {'participantId': participant_id, 'withdrawn': True}


def _set_admin_participant_access_api_payload(
    conv_id: int, participant_id: int, body: dict,
) -> dict:
    conv = _require_mod_for_conv(conv_id)
    try:
        result = set_participant_access(
            conversation=conv,
            roster_key=participant_id,
            by_account=_can_organize(conv),
            banned=body['banned'],
            summary=body.get('summary'),
            actor=_current_participant(),
            audit=record_audit,
        )
    except ParticipantNotInConversation:
        abort(404, description='Participant not found in this conversation.')

    def utc_iso(value):
        if value is None:
            return None
        aware = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return aware.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')

    return {
        'participantId': result.roster_key,
        'banned': result.banned,
        'changed': result.changed,
        'changedAt': utc_iso(result.changed_at),
        'summary': result.summary,
        'links': {
            'participants': url_for(
                'api_v1.get_admin_conversation_participants',
                conversation_id=conv.id,
            ),
        },
    }


def _admin_invitation_links(conv: Conversation) -> tuple[str, str]:
    return (
        url_for('api_v1.get_admin_conversation_invites', conversation_id=conv.id),
        _admin_client_link(conv.id),
    )


def _admin_invitation_roster_api_payload(conv_id: int) -> dict:
    conv = _require_mod_for_conv(conv_id)
    self_link, conversation_link = _admin_invitation_links(conv)
    return build_invitation_roster(
        conversation=conv,
        self_link=self_link,
        conversation_link=conversation_link,
        can_manage=_can_organize(conv),
        joining_open=_joining_open(conv),
    )


def _admin_access_code_batches_api_payload(conv_id: int) -> dict:
    """The batches of access codes with their counts (#544). Never a code.

    Moderators read it, as they read the invitation list; `capabilities.manage` tells
    the page whether the caller may also make and withdraw codes.
    """
    conv = _require_mod_for_conv(conv_id)
    return {
        'conversation': {'id': conv.id, 'slug': conv.slug, 'title': conv.title},
        'batches': batch_summaries(conv.id),
        'capabilities': {'manage': _can_organize(conv)},
        # What the forms of the page need to say about a code and a batch.
        'limits': {
            'codesPerRequest': BATCH_MAX_CODES,
            'codeMinLength': CODE_MIN_LENGTH,
            'codeMaxLength': CODE_MAX_LENGTH,
            'weakCodeLength': WEAK_CODE_LENGTH,
        },
        'links': {
            'self': url_for(
                'api_v1.get_admin_conversation_access_code_batches',
                conversation_id=conv.id,
            ),
            'conversation': _admin_client_link(conv.id),
            # Where a code is entered. A link to hand out is this address with ?v=<code>.
            'entry': _path_conversation(conv.slug, page='v'),
        },
    }


def _import_admin_access_codes_api_payload(conv_id: int, body: dict) -> dict:
    """Import the organizers' own codes as one labelled batch (#544).

    The rules are the command line's (`vouchers import`): codes are normalised as at
    entry, invalid lines are listed, duplicates and weak codes are counted and never
    listed (they may be live codes), and nothing is saved when no line is valid. No
    code goes into the audit row or a log line: only counts and the batch id. Every
    import gets an audit row, also one that added nothing.
    """
    # Access codes are access: organizers (and site admins) only, as for invitations.
    conv = _require_organizer_for_conv(conv_id)
    batch = VoucherBatch(conversation_id=conv.id, label=body['label'].strip())
    db.session.add(batch)
    try:
        result = import_voucher_codes(batch, codes_from_lines(body['codes']))
        if result.added:
            db.session.commit()
        else:
            db.session.rollback()
    except IntegrityError:
        db.session.rollback()
        raise AccessCodeSaveFailed() from None
    batch_id = batch.id if result.added else None
    # Every import is recorded, also one that added nothing: a run of imports that only
    # find duplicates is how someone would test which codes exist.
    record_audit('access_code.import', conv_id=conv.id,
                 target_type='voucher_batch' if batch_id is not None else None,
                 target_id=batch_id, count=len(result.added),
                 duplicates=len(result.duplicates), rejected=len(result.rejected))
    return {
        'batchId': batch_id,
        'outcome': {
            'added': len(result.added),
            'duplicates': len(result.duplicates),
            'weak': len(weak_codes(result.added)),
            # Not stored, so not codes that work: listed so the list can be corrected.
            'rejected': result.rejected,
        },
        'batches': batch_summaries(conv.id),
    }


def _generate_admin_access_codes_api_payload(conv_id: int, body: dict) -> dict:
    """Make a labelled batch of codes and return them, this once (#544).

    Only their HMACs are stored, so no later request can return them. They go into
    the answer and nowhere else: not into the audit row (count and batch id only), not
    into a log line, and not through an idempotency receipt, which would keep a copy
    of the answer in a table.
    """
    # Access codes are access: organizers (and site admins) only, as for invitations.
    conv = _require_organizer_for_conv(conv_id)
    batch = VoucherBatch(conversation_id=conv.id, label=body['label'].strip())
    db.session.add(batch)
    try:
        codes = generate_voucher_codes(batch, body['count'])
        # Everything the answer needs is read before the commit. A read that fails
        # after it would leave codes that work and that nobody was ever shown.
        db.session.flush()
        answer = {
            'batchId': batch.id,
            'codes': codes,
            'batches': batch_summaries(conv.id),
        }
        conversation_id = conv.id
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise AccessCodeSaveFailed() from None
    except Exception:
        db.session.rollback()
        raise
    # The codes are saved: from here nothing may stop the answer.
    try:
        record_audit('access_code.generate', conv_id=conversation_id,
                     target_type='voucher_batch', target_id=answer['batchId'],
                     count=len(codes))
    except Exception:
        current_app.logger.exception('audit failed: access_code.generate')
    return answer


def _withdraw_admin_access_code_batch_api_payload(conv_id: int, batch_id: int) -> dict:
    """Withdraw the codes of one batch that nobody has joined with (#544). A code in
    use is not touched: that is done per code, or per participant."""
    conv = _require_organizer_for_conv(conv_id)
    # The batch must be this consultation's: a role here gives nothing elsewhere.
    batch = VoucherBatch.query.filter_by(id=batch_id, conversation_id=conv.id).first()
    if batch is None:
        abort(404, description='Batch not found in this conversation.')
    withdrawn = withdraw_unused_codes(batch)
    db.session.commit()
    if withdrawn:
        record_audit('access_code.withdraw_batch', conv_id=conv.id,
                     target_type='voucher_batch', target_id=batch_id, count=withdrawn)
    return {
        'batchId': batch_id,
        'withdrawn': withdrawn,
        'batches': batch_summaries(conv.id),
    }


def _withdraw_admin_access_code_api_payload(conv_id: int, body: dict) -> dict:
    """Withdraw one code by typing it, whether or not it is in use (#544).

    The answer has two facts and no more. `withdrawn` is always true: afterwards nobody
    gets in with what was typed, and that holds just as well for a code this
    consultation never had and for one withdrawn before, so the three are answered
    alike. `accountLoggedOut` says whether somebody had joined with the code (owner,
    2026-12-10); it is true for such a code every time, also when it was withdrawn
    before, so the answer does not depend on what was done on the Participants page.
    It never says which account: no pseudonym, no id, no batch.

    The code is in the request body only. The audit row has no code, no batch and no
    participant, and is written only when a code was withdrawn by this request.
    """
    conv = _require_organizer_for_conv(conv_id)
    voucher = withdraw_code(body['code'], conv.id)
    changed = voucher is not None and voucher in db.session.dirty
    db.session.commit()
    in_use = voucher is not None and voucher.redeemed_at is not None
    if changed:
        record_audit('access_code.withdraw_code', conv_id=conv.id, in_use=in_use)
    return {'withdrawn': True, 'accountLoggedOut': in_use}


def _managed_polis_creation() -> bool:
    return all(current_app.config.get(key) for key in (
        'POLIS_SERVER_URL', 'POLIS_ADMIN_EMAIL', 'POLIS_ADMIN_PASSWORD',
    ))


def _require_admin_labels():
    if not _is_global_admin():
        _refuse_admin()
    return admin_labels.LabelCommands(getattr(_current_participant(), 'id', None), record_audit)


def _review_consultation_request(request_id, body):
    if not _is_global_admin():
        _refuse_admin()
    return consultation_requests.review(request_id, body, record_audit)


def _admin_catalog_api_payload() -> dict:
    if not _is_global_admin():
        _refuse_admin()
    conversations = Conversation.query.order_by(Conversation.created_at.desc()).all()
    actor_id = getattr(_current_participant(), 'id', None)
    snapshots = consultation_counts.snapshots_by_id([conv.id for conv in conversations])
    payload = build_admin_catalog(
        conversations=conversations,
        details=admin_dashboard.dashboard_details(
            conversations, actor_id=actor_id, phases=_active_phases, snapshots=snapshots),
        labels=admin_labels.all_labels(),
        labels_by_id=admin_labels.visible_labels(
            conversations, site_admin=True, phases=_active_phases, snapshots=snapshots),
        global_admins=Participant.query.filter_by(is_global_admin=True).order_by(
            Participant.mw_username,
        ).all(),
        configured_admins=ADMIN_USERS,
        actor_id=actor_id,
        phase_routes=PHASE_ROUTES,
        managed_creation=_managed_polis_creation(),
        self_link=url_for('api_v1.get_admin_catalog'),
        conversation_link=_admin_client_link,
    )
    payload['organizerRequests'] = consultation_requests.queue()
    return payload


def _set_dashboard_listing(conv_id: int, listing: str) -> dict:
    participant = _current_participant()
    if participant is None or participant.is_demo or not _is_global_admin(participant):
        _refuse_admin()
    admin_dashboard.set_listing(participant.id, conv_id, listing)
    return _admin_catalog_api_payload()


def _admin_tasks(conversations, organizer_ids):
    return build_tasks(
        conversations, organizer_ids=organizer_ids,
        stage=lambda conv: _current_stage_key(conv) if _is_linear_phase_state(conv) else None,
        pending_counts=lambda ids: _polis_server_client().get_pending_statement_counts(ids),
    )


def _site_tasks_api_payload() -> dict:
    """Fetch live work separately so the catalog, switcher and writes stay local."""
    if not _is_global_admin():
        _refuse_admin()
    conversations = Conversation.query.all()
    return _admin_tasks(conversations, {conv.id for conv in conversations})


def _admin_home_api_payload() -> dict:
    """Admin home (#538): the caller's own consultations, their role, status and open flags.

    Signed in, or 401 (a practice session is not a sign-in). Signed in without a role in
    any consultation and not a site admin: 403, so the page shows the access page rather
    than an empty list of things the caller cannot open. A site admin may hold no role, and
    then gets the empty list with the link to the dashboard.
    """
    participant = _current_participant()
    # A practice session is not a sign-in, whatever its demo participant holds: decide
    # site admin first and only for a real participant, since `_is_global_admin(None)`
    # would resolve the demo participant again.
    if participant is not None and participant.is_demo:
        participant = None
        site_admin = False
    else:
        site_admin = _is_global_admin(participant)
    if participant is None and not site_admin:
        abort(401)
    roles = (AdminRole.query.options(joinedload(AdminRole.conversation))
             .filter_by(participant_id=participant.id).all()) if participant else []
    if not roles and not site_admin:
        abort(403)
    tasks = _admin_tasks(
        (role.conversation for role in roles),
        {role.conversation_id for role in roles if role.role == 'organizer' or site_admin},
    )
    return build_admin_home(
        roles=roles,
        labels_by_id=admin_labels.visible_labels(
            (role.conversation for role in roles), site_admin=site_admin, phases=_active_phases),
        tasks=tasks,
        site_admin=site_admin,
        self_link=url_for('api_v1.get_admin_home'),
        conversation_link=_admin_client_link,
        site_admin_link=_path_site_admin(),
    )


def _admin_configuration_api_payload(conv_id: int) -> dict:
    conv = _require_organizer_for_conv(conv_id)
    return round_configuration.portable_configuration(
        conv, tier=_recommendation_profile(conv)['tier'],
        buckets=_polis_server_client().get_statements(conv.polis_id),
        copied_tids={row.polis_statement_id for row in
                     CopiedStatement.query.filter_by(conversation_id=conv.id)},
    )


def _create_admin_conversation_api_payload(body: dict) -> dict:
    if not _is_global_admin():
        _refuse_admin()
    managed = _managed_polis_creation()
    if not _valid_slug(body['slug']) or body['phaseRoute'] not in PHASE_ROUTES:
        abort(400, description='Invalid conversation slug or phase route.')
    if not managed and not _valid_polis_id(body['polisId'] or ''):
        abort(400, description='A valid Polis conversation ID is required in manual mode.')
    # A policy is checked only under wiki-based access (owner, 2026-12-02, answer 2b), and
    # a new consultation is open, invite-only or practice: the eligibility pair in the body
    # is ignored, as a settings save clears it (`services/admin_settings.py`). The fields
    # stay in the body so an older client is not refused.

    # Duplicating (#408): the source and, when asked, its seed statements are read before
    # anything is created, so a source that cannot be read leaves nothing half-made.
    approval = body.get('approval')
    proposal = consultation_requests.pending(approval['requestId']) if approval else None
    template = body.get('round')
    if template and template['seedStatements'] and not managed:
        abort(400, description='Importing seed statements requires a new managed voting conversation.')
    duplicate = body.get('duplicate')
    source = statements = None
    if duplicate is not None:
        source = db.session.get(Conversation, duplicate['sourceId'])
        if source is None:
            abort(404)
        if duplicate['seedStatements'] != 'none':
            featured_tids = frozenset(
                row.polis_statement_id
                for row in FeaturedStatement.query.filter_by(conversation_id=source.id)
            ) if duplicate['seedStatements'] == 'featured' else frozenset()
            # The voting service's own database only: the Particiapi fallback has no
            # moderation and lists rejected statements as approved, so without the
            # database nothing is created (503).
            statements = duplicate_statements(
                _polis_server_client().get_statements(source.polis_id),
                duplicate['seedStatements'], featured_tids=featured_tids,
            )
            if statements is None:
                raise DuplicateSeedStatementsUnavailable()
    copied = (duplicate_fields(source, access_policy=body['accessPolicy'])
              if source is not None else {})
    if template:
        copied['short_title'] = template['shortTitle'].strip() or None
        copied['recommended_quantities'] = {'tier': template['recommendationTier']}
    copied.update(consultation_setup.setup_changes(body))
    if 'argumentTarget' in body:
        current = copied.get('recommended_quantities') or {}
        copied['recommended_quantities'] = consultation_setup.quantities(
            current.get('tier', _DEFAULT_RECOMMENDATION_TIER), current, body,
        )

    def new_conversation(polis_id):
        conversation = Conversation(
            slug=body['slug'], title=body['title'].strip(), polis_id=polis_id,
            active=True, access_policy=body['accessPolicy'],
            phase_route=body['phaseRoute'],
            intro_text=body['introMarkdown'].strip(),
            outro_text=body['outroMarkdown'].strip(),
            eligibility_event_id=None,
            eligibility_label=None,
            statement_moderation_policy='moderate',
        )
        for field, value in copied.items():
            setattr(conversation, field, value)
        if conversation.access_policy == 'demo':
            apply_demo_access_settings(conversation)
        if proposal is not None:
            consultation_requests.approve(
                proposal, conversation, grant=approval['grantOrganizer'],
                actor_id=getattr(_current_participant(), 'id', None),
            )
        return conversation

    result = create_admin_conversation(
        fields={**body, 'polis_id': body['polisId']},
        existing_slug=Conversation.query.filter_by(slug=body['slug']).first() is not None,
        managed_creation=managed,
        create_upstream=lambda title: _polis_server_client().create_conversation(
            title, strict_moderation=True,
        ),
        conversation_factory=new_conversation,
        session=db.session,
        audit=lambda conversation_id, slug: record_audit(
            'conversation.create', conv_id=conversation_id, slug=slug,
            **({'duplicate_of': source.id} if source is not None else {}),
        ),
        upstream_errors=(PolisServerError,),
    )
    conversation = result.conversation
    payload = {
        'conversation': {
            'id': conversation.id,
            'slug': conversation.slug,
            'title': conversation.title,
        },
        'links': {
            'manage': _admin_client_link(conversation.id),
            'catalog': url_for('api_v1.get_admin_catalog'),
        },
    }
    if proposal is not None:
        record_audit('consultation_request.approve', conv_id=conversation.id,
                     target_type='request', target_id=proposal.id, granted=approval['grantOrganizer'])
        if approval['grantOrganizer']:
            record_audit('role.grant', conv_id=conversation.id, target_type='participant',
                         target_id=proposal.participant_id, role='organizer')
    if template:
        payload['importedSeeds'] = round_configuration.import_seeds(
            conversation, template['seedStatements'],
            add_seeds_each=_polis_server_client().add_seeds_each,
            upstream_errors=(PolisServerError,), audit=record_audit,
        )
    if source is not None:
        payload['duplicate'] = _finish_duplicate(
            source=source, target=conversation, duplicate=duplicate, statements=statements,
        )
    return payload


def _finish_duplicate(*, source, target, duplicate: dict, statements) -> dict:
    """What a duplicate adds once the copy exists (#408): roles and statements. The source
    is left exactly as it was (owner, 2026-12-20): the copy sits next to it.

    Every copied statement is posted as a seed statement by the system account in the
    copy's Polis conversation; a ``CopiedStatement`` row keeps where it came from (source
    conversation, source tid, and whether a participant wrote it); a meta statement is
    approved as meta. A statement Polis refuses, or creates but does not approve, is counted
    as failed in the receipt, never retried silently. Whatever stops the copying halfway,
    what was made keeps its provenance and the audit row is written. Statement text is
    never logged."""
    actor = _current_participant()
    actor_id = getattr(actor, 'id', None)
    # The person duplicating becomes organizer of the copy; the source's organizers and
    # moderators only when Roles is ticked.
    wanted = {(actor_id, 'organizer')} if actor_id is not None else set()
    if duplicate['roles']:
        wanted |= {(role.participant_id, role.role) for role in source.roles}
    for participant_id, role in sorted(wanted):
        db.session.add(AdminRole(
            participant_id=participant_id, conversation_id=target.id, role=role,
            granted_by=actor_id,
        ))
    db.session.commit()
    copied = []
    unapproved = 0
    done = 0
    statements = statements or []
    try:
        outcomes = _polis_server_client().add_seeds_each(
            target.polis_id, [statement.text for statement in statements],
            metas=[statement.meta for statement in statements],
        ) if statements else ()
        for statement, (created, tid, _error, approved) in zip(statements, outcomes):
            done += 1
            if not created:
                continue
            # Created: it exists in the copy, so its provenance is kept even when the
            # approval failed and it waits as pending (counted as failed in the receipt).
            db.session.add(CopiedStatement(
                conversation_id=target.id, polis_statement_id=tid,
                source_conversation_id=source.id, source_statement_id=statement.source_tid,
                by_participant=statement.by_participant,
            ))
            if approved:
                copied.append(statement)
            else:
                unapproved += 1
    except Exception as exc:  # noqa: BLE001 -- what was made is still recorded below
        # Ids and the exception class only: a Polis error can quote the statement.
        current_app.logger.warning(
            'duplicate %s of %s: copying statements stopped after %d of %d (%s)',
            target.id, source.id, done, len(statements), type(exc).__name__,
        )
    try:
        db.session.commit()
    except Exception as exc:  # noqa: BLE001 -- the audit row is still written
        db.session.rollback()
        current_app.logger.warning(
            'duplicate %s of %s: provenance not saved (%s)',
            target.id, source.id, type(exc).__name__,
        )
    failed = len(statements) - len(copied)
    record_audit(
        'conversation.duplicate', conv_id=target.id, target_type='conversation',
        target_id=source.id, roles=bool(duplicate['roles']),
        roles_granted=len(wanted), statements=duplicate['seedStatements'],
        statements_copied=len(copied),
        statements_copied_seed=sum(not item.by_participant for item in copied),
        statements_copied_participant=sum(item.by_participant for item in copied),
        statements_copied_meta=sum(item.meta for item in copied),
        statements_failed=failed, statements_unapproved=unapproved,
    )
    return {
        'sourceId': source.id,
        'seedStatements': ({'copied': len(copied), 'failed': failed}
                           if duplicate['seedStatements'] != 'none' else None),
    }


def _grant_global_admin_api_payload(body: dict) -> dict:
    if not _is_global_admin():
        _refuse_admin()
    participant = Participant.query.filter_by(
        mw_username=body['username'].strip(),
    ).first()
    changed = set_global_admin(
        participant=participant, granted=True, session=db.session,
        configured_usernames=ADMIN_USERS,
        audit=lambda participant_id, granted: record_audit(
            'global_admin.grant', target_type='participant', target_id=participant_id,
        ),
    )
    return {
        'participantId': participant.id,
        'username': participant.mw_username,
        'granted': True,
        'changed': changed,
        'catalog': _admin_catalog_api_payload(),
    }


def _reminder_settings() -> ReminderSettings:
    return ReminderSettings.from_config(current_app.config, user_agent=_MW_USER_AGENT)


def _run_reminder_test(*, wiki: str, channel: str, recipient: str):
    """One test message from the bot (#577): the API's test button and the CLI share this.

    Raises `ReminderTestRefused` for a request that is not allowed; otherwise returns a
    `ReminderTestResult`. Either way it writes one audit row (outcome, wiki, channel,
    reason; never the recipient's name)."""
    settings = _reminder_settings()
    message = ReminderTestMessage(
        subject=i18n.resolve('admin-reminder-test-mail-subject'),
        body=i18n.resolve('admin-reminder-test-mail-body'),
        summary=i18n.resolve('admin-reminder-test-talk-summary'),
    )
    # A command-line run has no signed-in actor; say so instead of leaving it unexplained.
    origin = {} if has_request_context() else {'actor_kind': 'cli'}
    # Only known values go into the audit row: a refused request may carry anything.
    audited = {
        'wiki': wiki if wiki in WIKI_HOSTS else 'other',
        'channel': channel if channel in REMINDER_CHANNELS else 'other',
    }
    try:
        result = send_test_message(
            wiki=wiki, channel=channel, recipient=recipient, settings=settings,
            message=message, client_factory=default_client_factory(settings),
        )
    except ReminderTestRefused as exc:
        record_audit('reminder.test', outcome='refused', reason=exc.code, **audited, **origin)
        raise
    record_audit(
        'reminder.test', outcome=result.outcome, reason=result.reason, code=result.code,
        sent_via=result.sent_via, **audited, **origin,
    )
    return result


TALK_CHECK_OPERATION = 'reminder.talk_check'


def _run_talk_check(hours: int):
    """One check of the bot's talk-page posts (#589 part b), and its audit row: counts and
    wiki keys only, which is what the console line reads."""
    settings = _reminder_settings()
    talk = settings.talk_credentials
    result = run_talk_check(
        now=datetime.now(timezone.utc).replace(tzinfo=None),
        bot_account=talk.account if talk else None,
        client_for=talk_check_client_for(settings.user_agent),
        window=timedelta(hours=hours),
    )
    record_audit(
        TALK_CHECK_OPERATION, outcome=result.outcome, checked=result.checked,
        missing=result.missing, not_checked=result.not_checked, unlinked=result.unlinked,
        unknown_wiki=result.unknown_wiki, no_account=result.no_account,
        failed_wikis=dict(result.failed_wikis), cut_off_wikis=list(result.cut_off_wikis),
        hours=hours, actor_kind='cli',
    )
    return result


def _talk_check_state() -> dict:
    """The last check of the bot's talk-page posts, for the console: when, and counts."""
    last = (AuditEvent.query.filter_by(operation=TALK_CHECK_OPERATION)
            .order_by(AuditEvent.id.desc()).first())
    if last is None:
        return {'ranAt': None, 'checked': 0, 'missing': 0, 'incomplete': False}
    detail = last.detail or {}
    ran_at = last.ts if last.ts.tzinfo else last.ts.replace(tzinfo=timezone.utc)
    return {
        'ranAt': ran_at.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z'),
        'checked': int(detail.get('checked') or 0),
        'missing': int(detail.get('missing') or 0),
        'incomplete': bool(detail.get('failed_wikis') or detail.get('cut_off_wikis')),
    }


def _reminder_test_api_payload() -> dict:
    if not _is_global_admin():
        _refuse_admin()
    settings = _reminder_settings()
    return {
        'talkCheck': _talk_check_state(),
        'wikis': [{'key': wiki, 'host': host} for wiki, host in WIKI_HOSTS.items()],
        'recipients': list(settings.test_recipients),
        'credentialsSet': {channel: settings.credentials_for(channel) is not None
                           for channel in REMINDER_CHANNELS},
    }


def _send_reminder_test_api_payload(body: dict) -> dict:
    if not _is_global_admin():
        _refuse_admin()
    result = _run_reminder_test(
        wiki=body['wiki'], channel=body['channel'], recipient=body['recipient'],
    )
    return {
        'outcome': result.outcome, 'reason': result.reason, 'code': result.code,
        'sentVia': result.sent_via,
    }


def _current_stage_key(conv) -> str:
    return _phase_sequence_for(conv)[_current_stage_index(conv)]['key']


def _reminders_paused() -> bool:
    """Reminders are paused, by the environment or by the app's configuration."""
    return (_truthy(os.environ.get('REMINDERS_PAUSED', ''))
            or bool(current_app.config['REMINDERS_PAUSED']))


def _over_unanswered_threshold(conv, participations) -> set:
    """Who of these participations has more statements left to answer than the site-wide
    number (#602). One query on Polis's database for all of them; only the ids of the
    people over the number come back, never a count."""
    return over_unanswered_threshold(
        conv, participations,
        threshold=current_app.config['REMINDERS_UNANSWERED_THRESHOLD'],
        subject=_progress_subject,
        progress=_polis_server_client().get_statement_progress_for_participants,
    )


def _staff_reminder_actor() -> 'Participant':
    """The super admin behind a staff reminder run (#576); anyone else is refused."""
    participant = _current_participant()
    if not can_send_reminders(participant, None, admin_usernames=ADMIN_USERS):
        _refuse_admin()
    return participant


def _reminder_bot_logins_set() -> bool:
    """Both bot logins are set: a real send may reach either channel."""
    settings = _reminder_settings()
    return all(settings.credentials_for(channel) is not None for channel in REMINDER_CHANNELS)


def _reminder_bot_client_for():
    """(wiki, channel) -> the bot's client for that channel's login; None unless both
    logins are set. Nothing is opened until the sender asks for a client."""
    if not _reminder_bot_logins_set():
        return None
    settings = _reminder_settings()
    make_client = default_client_factory(settings)
    return lambda wiki, channel: make_client(wiki, settings.credentials_for(channel))


def _public_base_url() -> str | None:
    """Proto's public address for permanent links in reports and reminders.

    Taken from the configured OAuth callback address, never from the request, so a
    link in a real message cannot follow a Host header. Only an https address with a
    plain host counts: no http, and no "name@" part that would make a link read as
    one site and lead to another."""
    address = urlparse(current_app.config.get('OAUTH_REDIRECT_URI') or '')
    if address.scheme != 'https' or '@' in address.netloc or not address.hostname:
        return None
    return f'{address.scheme}://{address.netloc}'


def _reminder_message_settings() -> 'MessageSettings | None':
    origin = _public_base_url()
    if not origin:
        return None
    return MessageSettings(
        base_url=origin,
        operator_username=current_app.config['REMINDERS_OPERATOR_USERNAME'],
        unanswered_threshold=current_app.config['REMINDERS_UNANSWERED_THRESHOLD'])


def _staff_reminder_state_api_payload(conv_id: int) -> dict:
    _staff_reminder_actor()
    conv = Conversation.query.get_or_404(conv_id)
    state = staff_reminder_state(conv, admin_usernames=ADMIN_USERS,
                                 phase_key=_current_stage_key(conv),
                                 active_phases=_active_phases)
    state['sendAvailable'] = (state['automatedSendApproved'] and _reminder_bot_logins_set()
                              and _reminder_message_settings() is not None)
    return state


def _run_staff_reminder_api_payload(conv_id: int, body: dict) -> dict:
    """Dry run of one reminder to this consultation's staff only (#576, step 1)."""
    actor = _staff_reminder_actor()
    conv = Conversation.query.get_or_404(conv_id)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    result = run_staff_dry_run(
        conv, body['reminderType'],
        phase_key=_current_stage_key(conv),
        now=now, triggered_by=actor, admin_usernames=ADMIN_USERS,
        active_phases=_active_phases,
        email_cap=current_app.config['REMINDERS_EMAIL_DAILY_CAP'],
        paused=_reminders_paused(),
    )
    outcomes = Counter(f"{row['channel']}_{row['status']}" for row in result.rows)
    record_audit('reminder.staff_dry_run', conv_id=conv.id, target_type='reminder',
                 target_id=result.reminder_id, reminder_type=body['reminderType'],
                 **outcomes)
    return {'reminderId': result.reminder_id, 'rows': result.rows}


def _send_staff_reminder_api_payload(conv_id: int, body: dict) -> dict:
    """One reminder sent for real to this consultation's staff only (#576 part a).

    Super admins only. Who receives it is decided in the service, from the
    consultation's roles and ticks; the request names a message type and the counts
    the super admin confirmed, nothing else. The audit row says who triggered it,
    for which consultation, and counts per channel and outcome; never a recipient."""
    actor = _staff_reminder_actor()
    conv = Conversation.query.get_or_404(conv_id)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    try:
        result = run_staff_send(
            conv, body['reminderType'],
            phase_key=_current_stage_key(conv),
            now=now, triggered_by=actor, admin_usernames=ADMIN_USERS,
            active_phases=_active_phases,
            email_cap=current_app.config['REMINDERS_EMAIL_DAILY_CAP'],
            paused=_reminders_paused(),
            confirmed_counts=body['confirmedCounts'],
            client_for=_reminder_bot_client_for(), messages=_reminder_message_settings(),
        )
    except STAFF_REMINDER_REFUSALS:
        raise                       # nothing was handed out; the route says why
    except Exception:
        # The run broke off after it began: some messages may have gone out.
        db.session.rollback()
        record_audit('reminder.staff_send', conv_id=conv.id, outcome='broke_off',
                     reminder_type=body['reminderType'])
        raise
    outcomes = Counter(f"{row['channel']}_{row['status']}" for row in result.rows)
    record_audit('reminder.staff_send', conv_id=conv.id, target_type='reminder',
                 target_id=result.reminder_id, reminder_type=body['reminderType'],
                 **outcomes)
    return {'reminderId': result.reminder_id, 'rows': result.rows}


def _participant_reminders_api_payload(conv_id: int) -> dict:
    """Super admins only (#576 part c): what queueing a participant reminder would
    reach, in counts, and this consultation's queued reminders."""
    _staff_reminder_actor()
    conv = Conversation.query.get_or_404(conv_id)
    return reminder_participant_run.state(
        conv, phase_key=_current_stage_key(conv), active_phases=_active_phases,
        now=datetime.now(timezone.utc).replace(tzinfo=None),
        email_cap=current_app.config['REMINDERS_EMAIL_DAILY_CAP'])


def _queue_participant_reminder_api_payload(conv_id: int, body: dict) -> dict:
    """A super admin queues one participant reminder: a message type and a day (UTC)."""
    actor = _staff_reminder_actor()
    conv = Conversation.query.get_or_404(conv_id)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    reminder = reminder_participant_run.queue(
        conv, body['reminderType'], body['sendDay'], phase_key=_current_stage_key(conv),
        now=now, queued_by=actor, active_phases=_active_phases, paused=_reminders_paused())
    # Counts only: never who would get it.
    record_audit('reminder.participant_queue', conv_id=conv.id, target_type='reminder',
                 target_id=reminder.id, reminder_type=reminder.reminder_type,
                 send_day=reminder.send_day.isoformat(),
                 wiki_approved=reminder_wikis.is_approved(conv.reminder_wiki),
                 **reminder_participant_run.queued_counts(
                     conv, reminder, now=now,
                     email_cap=current_app.config['REMINDERS_EMAIL_DAILY_CAP']))
    return {'reminderId': reminder.id, 'reminderType': reminder.reminder_type,
            'sendDay': reminder.send_day.isoformat()}


def _run_participant_reminder_api_payload(conv_id: int, reminder_id: int) -> dict:
    """A super admin hands out one queued participant reminder now, in dry run."""
    actor = _staff_reminder_actor()
    conv = Conversation.query.get_or_404(conv_id)
    result = reminder_participant_run.run_by_hand(
        conv, reminder_id, now=datetime.now(timezone.utc).replace(tzinfo=None),
        triggered_by=actor, active_phases=_active_phases,
        email_cap=current_app.config['REMINDERS_EMAIL_DAILY_CAP'],
        paused=_reminders_paused(), over_threshold=_over_unanswered_threshold)
    record_audit('reminder.participant_run', conv_id=conv.id, target_type='reminder',
                 target_id=reminder_id, reminder_type=result['reminderType'],
                 send_day=result['sendDay'],
                 **{f"{row['channel']}_{row['status']}": row['count']
                    for row in result['outcomes']})
    return result


def _updates_download_actor() -> 'Participant':
    """The site admin behind a download of who agreed to updates (#323).

    Any site admin by `_is_global_admin()`: the database flag `Participant.is_global_admin`
    or a username in the server configuration (`ADMIN_USERS`). A configured site admin
    cannot be given the flag (`GlobalAdminAlreadyConfigured`), so the configuration must
    count here too. The actor must still be a signed-in participant row, so every download
    has a participant id in its audit row. A practice session is not a sign-in.
    """
    participant = _current_participant()
    if participant is None or participant.is_demo or not _is_global_admin(participant):
        _refuse_admin()
    return participant


def _updates_download_state_api_payload(conv_id: int) -> dict:
    """Counts only, per channel: what the screen shows before a download."""
    _updates_download_actor()
    conv = Conversation.query.get_or_404(conv_id)
    return updates_download.counts(conv)


def _updates_download_file(conv_id: int, file: str | None) -> 'updates_download.Download':
    """One file of who agreed to updates for one consultation, built in memory.

    The role check comes first, before the consultation is looked up or the request is
    read. The audit row is written before the file is handed out, and not through
    `record_audit`, which carries on when the row cannot be written: here a failed write
    is an error and nobody gets a file. The row holds ids, the file kind and counts,
    never a username.
    """
    actor = _updates_download_actor()
    conv = Conversation.query.get_or_404(conv_id)
    made_at = datetime.now(timezone.utc)
    polis = _polis_server_client()
    download = updates_download.build(
        conv, file, made_at,
        left=lambda conversation, participants: updates_download.statements_left(
            conversation, participants, subject=_progress_subject,
            progress=polis.get_statement_progress_for_participants,
            voted=polis.get_voted_statements_for_participants,
            hidden=polis.get_hidden_statement_ids))
    db.session.add(AuditEvent(
        actor_participant_id=actor.id, conversation_id=conv.id,
        operation='updates.download', target_type='updates_download', target_id=file,
        outcome='ok', ts=made_at, detail={'rows': download.rows, **download.counts}))
    db.session.commit()
    current_app.logger.info(
        'audit %s', 'updates.download',
        extra={'audit': True, 'operation': 'updates.download', 'conversation_id': conv.id,
               'target_type': 'updates_download', 'target_id': file, 'outcome': 'ok'})
    return download


def _set_global_admin_api_payload(participant_id: int, body: dict) -> dict:
    if not _is_global_admin():
        _refuse_admin()
    participant = db.session.get(Participant, participant_id)
    actor = _current_participant()
    changed = set_global_admin(
        participant=participant, granted=body['granted'], session=db.session,
        actor_id=actor.id if actor is not None else None,
        configured_usernames=ADMIN_USERS,
        audit=lambda target_id, granted: record_audit(
            'global_admin.grant' if granted else 'global_admin.revoke',
            target_type='participant', target_id=target_id,
        ),
    )
    return {
        'participantId': participant.id,
        'username': participant.mw_username,
        'granted': body['granted'],
        'changed': changed,
        'catalog': _admin_catalog_api_payload(),
    }


def _admin_role_roster_api_payload(conv_id: int) -> dict:
    conv = _require_mod_for_conv(conv_id)
    return build_admin_role_roster(
        conversation=conv,
        can_manage=_is_global_admin(),
        self_link=url_for(
            'api_v1.get_admin_conversation_roles', conversation_id=conv.id,
        ),
        conversation_link=_admin_client_link(conv.id),
    )


_PUBLICATION_READINESS = (
    ('cleanup_reviewed_results', i18n.resolve('adminconv-cleanup-li1')),
    ('cleanup_moderated_flagged', i18n.resolve('adminconv-cleanup-li2')),
    ('cleanup_reviewed_exclusions', i18n.resolve('adminconv-cleanup-li3')),
    ('cleanup_report_intro', i18n.resolve('adminconv-cleanup-li4')),
)
_PUBLICATION_READINESS_IDS = {key for key, _label in _PUBLICATION_READINESS}


def _admin_lifecycle_api_payload(conv_id: int) -> dict:
    conv = _require_mod_for_conv(conv_id)
    participant = _current_participant()
    sequence = _phase_sequence_for(conv)
    active = _active_phases(conv)
    early_route = _early_close_route(conv)
    # Ending participation early leaves the informed vote out, so it needs no Phase 6 round.
    phase6_required = _route_has_phase(conv, 'informed_voting') and early_route is None
    phase6_ready = bool(conv.phase6_polis_conversation_id) or not phase6_required
    client = _polis_server_client()
    polis_stats = client.get_polis_stats(conv.polis_id)
    can_organize = _can_organize(conv, participant)
    # Share the report timeline query with the informed-round summary. Do not
    # perform any return-rate work for moderators, short routes or tiny cohorts.
    read_returns = bool(
        can_organize and current_app.config.get('POLIS_DATABASE_URL')
        and _route_has_phase(conv, 'argument_mapping') and polis_stats
        and polis_stats['n_participants'] >= reporting_rules.min_total()
    )
    phases = (_report_phase_timeline(conv, include_schedule=read_returns)
              if conv.phase6_polis_conversation_id or read_returns else [])
    informed_finished = _round_finished(conv, phases, 'informed_voting')
    initial_finished = _round_finished(conv, phases, 'submission')
    phase6_visible = bool(conv.phase6_polis_conversation_id) and (
        conv.phase_informed_voting or informed_finished
    )
    phase6_stats = (
        client.get_polis_stats(conv.phase6_polis_conversation_id)
        if phase6_visible else None
    )
    stats_unavailable = bool(current_app.config.get('POLIS_DATABASE_URL')) and (
        polis_stats is None or (phase6_visible and phase6_stats is None)
    )
    # The Overview names the largest shift. Apply the report's filter here too,
    # leaving out the summary on a failed read without blocking the console.
    phase6_results = None
    if informed_finished and not (conv.report_filter_snapshot or {}).get('all_featured_hidden'):
        try:
            result_filter = (Phase6ResultsFilter.from_snapshot(conv.report_filter_snapshot)
                             if conv.closed_at else _current_phase6_results_filter(conv))
        except ServiceUnavailable:
            stats_unavailable = True
        else:
            phase6_results = _build_phase6_results(
                conv, participation=None, include_initial=initial_finished, results_filter=result_filter,
            )
    phase_groups = _phase_stat_groups(conv, polis_stats, phase6_stats)
    confirmed_featured_count = FeaturedStatement.query.filter_by(
        conversation_id=conv.id, confirmed_by_admin=True,
    ).count()
    phase6_seeded_count = FeaturedStatement.query.filter(
        FeaturedStatement.conversation_id == conv.id,
        FeaturedStatement.confirmed_by_admin.is_(True),
        FeaturedStatement.phase6_polis_statement_id.isnot(None),
    ).count()
    reveal = _reveal_context(conv, participation=None)
    biggest_shift = None
    if phase6_results:
        # Preliminary rows are in statement order, so the largest shift is looked up.
        biggest = max((
            row for row in phase6_results.get('statements', [])
            if row.get('shift') is not None
        ), key=lambda row: abs(row['shift']), default=None)
        if biggest:
            # Before the final report the statement is named without the exact shift,
            # as in the report preview (reporting_rules: preliminary percentage bands).
            biggest_shift = {
                'text': biggest['text'],
                'shift': biggest['shift'] if conv.closed_at else None,
            }
        results_filter = phase6_results.get('filter')
        informed_summary = {
            'participants': phase6_results.get('p6_participants'),
            'statementCount': len(phase6_results.get('statements', [])),
            'largestShift': biggest_shift,
            'excludedStatementCount': len(results_filter.excluded_tids),
            'excludedParticipantCount': len(results_filter.excluded_pids),
        }
    else:
        informed_summary = None
    returns = []
    if read_returns and not stats_unavailable:
        snapshot = conv.report_filter_snapshot if conv.closed_at else None
        explore = _explore_report_filter(snapshot)
        informed = (Phase6ResultsFilter.from_snapshot(snapshot)
                    if isinstance(snapshot, dict) and snapshot.get('round') != 'submission'
                    else (phase6_results or {}).get('filter'))
        returns = build_phase_returns(
            conversation=conv, phases=phases, client=client,
            subject=((lambda xid: _conversation_subject(xid, conv))
                     if current_app.config.get('PARTICIAPI_SUB_SECRET') else None),
            explore_exclusions=explore.excluded_pids if explore else (),
            informed_exclusions=informed.excluded_pids if informed else (),
        )
    return build_admin_lifecycle(
        conversation=conv,
        labels=admin_labels.visible_labels(
            [conv], site_admin=_is_global_admin(participant), phases=_active_phases)[conv.id],
        role_label=_conversation_role_label(conv, participant),
        phase_sequence=sequence,
        current_stage_index=_current_stage_index(conv),
        active_phase_keys=active,
        linear=_is_linear_phase_state(conv),
        transition=_transition_context(conv),
        schedule=_schedule_context(conv),
        publication_readiness={
            'windowOpen': _in_cleanup_window(conv),
            'earlyClose': {
                'route': early_route,
                'skippedPhases': [
                    {'key': stage['key'], 'label': stage['label']} for stage in sequence
                    if stage['key'] not in PHASE_ROUTES[early_route]['keys']
                ],
            } if early_route else None,
            'preconditions': [
                {'id': key, 'label': label, 'met': None, 'note': None}
                for key, label in _PUBLICATION_READINESS
            ] + [{
                'id': 'phase6_initialized',
                'label': 'Informed voting round initialized',
                'met': phase6_ready,
                'note': None if phase6_ready else (
                    'Initialize informed voting before publishing.'
                ),
            }],
        },
        identity_reveal=(
            {
                'state': reveal['state'],
                'opensAt': (
                    reveal['opens_at'].isoformat()
                    if reveal.get('opens_at') else None
                ),
                'closesAt': (
                    reveal['closes_at'].isoformat()
                    if reveal.get('closes_at') else None
                ),
                'daysLeft': reveal.get('days_left'),
            }
            if reveal else None
        ),
        phase6_setup=(
            {
                'polisConversationId': conv.phase6_polis_conversation_id,
                'seededStatementCount': phase6_seeded_count,
                'confirmedStatementCount': confirmed_featured_count,
            }
            if conv.phase_informed_voting else None
        ),
        statistics={
            'upstreamUnavailable': stats_unavailable,
            'groups': [{
                'key': group['key'],
                'label': group['label'],
                'tiles': [{
                    'key': tile['key'],
                    'value': tile['value'],
                    'params': tile['params'],
                    'label': tile['label'],
                    'unit': tile.get('unit'),
                    'note': tile.get('note'),
                    'noteParams': tile.get('noteParams'),
                } for tile in group['tiles']],
            } for group in phase_groups],
            'informedVoting': informed_summary,
            **({'returns': returns} if returns else {}),
        },
        counts={
            'participants': Participation.query.filter_by(conversation_id=conv.id).count(),
            'openFlags': ContentFlag.query.filter_by(conversation_id=conv.id, status='open').count(),
            'featuredStatements': confirmed_featured_count,
        },
        can_organize=can_organize,
        can_administer=_is_global_admin(participant),
        links={
            'self': url_for('api_v1.get_admin_conversation_lifecycle', conversation_id=conv.id),
            'participantView': _path_conversation(conv.slug),
            'moderation': _admin_client_link(conv.id, 'flags'),
            'statements': _admin_client_link(conv.id, 'statements'),
            'settings': _admin_client_link(conv.id, 'settings'),
            'termination': _admin_client_link(conv.id, 'termination'),
        },
    )


def _admin_audit_api_payload(conv_id: int, category, actor, page) -> dict:
    conv = _require_organizer_for_conv(conv_id)
    viewer = _current_participant()
    # Site-wide privileges alone do not open the private moderation log.
    organizer = _holds_conversation_role(conv, viewer, role='organizer')
    return build_audit(conv, organizer=organizer, category=category, actor=actor, page=page,
                       phase_keys=_PHASE_BY_KEY, route_keys=PHASE_ROUTES)


def _admin_activity_api_payload(conv_id: int) -> dict:
    """Load history only on the Overview, never on every admin page (#768)."""
    conv = _require_organizer_for_conv(conv_id)
    client = _polis_server_client()
    informed_visible = bool(conv.phase6_polis_conversation_id) and (
        conv.phase_informed_voting or _round_finished(
            conv, _report_phase_timeline(conv), 'informed_voting')
    )
    return build_activity(
        conv, phase_keys=_PHASE_BY_KEY, explore=client.get_daily_activity(conv.polis_id),
        informed=(client.get_daily_activity(conv.phase6_polis_conversation_id)
                  if informed_visible else None),
        informed_visible=informed_visible,
    )


def _eligibility_configured() -> bool:
    """Whether this server has a canivote address to read the policy list from."""
    return bool((current_app.config.get('ACCOUNT_ELIGIBILITY_URL') or '').strip())


def _cached_eligibility_policies() -> list[dict] | None:
    return POLICY_CACHE.get(
        current_app.config.get('ACCOUNT_ELIGIBILITY_URL', ''),
        user_agent=_MW_USER_AGENT, logger=current_app.logger,
    )


def _peek_eligibility_policies() -> list[dict] | None:
    """canivote's policy list only if this process already holds it: never a request."""
    return POLICY_CACHE.peek(current_app.config.get('ACCOUNT_ELIGIBILITY_URL', ''))


def _eligibility_policies() -> list[dict] | None:
    """canivote's policy list (#530), cached; None when it is not configured or down."""
    policies = _cached_eligibility_policies()
    return None if policies is None else [public_policy(policy) for policy in policies]


def _admin_eligibility_policies_api_payload() -> dict:
    """The policies an organizer may choose from (#530): to a site admin, and to anyone
    who organizes at least one consultation. A moderator reads the chosen policy from the
    settings payload and never needs the list."""
    participant = _current_participant()
    # A practice session is not a sign-in (as on Admin home): decide site admin only for a
    # real participant, since `_is_global_admin(None)` would resolve the demo one again.
    if participant is not None and participant.is_demo:
        participant = None
        site_admin = False
    else:
        site_admin = _is_global_admin(participant)
    organizer = participant is not None and AdminRole.query.filter_by(
        participant_id=participant.id, role='organizer',
    ).first() is not None
    if not (site_admin or organizer):
        _refuse_admin()
    policies = _eligibility_policies()
    # `configured` false: no canivote address, so the list will never load and the console
    # says so instead of "cannot be loaded now".
    return {'available': policies is not None, 'configured': _eligibility_configured(),
            'policies': policies or []}


def _admin_settings_api_payload(conv_id: int) -> dict:
    conv = _require_mod_for_conv(conv_id)
    can_edit = _can_organize(conv)
    return build_admin_settings(
        home_wiki_locked=home_wiki_locked(conv_id, datetime.now(timezone.utc)),
        conversation=conv,
        recommendation_tiers=_RECOMMENDATION_TIERS,
        recommendation_profile=_recommendation_profile(conv),
        phase_route_label=PHASE_ROUTES.get(
            conv.phase_route, PHASE_ROUTES['default_7'],
        )['label'],
        can_edit=can_edit,
        can_switch_demo=_is_global_admin(),
        can_duplicate=_is_global_admin(),
        self_link=url_for(
            'api_v1.get_admin_conversation_settings', conversation_id=conv.id,
        ),
        lifecycle_link=_admin_client_link(conv.id),
        # Asked only for a viewer who may not edit, and only when a policy is stored: an
        # editor reads the list from its own endpoint, so Settings never waits on canivote
        # for them, and a consultation without a policy never does for anyone.
        eligibility_policies=(
            _eligibility_policies()
            if conv.eligibility_event_id and not can_edit else None
        ),
        # Whether a change of the admission answer concerns anybody: someone
        # joined, an invitation is stored, or an account holds a redeemed access code of
        # this consultation. One EXISTS each; no count leaves the server.
        people_affected=db.session.query(
            Participation.query.filter_by(conversation_id=conv.id).exists(),
        ).scalar() or db.session.query(
            ConversationInvite.query.filter_by(conversation_id=conv.id).exists(),
        ).scalar() or db.session.query(
            VoucherCode.query.join(VoucherBatch, VoucherCode.batch_id == VoucherBatch.id).filter(
                VoucherBatch.conversation_id == conv.id,
                VoucherCode.status == 'redeemed',
                VoucherCode.participant_id.isnot(None),
            ).exists(),
        ).scalar(),
    )


def _deletion_response_count(conv: Conversation) -> int | None:
    """What blocks deleting a consultation: responses in either round, arguments and
    argument votes. None when either round cannot be read, so nothing is deleted then."""
    client = _polis_server_client()
    total = 0
    for zinvite in (conv.polis_id, conv.phase6_polis_conversation_id):
        if not zinvite:
            continue
        count = client.get_valid_vote_count(zinvite)
        if count is None:
            return None
        total += count
    arguments = Argument.query.join(FeaturedStatement).filter(
        FeaturedStatement.conversation_id == conv.id)
    return total + arguments.count() + arguments.join(ArgumentVote).count()


def _admin_termination_api_payload(conv_id: int) -> dict:
    conv = Conversation.query.get_or_404(conv_id)
    if not _is_global_admin():
        _refuse_admin()
    return build_termination_state(
        conversation=conv,
        valid_vote_count=_deletion_response_count(conv),
        self_link=url_for(
            'api_v1.get_admin_conversation_termination', conversation_id=conv.id,
        ),
        lifecycle_link=_admin_client_link(conv.id),
    )


def _load_statement_buckets(conv: Conversation):
    """(pending, approved, hidden) from the stats database, else from Particiapi (which
    has no moderation and returns every statement as approved); None if neither answers."""
    result = _polis_server_client().get_statements(conv.polis_id)
    if result is None:
        try:
            result = PolisParticipantClient(
                current_app.config['PARTICIAPI_BASE'],
            ).get_statements(conv.polis_id)
            if result is not None:
                # The fallback does not know moderation. It cannot authorize a correction.
                result = tuple([{**row, 'unverified': True} for row in bucket] for bucket in result)
        except PolisParticipantError:
            result = None
    return result


def _load_admin_statement_sources(conv: Conversation):
    """Load the upstream statement buckets and policy without exposing raw rows."""
    result = _load_statement_buckets(conv)
    strict_moderation = None
    try:
        settings = PolisParticipantClient(
            current_app.config['PARTICIAPI_BASE'],
        ).get_settings(conv.polis_id)
        if isinstance(settings.get('strict_moderation'), bool):
            strict_moderation = settings['strict_moderation']
    except PolisParticipantError:
        pass
    return result, strict_moderation


def _admin_statements_api_payload(conv_id: int) -> dict:
    conv = _require_mod_for_conv(conv_id)
    result, strict_moderation = _load_admin_statement_sources(conv)
    pending, approved, hidden = result or ([], [], [])
    verified = not any(row.get('unverified') for row in approved)
    if verified and result:
        approved = verified_approved(result)
    all_tids = [row['tid'] for row in pending + approved + hidden]
    featured_tids = {
        row.polis_statement_id
        for row in FeaturedStatement.query.filter_by(conversation_id=conv.id).all()
    }
    return build_statement_workspace(
        conversation=conv,
        buckets={
            'pending': pending, 'approved': approved, 'hidden': hidden,
        },
        featured_tids=featured_tids,
        corrected=corrections(db.session, conv.id),
        can_correct=bool(result and verified and _can_organize(conv, _current_participant())),
        provenance_by_tid=_provenance_map(conv.id, all_tids),
        moderation_policy=resolved_moderation_policy(
            conversation=conv, upstream_strict=strict_moderation,
        ),
        statements_available=result is not None,
        seed_lock_reason=_seed_statement_lock_reason(conv),
        max_import_rows=MAX_ROWS,
        max_statement_characters=MAX_TEXT_CHARS,
        self_link=url_for(
            'api_v1.get_admin_conversation_statements', conversation_id=conv.id,
        ),
        lifecycle_link=_admin_client_link(conv.id),
    )


def _set_statement_moderation_policy_command(
    conv: Conversation, policy: str, *, sources=None, by_staff: bool,
):
    # A participant's submission can bring this about: the audit rows then name no one.
    audit = (functools.partial(record_audit, **moderation_log.STAFF_DECISION) if by_staff
             else functools.partial(record_audit, system=True))
    result, upstream_strict = sources or _load_admin_statement_sources(conv)
    pending = None if result is None else result[0]
    server = _polis_server_client()
    return set_statement_moderation_policy(
        conversation=conv,
        policy=policy,
        upstream_strict=upstream_strict,
        pending_statements=pending,
        moderate_upstream=server.moderate,
        set_upstream_strict=server.set_strict_moderation,
        session=db.session,
        audit_reconciled=lambda statement_id: audit(
            moderation_log.POLICY_BASELINE, conv_id=conv.id,
            target_type='statement', target_id=statement_id, decision=1,
        ),
        audit_policy=lambda policy, reconciled: audit(
            moderation_log.POLICY_CHANGE, conv_id=conv.id,
            policy=policy, reconciled_statements=reconciled,
        ),
        upstream_errors=(PolisServerError,),
    )


def _ensure_statement_moderation_policy(conv: Conversation) -> str:
    """Persist a safe strict baseline for legacy conversations on first write."""
    if conv.statement_moderation_policy is not None:
        return conv.statement_moderation_policy

    current_rows, upstream_strict = _load_admin_statement_sources(conv)
    if current_rows is None:
        raise ModerationPolicyVerificationUnavailable()
    policy = resolved_moderation_policy(
        conversation=conv, upstream_strict=upstream_strict,
    ) or 'moderate'
    return _set_statement_moderation_policy_command(
        conv, policy, sources=(current_rows, upstream_strict), by_staff=False,
    ).policy


def _set_admin_statement_policy_api_payload(conv_id: int, body: dict) -> dict:
    # Strict moderation is a consultation setting: organizers (and site admins) only.
    conv = _require_organizer_for_conv(conv_id)
    outcome = _set_statement_moderation_policy_command(conv, body['mode'], by_staff=True)
    return {
        'mode': outcome.policy,
        'changed': outcome.changed,
        'reconciledStatements': len(outcome.reconciled_statement_ids),
        'workspace': _admin_statements_api_payload(conv.id),
    }


def _moderate_admin_statement_api_payload(
    conv_id: int, statement_id: int, body: dict,
) -> dict:
    conv = _require_mod_for_conv(conv_id)
    # Serialize moderation with the approval check on a spelling correction.
    conv = Conversation.query.filter_by(id=conv.id).populate_existing().with_for_update().one()
    result, _strict = _load_admin_statement_sources(conv)
    if result is None:
        raise StatementModerationUpstreamFailed()
    pending, approved, hidden = result
    known_tids = {
        int(row['tid']) for row in pending + approved + hidden
    }
    if statement_id not in known_tids:
        abort(404, description='Statement not found in this conversation.')
    featured_count = FeaturedStatement.query.filter_by(
        conversation_id=conv.id,
    ).count()
    is_featured = FeaturedStatement.query.filter_by(
        conversation_id=conv.id, polis_statement_id=statement_id,
    ).first() is not None
    outcome = moderate_statement(
        conversation=conv,
        statement_id=statement_id,
        status=body['status'],
        is_featured=is_featured,
        featured_count=featured_count,
        moderate_upstream=_polis_server_client().moderate,
        audit=lambda tid, decision: record_audit(
            'statement.moderate', conv_id=conv.id,
            target_type='statement', target_id=tid, decision=decision,
        ),
        upstream_errors=(PolisServerError,),
    )
    return {
        'statementId': outcome.statement_id,
        'status': outcome.status,
        'links': {
            'statements': url_for(
                'api_v1.get_admin_conversation_statements',
                conversation_id=conv.id,
            ),
        },
    }


def _set_admin_statement_meta_api_payload(
    conv_id: int, statement_id: int, body: dict,
) -> dict:
    # Tagging is part of seeding, so it is open to whoever may add seeds (owner, 2026-11-07).
    conv = _require_mod_for_conv(conv_id)
    result, _strict = _load_admin_statement_sources(conv)
    if result is None:
        raise StatementMetaUpstreamFailed()
    row = next(
        (row for bucket in result for row in bucket if int(row['tid']) == statement_id),
        None,
    )
    if row is None:
        abort(404, description='Statement not found in this conversation.')
    is_featured = FeaturedStatement.query.filter_by(
        conversation_id=conv.id, polis_statement_id=statement_id,
    ).first() is not None
    outcome = set_statement_meta(
        conversation=conv,
        statement_id=statement_id,
        row=row,
        is_meta=body['meta'],
        is_featured=is_featured,
        acknowledge_responses=body.get('acknowledgeResponses', False),
        set_meta_upstream=_polis_server_client().set_meta,
        audit=lambda tid, meta, had_responses: record_audit(
            'statement.meta', conv_id=conv.id, target_type='statement',
            target_id=tid, meta=meta, had_responses=had_responses,
        ),
        upstream_errors=(PolisServerError,),
    )
    return {
        'statementId': outcome.statement_id,
        'meta': outcome.meta,
        'changed': outcome.changed,
        'links': {
            'statements': url_for(
                'api_v1.get_admin_conversation_statements',
                conversation_id=conv.id,
            ),
        },
    }


def _import_admin_seed_statements_api_payload(conv_id: int, body: dict) -> dict:
    conv = _require_mod_for_conv(conv_id)
    lock_reason = _seed_statement_lock_reason(conv)
    if lock_reason:
        raise SeedImportValidationFailed(lock_reason)
    existing, _strict = _load_admin_statement_sources(conv)
    result = import_seed_statements(
        conversation=conv,
        candidates=body['statements'],
        review=body.get('review', False),
        existing_buckets=existing, corrected=corrections(db.session, conv.id),
        bulk_add_seeds=_polis_server_client().bulk_add_seeds,
        max_rows=MAX_ROWS,
        max_characters=MAX_TEXT_CHARS,
        upstream_errors=(PolisServerError,),
        audit=lambda **detail: record_audit(
            'statement.seed_import', conv_id=conv.id, **detail,
        ),
    )
    if isinstance(result, SeedAdvice):
        return {'advice': result.findings}
    return {
        'outcome': {
            'imported': result.imported,
            'skippedExisting': result.skipped_existing,
            'skippedDuplicateInput': result.skipped_duplicate_input,
            'failedUpstream': result.failed_upstream,
        },
        'links': {
            'statements': url_for(
                'api_v1.get_admin_conversation_statements',
                conversation_id=conv.id,
            ),
        },
    }


def _add_admin_seed_statement_api_payload(conv_id: int, body: dict) -> dict:
    conv = _require_mod_for_conv(conv_id)
    lock_reason = _seed_statement_lock_reason(conv)
    if lock_reason:
        raise SeedStatementValidationFailed(lock_reason)
    result = add_seed_statement(
        conversation=conv,
        text=body['text'],
        derived_from_id=body['derivedFromId'],
        review=body.get('review', False),
        statement_text_map=lambda polis_id: with_latest(
            _statement_text_map(polis_id), corrections(db.session, conv.id),
        ),
        add_seed=_polis_server_client().add_seed,
        record_provenance=record_statement_provenance,
        audit=lambda statement_id, derived_from_id: record_audit(
            'statement.seed', conv_id=conv.id,
            **({'target_type': 'statement', 'target_id': statement_id,
                'derived_from': derived_from_id}
               if statement_id is not None else {}),
        ),
        # #240: organizer seeds are approved explicitly, whatever the conversation's
        # policy; the decision is audited like a participant statement's. `decision` is
        # the decision sent; outcome='failed' means Polis did not apply it (still pending).
        # statement_id is None when Polis created the seed but returned no id: the
        # row then records a failed approval with no target, and the request succeeds.
        audit_approval=lambda statement_id, approved: record_audit(
            'statement.creation_moderation', conv_id=conv.id,
            **({'target_type': 'statement', 'target_id': statement_id}
               if statement_id is not None else {}),
            outcome='ok' if approved else 'failed', decision=1, source='seed',
        ),
        max_characters=MAX_TEXT_CHARS,
        upstream_errors=(PolisServerError, PolisParticipantError),
        is_meta=body.get('isMeta', False),
        set_meta=_polis_server_client().set_meta,
        audit_meta=lambda statement_id: record_audit(
            'statement.meta', conv_id=conv.id,
            target_type='statement', target_id=statement_id, meta=True,
        ),
    )
    if isinstance(result, SeedAdvice):
        return {'advice': result.findings}
    return {
        'statementId': result.statement_id,
        'derivedFromId': result.derived_from_id,
        'provenanceRecorded': result.provenance_recorded,
        'metaRecorded': result.meta_recorded,
        'links': {
            'statements': url_for(
                'api_v1.get_admin_conversation_statements',
                conversation_id=conv.id,
            ),
        },
    }


def _admin_featured_api_payload(conv_id: int) -> dict:
    conv = _require_mod_for_conv(conv_id)
    confirmed = (
        FeaturedStatement.query.filter_by(conversation_id=conv.id)
        .options(joinedload(FeaturedStatement.arguments))
        .order_by(FeaturedStatement.created_at).all()
    )
    for selection in confirmed:
        selection.arguments.sort(
            key=lambda argument: (
                argument.side.value
                if hasattr(argument.side, 'value') else str(argument.side)
            ),
        )
    # Heal rows whose statement_text was never stored. The Jinja featured page
    # did this on every view; _sync_phase6_featured seeds Round 6 only for rows
    # with a persisted text, so without this a legacy empty row renders fine in
    # the admin UI (the response falls back to a live fetch below) while being
    # silently dropped from the informed-vote round.
    _backfill_statement_texts(conv, confirmed)
    confirmed_tids = {row.polis_statement_id for row in confirmed}
    candidates = _polis_server_client().get_featured_candidates(conv.polis_id)
    if candidates is not None:
        candidates = [
            row for row in candidates if row['tid'] not in confirmed_tids
        ]
    candidate_tids = [row['tid'] for row in candidates or []]
    statement_text_by_tid = {
        row['tid']: row['text'] for row in candidates or []
    }
    if any(not row.statement_text for row in confirmed):
        try:
            statement_text_by_tid.update(_statement_text_map(conv.polis_id))
        except PolisParticipantError:
            pass
    approved = {}
    if confirmed and _can_organize(conv, _current_participant()):
        try:
            approved = approved_texts(_polis_server_client().get_statements(conv.polis_id))
        except (CorrectionNoOriginal, PolisServerError):
            pass  # The list remains usable without the correction controls.
    return build_featured_workspace(
        conversation=conv,
        confirmed=confirmed,
        hidden_tids=_featured_hidden_tids(conv) if confirmed else set(),
        candidates=candidates,
        provenance_by_tid=_provenance_map(
            conv.id, list(confirmed_tids) + candidate_tids,
        ),
        statement_text_by_tid=statement_text_by_tid,
        recommendation=_recommended_quantity(conv, 'featured_statements'),
        self_link=url_for(
            'api_v1.get_admin_featured_statements', conversation_id=conv.id,
        ),
        lifecycle_link=_admin_client_link(conv.id),
        agreement_floor=_featured_agreement_floor(),
        agreement_mark_share=_featured_agreement_mark_share(),
        corrected=corrections(db.session, conv.id),
        correctable_tids=set(approved),
        arguments_beta=uses_beta(conv),
        can_add_reasons=_can_organize(conv) and organizer_reasons_open(conv),
    )


def _featured_agreement_floor() -> int:
    """REPORTING_MIN_TOTAL: fewest agree + disagree responses before a candidate's
    agreement share or split is shown (default 10, the floor for opinion data)."""
    return reporting_rules.min_total()


def _featured_agreement_mark_share() -> float:
    """REPORTING_LABEL_SHARE: agree share of agree + disagree at which a candidate is
    marked (default 0.7, as polis_report's label share)."""
    return reporting_rules.label_share()


def _select_admin_featured_api_payload(
    conv_id: int, statement_id: int, body: dict,
) -> dict:
    conv = _require_mod_for_conv(conv_id)
    try:
        text_by_id, meta_ids = _statement_text_and_meta(conv.polis_id)
    except PolisParticipantError as exc:
        raise FeaturedSourceUnavailable() from exc
    # A statement corrected before (#600) comes back with its latest wording: the
    # corrections belong to the statement, not to the selection (owner, 2026-12-20).
    corrected = corrections(db.session, conv.id).get(statement_id)
    result = select_featured_statement(
        conversation=conv,
        statement_id=statement_id,
        text=corrected.latest if corrected else text_by_id.get(statement_id, ''),
        is_meta=statement_id in meta_ids,
        system_suggested=body['source'] == 'system',
        find_existing=lambda tid: FeaturedStatement.query.filter_by(
            conversation_id=conv.id, polis_statement_id=tid,
        ).first(),
        create_selection=lambda tid, statement_text, suggested: FeaturedStatement(
            conversation_id=conv.id,
            polis_statement_id=tid,
            statement_text=statement_text,
            suggested_by_system=suggested,
            confirmed_by_admin=True,
        ),
        session=db.session,
        sync_live_round=_sync_phase6_featured,
        audit=lambda row: record_audit(
            'featured.select', conv_id=conv.id,
            target_type='statement', target_id=row.polis_statement_id,
            source=body['source'],
        ),
    )
    return {
        'featuredId': result.featured_id,
        'statementId': result.statement_id,
        'changed': result.changed,
        'links': {
            'featured': url_for(
                'api_v1.get_admin_featured_statements',
                conversation_id=conv.id,
            ),
        },
    }


def _correct_admin_statement_text_api_payload(
    conv_id: int, text: str, *, statement_id: int | None, featured_id: int | None,
) -> dict:
    """One correction command for the Statements page and the featured shortcut (#757)."""
    conv = _require_organizer_for_conv(conv_id)
    conv = Conversation.query.filter_by(id=conv.id).populate_existing().with_for_update().one()
    selections = FeaturedStatement.query.filter_by(conversation_id=conv.id).with_for_update()
    if featured_id is not None:
        selection = selections.filter_by(id=featured_id).first_or_404()
        statement_id = selection.polis_statement_id
    else:
        selection = selections.filter_by(polis_statement_id=statement_id).first()

    # Particiapi presents every row as approved. Only the moderation source is authoritative.
    try:
        approved = approved_texts(_polis_server_client().get_statements(conv.polis_id))
    except PolisServerError as exc:
        raise CorrectionNoOriginal() from exc
    actor = _current_participant()
    changed = correct_statement(
        conversation=conv, statement_id=statement_id, selection=selection, text=text,
        actor_participant_id=actor.id if actor else None,
        session=db.session, approved=approved,
        audit=lambda: record_audit(
            moderation_log.CORRECTION, conv_id=conv.id, target_type='statement',
            target_id=statement_id, statement_id=statement_id,
        ),
    )
    return {
        'featuredId': selection.id if selection else None,
        'statementId': statement_id,
        'text': text,
        'changed': changed,
        'links': {'featured': url_for('api_v1.get_admin_featured_statements', conversation_id=conv.id)},
    }


def _remove_admin_featured_api_payload(conv_id: int, featured_id: int) -> dict:
    conv = _require_mod_for_conv(conv_id)
    selection = FeaturedStatement.query.filter_by(
        id=featured_id, conversation_id=conv.id,
    ).first_or_404()
    statement_id = selection.polis_statement_id
    informed_statement_id = selection.phase6_polis_statement_id
    remove_featured_statement(
        conversation=conv,
        selection=selection,
        selection_count=FeaturedStatement.query.filter_by(
            conversation_id=conv.id,
        ).with_for_update().count(),
        session=db.session,
        sync_live_round=_sync_phase6_featured,
        audit=lambda removed_id: record_audit(
            'featured.remove', conv_id=conv.id,
            target_type='featured', target_id=removed_id,
            # _combined_phase6_filter reads both ids: they are the only record of the mapping.
            statement_id=statement_id, informed_statement_id=informed_statement_id,
        ),
    )
    return {
        'featuredId': featured_id,
        'statementId': statement_id,
        'removed': True,
        'links': {
            'featured': url_for(
                'api_v1.get_admin_featured_statements',
                conversation_id=conv.id,
            ),
        },
    }


def _add_admin_reason_api_payload(
    conv_id: int, featured_id: int, body: dict,
) -> tuple[dict, int]:
    """A reason from the organizers (#400, beta only). Participants are never told."""
    conv = _require_organizer_for_conv(conv_id)
    conv = Conversation.query.filter_by(id=conv.id).populate_existing().with_for_update().one()
    if not organizer_reasons_open(conv):
        abort(409, description='Organizers cannot add reasons to this consultation now.')
    argument, created = add_organizer_reason(
        conversation=conv, featured_statement_id=featured_id,
        side=body['side'], body=body['body'],
        audit=lambda argument_id, selection_id: record_audit(
            'argument.add', conv_id=conv_id, target_type='argument', target_id=argument_id,
            featured_statement_id=selection_id,
        ),
    )
    return {'argumentId': argument.id, 'created': created}, 201 if created else 200


def _require_admin_featured_argument(
    conv_id: int, argument_id: int, *, duplicate_of: int | None = None,
):
    conv = _require_mod_for_conv(conv_id)
    # Lock both rows in a consistent order so two simultaneous decisions to
    # keep opposite copies cannot make both disappear (#232).
    ids = [argument_id] if duplicate_of is None else [argument_id, duplicate_of]
    rows = (Argument.query.join(FeaturedStatement)
            .filter(Argument.id.in_(ids), FeaturedStatement.conversation_id == conv.id)
            .order_by(Argument.id).populate_existing().with_for_update().all())
    arguments = {item.id: item for item in rows}
    argument = arguments.get(argument_id)
    if argument is None:
        raise ArgumentNotInFeaturedWorkspace()
    if duplicate_of is not None:
        kept = arguments.get(duplicate_of)
        if (kept is None or kept.hidden or kept is argument or kept.side != argument.side
                or kept.featured_statement_id != argument.featured_statement_id):
            raise ArgumentNotInFeaturedWorkspace()
    return conv, argument


def _set_admin_featured_argument_api_payload(
    conv_id: int, argument_id: int, body: dict,
) -> dict:
    duplicate_of = body.get('duplicateOf')
    conv, argument = _require_admin_featured_argument(conv_id, argument_id, duplicate_of=duplicate_of)
    changed = set_featured_argument_visibility(
        argument=argument,
        hidden=body['hidden'],
        session=db.session,
        audit=lambda target_id, hidden: record_audit(
            'argument.moderate', conv_id=conv.id,
            target_type='argument', target_id=target_id, hidden=hidden,
            **({'duplicate_of': duplicate_of} if duplicate_of is not None else {}),
        ),
    )
    return {
        'argumentId': argument.id,
        'hidden': argument.hidden,
        'changed': changed,
        'links': {
            'featured': url_for(
                'api_v1.get_admin_featured_statements',
                conversation_id=conv.id,
            ),
        },
    }


def _delete_admin_featured_argument_api_payload(
    conv_id: int, argument_id: int,
) -> dict:
    conv, argument = _require_admin_featured_argument(conv_id, argument_id)
    featured_id = argument.featured_statement_id
    delete_featured_argument(
        argument=argument,
        session=db.session,
        audit=lambda target_id, selection_id: record_audit(
            'argument.delete', conv_id=conv.id,
            target_type='argument', target_id=target_id,
            featured_statement_id=selection_id,
        ),
    )
    return {
        'argumentId': argument_id,
        'featuredId': featured_id,
        'deleted': True,
        'links': {
            'featured': url_for(
                'api_v1.get_admin_featured_statements',
                conversation_id=conv.id,
            ),
        },
    }


def _delete_admin_conversation_api_payload(conv_id: int) -> dict:
    conv = Conversation.query.get_or_404(conv_id)
    if not _is_global_admin():
        _refuse_admin()
    client = _polis_server_client()
    result = delete_empty_conversation(
        conversation=conv,
        valid_vote_count=_deletion_response_count(conv),
        hide_upstream=client.close_and_hide_conversation,
        delete_local=_delete_local_conversation,
        session=db.session,
        audit_deleted=lambda deleted_id: record_audit(
            'conversation.delete', target_type='conversation',
            target_id=deleted_id, valid_vote_count=0,
        ),
        upstream_errors=(PolisServerError,),
    )
    return {
        'conversationId': result.conversation_id,
        'deleted': True,
        # Only a site admin can delete, from the dashboard, so that is where they go back to.
        'links': {'admin': _path_site_admin()},
    }


def _update_admin_settings_api_payload(conv_id: int, body: dict) -> dict:
    conv = _require_organizer_for_conv(conv_id)
    if (body.get('homeWiki', conv.reminder_wiki) != conv.reminder_wiki
            and home_wiki_locked(conv_id, datetime.now(timezone.utc))):
        abort(409, description='The home wiki cannot change while reminders are queued.')
    access_policy = body['accessPolicy']
    if access_policy is None:
        # The field set without the legacy alias: a demo item stays demo (a gate on it is
        # then refused as a gate, not as a switch); anything else is derived from the
        # gate. Only an explicit accessPolicy moves an item in or out of demo, and only
        # for a site admin.
        access_policy = ('demo' if conv.access_policy == 'demo'
                         else 'invite_only' if body.get('gated') else 'public')
    result = update_conversation_settings(
        conversation=conv,
        title=body['title'], intro_markdown=body['introMarkdown'],
        outro_markdown=body['outroMarkdown'], access_policy=access_policy,
        eligibility_event_id=body['eligibilityEventId'],
        eligibility_label=body['eligibilityLabel'],
        tier=body['recommendationTier'],
        session=db.session, audit=record_audit,
        gated=body.get('gated'),
        gating_type=body.get('gatingType'),
        announce=body.get('announce', False),
        information=body.get('information', False),
        results_shared=body.get('resultsShared', False),
        show_usernames=body.get('showUsernames', False),
        access_request_text=body.get('accessRequestText'),
        may_switch_demo=_is_global_admin(),
        eligibility_policies=_eligibility_policies,
        eligibility_configured=_eligibility_configured(),
        short_title=body.get('shortTitle'),
        setup=body,
        participation_ended=not _joining_open(conv),
    )
    return {
        'changed': result.changed,
        'changedFields': result.changed_fields,
        'settings': _admin_settings_api_payload(conv.id),
    }


def _update_admin_new_statements_closed_api_payload(conv_id: int, body: dict) -> dict:
    """Close or reopen new participant statements by hand (#304 part a): an organizer's or
    a site admin's choice, not a moderator's."""
    conv = _require_organizer_for_conv(conv_id)
    changed = update_new_statements_closed(
        conversation=conv, closed=body['closed'], session=db.session, audit=record_audit,
    )
    return {'changed': changed, 'settings': _admin_settings_api_payload(conv.id)}


def _update_admin_beta_feature_api_payload(conv_id: int, feature: str, body: dict) -> dict:
    """Switch a beta feature (Settings > Beta): an organizer's or a site admin's choice, not
    a moderator's, in a practice consultation too."""
    conv = _require_organizer_for_conv(conv_id)
    conv = Conversation.query.filter_by(id=conv.id).populate_existing().with_for_update().one()
    changed = switch_beta_feature(
        conversation=conv, key=feature, enabled=body['enabled'], session=db.session,
        audit=record_audit,
    )
    return {'changed': changed, 'settings': _admin_settings_api_payload(conv_id)}


def _update_admin_reminder_channels_api_payload(conv_id: int, body: dict) -> dict:
    """Which channels this consultation's reminders may use (owner Q161, Q162): an
    organizer's or a site admin's choice, not a moderator's."""
    conv = _require_organizer_for_conv(conv_id)
    changed = update_reminder_channels(
        conversation=conv, channels=body['channels'], session=db.session,
        audit=record_audit,
    )
    return {'changed': changed, 'settings': _admin_settings_api_payload(conv.id)}


def _update_admin_recommendation_tier_api_payload(
    conv_id: int, body: dict,
) -> dict:
    conv = _require_organizer_for_conv(conv_id)
    changed = update_recommendation_tier(
        conversation=conv, tier=body['tier'], session=db.session,
        audit=record_audit,
    )
    return {
        'changed': changed,
        'recommendations': _admin_settings_api_payload(conv.id)['recommendations'],
    }


def _refresh_phase_counts(conv):
    """Refresh only after the phase transaction has succeeded."""
    _invalidate_phase6_results_cache(conv)
    consultation_counts.refresh_counts(conv.id, polis=_polis_server_client(), subject=_progress_subject)


def _advance_admin_phase_command(conv: Conversation, confirmed_ids: set[str],
                                 expected_source: str | None = None):
    return advance_conversation_phase(
        conversation=conv,
        transition=_transition_context(conv),
        linear=_is_linear_phase_state(conv),
        confirmed_preconditions=confirmed_ids,
        session=db.session,
        init_phase6=_init_phase6,
        sync_phase6=_sync_phase6_featured,
        apply_transition=_apply_phase_transition,
        sync_visibility=_sync_vis_type,
        invalidate_results=_refresh_phase_counts,
        audit=record_audit,
        logger=current_app.logger,
        expected_source=expected_source,
    )


def _advance_admin_phase_api_payload(conv_id: int, body: dict) -> dict:
    conv = _require_organizer_for_conv(conv_id)
    # Hold the conversation row for the whole advance, as the scheduled advance and a
    # featured-text correction (#600) do, so a correction cannot land while round 6 is
    # seeded from the featured texts.
    conv = Conversation.query.filter_by(id=conv.id).populate_existing().with_for_update().one()
    result = _advance_admin_phase_command(
        conv, set(body['confirmedPreconditionIds']), body.get('sourcePhase'),
    )
    return {
        'transition': {
            'sourceKey': result.source_key,
            'targetKey': result.target_key,
            'targetLabel': result.target_label,
            'phase6Created': result.phase6_created,
            'phase6SyncMessage': result.sync_message,
            'visibilitySynced': result.visibility_synced,
        },
        'lifecycle': _admin_lifecycle_api_payload(conv.id),
    }


def _initialize_admin_phase6_command(conv: Conversation):
    return initialize_phase6(
        conversation=conv,
        session=db.session,
        initialize_upstream=_init_phase6,
        audit=record_audit,
        logger=current_app.logger,
    )


def _initialize_admin_phase6_api_payload(conv_id: int) -> dict:
    # A phase control, like Move on: organizers (and site admins) only.
    conv = _require_organizer_for_conv(conv_id)
    # Hold the conversation row while round 6 is seeded from the featured texts, as the
    # manual advance does, so a featured-text correction (#600) cannot land mid-seed.
    conv = Conversation.query.filter_by(id=conv.id).populate_existing().with_for_update().one()
    _initialize_admin_phase6_command(conv)
    return {
        'initialized': True,
        'lifecycle': _admin_lifecycle_api_payload(conv.id),
    }


def _set_admin_pause_api_payload(conv_id: int, body: dict) -> dict:
    conv = Conversation.query.get_or_404(conv_id)
    if not _is_global_admin():
        _refuse_admin()
    changed = set_conversation_paused(
        conversation=conv, paused=body['paused'],
        session=db.session, audit=record_audit,
    )
    return {
        'paused': bool(conv.paused),
        'changed': changed,
        'lifecycle': _admin_lifecycle_api_payload(conv.id),
    }


def _set_admin_archive_api_payload(conv_id: int, body: dict) -> dict:
    conv = Conversation.query.get_or_404(conv_id)
    if not _is_global_admin():
        _refuse_admin()
    changed = set_conversation_archived(
        conversation=conv, archived=body['archived'],
        clear_schedule=_clear_scheduled_transition,
        session=db.session, audit=record_audit,
    )
    return {
        'archived': not bool(conv.active),
        'changed': changed,
        'lifecycle': _admin_lifecycle_api_payload(conv.id),
    }


def _set_admin_schedule_api_payload(conv_id: int, body: dict) -> dict:
    # A phase control, like Move on: organizers (and site admins) only.
    conv = _require_organizer_for_conv(conv_id)
    scheduled_at = (
        _parse_utc_timestamp(body['scheduledAt'])
        if body['scheduledAt'] is not None else None
    )
    if body['scheduledAt'] is not None and scheduled_at is None:
        raise ScheduleInPast()
    # A scheduler run may have consumed the early closure or moved the phase.
    # Resolve the transition only after locking and refreshing the conversation.
    db.session.refresh(conv, with_for_update=True)
    context = _schedule_context(conv)
    changed = set_phase_schedule(
        conversation=conv, transition=context['transition'],
        schedulable=context['can_schedule'], scheduled_at=scheduled_at,
        frozen=body['frozen'], now=datetime.now(timezone.utc),
        close_statements_early=body.get('closeStatementsEarly', False),
        clear_schedule=_clear_scheduled_transition,
        session=db.session, audit=record_audit,
    )
    return {
        'changed': changed,
        'lifecycle': _admin_lifecycle_api_payload(conv.id),
    }


def _set_admin_phases_api_payload(conv_id: int, body: dict) -> dict:
    conv = Conversation.query.get_or_404(conv_id)
    if not _is_global_admin():
        _refuse_admin()
    # Hold the row, as Move on does: the phases the page started from are compared under it.
    conv = Conversation.query.filter_by(id=conv.id).populate_existing().with_for_update().one()
    source = body.get('sourceActiveKeys')
    result = set_advanced_phases(
        conversation=conv, phase_definitions=_phase_sequence_for(conv),
        active_keys=set(body['activeKeys']),
        expected_keys=None if source is None else set(source),
        clear_schedule=_clear_scheduled_transition,
        session=db.session, audit=record_audit,
        sync_visibility=_sync_vis_type,
        invalidate_results=_refresh_phase_counts,
    )
    return {
        'changed': result.changed,
        'activeKeys': result.active_keys,
        'visibilitySynced': result.visibility_synced,
        'lifecycle': _admin_lifecycle_api_payload(conv.id),
    }


def _publish_admin_report_api_payload(conv_id: int, body: dict) -> dict:
    # Publishing is the organizers' (and site admins') (owner, 2026-12-20); a moderator
    # gets nothing. Only from the Report window: there is no early publish (owner,
    # 2026-12-24); End participation takes the shorter route to Report first (#770).
    conv = _require_organizer_for_conv(conv_id)
    # Hold the conversation row for the whole publication, as Move on and the scheduled
    # job do (#762), and re-read it: every check below must see the state under the lock,
    # not the copy read before it, or a schedule that fired in between is overwritten.
    conv = Conversation.query.filter_by(id=conv.id).populate_existing().with_for_update().one()
    publish_final_report(
        conversation=conv,
        expected_source=body.get('sourcePhase'),
        current_source=_phase_sequence_for(conv)[_current_stage_index(conv)]['key'],
        in_cleanup_window=_in_cleanup_window(conv),
        required_precondition_ids=_PUBLICATION_READINESS_IDS,
        confirmed_precondition_ids=set(body['confirmedPreconditionIds']),
        phase6_required=_route_has_phase(conv, 'informed_voting'),
        publish=_publish_final_report,
        session=db.session,
        invalidate_results=_refresh_phase_counts,
        audit=record_audit,
    )
    # Store the report as published (#759). Publication is done and stays done: a copy
    # that cannot be made now leaves the report computed live, and a site admin's
    # Regenerate makes it later.
    try:
        _store_published_report(conv, regenerated=False)
    except Exception:
        db.session.rollback()
        current_app.logger.exception(
            'Could not store the published report of conversation %s', conv.id)
    return {'lifecycle': _admin_lifecycle_api_payload(conv.id)}


def _end_admin_participation_api_payload(conv_id: int, body: dict) -> dict:
    """End participation early (#770): take the shorter route and move to its Report phase.

    Nothing is published: the team reviews in the Report window and publishes from there
    (owner, 2026-12-23). Organizers and site admins, as for Publish. The row is locked and
    re-read first, as Publish does (#762).
    """
    conv = _require_organizer_for_conv(conv_id)
    conv = Conversation.query.filter_by(id=conv.id).populate_existing().with_for_update().one()
    end_participation_early(
        conversation=conv,
        requested_route=body['phaseRoute'],
        early_route=_early_close_route(conv),
        expected_source=body.get('sourcePhase'),
        current_source=_phase_sequence_for(conv)[_current_stage_index(conv)]['key'],
        shorten_route=_shorten_route_to_report,
        session=db.session,
        invalidate_results=_refresh_phase_counts,
        audit=record_audit,
        sync_visibility=_sync_vis_type,
    )
    return {'lifecycle': _admin_lifecycle_api_payload(conv.id)}


def _admin_report_preview_api_payload(
    conv_id: int, route: str | None = None, mode: str | None = None,
    view: str | None = None,
) -> dict:
    """The report preview for organizers and site admins: any phase, before publication.

    Read-only by design: it reads the live moderation filter
    (``_current_phase6_results_filter``), never ``_snapshot_report_filter``, which writes
    the snapshot, and it never calls ``_publish_final_report``. The only write is the
    audit row. It shows finished rounds in the published report's layout. Once the
    report is published there is nothing to preview: ``ReportPublished`` carries the
    published report's link, and the console page goes there.

    The conversation access check is skipped on purpose: it has no site-admin exception,
    so a gated process would refuse a site admin who does not pass its gate. The organizer
    check below replaces it: the consultation's organizers and site admins may preview, as
    they may publish (owner, 2026-12-20). The preview is built as a non-participant sees
    the report: no personal vote overlay and no identity-reveal callout.

    With ``route``, the shorter route that End participation would set (#738, #770), the preview
    is built as on that route. The route is swapped on the loaded object only, never
    marked as changed, so nothing can write it; it is put back before the audit row.
    Only the route is swapped, not the phase flags: the preview's timeline shows the
    Report phase as not started yet, while every figure is as after End participation.

    With ``mode='final'`` it is the final report preview (#738, owner Q60): the report
    exactly as Publish would publish it now, built by ``_final_report_preview`` and
    marked ``notPublished``. Without a ``route`` it is offered only where Publish is.
    """
    if view not in (None, 'participant') or mode not in (None, 'final'):
        abort(400, description='Unknown preview mode.')
    # The participant comparison can show exact figures in every phase. This
    # permission is separate from the organizers' publication preview (#738).
    if view == 'participant':
        if not _is_global_admin():
            _refuse_admin()
        if route is not None:
            abort(400, description='The participant view uses the current consultation.')
    # Refused before the 404, so only a site admin learns which ids exist.
    conv = Conversation.query.get(conv_id)
    if not (_can_organize(conv) if conv is not None else _is_global_admin()):
        _refuse_admin()
    if conv is None:
        abort(404)
    if conv.closed_at:
        raise ReportPublished(_path_conversation(conv.slug, page='report'))
    if route is not None and route != _early_close_route(conv):
        abort(409, description='This route is not the one End participation offers now.')
    if view == 'participant':
        payload, results_available = _participant_report_preview(conv, final=mode == 'final')
    elif mode == 'final':
        if route is None and not (conv.active and _in_cleanup_window(conv)):
            abort(409, description='The report cannot be published now.')
        payload, results_available = _final_report_preview(conv, route)
    elif route is None:
        payload, results_available = _build_admin_report_preview(conv)
    else:
        stored_route = conv.phase_route
        set_committed_value(conv, 'phase_route', route)
        try:
            payload, results_available = _build_admin_report_preview(conv)
        finally:
            set_committed_value(conv, 'phase_route', stored_route)
    # Ids and enums only (record_audit's privacy contract).
    record_audit(
        'report.preview', conv_id=conv.id,
        target_type='conversation', target_id=conv.id,
        phase=_phase_sequence_for(conv)[_current_stage_index(conv)]['key'],
        results_available=results_available,
        **({'mode': 'final'} if mode == 'final' else {}),
        **({'view': view} if view else {}),
    )
    return payload


def _participant_report_preview(conv, *, final: bool) -> tuple[dict, bool]:
    """Use the participant report builders without assuming a reader's identity."""
    if final:
        # Without an informed round, a consultation ending today would use Explore.
        route = None
        if _route_has_phase(conv, 'informed_voting') and not conv.phase6_polis_conversation_id:
            route = ('no_informed_vote' if conv.phase_argument_mapping or conv.phase_cleanup
                     else 'short_results')
        payload, available = _final_report_preview(conv, route, participant_view=True)
        payload['participantVisibility'] = 'publication'
        return payload, available

    phases = _report_phase_timeline(conv)
    payload = _build_results_report_payload(
        conv, participant=None, participation=None, can_organize=True,
        participant_view=True, phases=phases,
        self_link=url_for('api_v1.get_admin_conversation_report_preview',
                          conversation_id=conv.id, view='participant'),
        conversation_link=_admin_client_link(conv.id), identity_reveal_link=None,
    )
    if _preliminary_results_available(conv, phases):
        visibility = 'visible'
    elif _route_has_phase(conv, 'informed_voting'):
        visibility = 'after_informed'
    else:
        visibility = 'skipped'
    payload['participantVisibility'] = visibility
    return payload, payload['resultsAvailable']


def _final_report_preview(
    conv, route: str | None, *, participant_view: bool = False,
) -> tuple[dict, bool]:
    """The report as Publish would publish it now, on ``route`` after End participation.

    The publish steps (``_shorten_route_to_report``, ``_publish_final_report``) run on the
    loaded object only. Every attribute they change is then set as its committed value,
    so no flush or commit can write it, and ``expire`` reloads the stored row afterwards:
    nothing is published, closed or snapshotted. The audit rows publishing would write are
    replayed into the timeline in memory. The report is then built as the published report
    is served to an organizer who did not join, and marked ``notPublished``.
    """
    try:
        with db.session.no_autoflush:
            shortened = _shorten_route_to_report(conv, route) if route else None
            _publish_final_report(conv)
            state = sa_inspect(conv)
            staged = {
                attr.key: attr.value for attr in state.attrs if attr.history.has_changes()
            }
            for key, value in staged.items():
                set_committed_value(conv, key, value)
        events = []
        if shortened:
            events.append((conv.closed_at, 'phase.advance', 'public_results',
                           {'from_phase': shortened[1]}))
        events.append((conv.closed_at, 'conversation.close', None, {}))
        reveal = _reveal_context(conv, None)
        payload = _build_results_report_payload(
            conv, participant=None, participation=None, can_organize=True,
            participant_view=participant_view, phases=_report_phase_timeline(conv, extra_events=events),
            self_link=url_for(
                'api_v1.get_admin_conversation_report_preview',
                conversation_id=conv.id, mode='final',
                view='participant' if participant_view else None,
                route=None if participant_view else route,
            ),
            # The back link returns to the admin console, where it was opened.
            conversation_link=_admin_client_link(conv.id),
            identity_reveal_link=(
                _path_conversation(conv.slug, page='reveal') if reveal else None
            ),
        )
    finally:
        db.session.expire(conv)
    payload['notPublished'] = True
    return payload, payload['resultsAvailable']


def _report_visible_phases(phases, all_hidden):
    if not all_hidden:
        return phases
    return [phase for phase in phases if phase['key'] not in {'argument_mapping', 'informed_voting'}]


def _build_admin_report_preview(conv) -> tuple[dict, bool]:
    phases = _report_phase_timeline(conv)
    initial_filter = (_hidden_statements_filter(conv, conv.polis_id)
                      if _round_finished(conv, phases, 'submission') else None)
    all_hidden = _all_featured_hidden(conv, initial_filter)
    informed_filter = (_current_phase6_results_filter(conv, initial_filter)
                       if not all_hidden and _round_finished(conv, phases, 'informed_voting') else None)
    results = _build_preview_results(conv, phases, initial_filter, informed_filter, all_hidden)
    if results:
        # The builder orders an open process's rows by id; the report orders them by shift.
        _sort_by_shift(results['statements'])
    output_context = next(
        item for item in _output_items(conv) if item['key'] == 'report'
    )
    reveal = _reveal_context(conv, participation=None)
    # The groups go through the same live moderation filter as the rows. With excluded
    # participants the groups are withheld, as in the published report.
    initial_groups = []
    meta_statements = meta_by_group = None
    if initial_filter is not None:
        initial_groups = _report_opinion_groups(
            conv, conv.polis_id, preview=True, filt=initial_filter,
        )
        # This route is for organizers and site admins only (checked above), so the
        # per-group table of the meta statements is part of the preview (#322; owner,
        # 2026-12-20).
        meta_statements, meta_by_group = _report_meta_statements(
            conv, excluded_pids=initial_filter.excluded_pids, by_group=True, banded=True,
        )
    informed_groups = []
    if informed_filter is not None:
        informed_groups = _report_opinion_groups(
            conv, conv.phase6_polis_conversation_id, preview=True, filt=informed_filter,
        )
    payload = build_results_report(
        conversation=conv,
        phase6_results=results,
        output_context=output_context,
        participation=None,
        reveal_state=reveal['state'] if reveal else None,
        self_link=url_for(
            'api_v1.get_admin_conversation_report_preview', conversation_id=conv.id,
        ),
        # The preview's back link returns to the admin console, where it was opened.
        conversation_link=_admin_client_link(conv.id),
        about_link=_path_conversation(conv.slug, page='about'),
        identity_reveal_link=None,
        full_view=True,
        opinion_groups=informed_groups,
        initial_opinion_groups=initial_groups,
        phases=_report_visible_phases(phases, all_hidden),
        preview=True,
        informed_in_route=not all_hidden and _route_has_phase(conv, 'informed_voting'),
        meta_statements=meta_statements,
        meta_statements_by_group=meta_by_group,
    )
    return payload, results is not None


def _replace_admin_roles_api_payload(
    conv_id: int, participant_id: int, body: dict,
) -> dict:
    conv = _require_mod_for_conv(conv_id)
    if not _is_global_admin():
        _refuse_admin()
    try:
        result = replace_conversation_roles(
            conversation=conv,
            participant_id=participant_id,
            roles=body['roles'],
            grantor=_current_participant(),
            audit=record_audit,
        )
    except RoleParticipantNotFound:
        abort(404, description='Participant not found.')
    return {
        'participantId': result.participant.id,
        'username': result.participant.mw_username,
        'roles': result.roles,
        'changed': bool(result.added or result.removed),
        'added': result.added,
        'removed': result.removed,
        'links': {
            'roles': url_for(
                'api_v1.get_admin_conversation_roles', conversation_id=conv.id,
            ),
        },
    }


def _add_admin_invitations_api_payload(conv_id: int, body: dict) -> dict:
    # Invitations are access: organizers (and site admins) only (owner, 2026-10-09).
    # The role is checked first: someone without it learns nothing about the consultation's
    # access or stage from the refusals below, which are decided before the list is read.
    conv = _require_organizer_for_conv(conv_id)
    if not invitations_in_effect(conv):
        # B5-6: under open access, access codes or practice an invitation admits nobody.
        raise InvitationsNotInEffect()
    if not _joining_open(conv):
        # Q135: past the last participation phase an invitee could never join.
        raise InvitationsClosed()
    usernames = [username.strip() for username in body['usernames']]
    result = add_conversation_invites(
        db.session, conversation_id=conv.id, usernames=usernames,
        invited_by=(getattr(_current_participant(), 'mw_username', None)
                    or session.get('username')),
    )
    if result.added:
        # Which rows were added, by id (B5-7). Never the usernames: the audit record holds
        # ids, enums and counts only.
        record_audit('invite.add', conv_id=conv.id, target_type='invite',
                     count=result.added, invite_ids=list(result.added_ids))
    roster = _admin_invitation_roster_api_payload(conv.id)
    return {
        'outcome': {
            'added': result.added,
            'alreadyPresent': result.already_present,
            'concurrentConflicts': result.concurrent_conflicts,
            'duplicateInputs': result.duplicate_inputs,
        },
        'invitations': roster['invitations'],
        'links': {'invitations': roster['links']['self']},
    }


def _remove_admin_invitation_api_payload(conv_id: int, invite_id: int) -> dict:
    # Invitations are access: organizers (and site admins) only (owner, 2026-10-09).
    conv = _require_organizer_for_conv(conv_id)
    try:
        remove_conversation_invite(
            db.session, conversation_id=conv.id, invite_id=invite_id,
        )
    except InvitationNotInConversation:
        abort(404, description='Invitation not found in this conversation.')
    record_audit(
        'invite.remove', conv_id=conv.id,
        target_type='invite', target_id=invite_id,
    )
    roster = _admin_invitation_roster_api_payload(conv.id)
    return {
        'invitationId': invite_id,
        'removed': True,
        'invitations': roster['invitations'],
        'links': {'invitations': roster['links']['self']},
    }


def _active_conversation_ban(conversation, participant: 'Participant | None'):
    if participant is None:
        return None
    return ConversationBan.query.filter_by(
        conversation_id=conversation.id,
        participant_id=participant.id,
        lifted_at=None,
    ).first()


def _abort_if_banned(conversation, participant: 'Participant | None') -> None:
    if _active_conversation_ban(conversation, participant):
        abort(403)


def _allow_live_eligibility_check() -> None:
    """Let this request send a not-yet-joined account to canivote (#406 part b).

    Set only by the entry page, pseudonym suggestions and the join: the places where
    someone is trying to join. Every other read answers from a stored verdict.
    """
    g.eligibility_live_check = True


def _conversation_access_decision(conversation, participant):
    """Resolve access once; a participation classifies refusal, never grants it.

    A single-consultation (voucher) account whose code the organizers have revoked is
    logged out here, where that is found (#514): the account can do nothing any more,
    and the page then shows the one-time "no longer valid" logout note.
    """
    decision = check_access(
        conversation,
        participant,
        demo_session=_is_demo_session(),
        demo_conversation_id=_demo_bound_conversation_id(),
        live_check=bool(g.get('eligibility_live_check')),
        # Q135: past the last participation phase an invitation admits only who joined.
        participation_ended=not _joining_open(conversation),
    )
    if decision.reason == 'access-voucher-revoked':
        current = _signed_in_voucher_account()
        if current is not None and participant is not None and current.id == participant.id:
            _reset_session()
            _leave_logout_notice('revoked')
    return decision


def _conversation_access_denial(conversation, participant):
    """Compatibility wrapper returning the shared denial decision or ``None``."""
    decision = _conversation_access_decision(conversation, participant)
    return None if decision.allowed else decision


def _access_lost_read_allowed(decision, participant) -> bool:
    """Whether this refusal still lets the person read the process (#405 part c).

    "Joined, access lost" reads the process as a participant, like a ban
    (``allow_banned_read``), and every action stays refused with the access reason.
    Only a known refusal of someone who joined: an answer that could not be confirmed
    is never lost access. Never a voucher account: #514 logs it out where a withdrawn
    code is found (owner, 2026-12-02, answer 9).
    """
    return (
        decision.viewer == 'access_lost'
        and decision.certainty == 'known'
        and decision.gating_type != 'voucher'
        and participant is not None
        and getattr(participant, 'account_kind', None) != ACCOUNT_KIND_VOUCHER
    )


def _check_conversation_access(conversation, participant, *,
                               allow_access_lost_read: bool = False):
    """Abort 403 when this participant may not see this conversation.

    Every caller receives the same ``access_required`` envelope, including the
    viewer state and provider certainty. In particular, an existing participation
    is not an access shortcut. A read endpoint passes ``allow_access_lost_read`` to
    let a participant who lost access read on (#405 part c); the returned decision
    then still says ``allowed=False``, so the caller can tell.
    """
    decision = _conversation_access_decision(conversation, participant)
    if not decision.allowed and not (
        allow_access_lost_read and _access_lost_read_allowed(decision, participant)
    ):
        raise AccessRequired(conversation, decision)
    return decision


# ── Per-conversation Polis identity ───────────────────────────────────────────

def _progress_subject(participant: Participant, conv) -> str | None:
    """The subject Polis Postgres knows this participant by in this conversation.

    Without trusted-sub binding (PARTICIAPI_SUB_SECRET unset) nothing is bound, so there is
    no subject and the progress lookups report no count rather than "everything left".
    """
    if current_app.config.get('PARTICIAPI_SUB_SECRET'):
        return _conversation_subject(participant.xid, conv)
    return None


def _conversation_subject(xid: str, conv) -> str:
    """Conversation-scoped participant subject for Particiapi's trusted-sub binding.

    Keyed by the **wiki-polis conversation id** so the same person resolves to the same
    Polis uid across devices *within* one conversation, but to a **different** uid in a
    different conversation — no cross-conversation linkage chain (#246). Using ``conv.id``
    (not the Polis zinvite) keeps it stable across the conversation's Phase-2 and Phase-6
    rounds, so an individual's initial and informed votes share one uid.
    """
    secret = current_app.config.get('PARTICIAPI_SUB_SECRET') or current_app.config['SECRET_KEY']
    return hmac.new(str(secret).encode(), f'{xid}:{conv.id}'.encode(), hashlib.sha256).hexdigest()


# ── App factory ───────────────────────────────────────────────────────────────

def _git_version() -> str:
    try:
        import subprocess
        return subprocess.check_output(
            ['git', 'rev-parse', '--short', 'HEAD'],
            cwd=os.path.dirname(os.path.abspath(__file__)),
            stderr=subprocess.DEVNULL,
        ).decode().strip()
    except Exception:
        return 'unknown'

_GIT_VERSION = _git_version()


# ── Route helpers (lifted from _register_routes; issue #90) ─────────────────

def _get_or_create_side_state(participant_id, fs_id, side, current_args):
    """Return ArgumentSideState, creating it on first view.

    On creation: randomise argument_order from current_args.
    On subsequent views: append any new arguments at a random position.
    Commits to DB if any change is made.
    """
    state = ArgumentSideState.query.filter_by(
        participant_id=participant_id,
        featured_statement_id=fs_id,
        side=side,
    ).first()
    changed = False
    if state is None:
        order = [a.id for a in current_args]
        random.shuffle(order)
        state = ArgumentSideState(
            participant_id=participant_id,
            featured_statement_id=fs_id,
            side=side,
            argument_order=order,
        )
        db.session.add(state)
        changed = True
    else:
        known = set(state.argument_order)
        new_ids = [a.id for a in current_args if a.id not in known]
        if new_ids:
            order = list(state.argument_order)
            for aid in new_ids:
                pos = random.randint(0, len(order))
                order.insert(pos, aid)
            state.argument_order = order
            changed = True
    if changed:
        db.session.commit()
    return state

def _statement_text_map(conv_polis_id: str) -> dict[int, str]:
    """Map Polis tid -> approved-statement text for a conversation.

    Single source for the three call sites that fetch statement text. Unified key
    rule: prefer the 'text' field, fall back to 'txt'. Does not catch fetch errors —
    callers decide how to degrade (PolisParticipantError propagates).

    Note on the key rule: PolisParticipantClient.get_statements returns both 'text'
    and 'txt' set to the same value, so the choice is a no-op there. The 'txt'
    fallback is load-bearing only for admin-client-shaped payloads (PolisAdminClient
    emits 'txt' without 'text') — keep it if this helper is ever pointed at that path.
    """
    return _statement_text_and_meta(conv_polis_id)[0]


def _statement_text_and_meta(conv_polis_id: str) -> tuple[dict[int, str], set[int]]:
    """`_statement_text_map`, plus the ids of the meta statements among them (#415)."""
    client = PolisParticipantClient(current_app.config['PARTICIAPI_BASE'])
    _, approved, _ = client.get_statements(conv_polis_id)
    return (
        {s['tid']: (s.get('text') or s.get('txt', '')) for s in approved},
        {s['tid'] for s in approved if s.get('is_meta')},
    )

def _featured_texts(conv, featured) -> dict[int, str]:
    """The text participants see for each featured statement, by its id. A corrected
    statement shows its corrected text (#600, owner B10-5); otherwise the live text is
    preferred over the cached copy."""
    corrected = corrections(db.session, conv.id)
    live = {}
    try:
        live = _statement_text_map(conv.polis_id)
    except Exception:
        pass
    return {fs.id: ((corrected[fs.polis_statement_id].latest
                     if fs.polis_statement_id in corrected else None)
                    or live.get(fs.polis_statement_id)
                    or fs.statement_text
                    or f'Statement #{display_statement_number(fs.polis_statement_id)}')
            for fs in featured}


def _build_featured_data(conv, participation, can_mod=False):
    """Return list of dicts for the argument tab, one per confirmed FS.

    Each dict: {fs, text, short_title, pro_args, con_args, pro_state,
                con_state, voted_ids, pro_gate, con_gate}
    Creates/updates ArgumentSideState records as a side effect.
    Moderators see hidden arguments (marked); participants never see them.
    Order is deterministically randomised per participant.
    """
    fss = (visible_featured(conv.id, _featured_hidden_tids(conv))
           .options(joinedload(FeaturedStatement.arguments)
                    .joinedload(Argument.votes))
           .order_by(FeaturedStatement.created_at)
           .all())
    if not fss:
        return []
    texts = _featured_texts(conv, fss)

    pid = participation.participant_id
    voted_ids = {av.argument_id for av in
                 ArgumentVote.query.filter_by(participant_id=pid).all()}

    result = []
    for fs in fss:
        pro_args = [a for a in fs.arguments if a.side == 'pro' and (can_mod or not a.hidden)]
        con_args = [a for a in fs.arguments if a.side == 'con' and (can_mod or not a.hidden)]

        pro_state = _get_or_create_side_state(pid, fs.id, 'pro', pro_args)
        con_state = _get_or_create_side_state(pid, fs.id, 'con', con_args)

        def _ordered(args, state):
            arg_map = {a.id: a for a in args}
            return [arg_map[aid] for aid in state.argument_order if aid in arg_map]

        pro_proposed = Argument.query.filter_by(
            proposer_pseudonym=participation.pseudonym,
            featured_statement_id=fs.id, side='pro').first()
        con_proposed = Argument.query.filter_by(
            proposer_pseudonym=participation.pseudonym,
            featured_statement_id=fs.id, side='con').first()

        ordered_pro = _ordered(pro_args, pro_state)
        ordered_con = _ordered(con_args, con_state)
        pro_voted_count = sum(1 for a in ordered_pro if a.id in voted_ids)
        con_voted_count = sum(1 for a in ordered_con if a.id in voted_ids)

        text_value = texts[fs.id]
        result.append({
            'fs':          fs,
            'text':        text_value,
            'short_title': _short_title(text_value),
            'pro_args':  ordered_pro,
            'con_args':  ordered_con,
            'pro_state': pro_state,
            'con_state': con_state,
            'voted_ids': voted_ids,
            'pro_gate':  bool(pro_proposed or pro_state.skipped),
            'con_gate':  bool(con_proposed or con_state.skipped),
            'pro_proposed': pro_proposed,
            'con_proposed': con_proposed,
            'k': int((conv.argument_vote_data or {}).get('K', 2)),
            'pro_voted_count': pro_voted_count,
            'con_voted_count': con_voted_count,
        })

    random.Random(pid).shuffle(result)
    return result

def _backfill_statement_texts(conv, confirmed: list) -> bool:
    """Fetch and store statement_text for any confirmed FS that is missing it."""
    missing = [fs for fs in confirmed if not fs.statement_text]
    if not missing:
        return False
    try:
        text_by_tid = _statement_text_map(conv.polis_id)
    except PolisParticipantError:
        return False
    changed = False
    for fs in missing:
        text = text_by_tid.get(fs.polis_statement_id, '')
        if text:
            fs.statement_text = text
            changed = True
    if changed:
        db.session.commit()
    return changed


_FLAG_CATEGORY_LABELS = {
    'personal_attack': 'Personal attack',
    'privacy': 'Privacy violation',
    'off_topic': 'Off-topic',
    'unclear': 'Unclear wording',
    'other': 'Other',
}


def _seed_statement_lock_reason(conv: Conversation) -> str | None:
    """Why seed-statement controls are locked, or None when seeding is allowed."""
    if not conv.active:
        return 'Seed statements are locked because this conversation is permanently closed.'
    if conv.phase_submission:
        return None
    if not any(getattr(conv, flag) for flag in _PHASE_FLAGS):
        return None
    return 'Seed statements are locked because statement submission has ended.'


def _delete_local_conversation(conv: Conversation) -> None:
    """Delete local rows owned by a conversation after external deletion guards pass."""
    conv_id = conv.id
    # SQLite deployments without FK enforcement can reuse deleted IDs. Clean
    # child rows before their parent keys disappear, just as on MariaDB.
    participation_ids = db.select(Participation.id).where(Participation.conversation_id == conv_id)
    report_ids = db.select(PublishedReport.id).where(PublishedReport.conversation_id == conv_id)
    RecognitionLink.query.filter(RecognitionLink.participation_id.in_(participation_ids)).delete(
        synchronize_session=False)
    PublishedReportPDF.query.filter(PublishedReportPDF.report_id.in_(report_ids)).delete(
        synchronize_session=False)
    ConsultationRequest.query.filter_by(conversation_id=conv_id).update(
        {'conversation_id': None}, synchronize_session=False)
    for model in (ConsultationCounts, ConversationLabel, CommandReceipt, StatementPassSignal, ContentFlag):
        model.query.filter_by(conversation_id=conv_id).delete(synchronize_session=False)
    featured_ids = [
        row[0] for row in db.session.query(FeaturedStatement.id)
        .filter_by(conversation_id=conv_id)
        .all()
    ]
    if featured_ids:
        arg_ids = [
            row[0] for row in db.session.query(Argument.id)
            .filter(Argument.featured_statement_id.in_(featured_ids))
            .all()
        ]
        if arg_ids:
            ArgumentVote.query.filter(
                ArgumentVote.argument_id.in_(arg_ids)
            ).delete(synchronize_session=False)
            Argument.query.filter(
                Argument.id.in_(arg_ids)
            ).delete(synchronize_session=False)
        ArgumentSideState.query.filter(
            ArgumentSideState.featured_statement_id.in_(featured_ids)
        ).delete(synchronize_session=False)
        FeaturedStatement.query.filter(
            FeaturedStatement.id.in_(featured_ids)
        ).delete(synchronize_session=False)

    # Explicitly: SQLite here runs without foreign-key cascades (#600).
    StatementRevision.query.filter_by(conversation_id=conv_id).delete(synchronize_session=False)
    PublishedReport.query.filter_by(conversation_id=conv_id).delete(synchronize_session=False)

    provenance_ids = [
        row[0] for row in db.session.query(StatementProvenance.id)
        .filter_by(conversation_id=conv_id)
        .all()
    ]
    if provenance_ids:
        StatementSimilarityScore.query.filter(
            StatementSimilarityScore.provenance_id.in_(provenance_ids)
        ).delete(synchronize_session=False)
        StatementProvenance.query.filter(
            StatementProvenance.id.in_(provenance_ids)
        ).delete(synchronize_session=False)

    ReminderOptIn.query.filter(ReminderOptIn.participation_id.in_(participation_ids)).delete(
        synchronize_session=False)
    reminder_ids = db.session.query(Reminder.id).filter_by(conversation_id=conv_id)
    ReminderDelivery.query.filter(ReminderDelivery.reminder_id.in_(reminder_ids)).delete(
        synchronize_session=False)
    Reminder.query.filter_by(conversation_id=conv_id).delete(synchronize_session=False)
    ConversationBan.query.filter_by(conversation_id=conv_id).delete(synchronize_session=False)
    ConversationInvite.query.filter_by(conversation_id=conv_id).delete(synchronize_session=False)
    AdminRole.query.filter_by(conversation_id=conv_id).delete(synchronize_session=False)
    Participation.query.filter_by(conversation_id=conv_id).delete(synchronize_session=False)
    AuditEvent.query.filter_by(conversation_id=conv_id).update(
        {'conversation_id': None},
        synchronize_session=False,
    )
    db.session.delete(conv)


def _admin_flag_queue_model(conv: Conversation):
    return build_admin_flag_queue(
        conversation=conv,
        read_statement_texts=lambda: with_latest(
            _statement_text_map(conv.polis_id), corrections(db.session, conv.id),
        ),
        statement_read_errors=(PolisParticipantError,),
        category_labels=_FLAG_CATEGORY_LABELS,
    )


def _admin_flag_queue_api_payload(conv_id: int) -> dict:
    conv = _require_mod_for_conv(conv_id)
    queue = _admin_flag_queue_model(conv)
    return queue.to_api(
        self_link=url_for(
            'api_v1.get_admin_conversation_flags', conversation_id=conv.id,
        ),
        conversation_link=_admin_client_link(conv.id),
        statement_review_link=_admin_client_link(conv.id, 'statements'),
        argument_review_link=_admin_client_link(conv.id, 'featured'),
    )


def _resolve_admin_flag_api_payload(
    conv_id: int, flag_id: int, body: dict,
) -> dict:
    conv = _require_mod_for_conv(conv_id)
    try:
        result = resolve_content_flag(
            conversation=conv,
            flag_id=flag_id,
            note=body.get('note'),
            actor=_current_participant(),
            audit=record_audit,
        )
    except FlagNotInConversation:
        abort(404, description='Flag not found in this conversation.')
    flag = result.flag
    resolved_at = flag.resolved_at
    if resolved_at and not resolved_at.tzinfo:
        resolved_at = resolved_at.replace(tzinfo=timezone.utc)
    return {
        'flagId': flag.id,
        'status': flag.status,
        'changed': result.changed,
        'resolution': {
            'resolvedAt': (
                resolved_at.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
                if resolved_at else None
            ),
            'note': flag.resolution_note,
        },
        'links': {
            'flags': url_for(
                'api_v1.get_admin_conversation_flags', conversation_id=conv.id,
            ),
        },
    }


def _moderation_log_rows(conv: Conversation, *, staff: bool) -> list[dict]:
    """The rows of the public moderation log (which events: services/moderation_log.py).

    A statement row names the moderator and the statement's number, never its author. Its
    text is shown to the consultation's staff for every statement, and to everyone else
    only while the statement is approved (owner, B10-3). Text is read from the voting
    service when the page is opened; if that read fails, the rows show numbers only."""
    events = moderation_log.listed_events(conv.id)
    target_ids = []
    actor_ids = []
    for event in events:
        if event.operation in moderation_log.BAN_OPERATIONS:
            try:
                target_ids.append(int(event.target_id))
            except (TypeError, ValueError):
                pass
        if event.actor_participant_id and moderation_log.names_actor(event):
            actor_ids.append(event.actor_participant_id)

    pseudonyms = {
        p.participant_id: p.pseudonym
        for p in Participation.query.filter(
            Participation.conversation_id == conv.id,
            Participation.participant_id.in_(target_ids or [-1]),
        ).all()
    }
    actors = {
        p.id: p.mw_username
        for p in Participant.query.filter(
            Participant.id.in_(actor_ids or [-1]),
        ).all()
    }
    operations = {event.operation for event in events}
    statements = operations & {moderation_log.STATEMENT_DECISION, moderation_log.CORRECTION}
    arguments = moderation_log.ARGUMENT_DECISION in operations
    texts = _moderation_log_statement_texts(conv, staff=staff) if statements else {}
    if texts:
        texts = with_latest(texts, corrections(db.session, conv.id))

    argument_texts = {}
    if arguments:
        approved = (texts if statements and not staff
                    else _moderation_log_statement_texts(conv, staff=False))
        informed = (_read_hidden_statements_filter(conv, conv.phase6_polis_conversation_id)
                    if conv.phase6_polis_conversation_id else Phase6ResultsFilter.empty())
        argument_texts = moderation_log.argument_texts(conv.id, approved, informed)

    rows = []
    for event in events:
        row = {
            'ts': event.ts,
            'pseudonym': None,
            'statement_id': None,
            'statement_text': None,
            'statement_count': None,
            'actor': (actors.get(event.actor_participant_id) or None
                      if moderation_log.names_actor(event) else None),
            # record_audit marks an action by an env-listed admin, who has no Participant
            # row, so the page can name them rather than show an unknown moderator.
            'actor_kind': ('site_admin'
                           if event.actor_participant_id is None
                           and (event.detail or {}).get('actor_kind') == 'env_admin'
                           else None),
            'scope': 'conversation',
        }
        try:
            target_id = int(event.target_id)
        except (TypeError, ValueError):
            target_id = None
        row['action'] = moderation_log.action(event)
        if event.operation in (moderation_log.STATEMENT_DECISION, moderation_log.CORRECTION):
            if event.operation == moderation_log.CORRECTION:
                target_id = moderation_log.corrected_statement(event)
            row['statement_id'] = target_id
            row['statement_text'] = texts.get(target_id)
        elif event.operation == moderation_log.POLICY_CHANGE:
            row['statement_count'] = moderation_log.approved_by_setting(event)
        elif event.operation in moderation_log.BAN_OPERATIONS:
            row['pseudonym'] = pseudonyms.get(target_id) or None
        elif event.operation in (moderation_log.ARGUMENT_DECISION, moderation_log.ARGUMENT_DELETE):
            row['argument'] = {
                'argumentId': target_id,
                'argumentText': (argument_texts.get(target_id)
                                 if event.operation == moderation_log.ARGUMENT_DECISION else None),
            }
        rows.append(row)
    return rows


def _moderation_log_statement_texts(conv: Conversation, *, staff: bool) -> dict[int, str]:
    """Statement number -> text for the log: every statement for staff, approved ones for
    everyone else. A statement with an empty text is left out, so its row gets None. Empty
    when the voting service cannot be read. Readers get texts only from the stats database:
    the Particiapi fallback has no moderation and lists waiting and rejected statements as
    approved."""
    try:
        buckets = (_load_statement_buckets(conv) if staff
                   else _polis_server_client().get_statements(conv.polis_id))
    except (PolisServerError, PolisParticipantError):
        return {}
    if buckets is None:
        return {}
    pending, approved, hidden = buckets
    shown = [*pending, *approved, *hidden] if staff else verified_approved(buckets)
    texts = {}
    for statement in shown:
        try:
            tid = int(statement['tid'])
        except (KeyError, TypeError, ValueError):
            continue
        # An empty text is no text: leave it out, so the row says None, not ''.
        text = statement.get('text') or statement.get('txt')
        if text:
            texts[tid] = text
    return texts

def _sync_vis_type(conv) -> bool:
    """Mirror the results phases onto Polis's vis_type, which gates GET /results/
    (off by default — otherwise the Results tab stays empty no matter how many votes
    are cast). Returns False on a Polis failure (best-effort; never raises).

    CAVEAT: vis_type is a single all-or-nothing Polis flag — it cannot distinguish
    public vs personal results. Enabling it for *personal* results makes the full
    aggregate /results/ fetchable by any logged-in participant through the proxy.
    Withholding/scoping the aggregate for personal results (the anti-anchoring intent)
    must be enforced app-side — tracked as #81 Part 2 — not via vis_type.
    """
    if not conv.polis_id:
        return True
    results_on = conv.phase_public_results or conv.phase_personal_results
    try:
        _polis_server_client().set_vis_type(conv.polis_id, 1 if results_on else 0)
        return True
    except PolisServerError as exc:
        current_app.logger.warning('vis_type update failed for %s: %s', conv.slug, exc)
        return False


def _init_phase6(conv) -> tuple[bool, str]:
    """Create the Phase 6 Polis conversation and seed all confirmed featured statements,
    assigning the resulting ids onto the conversation and featured rows.

    Does NOT commit — the caller commits so a flag flip plus this init are one
    transaction. All-or-nothing: on any Polis failure no model fields are changed and
    the orphaned remote conversation id is logged for manual cleanup. Returns
    (ok, message).
    """
    statements = (FeaturedStatement.query
                  .filter_by(conversation_id=conv.id, confirmed_by_admin=True)
                  .all())
    if not statements:
        return False, 'No confirmed featured statements — confirm at least one before initialising Phase 6.'

    client = _polis_server_client()
    try:
        p6_conv_id = client.create_conversation(
            f'{conv.title} — Informed Voting', strict_moderation=True)
    except PolisServerError as exc:
        current_app.logger.error('Phase 6 conversation creation failed: %s', exc)
        return False, f'Could not create Phase 6 Polis conversation: {exc}'

    seeded: list[tuple[FeaturedStatement, int]] = []
    for fs in statements:
        text = fs.statement_text or ''
        if not text:
            current_app.logger.error(
                'Phase 6 init: fs %s has no cached text — abandoning Polis conversation %s',
                fs.id, p6_conv_id)
            return False, (f'Phase 6 init failed: statement {fs.id} has no cached text. '
                           'The orphaned Polis conversation id has been logged.')
        try:
            seeded.append((fs, client.add_seed_return_id(p6_conv_id, text)))
        except PolisServerError as exc:
            current_app.logger.error(
                'Phase 6 init: seed failed for fs %s: %s; abandoning Polis conversation %s',
                fs.id, exc, p6_conv_id)
            return False, (f'Phase 6 init failed while seeding statement {fs.id}. '
                           'The orphaned Polis conversation id has been logged.')

    for fs, tid in seeded:
        fs.phase6_polis_statement_id = tid
    conv.phase6_polis_conversation_id = p6_conv_id
    return True, f'Phase 6 initialised — {len(seeded)} statement(s) seeded.'


def _norm(text) -> str:
    """Case/space-insensitive key shared with the correction history (#757)."""
    return match_key(text)


def _sync_phase6_featured(conv) -> tuple[bool, str]:
    """Reconcile an ALREADY-initialised Phase 6 round with the CURRENT confirmed
    featured set, preserving votes (#175). Match the stored id, then its wording history (#757):

    - featured but missing from round 6        → add_seed_return_id (new)
    - featured but hidden in round 6           → moderate(+1) to restore
    - featured and live                        → adopt its tid
    - live in round 6 but no longer featured   → moderate(-1) to hide (votes kept)

    Does NOT commit — the caller commits so the reconciliation and the flag flip are
    one transaction. On any Polis failure returns (False, msg) so the caller rolls back
    the DB; note that remote moderation calls already applied are non-transactional and
    persist — re-running the sync is idempotent and reconciles them.

    Hiding requires reading round 6's actual moderation state from the Polis stats DB:
    - stats DB read succeeds → full reconcile (add / restore / adopt / hide);
    - stats DB not configured → add-side only (seed unmapped featured statements) and
      warn that removed statements could not be hidden;
    - stats DB configured but the read FAILS → return failure (caller rolls back) rather
      than risk double-seeding a live statement we momentarily couldn't see.
    """
    round6 = conv.phase6_polis_conversation_id
    client = _polis_server_client()
    featured = (FeaturedStatement.query
                .filter_by(conversation_id=conv.id, confirmed_by_admin=True).all())
    rows = client.get_statements(round6)   # None if stats DB unconfigured OR the read failed

    added = restored = removed = 0
    try:
        if rows is not None:
            try:
                featured_by_text = informed_seed_keys(db.session, conv.id, featured, rows)
            except CorrectionDuplicate:
                return False, 'Ambiguous informed-vote wording. No statements were changed.'
            pending, approved, hidden = rows
            live_tid   = {_norm(s['txt']): s['tid'] for s in approved + pending}
            hidden_tid = {_norm(s['txt']): s['tid'] for s in hidden}

            for key, fs in featured_by_text.items():
                if key in live_tid:
                    fs.phase6_polis_statement_id = live_tid[key]          # already live
                elif key in hidden_tid:
                    client.moderate(round6, hidden_tid[key], 1)           # restore
                    fs.phase6_polis_statement_id = hidden_tid[key]
                    restored += 1
                else:
                    # New statement. Owner-authored seeds are auto-approved even under
                    # strict_moderation (same path as _init_phase6), so it's visible.
                    fs.phase6_polis_statement_id = client.add_seed_return_id(
                        round6, fs.statement_text)
                    added += 1

            for key, tid in live_tid.items():                            # de-featured → hide
                if key not in featured_by_text:
                    client.moderate(round6, tid, -1)
                    removed += 1

            return True, (f'Round 6 re-synced to the current featured set — '
                          f'{added} added, {restored} restored, {removed} hidden.')

        if not client._db_url:
            # Stats DB genuinely not configured — add side only (cannot read round 6 to
            # hide removed statements). Only seed featured statements with no local
            # mapping (i.e. genuinely new ones); warn about the limitation.
            # A corrected re-selection might already have a hidden seed and responses.
            # Never create a second one without checking the earlier wordings.
            unmapped = {fs.polis_statement_id for fs in featured
                        if fs.phase6_polis_statement_id is None}
            if unmapped and StatementRevision.query.filter(
                StatementRevision.conversation_id == conv.id,
                StatementRevision.polis_statement_id.in_(unmapped),
            ).first() is not None:
                return False, 'The stats database is needed to verify earlier statement wording.'
            for fs in featured:
                if fs.phase6_polis_statement_id is None and _norm(fs.statement_text):
                    fs.phase6_polis_statement_id = client.add_seed_return_id(
                        round6, fs.statement_text)
                    added += 1
            return True, (f'Round 6: added {added} new statement(s). The stats DB is not '
                          'configured, so de-featured statements could not be hidden — '
                          'check manually.')

        # Stats DB IS configured but the read failed — do not guess (seeding here could
        # double-seed a live statement we couldn't see). Fail so the caller rolls back.
        current_app.logger.error('Round 6 re-sync: stats DB read failed for %s', round6)
        return False, ('Could not read round 6 from the stats DB to re-sync — nothing was '
                       'changed; reload and try again.')
    except PolisServerError as exc:
        current_app.logger.error('Round 6 re-sync failed: %s', exc)
        return False, f'Could not re-sync round 6 with the featured set: {exc}'


# Accepted shape for a reused inbound X-Request-Id (only honoured behind a trusted proxy).
_REQUEST_ID_RE = re.compile(r'^[A-Za-z0-9_-]{1,64}$')


def record_audit(operation, *, conv_id=None, target_type=None, target_id=None,
                 outcome='ok', system=False, **detail):
    """Append an AuditEvent (#135) and emit a correlated structured log line.

    Table-primary, log-as-backstop: the row is the system of record; the log line is the
    redundant correlated copy (carries request_id + participant_id via the Phase-1 factory),
    so the event survives even if the row write fails.

    Call AFTER the audited action has committed — so a rolled-back action leaves no audit row.

    PRIVACY CONTRACT: `detail` and target_* may contain ONLY ids / enums / counts — never
    statement text, vote values, usernames, xid, or any PII. The row is not redaction-filtered;
    this contract is the control (enforced by tests).

    `system`: the app did this by itself during someone's request; that person is not the actor.
    """
    participant = None if system else g.get('participant')
    if system:
        detail['actor_kind'] = 'system'
    elif participant is None and has_request_context():
        # An ADMIN_USERS admin passes _is_global_admin without g.participant ever being
        # loaded (#309), so resolve it here rather than record a NULL actor. A failed
        # lookup must not break the caller. It runs in a savepoint, so a failure rolls back
        # the lookup alone, not changes the caller has not committed yet.
        try:
            with db.session.begin_nested():
                participant = _current_participant()
        except Exception:
            participant = None
            current_app.logger.exception('audit actor lookup failed: %s', operation)
    actor = getattr(participant, 'id', None)
    if actor is None and not system and has_request_context() and session.get('username'):
        # Authenticated admin with no Participant row (env-listed ADMIN_USERS superadmin).
        # Mark the row so a NULL actor is explained, not ambiguous — without storing the
        # username (PII). See _is_global_admin's ADMIN_USERS branch.
        detail.setdefault('actor_kind', 'env_admin')
    try:
        db.session.add(AuditEvent(
            actor_participant_id=actor, conversation_id=conv_id, operation=operation,
            target_type=target_type,
            target_id=(str(target_id) if target_id is not None else None),
            outcome=outcome, detail=detail))
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception('audit write failed: %s', operation)
    current_app.logger.info(
        'audit %s', operation,
        extra={'audit': True, 'operation': operation, 'conversation_id': conv_id,
               'target_type': target_type, 'target_id': target_id, 'outcome': outcome})


def _char_similarity(new_text, parent_text):
    """Cheap, always-available character-level similarity (stdlib difflib; no dependency,
    language-agnostic). 1.0 = identical, 0.0 = no overlap."""
    import difflib
    # autojunk would ignore every common letter from 200 characters on.
    return round(difflib.SequenceMatcher(
        None, parent_text or '', new_text or '', autojunk=False).ratio(), 4)


def _semantic_similarity(new_text, parent_text):
    """Semantic scorer (#207) backed by the optional embedding sidecar (#208).

    Contract (matches the embedding sidecar #208): POST STATEMENT_SIMILARITY_URL with
    {"left": parent_text, "right": new_text}; response {"similarity": float}.
    The call is best-effort and short-timeout; absent config or sidecar failure returns
    None so the always-available char score remains the fallback.
    """
    url = current_app.config.get('STATEMENT_SIMILARITY_URL', '').strip()
    if not url:
        return None
    timeout = float(current_app.config.get('STATEMENT_SIMILARITY_TIMEOUT', 1.5))
    try:
        resp = requests.post(
            url,
            json={'left': parent_text or '', 'right': new_text or ''},
            headers={'User-Agent': _MW_USER_AGENT},
            timeout=timeout,
        )
        resp.raise_for_status()
        payload = resp.json()
        raw = payload.get('similarity', payload.get('score'))
        value = float(raw)
    except Exception:
        current_app.logger.exception('semantic similarity sidecar failed')
        return None
    return round(max(0.0, min(1.0, value)), 4)


# Similarity-at-creation scorers (#143/#207). Each: (new_text, parent_text) -> float | None
# in [0, 1], higher = more similar. Best-effort — a scorer returning None or raising is
# skipped. The 'char' fallback ships working now; #207 fills in 'semantic' (cosine).
_SIMILARITY_SCORERS = {'char': _char_similarity, 'semantic': _semantic_similarity}


def _statement_similarity_scores(new_text, parent_text) -> dict[str, float]:
    scores = {}
    for name, fn in _SIMILARITY_SCORERS.items():
        try:
            value = fn(new_text, parent_text)
        except Exception:
            current_app.logger.exception('similarity scorer %s failed', name)
            continue
        if value is not None:
            scores[name] = value
    return scores


def _preferred_similarity_score(scores: dict[str, float]) -> tuple[str | None, float | None]:
    if 'semantic' in scores:
        return 'semantic', scores['semantic']
    if 'char' in scores:
        return 'char', scores['char']
    return None, None


def _derivative_similarity_threshold() -> float:
    return _similarity_setting('STATEMENT_DERIVATIVE_MIN_SIMILARITY')


def record_statement_provenance(conv_id, new_tid, derived_from_tid,
                                parent_text=None, new_text=None, scores=None):
    """Record that `new_tid` is a derivative of `derived_from_tid` (#143), best-effort.

    Writes one StatementProvenance row (declared link) plus a StatementSimilarityScore row
    per scorer that yields a value. A scorer failure never blocks the link; a provenance
    write failure is swallowed (logged). Returns the row, or None on failure.

    Pass `scores` (from an earlier `_statement_similarity_scores` call) to avoid
    recomputing them — the caller already scores the pair for the derivative gate,
    so recomputing here would repeat the similarity sidecar call.
    """
    try:
        row = StatementProvenance(
            conversation_id=conv_id, polis_statement_id=new_tid,
            derived_from_tid=derived_from_tid, provenance_type='derivative',
            link_method='declared')
        db.session.add(row)
        db.session.flush()        # need row.id for the score FKs
        if scores is None and parent_text is not None and new_text is not None:
            scores = _statement_similarity_scores(new_text, parent_text)
        if scores:
            for name, value in scores.items():
                db.session.add(StatementSimilarityScore(
                    provenance_id=row.id, model=name, value=value))
        db.session.commit()
        return row
    except Exception:
        db.session.rollback()
        current_app.logger.exception('provenance write failed for tid %s', new_tid)
        return None


def _provenance_map(conv_id, tids):
    """{tid: StatementProvenance} for the given tids in one query (bulk, like the other maps)."""
    tids = [t for t in tids if t is not None]
    if not tids:
        return {}
    rows = (StatementProvenance.query
            .options(joinedload(StatementProvenance.scores))
            .filter(StatementProvenance.conversation_id == conv_id,
                    StatementProvenance.polis_statement_id.in_(tids))
            .all())
    return {r.polis_statement_id: r for r in rows}


def _parent_map(conv_id, *, in_creation_order=False):
    """{tid: derived_from_tid} for the whole conversation, in one two-column query."""
    rows = (db.session.query(StatementProvenance.polis_statement_id,
                             StatementProvenance.derived_from_tid)
            .filter(StatementProvenance.conversation_id == conv_id))
    if in_creation_order:
        rows = rows.order_by(StatementProvenance.created_at, StatementProvenance.id)
    return dict(rows.all())


def _family_roots(by_tid):
    """{tid: root} for every tid in `by_tid`: walk `derived_from_tid` up. Cycle-safe.

    The walk is the one :func:`_lineage_group` does. A cycle has no root, so its smallest
    id stands in for one: every statement on or under the cycle then gets the same root,
    whichever member the walk started from. Memoised: a walk stops at the first statement
    whose root is already known, so the whole map costs O(n).
    """
    roots: dict = {}
    for start in by_tid:
        if start in roots:
            continue
        path, index = [start], {start: 0}
        cur = start
        while True:
            if cur in roots:
                root = roots[cur]
                break
            if cur not in by_tid:
                root = cur
                break
            parent = by_tid[cur]
            if parent in index:     # defensive: stop on any cycle
                root = min(path[index[parent]:])
                break
            index[parent] = len(path)
            path.append(parent)
            cur = parent
        for tid in path:
            if tid in by_tid:
                roots[tid] = root
    return roots


def _lineage_group(conv_id, tid):
    """Walk `derived_from_tid` from `tid` up to its root; return [tid, parent, …, root].

    The primitive the clustering/weighting consumers (#143 follow-ups) build on. Cycle-safe.
    """
    by_tid = _parent_map(conv_id)
    chain, seen = [tid], {tid}
    cur = tid
    while cur in by_tid:
        parent = by_tid[cur]
        if parent in seen:          # defensive: stop on any cycle
            break
        chain.append(parent)
        seen.add(parent)
        cur = parent
    return chain


def _statement_family_roots(conv_id, *, in_creation_order=False):
    """{statement_id: family_root} for one conversation, from one provenance query (#504).

    Every statement that has a provenance row; the walk is the same cycle-safe one as
    :func:`_lineage_group`, over the map it reads for the conversation. Statements with no
    row are their own root and simply stay out of the map.
    """
    parents = _parent_map(conv_id, in_creation_order=in_creation_order)
    roots = _family_roots(parents)
    # The walk can visit a parent before its own turn. Restore creation order for #506.
    return {tid: roots[tid] for tid in parents} if in_creation_order else roots


def _register_branded_error_pages(app) -> None:
    """Serve a self-contained branded page for 403/404/405/500 on HTML routes.

    Registered after :func:`register_api_error_handlers`. Flask resolves a
    status-code handler before the generic ``HTTPException`` one, so these take
    precedence for these statuses and must hand ``/api/v1/*`` back to the JSON
    envelope themselves — that is what :func:`is_api_request` is for. Every other
    status (400, 401, 409, ...) still falls through to the API handlers.

    405 was added for #356: ``/logout`` opened as a link reaches it. The other 400 in
    ordinary use, a form sent after the session expired, is a CSRF failure; its own
    handler in api/v1.py renders the branded 400. A plain 400 is deliberately not
    branded: it comes from a bad Host header or a malformed request, not from a
    person, and the 400 page's "Session failure" copy would be wrong for it.

    The page deliberately depends on nothing: not the SPA bundle (``static/spa`` is
    gitignored and built at deploy time, so a missing build is exactly the failure
    these handlers cover), not ``base.html``, not a stylesheet. See error_pages.py.
    """

    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(405)
    @app.errorhandler(500)
    def _branded_error_page(exc):
        if is_api_request():
            return http_exception_json(exc)
        code = getattr(exc, 'code', 500) or 500
        # A 405 must still say which methods the address takes (RFC 9110 15.5.6).
        headers = {'Allow': ', '.join(exc.valid_methods)} if getattr(
            exc, 'valid_methods', None) else {}
        return render_error_page(code), code, headers


def create_app(test_config: dict | None = None, *, web_only: bool = False) -> Flask:
    app = Flask(__name__)

    # ── Dev DB isolation ──────────────────────────────────────────────────────
    # When running locally with DEV_LOGIN_USER set, force a separate SQLite DB
    # regardless of what database-url/DATABASE_URL contains. This prevents a
    # stray prod URL in .env from being touched during local dev.
    # Production (Toolforge) is detected via TOOL_TOOLFORGE_API_URL and bypasses
    # this branch entirely.
    _dev_user     = os.environ.get('DEV_LOGIN_USER', '').strip()
    _on_toolforge = bool(os.environ.get('TOOL_TOOLFORGE_API_URL'))
    _is_dev_mode  = (app.debug or os.environ.get('FLASK_DEBUG') == '1') \
                    and _dev_user and not _on_toolforge

    if _is_dev_mode:
        dev_url = os.environ.get('DEV_DATABASE_URL', '').strip() or 'sqlite:///dev.db'
        if not dev_url.startswith('sqlite:///'):
            raise RuntimeError(
                'DEV_DATABASE_URL must be a sqlite:/// URL when DEV_LOGIN_USER '
                'is set. Refusing to start to prevent accidental prod writes.'
            )
        app.config['SQLALCHEMY_DATABASE_URI'] = dev_url
        app.logger.warning(
            'DEV MODE: SQLALCHEMY_DATABASE_URI forced to %s '
            '(ignoring database-url secret / DATABASE_URL env)', dev_url)
    else:
        _db_url = (test_config or {}).get('SQLALCHEMY_DATABASE_URI') or _read_secret('database-url')
        if not _db_url:
            raise RuntimeError(
                'DATABASE_URL is not set. '
                'Set it via `toolforge envvars create DATABASE_URL <url>` or the '
                'DATABASE_URL environment variable. '
                'Example: mysql+pymysql://s11111:<pw>@tools.db.svc.wikimedia.cloud/s11111__wiki-polis?charset=utf8mb4'
            )
        app.config['SQLALCHEMY_DATABASE_URI'] = _db_url

    _secret_key = (test_config or {}).get('SECRET_KEY') or _read_secret('secret-key')
    if not _secret_key:
        if not app.debug:
            raise RuntimeError(
                'SECRET_KEY is not set. '
                'Generate one with: python -c "import secrets; print(secrets.token_hex(32))" '
                'then set it as the "secret-key" Kubernetes secret or SECRET_KEY env var.'
            )
        _secret_key = 'dev-insecure-key'
    app.config['SECRET_KEY'] = _secret_key
    app.config['XID_HASH_SECRET'] = (
        (test_config or {}).get('XID_HASH_SECRET')
        or _read_secret('xid-hash-secret')
        or os.environ.get('XID_HASH_SECRET', '')
        or _secret_key
    )
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    # On MariaDB/MySQL (prod ToolsDB) size the pool so threaded uWSGI workers don't
    # starve waiting on a connection, and fail fast (pool_timeout) rather than hang
    # under exhaustion. SQLite (dev/tests) keeps the default pool — pool_size /
    # max_overflow are for QueuePool and don't apply to its thread-local connections.
    # Reconcile processes x (pool_size + max_overflow) with ToolsDB max_user_connections.
    # A failed Flask-Session retry logs the SQLAlchemy exception. Its bound
    # parameters can include the entire serialized session.
    _engine_options = {'pool_recycle': 280, 'pool_pre_ping': True, 'hide_parameters': True}
    if not str(app.config.get('SQLALCHEMY_DATABASE_URI', '')).startswith('sqlite'):
        _engine_options['pool_size']    = int(os.environ.get('TOOLSDB_POOL_SIZE', '10'))
        _engine_options['max_overflow'] = int(os.environ.get('TOOLSDB_MAX_OVERFLOW', '10'))
        _engine_options['pool_timeout'] = int(os.environ.get('TOOLSDB_POOL_TIMEOUT', '10'))
    app.config['SQLALCHEMY_ENGINE_OPTIONS'] = _engine_options

    app.config['SESSION_TYPE']               = 'sqlalchemy'
    app.config['SESSION_SQLALCHEMY']         = db
    app.config['SESSION_PERMANENT']          = True
    app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=30)
    app.config['SESSION_COOKIE_HTTPONLY']    = True
    app.config['SESSION_COOKIE_SAMESITE']    = 'Lax'
    app.config['SESSION_COOKIE_SECURE']      = not app.debug
    # Werkzeug 3.1.9 no longer caps form bodies; 2 MB is far above any real request.
    app.config['MAX_CONTENT_LENGTH']         = 2 * 1024 * 1024

    app.config['OAUTH_CLIENT_ID']     = _read_secret('oauth-client-id')
    app.config['OAUTH_CLIENT_SECRET'] = _read_secret('oauth-client-secret')
    # Optional isolated report renderer. Unknown modes leave it disabled.
    app.config['REPORT_PDF_MODE'] = os.environ.get('REPORT_PDF_MODE', 'off')
    app.config['REPORT_PDF_PYTHON'] = os.environ.get('REPORT_PDF_PYTHON', 'python3')
    app.config['REPORT_PDF_NODE'] = os.environ.get('REPORT_PDF_NODE', 'node')
    app.config['OAUTH_REDIRECT_URI']  = _read_secret('oauth-redirect-uri')
    app.config['PARTICIAPI_BASE']     = (_read_secret('particiapi-base-url')
                                         or os.environ.get('PARTICIAPI_BASE_URL', 'http://localhost:8000'))
    # Shared secret that lets the proxy assert the logged-in user's stable identity
    # (xid) to Particiapi, so a participant keeps the same Polis uid across devices
    # instead of a fresh anonymous one per session. Must match Particiapi's
    # TRUSTED_SUB_SECRET. Unset → falls back to the old anonymous-per-session behaviour.
    app.config['PARTICIAPI_SUB_SECRET'] = (_read_secret('particiapi-sub-secret')
                                           or os.environ.get('PARTICIAPI_SUB_SECRET', ''))
    app.config['POLIS_DATABASE_URL'] = (_read_secret('polis-database-url')
                                        or os.environ.get('POLIS_DATABASE_URL', ''))
    app.config['POLIS_SERVER_URL']   = (_read_secret('polis-server-url')
                                        or os.environ.get('POLIS_SERVER_URL', ''))
    app.config['POLIS_ADMIN_EMAIL']  = (_read_secret('polis-admin-email')
                                        or os.environ.get('POLIS_ADMIN_EMAIL', ''))
    app.config['POLIS_ADMIN_PASSWORD'] = (_read_secret('polis-admin-password')
                                          or os.environ.get('POLIS_ADMIN_PASSWORD', ''))
    app.config['ACCOUNT_ELIGIBILITY_URL'] = (
        _read_secret('account-eligibility-url')
        or os.environ.get('ACCOUNT_ELIGIBILITY_URL')
        # Keep legacy event ids offline until #406 work item 2 migrates them to
        # canivote policy ids; otherwise the default would disclose usernames
        # for checks that can only return a policy-not-found response.
        or ''
    )
    app.config['STATEMENT_SIMILARITY_URL'] = (
        _read_secret('statement-similarity-url')
        or os.environ.get('STATEMENT_SIMILARITY_URL', '')
    )
    app.config['STATEMENT_SIMILARITY_TIMEOUT'] = (
        os.environ.get('STATEMENT_SIMILARITY_TIMEOUT', '1.5')
    )
    # Similar-statement hints at the Check step (#561): off (0) unless set.
    app.config['STATEMENT_DUPLICATE_MIN_SIMILARITY'] = (
        os.environ.get('STATEMENT_DUPLICATE_MIN_SIMILARITY', '0')
    )
    app.config['STATEMENT_SIBLING_MIN_SIMILARITY'] = (
        os.environ.get('STATEMENT_SIBLING_MIN_SIMILARITY', '0')
    )
    app.config['STATEMENT_DERIVATIVE_MIN_SIMILARITY'] = (
        os.environ.get('STATEMENT_DERIVATIVE_MIN_SIMILARITY', '0')
    )
    # Participant reminders (#577). The bot's logins (bot passwords: one for wiki-mail, one
    # for talk-page posts, each with only its own grants), and two guards that are empty by
    # default: the wikis where real sends are switched on, and the only accounts that may
    # receive anything while the bot is being tested (#581, #582).
    app.config.update(login_settings(_read_secret))
    for _channel, _empty in missing_login_parts(app.config).items():
        # Names only, never values: a half-set login counts as not set (a dry run).
        app.logger.warning('reminder bot login for %s is half set: %s is empty',
                           _channel, _empty[0])
    app.config['REMINDERS_TEST_RECIPIENTS'] = _split_csv(
        os.environ.get('REMINDERS_TEST_RECIPIENTS', ''))
    # The daily batch (#577): an emergency stop read at every run, and the wiki-mail
    # cap per day. Wikimedia allows an unflagged bot 20 a day, 5 until autoconfirmed.
    app.config['REMINDERS_PAUSED'] = _truthy(os.environ.get('REMINDERS_PAUSED', ''))
    app.config['REMINDERS_OPERATOR_USERNAME'] = os.environ.get('REMINDERS_OPERATOR_USERNAME', '')
    app.config['REMINDERS_EMAIL_DAILY_CAP'] = email_cap_from(
        os.environ.get('REMINDERS_EMAIL_DAILY_CAP', ''))
    # "Unanswered items" (#602): the reminder goes to people with more than this many
    # statements left to answer, and says "more than <this number>". 5 for now (Q69).
    app.config['REMINDERS_UNANSWERED_THRESHOLD'] = unanswered_threshold_from(
        os.environ.get('REMINDERS_UNANSWERED_THRESHOLD', ''))

    # Maintenance mode (#619): the flag file whose presence pauses participation.
    app.config['MAINTENANCE_FLAG_PATH'] = maintenance.configured_flag_path()

    # Apply test overrides before extensions are initialised so SESSION_TYPE,
    # SQLALCHEMY_DATABASE_URI, etc. are effective from the first db.init_app call.
    if test_config is not None:
        app.config.update(test_config)

    _polis_config_error = polis_server_config_error(
        app.config.get('POLIS_SERVER_URL', ''),
        app.config.get('POLIS_ADMIN_EMAIL', ''),
        app.config.get('POLIS_ADMIN_PASSWORD', ''),
    )
    if _polis_config_error:
        app.logger.warning('Polis HTTP admin configuration: %s', _polis_config_error)

    # Migration mode: set by deploy.sh --migrate to skip web-server-only
    # startup checks (rate limiting, trusted hosts) that require
    # Kubernetes-injected vars unavailable on the Toolforge bastion.
    # Has no effect on which code runs at request time.
    _migration_mode = bool(os.environ.get('MIGRATION_MODE'))

    _trust_proxy_headers = app.config.get('TRUST_PROXY_HEADERS')
    _trust_proxy_headers_explicit = 'TRUST_PROXY_HEADERS' in app.config
    if _trust_proxy_headers is None:
        _trust_proxy_headers_explicit = (
            'TRUST_PROXY_HEADERS' in os.environ
            or os.path.exists('/run/secrets/wiki-polis/trust-proxy-headers')
        )
        _trust_proxy_headers = _read_secret('trust-proxy-headers')
    if _on_toolforge and _trust_proxy_headers_explicit:
        app.logger.warning(
            'TRUST_PROXY_HEADERS is ignored on Toolforge; '
            'X-Forwarded-For is not trusted for rate-limit identity'
        )
    app.config['TRUST_PROXY_HEADERS'] = (
        _truthy(_trust_proxy_headers) or bool(os.environ.get('TOOL_TOOLFORGE_API_URL'))
    )

    _trusted_hosts = app.config.get('TRUSTED_HOSTS')
    if _trusted_hosts is None:
        _trusted_hosts = _split_csv(_read_secret('trusted-hosts'))
    elif isinstance(_trusted_hosts, str):
        _trusted_hosts = _split_csv(_trusted_hosts)
    if _trusted_hosts:
        app.config['TRUSTED_HOSTS'] = _trusted_hosts
    elif not app.debug and not app.testing and not _migration_mode:
        raise RuntimeError(
            'TRUSTED_HOSTS is not set. Configure comma-separated allowed hostnames '
            'such as wiki-polis.toolforge.org before starting production.'
        )

    # Lowered report minimums for testing (#741): only when the app runs as staging and
    # STAGING_LOWER_REPORT_MINIMUMS is set. Set here, after any test config, so the app
    # config cannot switch it on directly, and after TRUSTED_HOSTS is read from the
    # environment, because the staging check needs it. A production tool name always wins,
    # even if TRUSTED_HOSTS also names the staging host, so production ignores the setting.
    production_tool = any(
        os.environ.get(name, '').strip() == 'wiki-polis' for name in ('TOOL_NAME', 'TOOLFORGE_TOOL_NAME')
    ) or os.environ.get('WIKI_POLIS_ENV', '').strip().lower() in ('prod', 'production')
    app.config['REPORTING_STAGING_MINIMUMS'] = bool(
        _truthy(os.environ.get('STAGING_LOWER_REPORT_MINIMUMS', ''))
        and not production_tool
        and _is_staging_toolforge_app(app)
    )
    if app.config['REPORTING_STAGING_MINIMUMS']:
        app.logger.warning('Report minimums lowered for testing (staging only, #741).')

    _ratelimit_storage_uri = (
        app.config.get('RATELIMIT_STORAGE_URI')
        or _read_secret('ratelimit-storage-uri')
        or os.environ.get('TOOL_REDIS_URI', '').strip()
    )
    if _ratelimit_storage_uri:
        if (not app.debug and not app.testing and not _migration_mode
                and not _ratelimit_storage_uri.startswith(_REDIS_RATELIMIT_SCHEMES)):
            raise RuntimeError(
                'RATELIMIT_STORAGE_URI must use a Redis backend in production '
                '(for example Toolforge TOOL_REDIS_URI or redis://...).'
            )
        app.config['RATELIMIT_STORAGE_URI'] = _ratelimit_storage_uri
    elif not app.debug and not app.testing and not _migration_mode:
        raise RuntimeError(
            'RATELIMIT_STORAGE_URI is not set and Toolforge TOOL_REDIS_URI is unavailable. '
            'Configure Redis-backed Flask-Limiter storage before starting production.'
        )

    _ratelimit_key_prefix = app.config.get('RATELIMIT_KEY_PREFIX')
    if _ratelimit_key_prefix is None:
        _ratelimit_key_prefix = _read_secret('ratelimit-key-prefix')
    _ratelimit_key_prefix = str(_ratelimit_key_prefix).strip() if _ratelimit_key_prefix else ''
    if _ratelimit_key_prefix:
        app.config['RATELIMIT_KEY_PREFIX'] = _ratelimit_key_prefix
    elif not app.debug and not app.testing and not _migration_mode:
        raise RuntimeError(
            'RATELIMIT_KEY_PREFIX is not set. Configure a unique Toolforge Redis key '
            'prefix such as wiki-polis:<random>: before starting production.'
        )

    _ratelimit_identity_secret = app.config.get('RATELIMIT_IDENTITY_SECRET')
    if _ratelimit_identity_secret is None:
        _ratelimit_identity_secret = _read_secret('ratelimit-identity-secret')
    _ratelimit_identity_secret = (
        str(_ratelimit_identity_secret).strip() if _ratelimit_identity_secret else ''
    )
    if _ratelimit_identity_secret:
        if (not app.debug and not app.testing and not _migration_mode
                and len(_ratelimit_identity_secret) < _MIN_RATELIMIT_IDENTITY_SECRET_LEN):
            raise RuntimeError(
                'RATELIMIT_IDENTITY_SECRET must be at least 32 characters in production.'
            )
        app.config['RATELIMIT_IDENTITY_SECRET'] = _ratelimit_identity_secret
    elif not app.debug and not app.testing and not _migration_mode:
        raise RuntimeError(
            'RATELIMIT_IDENTITY_SECRET is not set. Configure a random secret so '
            'rate-limit keys do not expose raw client identities in shared Redis.'
        )

    # Configure logging before extensions init so their startup logs are formatted/correlated.
    configure_logging(app, on_toolforge=_on_toolforge)
    # i18n loads its catalogue at import, before logging exists; report what it refused now.
    i18n.log_refusals(app.logger)

    db.init_app(app)
    # No HTTP route runs a migration. Keep Alembic out of the WSGI import path.
    if not web_only:
        from flask_migrate import Migrate
        Migrate(app, db)
    Session(app)
    app.session_interface = RenewableSessions(app.session_interface)
    csrf.init_app(app)
    app.session_interface = PublicReadSessions(app)
    limiter.init_app(app)

    def _alembic_revisions():
        """(Alembic config, the database's revision, the checked-out code's head revision)."""
        from alembic.runtime.migration import MigrationContext
        from alembic.script import ScriptDirectory
        alembic_cfg = app.extensions['migrate'].migrate.get_config()
        with db.engine.connect() as _conn:
            current_rev = MigrationContext.configure(_conn).get_current_revision()
        head_rev = ScriptDirectory.from_config(alembic_cfg).get_current_head()
        return alembic_cfg, current_rev, head_rev

    @app.cli.command('render-report-pdfs')
    @click.option('--version', type=click.IntRange(min=1), help='Retry just this version ID.')
    @click.option('--limit', type=click.IntRange(1, 100), default=10, show_default=True)
    def render_report_pdfs(version, limit):
        """Fill missing public PDFs from the stored snapshots. Never regenerate reports."""
        if not _report_pdfs_enabled():
            raise click.ClickException('Set REPORT_PDF_MODE to job or inline after the preflight.')
        if maintenance.is_on():      # no writes during a backup; the next run catches up
            click.echo(maintenance.skip_message())
            return
        pending = (db.session.query(PublishedReport.id)
                   .join(Conversation, Conversation.id == PublishedReport.conversation_id)
                   .outerjoin(PublishedReportPDF, PublishedReportPDF.report_id == PublishedReport.id)
                   .filter(Conversation.closed_at.isnot(None), PublishedReport.withdrawn_at.is_(None),
                           PublishedReportPDF.report_id.is_(None)))
        attempted = PublishedReport.pdf_last_attempt_at
        # Also what keeps overlapping runs apart: a version one run started on is not due.
        due = db.or_(attempted.is_(None), attempted < datetime.now(timezone.utc) - _PDF_RETRY_AFTER)
        if version is not None:
            pending, due = pending.filter(PublishedReport.id == version), db.true()
        ids = [row.id for row in pending.filter(due).order_by(
            attempted.isnot(None), attempted, PublishedReport.id).limit(limit)]
        stored, failed = 0, []
        for vid in ids:
            # Claim just before rendering, so an interrupted run holds back one version only.
            claimed = PublishedReport.query.filter(PublishedReport.id == vid, due).update(
                {attempted: datetime.now(timezone.utc)}, synchronize_session=False)
            db.session.commit()
            if not claimed:
                continue
            if _try_store_report_pdf(vid):
                stored += 1
            else:
                failed.append(vid)
        click.echo(f'{stored} PDF(s) stored.')
        if failed:
            raise click.ClickException('Failed report versions: ' + ', '.join(map(str, failed)))

    @app.cli.command('init-db')
    def init_db_cmd():
        """Initialise or migrate the database. Idempotent.

        Fresh DB: creates all tables via SQLAlchemy then stamps Alembic at head
        (the incremental migrations assume a base schema already exists).
        Existing DB: runs any pending Alembic migrations.
        """
        import sqlalchemy as _sa
        from flask_migrate import upgrade as _upgrade
        from alembic import command as _alembic_cmd
        inspector = _sa.inspect(db.engine)
        alembic_cfg, current_rev, head_rev = _alembic_revisions()
        if current_rev == head_rev:
            click.echo('Database already at head revision.')
        elif 'participants' not in inspector.get_table_names():
            db.create_all()
            _alembic_cmd.stamp(alembic_cfg, 'head')
            click.echo('Fresh database created and stamped at head.')
        elif current_rev is None:
            # Tables exist but alembic_version is empty — create_all() ran but
            # stamp() failed (e.g. wrong working directory). Schema is already
            # current; just record the revision.
            _alembic_cmd.stamp(alembic_cfg, 'head')
            click.echo('Existing schema stamped at head.')
        else:
            _upgrade()
            click.echo('Database migrated to head revision.')

    # Until the organizer screens exist (#368), codes are created from the shell:
    #   flask --app app vouchers generate <slug> <count> [--label TEXT]
    #   flask --app app vouchers import <slug> <file|-> [--label TEXT]
    # Only HMACs are stored, so generated codes are printed once and cannot be
    # shown again. To use the same codes in several processes, import one list
    # into each of them.
    vouchers_cli = click.Group('vouchers', help='Create voucher codes for a process.')
    app.cli.add_command(vouchers_cli)

    def _link_resume_end(day):
        """A --link-resume-until day as the moment links stop: the end of that day, UTC."""
        return None if day is None else day.replace(tzinfo=None) + timedelta(days=1)

    _LINK_RESUME_HELP = ('Last day (YYYY-MM-DD, UTC) on which a link signs a returning holder '
                         'back in; after it the code must be typed. Default: no end.')

    def _voucher_batch_for(slug: str, label: str | None, link_resume_until=None):
        conv = Conversation.query.filter_by(slug=slug).first()
        if conv is None:
            raise click.ClickException(f'No conversation with slug {slug!r}.')
        if not (is_gated_conversation(conv) and conversation_gating_type(conv) == 'voucher'):
            click.echo(f'Warning: {slug!r} is not voucher-gated yet; the codes will not '
                       'work until its gating type is set to voucher.', err=True)
        batch = VoucherBatch(conversation_id=conv.id, label=label,
                             link_resume_until=_link_resume_end(link_resume_until))
        db.session.add(batch)
        return batch

    @vouchers_cli.command('generate')
    @click.argument('slug')
    @click.argument('count', type=click.IntRange(1, BATCH_MAX_CODES))
    @click.option('--label', default=None, help='Batch label, e.g. "Workshop Utrecht 12 Oct".')
    @click.option('--link-resume-until', type=click.DateTime(formats=['%Y-%m-%d']),
                  default=None, help=_LINK_RESUME_HELP)
    def vouchers_generate_cmd(slug, count, label, link_resume_until):
        """Generate COUNT codes and print them, one per line. Shown only once."""
        codes = generate_voucher_codes(
            _voucher_batch_for(slug, label, link_resume_until), count)
        db.session.commit()
        for code in codes:
            click.echo(' '.join(code[i:i + 4] for i in range(0, len(code), 4)))

    @vouchers_cli.command('import')
    @click.argument('slug')
    @click.argument('source', type=click.File('r', encoding='utf-8'))
    @click.option('--label', default=None, help='Batch label, e.g. "Workshop Utrecht 12 Oct".')
    @click.option('--link-resume-until', type=click.DateTime(formats=['%Y-%m-%d']),
                  default=None, help=_LINK_RESUME_HELP)
    def vouchers_import_cmd(slug, source, label, link_resume_until):
        """Import organizer-made codes from SOURCE (a file, or - for stdin), one per line.

        Capitals, spaces and hyphens do not matter. Codes must be 5-64 letters and
        digits; a code is only as hard to guess as it is long and random.
        """
        result = import_voucher_codes(
            _voucher_batch_for(slug, label, link_resume_until), source)
        if not result.added:
            db.session.rollback()
            raise click.ClickException('No codes imported.')
        db.session.commit()
        click.echo(f'Imported {len(result.added)} codes.')
        weak = weak_codes(result.added)
        if weak:
            # Counted, not printed: they are live codes now.
            click.echo(f'Warning: {len(weak)} of these codes are digits only or shorter '
                       f'than {WEAK_CODE_LENGTH} characters, and easy to guess. See '
                       'guide_runbook.md, "Voucher codes".', err=True)
        if result.duplicates:
            # Counted, not printed: a duplicate may be a live code.
            click.echo(f'Skipped {len(result.duplicates)} duplicates.', err=True)
        if result.rejected:
            # Not stored, so not credentials: list them so the file can be fixed.
            click.echo(f'Rejected {len(result.rejected)} lines that are not 5-64 letters '
                       'and digits:', err=True)
            for line in result.rejected:
                click.echo(f'  {line}', err=True)

    @vouchers_cli.command('set-link-resume')
    @click.argument('slug')
    @click.argument('until')
    @click.option('--label', default=None,
                  help='Only the batches with this label; default: every batch of SLUG.')
    def vouchers_set_link_resume_cmd(slug, until, label):
        """Set the last day (YYYY-MM-DD, UTC) on which links resume, or 'never-ends'.

        After that day a link opens the code page and the code must be typed; typing
        still resumes the account. 'never-ends' lets links resume again with no end.
        """
        conv = Conversation.query.filter_by(slug=slug).first()
        if conv is None:
            raise click.ClickException(f'No conversation with slug {slug!r}.')
        if until == 'never-ends':
            end = None
        else:
            try:
                end = _link_resume_end(datetime.strptime(until, '%Y-%m-%d'))
            except ValueError:
                raise click.ClickException('UNTIL is a date (YYYY-MM-DD) or never-ends.')
        batches = VoucherBatch.query.filter_by(conversation_id=conv.id)
        if label is not None:
            batches = batches.filter_by(label=label)
        changed = 0
        for batch in batches:
            batch.link_resume_until = end
            changed += 1
        if not changed:
            raise click.ClickException('No voucher batch matched.')
        db.session.commit()
        click.echo(f'Updated {changed} batch(es).')

    def _escaped(text: str) -> bool:
        """True when ``text`` still holds an HTML entity nh3 wrote (any entity, &nbsp; too)."""
        return html.unescape(text) != text

    def _tsv_field(text: str) -> str:
        """Seed text on one TSV line: backslash, tab, newline and other unprintable
        characters as escapes, so a column never breaks and nothing reaches the
        terminal as a control sequence."""
        return ''.join(ch if ch.isprintable() and ch != '\\'
                       else ch.encode('unicode_escape').decode('ascii')
                       for ch in text)

    @app.cli.command('reminder-wiki')
    @click.argument('wiki', type=click.Choice(reminder_wikis.known_wikis()))
    @click.argument('action', type=click.Choice(['approve', 'revoke']))
    @click.option('--by', required=True, help='Wikimedia username of the site admin.')
    def reminder_wiki_cmd(wiki, action, by):
        """Confirm or withdraw the reviewed sending approval for a wiki. Sends nothing."""
        actor = Participant.query.filter_by(
            mw_username=by, account_kind=ACCOUNT_KIND_WIKIMEDIA, is_demo=False,
        ).one_or_none()
        if not can_send_reminders(actor, None, admin_usernames=ADMIN_USERS):
            raise click.ClickException('--by must name a site admin.')
        try:
            reminder_wikis.set_approval(wiki, enabled=action == 'approve', actor_id=actor.id)
        except ValueError as exc:
            raise click.ClickException(str(exc)) from exc
        click.echo(f'{wiki}: ' + ('approved' if reminder_wikis.is_approved(wiki) else 'disabled'))

    @app.cli.command('identity-continuity')
    @click.pass_context
    def identity_continuity_cmd(ctx):
        """Check existing legacy and proposed subject bindings. Counts only, no writes."""
        from services.identity_continuity import continuity_inventory

        if not app.config.get('PARTICIAPI_SUB_SECRET'):
            raise click.ClickException('Trusted subject binding is not configured.')
        try:
            counts = continuity_inventory(
                polis=_polis_server_client(), derive=_derive_xid, subject=_conversation_subject)
        except Exception:
            # Even driver and validation exceptions can contain bound identifiers.
            raise click.ClickException('Continuity check unavailable. No counts returned.') from None
        click.echo(json.dumps(counts, sort_keys=True))
        if counts['blockers']:
            ctx.exit(1)

    @app.cli.command('identity-inventory')
    @click.option('--days', type=click.IntRange(1, 36500), required=True,
                  help='Count links for consultations closed at least this many days ago.')
    def identity_inventory_cmd(days):
        """Dry run only. Count local identity records without reading credentials or changing data."""
        from sqlalchemy.exc import SQLAlchemyError
        from services.identity_inventory import identity_inventory

        try:
            counts = identity_inventory(days=days, now=datetime.now(timezone.utc))
        except SQLAlchemyError:
            raise click.ClickException('Identity inventory unavailable. No counts returned.') from None
        click.echo(json.dumps(counts, sort_keys=True))

    @app.cli.command('markdown-check')
    def markdown_check_cmd():
        """Before the #631 migration: list introduction and closing texts that would change.

        Read-only. Converts every stored introduction and closing text to Markdown the way
        the migration will, and prints each one whose result would not look the same: the
        consultation's slug and id, which text, the text as stored now (HTML), the Markdown
        the migration would store and how that renders. Fix those texts by hand on
        Settings › Basics, run this again, then migrate. Meaningless after migrating.
        """
        from importlib.util import module_from_spec, spec_from_file_location
        from pathlib import Path

        path = (Path(__file__).parent / 'migrations' / 'versions'
                / '9461d309d17e_organizer_texts_as_markdown.py')
        spec = spec_from_file_location('organizer_texts_as_markdown', path)
        migration = module_from_spec(spec)
        spec.loader.exec_module(migration)
        checked = found = 0
        for conv in Conversation.query.order_by(Conversation.id):
            for field, label in (('intro_text', 'introduction'), ('outro_text', 'closing text')):
                stored = getattr(conv, field)
                if not stored:
                    continue
                checked += 1
                result = migration.changes(stored)
                if result is None:
                    continue
                found += 1
                markdown, rendered = result
                click.echo(f'{conv.slug} (id {conv.id}), {label}:')
                click.echo(f'  now:      {stored}')
                click.echo(f'  markdown: {markdown}')
                click.echo(f'  after:    {rendered}')
        click.echo(f'{found} of {checked} texts would look different.')

    @app.cli.command('escaped-seeds')
    @click.argument('slug', required=False)
    @click.option('--refresh-cache', is_flag=True,
                  help="Replace the listed cache rows with the text now in Polis, once it is "
                       "fixed there.")
    def escaped_seeds_cmd(slug, refresh_cache):
        """List seed statements stored HTML-escaped before #616, for a manual fix in Polis.

        For every consultation (or only SLUG) it prints, tab-separated: the slug, where
        the text is, the statement id, the text as stored and as it should read. Places:
        polis (the seed in the consultation's Polis conversation), round6 (its copy in
        the Round 6 conversation) and cache (Proto's copy in featured_statements).
        Statements Polis returns without a seed flag follow as polis-unflagged and
        round6-unflagged: check those by hand, they may be a participant's own text.
        Text is printed with tabs, newlines and unprintable characters escaped.

        Read-only, except --refresh-cache: it copies the text now in Polis into each
        listed cache row, and only once that seed is fixed in Polis and its own Round 6
        copy is no longer escaped (the Round 6 re-sync matches by text). Other
        statements in Round 6, a participant's included, do not hold it back. A row it
        cannot refresh is left as it is, with the reason on stderr.
        """
        query = Conversation.query.filter(Conversation.polis_id.isnot(None))
        if slug:
            query = query.filter_by(slug=slug)
        conversations = query.order_by(Conversation.slug).all()
        if slug and not conversations:
            raise click.ClickException(f'No conversation with slug {slug!r}.')
        found = refreshed = 0

        def listed(buckets, place):
            """(flagged, unflagged) TSV lines for the escaped statements in ``buckets``."""
            flagged, unflagged = [], []
            for bucket in buckets:
                for row in bucket:
                    text = str(row.get('txt') or row.get('text') or '')
                    if row.get('is_seed') is False or not _escaped(text):
                        continue
                    target, where = ((flagged, place) if 'is_seed' in row
                                     else (unflagged, f'{place}-unflagged'))
                    target.append((where, row.get('tid'), text))
            return flagged, unflagged

        def say(conv, message):
            click.echo(f'{conv.slug}: {message}', err=True)

        for conv in conversations:
            buckets, _strict = _load_admin_statement_sources(conv)
            if buckets is None:
                say(conv, 'Polis could not be reached; not checked.')
                continue
            flagged, unflagged = listed(buckets, 'polis')
            # The Round 6 re-sync finds a featured statement's copy by text. A copy still
            # escaped there would no longer match a refreshed cache, so that statement
            # waits; the mapped id is checked too, in case its text differs. Only those
            # statements wait, not the whole consultation.
            round6_readable = True
            r6_escaped_tids, r6_escaped_texts = set(), set()
            if conv.phase6_polis_conversation_id:
                round6 = _polis_server_client().get_statements(conv.phase6_polis_conversation_id)
                if round6 is None:
                    round6_readable = False
                    say(conv, 'the Round 6 conversation could not be read; not checked.')
                else:
                    r6_flagged, r6_unflagged = listed(round6, 'round6')
                    flagged += r6_flagged
                    unflagged += r6_unflagged
                    for bucket in round6:
                        for row in bucket:
                            r6_text = str(row.get('txt') or row.get('text') or '')
                            if _escaped(r6_text):
                                r6_escaped_tids.add(row.get('tid'))
                                r6_escaped_texts.add(_norm(r6_text))
            polis_text = {row.get('tid'): str(row.get('txt') or row.get('text') or '')
                          for bucket in buckets for row in bucket}
            cache = []
            corrected_tids = set(corrections(db.session, conv.id))
            for featured in (FeaturedStatement.query.filter_by(conversation_id=conv.id)
                             .order_by(FeaturedStatement.polis_statement_id)):
                text = featured.statement_text or ''
                if _escaped(text):
                    cache.append(('cache', featured.polis_statement_id, text))
                    if not refresh_cache:
                        continue
                    live = polis_text.get(featured.polis_statement_id)
                    if live is None:
                        say(conv, f'cache {featured.polis_statement_id} not refreshed: '
                                  'not found in Polis.')
                    elif featured.polis_statement_id in corrected_tids:
                        # Corrected by an organizer (#600): the live text is the original.
                        say(conv, f'cache {featured.polis_statement_id} not refreshed: '
                                  'it was corrected; the live text is the original.')
                    elif _escaped(live):
                        say(conv, f'cache {featured.polis_statement_id} not refreshed: '
                                  'still escaped in Polis; fix it there first.')
                    elif not round6_readable:
                        say(conv, f'cache {featured.polis_statement_id} not refreshed: '
                                  'the Round 6 conversation could not be read.')
                    elif (featured.phase6_polis_statement_id in r6_escaped_tids
                          or _norm(text) in r6_escaped_texts):
                        say(conv, f'cache {featured.polis_statement_id} not refreshed: '
                                  'its Round 6 copy is still escaped; fix it there first.')
                    else:
                        featured.statement_text = live
                        refreshed += 1
            for where, tid, text in flagged + cache + unflagged:
                click.echo('\t'.join((conv.slug, where, str(tid), _tsv_field(text),
                                       _tsv_field(html.unescape(text)))))
            found += len(flagged) + len(cache) + len(unflagged)
        if refresh_cache:
            db.session.commit()
            click.echo(f'{refreshed} cache row(s) refreshed.', err=True)
        click.echo(f'{found} escaped text(s) found.', err=True)

    @app.cli.command('waiting-visible')
    @click.option('--fix', 'fix_slug', metavar='SLUG',
                  help='Hide waiting statements in this one consultation from now on.')
    def waiting_visible_cmd(fix_slug):
        """List consultations whose Polis conversation shows waiting statements to participants.

        A duplicate of a consultation that approves statements automatically used to get
        such a Polis conversation. Prints, tab-separated: the slug, the approval setting,
        and how many statements wait for approval now. Read-only without --fix.

        --fix SLUG makes Polis hide waiting statements in that consultation, and changes
        nothing else: no statement is approved or hidden, and the approval setting stays.
        (Changing the approval setting on the console would approve the waiting ones.)
        """
        query = Conversation.query.filter(Conversation.polis_id.isnot(None),
                                          Conversation.statement_moderation_policy.isnot(None))
        if fix_slug:
            query = query.filter_by(slug=fix_slug)
        conversations = query.order_by(Conversation.slug).all()
        if fix_slug and not conversations:
            raise click.ClickException(
                f'No conversation with slug {fix_slug!r} and a stored approval setting.')
        found = 0
        for conv in conversations:
            strict = _polis_server_client().get_strict_moderation(conv.polis_id)
            if strict is None:
                click.echo(f'{conv.slug}: the Polis database could not be read; not checked.', err=True)
                continue
            if strict:
                continue
            buckets = _load_statement_buckets(conv)
            found += 1
            waiting = 'unknown' if buckets is None else len(buckets[0])
            click.echo(f'{conv.slug}\t{conv.statement_moderation_policy}\t{waiting}')
            if fix_slug:
                try:
                    _polis_server_client().set_strict_moderation(conv.polis_id, True)
                except PolisServerError as exc:
                    raise click.ClickException('Polis did not accept the change.') from exc
                record_audit('statement.moderation_policy.set', conv_id=conv.id,
                             policy=conv.statement_moderation_policy, reconciled_statements=0)
                click.echo(f'{conv.slug}: waiting statements are now hidden.', err=True)
        click.echo(f'{found} consultation(s) found.', err=True)

    @app.cli.command('process-phase-schedules')
    def process_phase_schedules_cmd():
        """Fire due scheduled active-to-passive phase transitions."""
        # Maintenance mode (#619): a phase change must not fire while Polis is restarted or
        # a backup is taken. The next run after the switch is off fires whatever is due.
        if maintenance.is_on():
            msg = maintenance.skip_message()
            app.logger.info('phase scheduler: %s', msg)
            click.echo(msg)
            return
        # A deploy checks out the new code minutes before it runs `flask db upgrade` (#456).
        # A run in that gap would query columns the database does not have yet; the next
        # run after the migration fires whatever is due, so skip without failing the job.
        # Only a database *behind* the code skips: one ahead of it (a rollback) or at a
        # revision the code does not know runs as it did before.
        alembic_cfg, current_rev, head_rev = _alembic_revisions()
        if current_rev is not None and current_rev != head_rev:
            from alembic.script import ScriptDirectory
            script = ScriptDirectory.from_config(alembic_cfg)
            if current_rev in {rev.revision for rev in script.iterate_revisions(head_rev, 'base')}:
                click.echo(f'Skipping: migrations pending (database at {current_rev}, '
                           f'code expects {head_rev}).')
                return
        result = _process_due_scheduled_transitions()
        consultation_counts.refresh_due_counts(polis=_polis_server_client(), subject=_progress_subject)
        click.echo(
            'Scheduled transitions: '
            f'{result["fired"]} fired, {result["aborted"]} aborted, '
            f'{result["statements_closed"]} closed new statements, '
            f'{result["skipped"]} not due or already handled, {result["failed"]} failed.'
        )
        if result['failed']:
            raise SystemExit(1)                # the job's failure email names the run; logs name the conversation

    @app.cli.command('process-reminders')
    @click.option('--day', type=click.DateTime(formats=['%Y-%m-%d']), default=None,
                  help='The UTC day to handle (default: today; never a later day).')
    @click.option('--reminder', 'reminder_id', type=int, default=None,
                  help="A super admin's trigger: handle this one reminder now, on any wiki. "
                       'Needs --by.')
    @click.option('--by', 'by_username', default=None,
                  help='With --reminder: the super admin who triggers it (Wikimedia username).')
    def process_reminders_cmd(day, reminder_id, by_username):
        """Handle one day's reminders (#577): what a super admin queued for that day, on
        the wikis where the bot is approved. Dry run: nothing is sent yet.

        Exit codes: 0 done, or skipped because maintenance mode is on (#619); 1 done, but a
        wiki was unknown or the bot was blocked;
        2 refused, nothing changed; 3 the run broke off (see the log).
        """
        def refuse(text):
            click.echo(text, err=True)
            raise SystemExit(2)

        # Maintenance mode (#619): a run writes claim and status rows, so it waits. The next
        # run after the switch is off handles the day.
        if maintenance.is_on():
            msg = maintenance.skip_message()
            app.logger.info('process-reminders: %s', msg)
            click.echo(msg)
            return

        now = datetime.now(timezone.utc).replace(tzinfo=None)
        if day is not None and day.date() > now.date():
            refuse('--day cannot be a later day than today (UTC).')
        triggered_by = None
        if reminder_id is not None:
            if by_username is None:
                refuse('--reminder needs --by: the super admin who triggers it.')
            triggered_by = Participant.query.filter_by(
                mw_username=by_username, account_kind=ACCOUNT_KIND_WIKIMEDIA).one_or_none()
            if not can_send_reminders(triggered_by, None, admin_usernames=ADMIN_USERS):
                refuse('--by must name a super admin.')
        elif by_username is not None:
            refuse('--by needs --reminder.')

        handled_day = (day or now).date()
        try:
            result = run_reminder_batch(
                handled_day, now=now, active_phases=_active_phases,
                email_cap=current_app.config['REMINDERS_EMAIL_DAILY_CAP'],
                # Read when the run starts. A running process never sees a changed
                # setting, so stopping a running job means stopping the job itself.
                paused=_reminders_paused,
                reminder_id=reminder_id,
                triggered_by_id=triggered_by.id if triggered_by else None,
                over_threshold=_over_unanswered_threshold,
            )
        except ReminderNotFound:
            refuse(f'No reminder {reminder_id}.')
        except StaffRunReminder:
            refuse(f"Reminder {reminder_id} is a super admin's own test run; "
                   'only that run hands it out.')
        except UnknownReminderWiki as exc:
            refuse(f'Reminder {reminder_id} is set to a wiki the bot does not know: {exc}.')
        except BatchBusy:
            refuse('Another reminder run is in progress; nothing was handled.')
        except Exception:
            current_app.logger.exception('process-reminders broke off (day %s, reminder %s)',
                                         handled_day, reminder_id)
            click.echo('The reminder run broke off; see the log.', err=True)
            raise SystemExit(3)
        if result.paused:
            current_app.logger.warning('process-reminders: paused, nothing handled')
            click.echo('Reminders are paused (REMINDERS_PAUSED); nothing was handled.')
            return

        def ids(values):
            return ', '.join(map(str, values)) or '-'
        click.echo(f'Day {handled_day}. Reminders handled: {ids(result.due)}; waiting for a '
                   f'super admin: {ids(result.waiting_for_trigger)}; missed and dropped as '
                   f'expired: {ids(result.missed)}; rows unlinked: {result.unlinked}.')
        for label, counts in (('This run', result.this_run), ('All rows', result.totals)):
            if counts:
                click.echo(f'{label}: ' + ', '.join(
                    f'{channel} {status}: {n}' for (channel, status), n in sorted(counts.items()))
                    + '.')
        if result.stale_claims:
            click.echo(f'Unsettled claims from an earlier run, recorded as outcome_unknown: '
                       f'{result.stale_claims}.')
        if result.notes or result.mail_paused:
            # Counts only (#579): never who.
            click.echo('Accounts that cannot receive wiki-mail: talk-page notes '
                       + (', '.join(f'{status}: {n}' for status, n in sorted(result.notes.items()))
                          or '-')
                       + f'; wiki-mail paused for: {result.mail_paused}.')
        if result.unknown_wiki:
            current_app.logger.error('reminders on a wiki the bot does not know: %s',
                                     result.unknown_wiki)
            click.echo(f'Not handled, wiki unknown to the bot: reminder {ids(result.unknown_wiki)}.',
                       err=True)
        for channel, wiki in sorted(result.blocked_wikis):
            current_app.logger.error('reminder bot is blocked on %s; %s batch stopped there',
                                     wiki, channel)
            click.echo(f'The bot is blocked on {wiki}: {channel} stopped there.', err=True)
        if result.unknown_wiki or result.blocked_wikis:
            raise SystemExit(1)            # the job's failure mail names the run; the log says why

    @app.cli.command('check-talk-posts')
    @click.option('--hours', type=click.IntRange(1, 24 * 30), default=TALK_CHECK_WINDOW_HOURS,
                  show_default=True, help='How far back to check the logged talk-page posts.')
    def check_talk_posts_cmd(hours):
        """Check that the bot's logged talk-page posts exist on the wiki (#589 part b).

        One request per wiki, for the bot's own edits; nothing is sent or changed.
        Exit codes: 0 every post was found, there was nothing to check, or skipped because
        maintenance mode is on (#619); 1 a post was not found, or a wiki could not be
        checked in full; 3 the check broke off (see the log).
        """
        # Maintenance mode (#619): the check writes an audit row, so it waits like the
        # other jobs. The next run reads the same posts again.
        if maintenance.is_on():
            msg = maintenance.skip_message()
            app.logger.info('check-talk-posts: %s', msg)
            click.echo(msg)
            return
        try:
            result = _run_talk_check(hours)
        except Exception:
            current_app.logger.exception('check-talk-posts broke off')
            click.echo('The check of talk-page posts broke off; see the log.', err=True)
            raise SystemExit(3)
        click.echo(f'Talk-page posts logged in the last {hours} hours: {result.checked} checked, '
                   f'{result.missing} not found on the wiki, {result.not_checked} not checked.')
        if result.unlinked or result.unknown_wiki:
            click.echo(f'Left out: {result.unlinked} no longer linked to a person, '
                       f'{result.unknown_wiki} on a wiki the bot does not know.')
        if result.no_account:
            click.echo('No bot account is set for talk pages (REMINDERS_BOT_TALK_USERNAME), '
                       'so nothing was compared.')
        for wiki, code in sorted(result.failed_wikis.items()):
            current_app.logger.error("check-talk-posts: could not read the bot's edits on %s: %s",
                                     wiki, code)
            click.echo(f"Could not read the bot's edits on {wiki}: {code}.", err=True)
        for wiki in result.cut_off_wikis:
            current_app.logger.error('check-talk-posts: more bot edits on %s than one request '
                                     'returns', wiki)
            click.echo(f'On {wiki} the bot made more talk-page edits than one request returns; '
                       'older posts were not checked. Run it more often, or with fewer --hours.',
                       err=True)
        if result.missing:
            current_app.logger.error('check-talk-posts: %s logged talk-page post(s) not found '
                                     'on the wiki', result.missing)
        if result.alert:
            raise SystemExit(1)            # the job's failure mail names the run; the log says why

    @app.cli.command('send-test-reminder')
    @click.option('--wiki', required=True, type=click.Choice(sorted(WIKI_HOSTS)))
    @click.option('--channel', required=True, type=click.Choice(REMINDER_CHANNELS))
    @click.option('--to', 'recipient', required=True,
                  help='A username listed in REMINDERS_TEST_RECIPIENTS.')
    def send_test_reminder_cmd(wiki, channel, recipient):
        """Send one test message from the Proto bot to a test account (#577)."""
        try:
            result = _run_reminder_test(wiki=wiki, channel=channel, recipient=recipient)
        except ReminderTestRefused as exc:
            click.echo(f'Refused: {exc.code}.')
            raise SystemExit(2)
        line = f'Test {channel} on {wiki}: {result.outcome}'
        if result.sent_via:
            line += f' (sent from {result.sent_via})'
        if result.reason:
            line += f', reason {result.reason}'
        if result.code:
            line += f' ({result.code})'
        if result.reason == 'no_credentials':
            half = missing_login_parts(current_app.config).get(channel)
            prefix = LOGIN_PREFIX[channel]
            line += (f': {half[0]} is empty' if half
                     else f': set {prefix}_USERNAME and {prefix}_PASSWORD')
        click.echo(line + '.')
        if result.outcome == 'failed':
            raise SystemExit(1)

    # UI locale config: which locales are offered (CSV) + the fallback. Defaults to
    # English and the in-repo translations, so the language switcher is visible as
    # soon as a locale ships its first catalogue.  Set ENABLED_LOCALES to override.
    _default_locale = os.environ.get('DEFAULT_LOCALE', '').strip() or i18n.SOURCE_LOCALE
    _enabled_locales = (_split_csv(os.environ.get('ENABLED_LOCALES', ''))
                        or [i18n.SOURCE_LOCALE, 'nl'])
    if _default_locale not in _enabled_locales:
        _enabled_locales.append(_default_locale)
    app.config['DEFAULT_LOCALE']  = _default_locale
    app.config['ENABLED_LOCALES'] = _enabled_locales

    @app.before_request
    def _set_csp_nonce():
        g.csp_nonce = secrets.token_urlsafe(16)
        # Per request only (#406 part b); a test's app context can outlive a request.
        g.pop('eligibility_live_check', None)

    @app.before_request
    def _set_request_id():
        # Mint a fresh id by default. Only honour an inbound X-Request-Id when behind a
        # trusted proxy AND it is well-formed — an unvalidated inbound value is a
        # log-forging / header-injection vector.
        rid = None
        if app.config.get('TRUST_PROXY_HEADERS'):
            inbound = request.headers.get('X-Request-Id', '')
            if _REQUEST_ID_RE.match(inbound):
                rid = inbound
        g.request_id = rid or secrets.token_urlsafe(8)
        g._t0 = time.perf_counter()

    @app.before_request
    def _negotiate_locale():
        # Resolve the UI locale: ?uselang= (explicit) -> uselang cookie -> default. qqx
        # (message keys) is always available for QA. Registered ahead of the SPA shell handler
        # so the locale is settled even on requests that short-circuit before route dispatch.
        #
        # Deliberately no Accept-Language step. The SPA has to compute the same locale as the
        # server — it decides which catalogue to fetch — and it cannot reproduce a best_match
        # against ENABLED_LOCALES, which it does not know. Keeping a step only one end can
        # perform means the document says one language and the content is another. It also
        # means a browser header could hand someone a partly-translated interface they never
        # asked for; the language switcher in the header makes that an explicit choice, and
        # the choice persists in the cookie set below.
        enabled = app.config['ENABLED_LOCALES']
        requested = (request.args.get('uselang') or '').strip()
        if requested and not _USELANG_RE.match(requested):
            requested = ''
        persist = None
        if requested:
            # Any locale, not only an enabled one. ENABLED_LOCALES says what the switcher
            # offers; ?uselang= is the inspection door, which is how qqx has always worked
            # and is what lets a translator see their language — or an RTL layout — before it
            # is switched on. Untranslated messages fall back to English per key, so the page
            # renders in the requested language's direction with English text, which is the
            # familiar MediaWiki behaviour. Only an *enabled* locale is remembered below, so
            # a forced preview is deliberately not sticky.
            locale = requested
            persist = requested if requested in enabled else None
        elif (cookie := unquote((request.cookies.get('uselang') or '').strip())) in enabled:
            # Decoded before comparing, because the client decodes it too: a "%6El" cookie
            # would otherwise be rejected here and accepted as "nl" there.
            locale = cookie
        else:
            locale = app.config['DEFAULT_LOCALE']
        g.locale = locale
        g.dir = i18n.text_direction(locale)
        g._persist_locale = persist


    @app.before_request
    def _pause_for_maintenance():
        # Registered after locale negotiation, so the refusal is in the reader's language,
        # and before the SPA shell, so the paused pages it knows answer with the 503 page. A
        # route it does not list (such as /app/c/<slug>) loads the shell, whose API reads are
        # refused, so the app shows the maintenance notice instead.
        if not maintenance.is_on():
            return None
        if not maintenance.blocks(request.method, request.path,
                                  site_admin=_is_global_admin()):
            return None
        headers = {'Retry-After': str(maintenance.RETRY_AFTER_SECONDS)}
        if is_api_request():
            body, status = error_response(
                'maintenance', maintenance_message(), 503)
            body.headers.update(headers)
            return body, status
        return render_error_page(503), 503, headers

    app.before_request(_protect_voucher_account)

    @app.before_request
    def _serve_canonical_spa_request():
        # HEAD is answered exactly like GET (#636): Werkzeug drops the body and keeps the
        # status and headers, so uptime checks and link checkers see the page that is there.
        if request.method not in ('GET', 'HEAD') or not _is_canonical_spa_path(request.path):
            return None
        linked = _linked_voucher_redirect()
        if linked is not None:
            return linked
        # Accessing ``request.host`` applies Flask's TRUSTED_HOSTS validation.
        # Route dispatch normally triggers it later, but this before-request SPA
        # response intentionally bypasses route dispatch.
        _ = request.host
        response = _spa_shell_response()
        if _ACCESS_CODE_PAGE_RE.fullmatch(request.path):
            # The code page is the shell like any other page. A GET never redeems or
            # resumes, with or without ?v=: the page sends the code by POST to the
            # entry API. The address may carry a code, so the answer is never stored
            # and never indexed.
            response.headers['Cache-Control'] = 'no-store'
            response.headers['X-Robots-Tag'] = 'noindex, nofollow'
        return response

    @app.after_request
    def _security_headers(response):
        nonce = g.get('csp_nonce', '')
        csp = (
            "default-src 'self'; "
            f"script-src 'self' 'nonce-{nonce}'; "
            "style-src 'self' 'unsafe-inline'; "
            "font-src 'self'; "
            "connect-src 'self'; "
            "img-src 'self' data:; "
            "frame-ancestors 'none';"
        )
        response.headers['Content-Security-Policy'] = csp
        response.headers['X-Content-Type-Options']  = 'nosniff'
        # A linked voucher code arrives as /c/<slug>/v?v=<code> or
        # /c/<slug>?v=<code>. 'strict-origin' sends only this site's origin, and
        # only over HTTPS: the code never leaves in a Referer, while the code
        # page's POST to the entry API still carries the Referer that Flask-WTF
        # requires over HTTPS (no-referrer made it fail with "The referrer header
        # is missing").
        response.headers['Referrer-Policy'] = (
            'strict-origin'
            if request.path.endswith('/v') or 'v' in request.args
            else 'strict-origin-when-cross-origin'
        )
        # X-Frame-Options superseded by frame-ancestors in CSP above, but kept for old browsers
        response.headers['X-Frame-Options']         = 'DENY'
        response.headers['X-Request-Id']            = g.get('request_id', '-')

        # Diagnostic completion line. request_id + participant_id ride the LogRecord factory
        # (no DB access here). Skip successful static-asset hits to keep the log signal-dense;
        # static errors (>=400) still log.
        if not (request.path.startswith('/static/') and response.status_code < 400):
            _t0 = g.get('_t0')
            _ms = round((time.perf_counter() - _t0) * 1000, 1) if _t0 is not None else None
            app.logger.info(
                '%s %s -> %s (%sms)', request.method, request.path, response.status_code, _ms,
                extra={'http_method': request.method, 'http_path': request.path,
                       'http_status': response.status_code, 'duration_ms': _ms})

        # Cache static assets (fonts, CSS, JS) for 1 week.
        # URLs include ?v=<git-sha> so each deploy busts the cache automatically.
        # 1 week (not 1 year) limits blast radius if a bad asset slips through.
        # Note: .woff2 font files are referenced by relative URL from fonts.css (a static
        # file, not a template) so they cannot carry ?v= — treat them as immutable; rename
        # the files if fonts ever need to change.
        if request.path.startswith('/static/') and response.status_code == 200:
            response.headers['Cache-Control'] = 'public, max-age=604800'
        elif response.content_type.startswith('text/html'):
            # Prevent intermediary proxies from caching HTML pages; stale HTML pointing
            # to old ?v= URLs would cause users to load mismatched assets after a deploy.
            response.headers.setdefault('Cache-Control', 'no-store')

        # Persist an explicit ?uselang= choice so the UI language sticks across requests.
        if g.get('_persist_locale'):
            response.set_cookie('uselang', g._persist_locale, max_age=31536000,
                                path='/', samesite='Lax', secure=not app.debug)

        return response

    _register_routes(app)

    app.register_blueprint(create_api_v1_blueprint(
        resolve_participant=_current_participant,
        take_logout_notice=take_logout_notice,
        resolve_global_admin=_is_global_admin,
        resolve_developer_logins=lambda: [
            {
                'username': user['username'],
                'href': url_for('dev_fake_login', username=user['username']),
            }
            for user in current_app.config.get('DEV_TEST_USERS', [])
        ],
        resolve_git_version=lambda: _GIT_VERSION,
        submit_consultation_request=lambda body: consultation_requests.submit(
            _current_participant(), body, record_audit,
        ),
        review_consultation_request=_review_consultation_request,
        resolve_own_contributions=_own_contributions_api_payload,
        resolve_recognition=_recognition_api_payload,
        resolve_conversation_lane=_conversation_lane_api_payload,
        resolve_conversation_workspace=_conversation_workspace_api_payload,
        resolve_conversation_about=_conversation_about_api_payload,
        resolve_moderation_log=_moderation_log_api_payload,
        resolve_conversation_output=_conversation_output_api_payload,
        resolve_identity_reveal=_identity_reveal_api_payload,
        reveal_identity=_reveal_identity_api_payload,
        resolve_feature_preferences=_feature_preferences_api_payload,
        set_feature_preference=_set_feature_preference_api_payload,
        resolve_reminder_settings=_reminder_settings_api_payload,
        set_reminder_settings=_set_reminder_settings_api_payload,
        check_reminder_mail=_reminder_mail_check_api_payload,
        resolve_participation_entry=_participation_entry_api_payload,
        join_conversation=_join_conversation_api_payload,
        record_practice_consent=_practice_consent_api_payload,
        resolve_access_code_page=_access_code_page_api_payload,
        enter_access_code=_enter_access_code_api_payload,
        access_code_page_limits=_access_code_page_limits,
        access_code_entry_limits=_access_code_entry_limits,
        resolve_pseudonym_suggestions=_pseudonym_suggestions_api_payload,
        resolve_explore_state=_explore_api_payload,
        open_explore_pack=_explore_pack_api_payload,
        resolve_argument_mapping=_argument_mapping_api_payload,
        resolve_reasons=_reasons_api_payload,
        resolve_informed_voting=_informed_voting_api_payload,
        submit_informed_vote=_informed_vote_api_payload,
        resolve_intermediate_results=_intermediate_results_api_payload,
        resolve_results_report=_results_report_api_payload,
        regenerate_results_report=_regenerate_results_report_api_payload,
        withdraw_results_report_version=_withdraw_results_report_version_api_payload,
        resolve_results_report_version=_results_report_version_api_payload,
        resolve_results_report_pdf=_results_report_pdf,
        resolve_admin_catalog=_admin_catalog_api_payload,
        require_admin_labels=_require_admin_labels,
        set_dashboard_listing=_set_dashboard_listing,
        resolve_admin_home=_admin_home_api_payload,
        resolve_site_tasks=_site_tasks_api_payload,
        create_admin_conversation=_create_admin_conversation_api_payload,
        grant_global_admin=_grant_global_admin_api_payload,
        set_global_admin=_set_global_admin_api_payload,
        resolve_reminder_test=_reminder_test_api_payload,
        send_reminder_test=_send_reminder_test_api_payload,
        resolve_staff_reminder=_staff_reminder_state_api_payload,
        run_staff_reminder=_run_staff_reminder_api_payload,
        send_staff_reminder=_send_staff_reminder_api_payload,
        resolve_participant_reminders=_participant_reminders_api_payload,
        queue_participant_reminder=_queue_participant_reminder_api_payload,
        run_participant_reminder=_run_participant_reminder_api_payload,
        resolve_updates_download=_updates_download_state_api_payload,
        make_updates_download=_updates_download_file,
        resolve_admin_participants=_admin_participant_roster_api_payload,
        set_admin_participant_access=_set_admin_participant_access_api_payload,
        resolve_admin_flags=_admin_flag_queue_api_payload,
        resolve_admin_flag=_resolve_admin_flag_api_payload,
        resolve_admin_invites=_admin_invitation_roster_api_payload,
        add_admin_invites=_add_admin_invitations_api_payload,
        remove_admin_invite=_remove_admin_invitation_api_payload,
        resolve_admin_access_code_batches=_admin_access_code_batches_api_payload,
        generate_admin_access_codes=_generate_admin_access_codes_api_payload,
        import_admin_access_codes=_import_admin_access_codes_api_payload,
        withdraw_admin_access_code_batch=_withdraw_admin_access_code_batch_api_payload,
        withdraw_admin_access_code=_withdraw_admin_access_code_api_payload,
        withdraw_admin_participant_access=_withdraw_admin_participant_access_api_payload,
        resolve_admin_roles=_admin_role_roster_api_payload,
        replace_admin_roles=_replace_admin_roles_api_payload,
        resolve_admin_lifecycle=_admin_lifecycle_api_payload,
        resolve_admin_activity=_admin_activity_api_payload,
        resolve_admin_configuration=_admin_configuration_api_payload,
        resolve_admin_audit=_admin_audit_api_payload,
        resolve_admin_settings=_admin_settings_api_payload,
        update_admin_settings=_update_admin_settings_api_payload,
        resolve_admin_eligibility_policies=_admin_eligibility_policies_api_payload,
        update_admin_recommendation_tier=_update_admin_recommendation_tier_api_payload,
        update_admin_reminder_channels=_update_admin_reminder_channels_api_payload,
        update_admin_new_statements_closed=_update_admin_new_statements_closed_api_payload,
        update_admin_beta_feature=_update_admin_beta_feature_api_payload,
        resolve_admin_termination=_admin_termination_api_payload,
        delete_admin_conversation=_delete_admin_conversation_api_payload,
        resolve_admin_statements=_admin_statements_api_payload,
        set_admin_statement_policy=_set_admin_statement_policy_api_payload,
        moderate_admin_statement=_moderate_admin_statement_api_payload,
        add_admin_seed_statement=_add_admin_seed_statement_api_payload,
        set_admin_statement_meta=_set_admin_statement_meta_api_payload,
        import_admin_seed_statements=_import_admin_seed_statements_api_payload,
        resolve_admin_featured=_admin_featured_api_payload,
        select_admin_featured=_select_admin_featured_api_payload,
        remove_admin_featured=_remove_admin_featured_api_payload,
        correct_admin_statement_text=_correct_admin_statement_text_api_payload,
        set_admin_featured_argument=_set_admin_featured_argument_api_payload,
        add_admin_reason=_add_admin_reason_api_payload,
        delete_admin_featured_argument=_delete_admin_featured_argument_api_payload,
        advance_admin_phase=_advance_admin_phase_api_payload,
        initialize_admin_phase6=_initialize_admin_phase6_api_payload,
        set_admin_pause=_set_admin_pause_api_payload,
        set_admin_archive=_set_admin_archive_api_payload,
        set_admin_schedule=_set_admin_schedule_api_payload,
        set_admin_phases=_set_admin_phases_api_payload,
        publish_admin_report=_publish_admin_report_api_payload,
        end_admin_participation=_end_admin_participation_api_payload,
        resolve_admin_report_preview=_admin_report_preview_api_payload,
        submit_argument=_submit_argument_api_payload,
        skip_argument=_skip_argument_api_payload,
        set_argument_priority=_set_argument_priority_api_payload,
        set_reason_tick=_set_reason_tick_api_payload,
        finish_reasons=_finish_reasons_api_payload,
        submit_content_flag=_submit_content_flag_api_payload,
        submit_explore_vote=_explore_vote_api_payload,
        submit_statement=_statement_api_payload,
        check_statement=_statement_check_api_payload,
        limiter=limiter,
    ))
    register_api_error_handlers(app)
    _register_branded_error_pages(app)

    # Startup fingerprint — config-only, no secrets, no live probe. Answers
    # "is this environment configured as expected" before chasing a phantom bug.
    try:
        _db_backend = make_url(app.config.get('SQLALCHEMY_DATABASE_URI', '')).drivername
    except Exception:
        _db_backend = 'unknown'
    app.logger.info(
        'startup env=%s db=%s polis=%s polis_pg=%s version=%s',
        'toolforge' if _on_toolforge else 'dev', _db_backend,
        bool(app.config.get('POLIS_SERVER_URL')), bool(app.config.get('POLIS_DATABASE_URL')),
        _GIT_VERSION,
        extra={'env': 'toolforge' if _on_toolforge else 'dev', 'db_backend': _db_backend,
               'polis_configured': bool(app.config.get('POLIS_SERVER_URL')),
               'polis_pg_configured': bool(app.config.get('POLIS_DATABASE_URL')),
               'git_version': _GIT_VERSION})

    if web_only:
        # uWSGI loads the app once and then forks its workers. Setting up the session store
        # opened a database connection; close it, or every worker talks over the same one.
        with app.app_context():
            db.engine.dispose()

    return app


# ── Routes ────────────────────────────────────────────────────────────────────

def _register_routes(app: Flask) -> None:

    _dev_login_user = os.environ.get('DEV_LOGIN_USER', '').strip()
    _on_toolforge   = bool(os.environ.get('TOOL_TOOLFORGE_API_URL'))
    _staging_dev_token = _read_secret('staging-dev-token')
    _staging_dev_login_enabled = bool(
        _on_toolforge
        and _staging_dev_token
        and len(_staging_dev_token) >= _MIN_STAGING_DEV_TOKEN_LEN
        and _is_staging_toolforge_app(app)
    )
    app.config['STAGING_DEV_LOGIN'] = _staging_dev_login_enabled

    if app.debug and _dev_login_user and not _on_toolforge:
        @app.get('/dev-login')
        @limiter.limit('20 per minute')
        def dev_login():
            username = _dev_login_user
            xid = _derive_xid(f'dev:{username}')
            participant = reconcile_participant_login(
                Participant.query.filter_by(mw_username=username).first(),
                mw_user_id=abs(hash(username)) % 10**9,
                mw_username=username,
                new_xid=xid,
                xid_key_version=_XID_HMAC_VERSION,
            )
            if participant.id is None:
                db.session.add(participant)
            _claim_invites_at_login(participant)
            db.session.commit()
            _reset_session()  # one identity per browser session, as at a real login (#354)
            session['username']  = username
            session['xid']       = participant.xid
            session['emailable'] = _is_emailable(username)
            return redirect('/')

    # ── Dev test users (DEV_FAKE_LOGIN=1) ────────────────────────────────────
    # Hardcoded test accounts with negative mw_user_ids so they can never
    # collide with real Wikimedia accounts. Only active for local debug runs;
    # never register this bypass on Toolforge or other non-debug deployments.

    _DEV_TEST_USERS = [
        {'username': 'dev-user-1', 'mw_user_id': -1},
        {'username': 'dev-user-2', 'mw_user_id': -2},
        {'username': 'dev-user-3', 'mw_user_id': -3},
    ]

    _fake_login_requested = os.environ.get('DEV_FAKE_LOGIN', '').strip() == '1'
    _fake_login_enabled = bool(app.debug and _fake_login_requested and not _on_toolforge)
    if _fake_login_requested and not _fake_login_enabled:
        app.logger.warning(
            'DEV_FAKE_LOGIN ignored because fake login is only allowed in local debug mode'
        )
    app.config['DEV_FAKE_LOGIN'] = _fake_login_enabled
    app.config['DEV_TEST_USERS'] = (
        _DEV_TEST_USERS if (_fake_login_enabled or _staging_dev_login_enabled) else []
    )

    if _fake_login_enabled or _staging_dev_login_enabled:
        @app.get('/dev/login/<username>')
        @limiter.limit('30 per minute')
        def dev_fake_login(username):
            user = next((u for u in _DEV_TEST_USERS if u['username'] == username), None)
            if user is None:
                return 'Unknown test user', 404
            if _staging_dev_login_enabled and not _fake_login_enabled:
                supplied = request.args.get('token', '')
                expected = _staging_dev_login_token(username, _staging_dev_token)
                if not hmac.compare_digest(supplied, expected):
                    abort(403)
            xid = _derive_xid(f'dev-fake:{user["mw_user_id"]}:{username}')
            participant = reconcile_participant_login(
                Participant.query.filter_by(mw_user_id=user['mw_user_id']).first(),
                mw_user_id=user['mw_user_id'],
                mw_username=username,
                new_xid=xid,
                xid_key_version=_XID_HMAC_VERSION,
            )
            if participant.id is None:
                db.session.add(participant)
            _claim_invites_at_login(participant)
            db.session.commit()
            _reset_session()  # one identity per browser session, as at a real login (#354)
            session['username']  = username
            session['xid']       = participant.xid
            session['emailable'] = False
            return redirect('/')

    # ── Error-page self-test (staging/local only) ─────────────────────────────
    # The branded 404/403/500 pages exist for the moment a deploy is broken, which
    # is exactly when unit tests are no proof. This is the Sentry /sentry-debug
    # pattern: a deliberately failing endpoint so the real pages can be seen on a
    # real deployment.
    #
    # It covers BOTH ways a status is reached, because they do not travel the same
    # path through Flask:
    #   ?mode=abort  -> abort(code) raises an HTTPException, which api/v1.py's
    #                   generic HTTPException handler can claim before the branded
    #                   per-status handler ever runs;
    #   ?mode=raise  -> an uncaught exception, which is what an actual bug looks
    #                   like and the only way to reach the 500 handler honestly.
    # Testing only the first proves less than it appears to.
    #
    # NOTE: with FLASK_DEBUG=1 a raising route shows Werkzeug's interactive
    # debugger instead of the branded page, so ?mode=raise only demonstrates
    # anything with debug OFF — i.e. on staging, not on a local dev server.
    #
    # Gating reuses the audited STAGING_DEV_LOGIN / DEV_FAKE_LOGIN switches rather
    # than adding a new flag: both are off on the production Toolforge tool, and
    # the route is not registered at all when they are.
    if _fake_login_enabled or _staging_dev_login_enabled:
        @app.get('/dev/error-page-check/<int:code>')
        @login_required
        @admin_required
        @limiter.limit('20 per minute')
        def dev_error_page_check(code: int):
            if code not in {403, 404, 500}:
                abort(400)
            # 500 defaults to a genuine uncaught exception; ?mode=abort forces the
            # HTTPException route for the same status so both can be compared.
            # Raising is only meaningful for 500 — abort(403) already *is* a raised
            # Forbidden, so 403/404 have nothing else to demonstrate.
            if code == 500 and request.args.get('mode') != 'abort':
                raise RuntimeError('deliberate error-page self-test')
            abort(code)

    # ── SPA shell ─────────────────────────────────────────────────────────────
    # Canonical paths (/, /demo, /c/<slug>, /admin/...) are answered by the
    # _serve_canonical_spa_request before-request hook, so they need no view
    # function. This route covers the /app/* mirror the React router also owns.

    @app.get('/app')
    @app.get('/app/<path:spa_path>')
    def spa_shell(spa_path: str = ''):
        """Serve the built React shell; client routing owns the remaining path."""
        return _spa_shell_response()


    # ── OAuth ─────────────────────────────────────────────────────────────────

    @app.get('/login')
    @_unauthenticated_site_limit()
    @limiter.limit('20 per minute')
    def login():
        if not app.config.get('OAUTH_CLIENT_ID'):
            if app.debug and _dev_login_user and not _on_toolforge:
                return redirect(url_for('dev_login'))
            return 'OAuth not configured — set OAUTH_CLIENT_ID, OAUTH_CLIENT_SECRET, OAUTH_REDIRECT_URI', 503

        # Deep links arrive as /login?next=/c/<slug> (SPA client routes are not
        # behind login_required, so the decorator's session['next'] never fires).
        # Store the validated same-origin path for the OAuth callback (#432).
        # Without an access code: the session is stored, and a code is stored
        # nowhere (#663). The holder lands on the code page and types it.
        next_url = request.args.get('next', '').strip()
        if next_url:
            session['next'] = _without_voucher_code(_safe_redirect(next_url, '/'))

        code_verifier  = secrets.token_urlsafe(64)
        code_challenge = base64.urlsafe_b64encode(
            hashlib.sha256(code_verifier.encode()).digest()
        ).rstrip(b'=').decode()

        # Under a new id: a browser still on a retired one could not save the state.
        renew_session_id(session)
        state = secrets.token_urlsafe(32)
        session['oauth_state']         = state
        session['oauth_code_verifier'] = code_verifier

        params = urlencode({
            'response_type':         'code',
            'client_id':             app.config['OAUTH_CLIENT_ID'],
            'redirect_uri':          app.config['OAUTH_REDIRECT_URI'],
            'scope':                 'basic',
            'state':                 state,
            'code_challenge':        code_challenge,
            'code_challenge_method': 'S256',
        })
        return redirect(f'https://meta.wikimedia.org/w/rest.php/oauth2/authorize?{params}')

    @app.get('/oauth-callback')
    @_unauthenticated_site_limit()
    @limiter.limit('30 per minute')
    def oauth_callback():
        # Both sides must be present: a callback with no state, arriving in a session
        # that never started a login, would otherwise compare None with None.
        expected_state = session.pop('oauth_state', None)
        if not expected_state or request.args.get('state') != expected_state:
            session.pop('oauth_code_verifier', None)
            app.logger.warning('OAuth callback: state mismatch (likely duplicate login tab or expired session)')
            # The failure is currently unreported to the user: they are bounced
            # back to /login with no explanation. base.html was the only consumer
            # of get_flashed_messages, so the flash that used to live here reached
            # nobody once the templates went. Surfacing this through the session
            # contract the SPA reads is open work.
            return redirect(url_for('login'))

        code          = request.args.get('code', '')
        code_verifier = session.pop('oauth_code_verifier', '')
        if not code:
            return redirect('/')

        try:
            token_resp = requests.post(
                'https://meta.wikimedia.org/w/rest.php/oauth2/access_token',
                data={
                    'grant_type':    'authorization_code',
                    'code':          code,
                    'redirect_uri':  app.config['OAUTH_REDIRECT_URI'],
                    'client_id':     app.config['OAUTH_CLIENT_ID'],
                    'client_secret': app.config['OAUTH_CLIENT_SECRET'],
                    'code_verifier': code_verifier,
                },
                headers={'User-Agent': _MW_USER_AGENT},
                timeout=10,
            )
            token_resp.raise_for_status()
            access_token = token_resp.json()['access_token']

            profile_resp = requests.get(
                'https://meta.wikimedia.org/w/rest.php/oauth2/resource/profile',
                headers={'Authorization': f'Bearer {access_token}',
                         'User-Agent': _MW_USER_AGENT},
                timeout=10,
            )
            profile_resp.raise_for_status()
            identity = profile_resp.json()
        except Exception as exc:
            app.logger.warning('OAuth callback failed: %s', exc)
            return redirect('/')

        username   = identity.get('username', '').strip()
        mw_user_id = identity.get('sub')
        if not username or not mw_user_id:
            return redirect('/')

        xid = _derive_xid(f'mw:{mw_user_id}')

        participant = reconcile_participant_login(
            Participant.query.filter_by(mw_user_id=mw_user_id).first(),
            mw_user_id=mw_user_id,
            mw_username=username,
            new_xid=xid,
            xid_key_version=_XID_HMAC_VERSION,
        )
        if participant.id is None:
            db.session.add(participant)
        _claim_invites_at_login(participant)
        db.session.commit()

        next_url = session.pop('next', None)
        _reset_session()
        session['username']   = username
        session['xid']        = participant.xid
        session['emailable']  = _is_emailable(username)

        return redirect(_safe_redirect(next_url or '', '/'))

    # Not behind login_required, which checks for a Wikimedia username: a voucher account
    # has none, so its "log out" button used to start a Wikimedia login instead of logging
    # out (#511). Any session that passes the CSRF check is cleared and sent home, or to
    # `next` (a plain path on this site, without a code) when the logout was a step towards
    # a page (#514). That page shows a one-time "You are logged out." note; for a
    # single-consultation (voucher) account it adds how to come back to the account.
    # A stale form (CSRF token from an expired session) is redirected home by the CSRF
    # error handler in api/v1.py, nothing cleared.
    @app.post('/logout')
    def logout():
        next_url = _without_voucher_code(
            _safe_redirect(request.form.get('next', '').strip(), '/'))
        if _signed_in_voucher_account() is not None:
            kind = 'voucher'
        elif 'username' in session:
            kind = 'logged-out'
        else:
            kind = None  # nobody was logged in (a demo guest, an expired session)
        _reset_session()
        if kind is not None:
            _leave_logout_notice(kind)
        return redirect(next_url)

    # ── Health ────────────────────────────────────────────────────────────────

    @app.get('/health')
    @limiter.exempt
    def health():
        result = {'db': 'ok', 'particiapi': 'ok'}

        try:
            with db.engine.connect() as conn:
                conn.execute(_sa_text('SELECT 1'))
        except Exception:
            result['db'] = 'error'

        try:
            base = current_app.config.get('PARTICIAPI_BASE', '')
            requests.get(f'{base}/api/conversations/', timeout=2)
        except Exception:
            result['particiapi'] = 'unreachable'

        result['status'] = 'ok' if all(v == 'ok' for v in result.values()) else 'degraded'
        status_code = 200 if result['status'] == 'ok' else 503
        return jsonify(result), status_code


def __getattr__(name):
    """Keep `from app import app` and Flask CLI discovery without creating a
    second, CLI-enabled application when WSGI imports the factory (#536).
    """
    if name != 'app':
        raise AttributeError(name)
    globals()['app'] = default = create_app()
    return default


# The Toolforge Python webservice loads this file itself, as a module named
# ``uwsgi_file_<path>``, and reads ``app`` from the module's dict. That never calls
# ``__getattr__``, so the web application is created here, as the root wsgi.py does.
if __name__.startswith('uwsgi_file_'):
    app = create_app(web_only=True)

if __name__ == '__main__':
    app = create_app()
    app.run(host='127.0.0.1', debug=app.debug)
