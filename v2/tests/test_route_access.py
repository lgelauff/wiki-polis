"""Who may call which route: one table, checked against the app's url_map (#551).

`ROUTE_ACCESS` gives every ``(method, rule)`` the app registers one access rule, taken
from `docs/route_authorization_matrix.md` and checked against the code. The tests check the following:

* `test_matrix_matches_access_rules` checks the documented method, path and class of
  every route, including the conditionally registered routes.

* `test_every_route_has_an_access_rule` fails when the app registers a route the table
  does not place, or the table names a route the app no longer has, so a new route
  needs an access decision before it ships.
* `test_only_the_listed_api_routes_are_open` fails when a route under ``/api/`` is placed
  as PUBLIC or LOGIN_REQUIRED and is not one of the routes in `OPEN_API_ROUTES`.
* `test_signed_in_routes_are_the_two_known_ones` fixes the SIGNED_IN set at the two routes
  it has today; a new SIGNED_IN route fails until the owner decides.
* `test_restricted_route_answers_each_caller_by_its_rule` calls every restricted route.
  Access-code accounts outside their own consultation get 403 ``logout_required``
  (#514), including the two SIGNED_IN routes. Other callers follow these rules.

  - Public report versions stay unavailable before close (404).
  - Feature preference routes allow a Wikimedia account, practice session or access-code
    account and refuse signed-out callers (401).
  - Admin routes are called on consultation A by eight callers: signed out, practice
    session, logged in without a role, access-code account of B, organizer of B,
    moderator of A, organizer of A, site admin. A refusal must be exactly 401
    ``unauthorized`` or 403 ``forbidden``, as the rule says.
  - The own-account routes (OWN_ACCOUNT) are called like participant routes:
    signed out and practice sessions are refused (401 and 403
    ``forbidden``), and the joined participant is let through on A. That another person's
    settings are never found is in tests/test_reminder_settings.py, and that "check
    again" acts on the caller's own pause only is in tests/test_reminder_mail_check.py.
  - Participant routes are called on gated consultation G (access-code gate) by the
    callers who may not enter it: signed out, practice session, logged in without a
    role, access-code account of B, site admin. The two SIGNED_IN routes are called on
    G by the signed-out caller and access-code account. A refusal must be exactly 401
    ``unauthorized`` or 403 ``access_required``. On public consultation A, one allowed
    caller per rule and a practice session are called.

  A caller the rule lets through is only checked for "not 401 and not 403"; what the
  route does next (404 for a missing row, 409 for a closed phase, 502 without Polis) is
  not checked.

Not covered: the participation, phase and ban parts of the participant guard; an
existing participation on a gated consultation without access, except on the wiki-based
consultation W (see below); gate types other than the access code and wiki-based; object ids from another consultation (every ``<int:...>`` id is 1);
moderators and organizers on participant routes; the dev-only, PUBLIC and
LOGIN_REQUIRED routes (placed, not called); Wikimedia callers on the two SIGNED_IN routes
of G; a new PUBLIC or LOGIN_REQUIRED route outside ``/api/`` (placed, not called); CSRF
and rate limiting (off in the test app).

`test_wiki_based_route_answers_by_the_verdict` calls every PARTICIPANT and READER route
on wiki-based consultation W (#406 part b) as two joined accounts, one canivote finds
eligible and one it does not (a fake canivote; nothing reaches the network): the first is
let through, the second gets exactly 403 ``access_required``.

Write routes validate their body before the access check (the matrix's ordering
caveat), so every write is sent a schema-valid body from `BODIES`.

Answers marked "recorded as answered today; open question (#551)" are what the code
does now, not a decision: a practice session on a public consultation
(`PRACTICE_ON_PUBLIC`), the two SIGNED_IN rows, a site admin on a gated consultation,
and a signed-out visitor of a gated workspace (`OVERRIDES`). The other `OVERRIDES` rows
are decided: a signed-out visitor of a gated consultation's results routes gets
`access_required` (#645), and a site admin reads a consultation's moderation log only with
a role on it, like anyone else (Q83, Q110).
"""

import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from flask import g

from db import (ACCOUNT_KIND_VOUCHER, AdminRole, Conversation, Participant, Participation,
                db)
from tests.conftest import _xid, login

# ── Access rules ──────────────────────────────────────────────────────────────

PUBLIC = 'public'                  # no access decision (bootstrap, OAuth, health, shell)
SITE_ADMIN = 'site admin'          # `_is_global_admin()` only
ORGANIZER = 'organizer'            # organizer of this consultation, or site admin
MODERATOR = 'moderator'            # any role in this consultation, or site admin
ANY_ORGANIZER = 'any organizer'    # organizer of at least one consultation, or site admin
ANY_ROLE = 'any role'              # a role in at least one consultation, or site admin
PARTICIPANT = 'participant'        # signed in, and the consultation's access policy allows
SIGNED_IN = 'signed in'            # signed in; access is reported in the answer, not refused
PUBLISHED_REPORT = 'published report'  # stored versions are public only after close
READER = 'reader'                  # the consultation's access policy; no sign-in needed
LOGIN_REQUIRED = 'login required'  # `@login_required` (non-API)
FEATURE_PREFERENCES = 'feature preferences'  # any account, its own settings only
OWN_ACCOUNT = 'own account'        # signed in with a Wikimedia account; own rows only

_ADMIN = '/api/v1/admin'
_CONV = f'{_ADMIN}/conversations/<int:conversation_id>'
_PART = '/api/v1/conversations/<slug>'
_FS = f'{_PART}/featured-statements/<int:featured_statement_id>'

ROUTE_ACCESS = {
    # Public bootstrap and non-API routes.
    ('GET', '/api/v1/session'): PUBLIC,
    ('GET', '/api/v1/i18n/<locale>'): PUBLIC,
    ('GET', '/api/v1/openapi.json'): PUBLIC,
    ('GET', '/api/v1/conversations'): PUBLIC,
    ('GET', '/health'): PUBLIC,
    ('GET', '/login'): PUBLIC,
    ('GET', '/oauth-callback'): PUBLIC,
    # The code page's read and the access-code entry (#454): public by nature, since
    # the code is what signs the caller in.
    ('GET', f'{_PART}/access-code'): PUBLIC,
    ('POST', f'{_PART}/access-code'): PUBLIC,
    ('GET', '/app'): PUBLIC,
    ('GET', '/app/<path:spa_path>'): PUBLIC,
    ('GET', '/static/<path:filename>'): PUBLIC,
    ('POST', '/logout'): PUBLIC,  # CSRF-protected even for a signed-out caller (#511).

    # Site-wide admin acts.
    ('GET', _ADMIN): SITE_ADMIN,
    ('GET', f'{_ADMIN}/tasks'): SITE_ADMIN,
    ('GET', f'{_ADMIN}/home'): ANY_ROLE,
    ('GET', f'{_ADMIN}/eligibility-policies'): ANY_ORGANIZER,
    ('POST', f'{_ADMIN}/conversations'): SITE_ADMIN,
    ('GET', f'{_ADMIN}/labels'): SITE_ADMIN,
    ('POST', f'{_ADMIN}/labels'): SITE_ADMIN,
    ('PUT', f'{_ADMIN}/labels/<int:label_id>'): SITE_ADMIN,
    ('DELETE', f'{_ADMIN}/labels/<int:label_id>'): SITE_ADMIN,
    ('PUT', f'{_CONV}/labels'): SITE_ADMIN,
    ('PUT', f'{_CONV}/listing'): SITE_ADMIN,
    ('POST', f'{_ADMIN}/global-admin-grants'): SITE_ADMIN,
    ('PUT', f'{_ADMIN}/global-admins/<int:participant_id>'): SITE_ADMIN,
    ('GET', f'{_ADMIN}/reminder-test'): SITE_ADMIN,
    ('POST', f'{_ADMIN}/reminder-test-sends'): SITE_ADMIN,

    # Consultation-scoped admin acts.
    ('GET', _CONV): MODERATOR,
    ('GET', f'{_CONV}/activity'): ORGANIZER,
    ('GET', f'{_CONV}/audit'): ORGANIZER,
    ('DELETE', _CONV): SITE_ADMIN,
    ('GET', f'{_CONV}/termination'): SITE_ADMIN,
    ('PUT', f'{_CONV}/pause'): SITE_ADMIN,
    ('PUT', f'{_CONV}/archive'): SITE_ADMIN,
    ('PUT', f'{_CONV}/phases'): SITE_ADMIN,
    ('POST', f'{_CONV}/publication'): ORGANIZER,
    ('POST', f'{_CONV}/participation-end'): ORGANIZER,
    ('GET', f'{_CONV}/report-preview'): ORGANIZER,
    # Regenerating the published report (#759).
    ('POST', f'{_PART}/results/regeneration'): SITE_ADMIN,
    ('POST', f'{_PART}/results/versions/<int:version_id>/withdrawal'): SITE_ADMIN,
    ('GET', f'{_CONV}/reminder-dry-run'): SITE_ADMIN,
    ('POST', f'{_CONV}/reminder-dry-runs'): SITE_ADMIN,
    ('POST', f'{_CONV}/reminder-staff-sends'): SITE_ADMIN,
    ('GET', f'{_CONV}/participant-reminders'): SITE_ADMIN,
    ('POST', f'{_CONV}/participant-reminders'): SITE_ADMIN,
    ('POST', f'{_CONV}/participant-reminders/<int:reminder_id>/runs'): SITE_ADMIN,
    ('GET', f'{_CONV}/updates-download'): SITE_ADMIN,
    ('POST', f'{_CONV}/updates-downloads'): SITE_ADMIN,
    ('PUT', f'{_CONV}/roles/<int:participant_id>'): SITE_ADMIN,
    ('PUT', f'{_CONV}/schedule'): ORGANIZER,
    ('PUT', f'{_CONV}/phase'): ORGANIZER,
    ('PUT', f'{_CONV}/recommendation-tier'): ORGANIZER,
    ('PUT', f'{_CONV}/reminder-channels'): ORGANIZER,
    ('PUT', f'{_CONV}/new-statements'): ORGANIZER,
    ('PUT', f'{_CONV}/beta-features/<feature>'): ORGANIZER,
    ('PUT', f'{_CONV}/settings'): ORGANIZER,
    ('PUT', f'{_CONV}/statement-moderation-policy'): ORGANIZER,
    ('PUT', f'{_CONV}/invitations'): ORGANIZER,
    ('DELETE', f'{_CONV}/invitations/<int:invite_id>'): ORGANIZER,
    ('POST', f'{_CONV}/access-code-batches'): ORGANIZER,
    ('POST', f'{_CONV}/access-code-imports'): ORGANIZER,
    ('POST', f'{_CONV}/access-code-batches/<int:batch_id>/withdrawal'): ORGANIZER,
    ('POST', f'{_CONV}/access-code-withdrawals'): ORGANIZER,
    ('POST', f'{_CONV}/participants/<int:participant_id>/access-withdrawal'): ORGANIZER,
    ('POST', f'{_CONV}/phase6-initialization'): ORGANIZER,
    ('GET', f'{_CONV}/configuration'): ORGANIZER,
    ('GET', f'{_CONV}/settings'): MODERATOR,
    ('GET', f'{_CONV}/roles'): MODERATOR,
    ('GET', f'{_CONV}/participants'): MODERATOR,
    ('PUT', f'{_CONV}/participants/<int:participant_id>/access'): MODERATOR,
    ('GET', f'{_CONV}/invitations'): MODERATOR,
    ('GET', f'{_CONV}/access-code-batches'): MODERATOR,
    ('GET', f'{_CONV}/statements'): MODERATOR,
    ('POST', f'{_CONV}/statements'): MODERATOR,
    ('PUT', f'{_CONV}/statements/<int:statement_id>/moderation'): MODERATOR,
    ('PUT', f'{_CONV}/statements/<int:statement_id>/meta'): MODERATOR,
    ('PUT', f'{_CONV}/statements/<int:statement_id>/text'): ORGANIZER,
    ('POST', f'{_CONV}/statement-imports'): MODERATOR,
    ('GET', f'{_CONV}/featured-statements'): MODERATOR,
    ('PUT', f'{_CONV}/featured-statements/<int:statement_id>'): MODERATOR,
    ('DELETE', f'{_CONV}/featured-selections/<int:featured_id>'): MODERATOR,
    ('PUT', f'{_CONV}/featured-selections/<int:featured_id>/text'): ORGANIZER,
    ('PUT', f'{_CONV}/featured-arguments/<int:argument_id>'): MODERATOR,
    ('POST', f'{_CONV}/featured-selections/<int:featured_id>/reasons'): ORGANIZER,
    ('DELETE', f'{_CONV}/featured-arguments/<int:argument_id>'): MODERATOR,
    ('GET', f'{_CONV}/flags'): MODERATOR,
    ('PUT', f'{_CONV}/flags/<int:flag_id>/resolution'): MODERATOR,

    ('GET', '/api/v1/feature-preferences'): FEATURE_PREFERENCES,
    ('PUT', '/api/v1/feature-preferences'): FEATURE_PREFERENCES,

    # A person's own reminder settings (#576 part b): no consultation access rule, since
    # the routes only ever find the caller's own participations (tests/test_reminder_settings.py).
    ('POST', '/api/v1/consultation-requests'): OWN_ACCOUNT,
    ('PUT', f'{_ADMIN}/consultation-requests/<int:request_id>'): SITE_ADMIN,
    ('GET', '/api/v1/contributions'): OWN_ACCOUNT,
    ('GET', '/api/v1/contributions/<slug>/recognition'): OWN_ACCOUNT,
    ('PUT', '/api/v1/contributions/<slug>/recognition'): OWN_ACCOUNT,
    ('GET', '/api/v1/recognition'): PUBLIC,
    ('GET', '/api/v1/reminder-settings'): OWN_ACCOUNT,
    ('PUT', '/api/v1/reminder-settings/<slug>'): OWN_ACCOUNT,
    # "Check again" for the caller's own paused wiki-mail (#580): no id in the URL or body.
    ('POST', '/api/v1/reminder-mail-check'): OWN_ACCOUNT,

    # Participant API.
    ('GET', f'{_PART}/about'): READER,
    ('GET', f'{_PART}/results/versions/<int:version_id>'): PUBLISHED_REPORT,
    ('GET', f'{_PART}/results/versions/<int:version_id>/pdf'): PUBLISHED_REPORT,
    # The three results routes, before close (every consultation here is open): the
    # access policy and participation (#645). After close the report and the redacted
    # log are public; that half is in tests/test_results_access.py.
    ('GET', f'{_PART}/moderation-log'): PARTICIPANT,
    ('GET', f'{_PART}/results'): PARTICIPANT,
    ('GET', f'{_PART}/intermediate-results'): PARTICIPANT,
    # These two rows: recorded as answered today; open question (#551). The code refuses
    # no signed-in caller with 401 or 403, also on a gated consultation:
    # participation-entry answers the invite_denied state with the consultation's id, slug
    # and title; pseudonym-suggestions answers 409 unless the caller can join. Whether that
    # title may be shown is the owner's call.
    ('GET', f'{_PART}/participation-entry'): SIGNED_IN,
    ('GET', f'{_PART}/pseudonym-suggestions'): SIGNED_IN,
    ('GET', f'{_PART}/workspace'): PARTICIPANT,
    ('GET', f'{_PART}/outputs/<output_key>'): PARTICIPANT,
    ('POST', f'{_PART}/participation'): PARTICIPANT,
    ('POST', f'{_PART}/practice-consent'): PARTICIPANT,
    ('POST', f'{_PART}/flags'): PARTICIPANT,
    ('GET', f'{_PART}/identity-reveal'): PARTICIPANT,
    ('POST', f'{_PART}/identity-reveal'): PARTICIPANT,
    ('GET', f'{_PART}/explore'): PARTICIPANT,
    ('POST', f'{_PART}/explore/packs'): PARTICIPANT,
    ('PUT', f'{_PART}/statements/<int:statement_id>/vote'): PARTICIPANT,
    ('POST', f'{_PART}/statements'): PARTICIPANT,
    ('POST', f'{_PART}/statement-checks/<criterion>'): PARTICIPANT,
    ('GET', f'{_PART}/arguments'): PARTICIPANT,
    ('GET', f'{_PART}/reasons'): PARTICIPANT,
    ('PUT', f'{_PART}/reasons/<int:reason_id>'): PARTICIPANT,
    ('PUT', f'{_FS}/reasons-done'): PARTICIPANT,
    ('POST', f'{_FS}/arguments'): PARTICIPANT,
    ('PUT', f'{_FS}/contributions/<side>/skip'): PARTICIPANT,
    ('PUT', f'{_PART}/arguments/<int:argument_id>/priority'): PARTICIPANT,
    ('GET', f'{_PART}/informed-voting'): PARTICIPANT,
    ('PUT', f'{_FS}/informed-vote'): PARTICIPANT,
}

# The reads a participant who joined and lost access still gets (#405 part c): each passes
# ``allow_access_lost_read`` in app.py. Every other participant route, including any GET
# added later, refuses them with access_required until it is listed here on purpose.
ACCESS_LOST_READS = frozenset({
    ('GET', f'{_PART}/about'),
    ('GET', f'{_PART}/moderation-log'),
    ('GET', f'{_PART}/results'),
    ('GET', f'{_PART}/intermediate-results'),
    ('GET', f'{_PART}/workspace'),
    ('GET', f'{_PART}/outputs/<output_key>'),
    ('GET', f'{_PART}/identity-reveal'),
    ('GET', f'{_PART}/explore'),
    ('POST', f'{_PART}/explore/packs'),  # A read. POST records the first opening.
    ('GET', f'{_PART}/arguments'),
    ('GET', f'{_PART}/reasons'),
    ('GET', f'{_PART}/informed-voting'),
})

# Registered only in a debug or staging deployment, never in the test app; the table
# still places them so a deployment that registers them is covered by the same check.
CONDITIONAL_ROUTES = {
    ('GET', '/dev-login'): PUBLIC,
    ('GET', '/dev/login/<username>'): PUBLIC,
    ('GET', '/dev/error-page-check/<int:code>'): SITE_ADMIN,
}

# A schema-valid body for every write, so the access check is what answers.
BODIES = {
    ('PUT', '/api/v1/contributions/<slug>/recognition'): {'action': 'revoke', 'selectionId': 1},
    ('POST', '/api/v1/consultation-requests'): {'title': 'Town', 'purpose': 'Discuss local changes'},
    ('PUT', f'{_ADMIN}/consultation-requests/<int:request_id>'): {'action': 'decline', 'reason': ''},
    ('POST', f'{_ADMIN}/conversations'): {
        'slug': 'new-conv', 'title': 'New', 'introMarkdown': '', 'outroMarkdown': '',
        'homeWiki': 'metawiki', 'homeLanguage': 'en',
        'accessPolicy': 'public', 'phaseRoute': 'default_7', 'eligibilityEventId': '',
        'eligibilityLabel': '', 'polisId': None,
    },
    ('POST', f'{_ADMIN}/labels'): {'name': 'Pilot', 'kind': 'shared', 'colour': 'blue'},
    ('PUT', f'{_ADMIN}/labels/<int:label_id>'): {'name': 'Review', 'kind': 'site_admin', 'colour': 'green'},
    ('PUT', f'{_CONV}/listing'): {'listing': 'following'},
    ('PUT', f'{_CONV}/labels'): {'labelIds': [], 'expectedLabelIds': []},
    ('POST', f'{_ADMIN}/global-admin-grants'): {'username': 'someone'},
    ('PUT', f'{_ADMIN}/global-admins/<int:participant_id>'): {'granted': False},
    ('POST', f'{_ADMIN}/reminder-test-sends'): {
        'wiki': 'metawiki', 'channel': 'email', 'recipient': 'someone'},
    ('POST', f'{_CONV}/reminder-dry-runs'): {'reminderType': 'phase_opened'},
    ('POST', f'{_CONV}/reminder-staff-sends'): {
        'reminderType': 'phase_opened', 'confirmedCounts': {'email': 0, 'talk': 0}},
    ('POST', f'{_CONV}/participant-reminders'): {
        'reminderType': 'phase_opened', 'sendDay': '2999-01-01'},
    ('POST', f'{_CONV}/updates-downloads'): {'file': 'csv'},
    ('PUT', f'{_CONV}/participants/<int:participant_id>/access'): {'banned': False},
    ('PUT', f'{_CONV}/flags/<int:flag_id>/resolution'): {'resolved': True},
    ('PUT', f'{_CONV}/invitations'): {'usernames': ['someone']},
    ('POST', f'{_CONV}/access-code-batches'): {'label': 'Batch', 'count': 1},
    ('POST', f'{_CONV}/access-code-imports'): {'label': 'Batch', 'codes': ['K7Q2M9X4TBCD']},
    ('POST', f'{_CONV}/access-code-withdrawals'): {'code': 'K7Q2M9X4TBCD'},
    ('PUT', f'{_CONV}/roles/<int:participant_id>'): {'roles': []},
    ('PUT', f'{_CONV}/settings'): {
        'title': 'A', 'introMarkdown': '', 'outroMarkdown': '', 'accessPolicy': 'public',
        'gated': False, 'gatingType': None, 'announce': False, 'information': False,
        'resultsShared': False, 'showUsernames': False, 'accessRequestText': None,
        'eligibilityEventId': '', 'eligibilityLabel': '', 'recommendationTier': 'simple',
    },
    ('PUT', f'{_CONV}/recommendation-tier'): {'tier': 'simple'},
    ('PUT', f'{_CONV}/reminder-channels'): {'channels': 'both'},
    ('PUT', f'{_CONV}/new-statements'): {'closed': True},
    ('POST', f'{_CONV}/statements'): {'text': 'A seed.', 'derivedFromId': None},
    ('PUT', f'{_CONV}/statement-moderation-policy'): {'mode': 'moderate'},
    ('PUT', f'{_CONV}/statements/<int:statement_id>/meta'): {'meta': False},
    ('PUT', f'{_CONV}/statements/<int:statement_id>/text'): {'text': 'A corrected text.'},
    ('PUT', f'{_CONV}/statements/<int:statement_id>/moderation'): {'status': 'approved'},
    ('POST', f'{_CONV}/statement-imports'): {'statements': ['A seed.']},
    ('PUT', f'{_CONV}/featured-statements/<int:statement_id>'): {'source': 'manual'},
    ('PUT', f'{_CONV}/featured-arguments/<int:argument_id>'): {'hidden': False},
    ('POST', f'{_CONV}/featured-selections/<int:featured_id>/reasons'): {'side': 'pro', 'body': 'Because.'},
    ('PUT', f'{_CONV}/beta-features/<feature>'): {'enabled': True},
    ('PUT', f'{_CONV}/featured-selections/<int:featured_id>/text'): {'text': 'A corrected text.'},
    ('PUT', f'{_CONV}/phase'): {'confirmedPreconditionIds': []},
    ('PUT', f'{_CONV}/phases'): {'activeKeys': ['explore']},
    ('PUT', f'{_CONV}/pause'): {'paused': False},
    ('PUT', f'{_CONV}/archive'): {'archived': False},
    ('PUT', f'{_CONV}/schedule'): {'scheduledAt': None, 'frozen': False},
    ('POST', f'{_CONV}/publication'): {'confirmedPreconditionIds': []},
    ('POST', f'{_CONV}/participation-end'): {'phaseRoute': 'short_results'},
    ('POST', f'{_PART}/identity-reveal'): {'confirm': True},
    ('PUT', '/api/v1/feature-preferences'): {'feature': 'writingTips', 'enabled': False},
    ('PUT', '/api/v1/reminder-settings/<slug>'): {'settings': {
        channel: {'phase_opened': False, 'phase_closing': False, 'results': False,
                  'unanswered': False}
        for channel in ('email', 'talk')}},
    ('POST', f'{_PART}/participation'): {'pseudonym': 'blue-fox', 'consent': True},
    ('POST', f'{_PART}/practice-consent'): {'consent': True},
    ('PUT', f'{_FS}/informed-vote'): {'choice': 'agree'},
    ('POST', f'{_FS}/arguments'): {'side': 'pro', 'body': 'Because.'},
    ('PUT', f'{_PART}/arguments/<int:argument_id>/priority'): {'selected': True},
    ('PUT', f'{_PART}/reasons/<int:reason_id>'): {'selected': True},
    ('POST', f'{_PART}/flags'): {'contentType': 'statement', 'targetId': 1, 'category': 'other'},
    ('PUT', f'{_PART}/statements/<int:statement_id>/vote'): {'choice': 'agree'},
    ('POST', f'{_PART}/statements'): {'text': 'A statement.'},
    ('POST', f'{_PART}/explore/packs'): {'number': 1, 'compare': False},
    ('POST', f'{_PART}/statement-checks/<criterion>'): {'text': 'A statement.'},
}
# Writes that take no body.
NO_BODY = {
    ('POST', f'{_CONV}/phase6-initialization'),
    ('POST', f'{_CONV}/participant-reminders/<int:reminder_id>/runs'),
    ('PUT', f'{_FS}/contributions/<side>/skip'),
    ('PUT', f'{_FS}/reasons-done'),
    ('POST', f'{_CONV}/access-code-batches/<int:batch_id>/withdrawal'),
    ('POST', f'{_CONV}/participants/<int:participant_id>/access-withdrawal'),
    ('POST', '/api/v1/reminder-mail-check'),
    ('POST', f'{_PART}/results/regeneration'),
    ('POST', f'{_PART}/results/versions/<int:version_id>/withdrawal'),
}
HEADERS = {('POST', f'{_PART}/statements'): {'Idempotency-Key': 'route-access-0001'}}

# ── Callers ───────────────────────────────────────────────────────────────────

SIGNED_OUT = 'signed out'
PRACTICE = 'practice session'
NO_ROLE = 'logged in, no role'
CODE_OTHER = 'access-code account of another consultation'
ORGANIZER_OTHER = 'organizer of another consultation'
AS_MODERATOR = 'moderator'
AS_ORGANIZER = 'organizer'
AS_SITE_ADMIN = 'site admin'
JOINED = 'joined participant'

ALLOW = 'allow'
UNAUTHORIZED = (401, 'unauthorized')
FORBIDDEN = (403, 'forbidden')
ACCESS_REQUIRED = (403, 'access_required')
LOGOUT_REQUIRED = (403, 'logout_required')

# Admin routes are called on consultation A, where the moderator and organizer hold
# their role; `ORGANIZER_OTHER` organizes consultation B and `CODE_OTHER` belongs to B.
_ADMIN_EXPECTED = {
    SITE_ADMIN: {AS_MODERATOR: FORBIDDEN, AS_ORGANIZER: FORBIDDEN, ORGANIZER_OTHER: FORBIDDEN},
    ORGANIZER: {AS_MODERATOR: FORBIDDEN, AS_ORGANIZER: ALLOW, ORGANIZER_OTHER: FORBIDDEN},
    MODERATOR: {AS_MODERATOR: ALLOW, AS_ORGANIZER: ALLOW, ORGANIZER_OTHER: FORBIDDEN},
    ANY_ORGANIZER: {AS_MODERATOR: FORBIDDEN, AS_ORGANIZER: ALLOW, ORGANIZER_OTHER: ALLOW},
    ANY_ROLE: {AS_MODERATOR: ALLOW, AS_ORGANIZER: ALLOW, ORGANIZER_OTHER: ALLOW},
}

# Participant routes are refused on a gated consultation G that no caller has access
# to, and let through on public consultation A, which the joined participant has joined.
# The site admin's ACCESS_REQUIRED on G (a role grants no participant access): recorded
# as answered today; open question (#551).
_PARTICIPANT_REFUSED = {
    PARTICIPANT: {SIGNED_OUT: UNAUTHORIZED, PRACTICE: ACCESS_REQUIRED, NO_ROLE: ACCESS_REQUIRED,
                  CODE_OTHER: LOGOUT_REQUIRED, AS_SITE_ADMIN: ACCESS_REQUIRED},
    SIGNED_IN: {SIGNED_OUT: UNAUTHORIZED, CODE_OTHER: LOGOUT_REQUIRED},
    READER: {SIGNED_OUT: ACCESS_REQUIRED, PRACTICE: ACCESS_REQUIRED, NO_ROLE: ACCESS_REQUIRED,
             CODE_OTHER: LOGOUT_REQUIRED, AS_SITE_ADMIN: ACCESS_REQUIRED},
    # An access-code or practice account gets no reminders, so it has no settings.
    OWN_ACCOUNT: {SIGNED_OUT: UNAUTHORIZED, PRACTICE: FORBIDDEN, CODE_OTHER: LOGOUT_REQUIRED},
}
_PARTICIPANT_ALLOWED = {PARTICIPANT: JOINED, SIGNED_IN: NO_ROLE, READER: SIGNED_OUT,
                        OWN_ACCOUNT: JOINED}

# A practice session on public consultation A: recorded as answered today; open
# question (#551). The session is bound to its practice consultation (`access-demo-scope`).
PRACTICE_ON_PUBLIC = {PARTICIPANT: ACCESS_REQUIRED, SIGNED_IN: ALLOW, READER: ACCESS_REQUIRED,
                      OWN_ACCOUNT: FORBIDDEN}

# Where today's answer differs from the route's rule, per (caller, consultation slug).
OVERRIDES = {
    ('GET', f'{_PART}/workspace'): {
        # The workspace decides access before sign-in: a signed-out visitor of a gated
        # consultation gets the join flow (`access_required`), not the login. Recorded
        # as answered today; open question (#551).
        (SIGNED_OUT, 'conv-g'): ACCESS_REQUIRED,
        # It ends a practice session that opens a real consultation (#293), and the
        # visitor is then signed out.
        (PRACTICE, 'conv-a'): UNAUTHORIZED,
    },
    # The results routes decide access before sign-in too (#645), so a signed-out visitor
    # of a gated consultation gets `access_required`, not the login.
    ('GET', f'{_PART}/results'): {(SIGNED_OUT, 'conv-g'): ACCESS_REQUIRED},
    ('GET', f'{_PART}/intermediate-results'): {(SIGNED_OUT, 'conv-g'): ACCESS_REQUIRED},
    # Staff of a consultation read its log before close without joining, whatever its
    # access policy (owner Q83); a site admin without a role on it is not staff (Q110)
    # and follows the participant rule.
    ('GET', f'{_PART}/moderation-log'): {(SIGNED_OUT, 'conv-g'): ACCESS_REQUIRED},
}


def _registered_routes(app):
    return {
        (method, rule.rule)
        for rule in app.url_map.iter_rules()
        for method in rule.methods - {'HEAD', 'OPTIONS'}
    }


def _restricted(rule):
    return rule not in (PUBLIC, LOGIN_REQUIRED)


RESTRICTED = sorted(key for key, rule in ROUTE_ACCESS.items() if _restricted(rule))


def test_matrix_matches_access_rules():
    """Each route must have one row, with the same access class as the executable table."""
    matrix = Path(__file__).resolve().parents[1] / 'docs' / 'route_authorization_matrix.md'
    documented = {}
    for number, line in enumerate(matrix.read_text(encoding='utf-8').splitlines(), start=1):
        if not line.lstrip().startswith('|'):
            continue
        _, path, *columns = (cell.strip() for cell in line.split('|'))
        if not path.strip('`').startswith('/'):
            continue
        method, access, *_ = columns
        key = (method, path.strip('`'))
        assert key not in documented, f'{matrix.name}:{number}: duplicate row for {key}'
        documented[key] = access

    assert documented == {**ROUTE_ACCESS, **CONDITIONAL_ROUTES}


def test_every_route_has_an_access_rule(app):
    registered = _registered_routes(app)
    unplaced = sorted(registered - ROUTE_ACCESS.keys() - CONDITIONAL_ROUTES.keys())
    stale = sorted(ROUTE_ACCESS.keys() - registered)
    assert not unplaced, (
        'Routes with no access rule in ROUTE_ACCESS (decide who may call them, then add '
        'them here and to docs/route_authorization_matrix.md): '
        + ', '.join(f'{m} {r}' for m, r in unplaced))
    assert not stale, 'ROUTE_ACCESS names routes the app no longer has: ' + ', '.join(
        f'{m} {r}' for m, r in stale)
    missing_bodies = sorted(
        key for key in RESTRICTED
        if key[0] in ('POST', 'PUT') and key not in BODIES and key not in NO_BODY)
    assert not missing_bodies, f'Writes without a schema-valid body in BODIES: {missing_bodies}'


# The only API routes without an access decision. Listed one by one, not by prefix, so a
# new route under /api/ fails the check however the rest of its path is spelled.
OPEN_API_ROUTES = {
    ('GET', '/api/v1/recognition'),  # Requires the author-issued 192-bit link capability.
    ('GET', '/api/v1/session'),
    ('GET', '/api/v1/i18n/<locale>'),
    ('GET', '/api/v1/openapi.json'),
    ('GET', '/api/v1/conversations'),
    ('GET', '/api/v1/conversations/<slug>/access-code'),
    ('POST', '/api/v1/conversations/<slug>/access-code'),
}


def test_only_the_listed_api_routes_are_open():
    """An API route gets a real access rule unless it is one of the listed open ones."""
    # A conditional row is never called, so an API route may not hide there.
    conditional_api = sorted(key for key in CONDITIONAL_ROUTES if key[1].startswith('/api/'))
    assert not conditional_api, f'API routes belong in ROUTE_ACCESS: {conditional_api}'
    open_routes = {
        (m, r) for (m, r), rule in {**ROUTE_ACCESS, **CONDITIONAL_ROUTES}.items()
        if r.startswith('/api/') and not _restricted(rule)}
    assert open_routes == OPEN_API_ROUTES, (
        f'Open but not listed: {sorted(open_routes - OPEN_API_ROUTES)}; '
        f'listed but not open: {sorted(OPEN_API_ROUTES - open_routes)}')


def test_signed_in_routes_are_the_two_known_ones():
    """SIGNED_IN is a recorded open question (#551): a new route must not join it quietly."""
    signed_in = sorted(
        key for key, rule in {**ROUTE_ACCESS, **CONDITIONAL_ROUTES}.items() if rule == SIGNED_IN)
    assert signed_in == sorted([
        ('GET', f'{_PART}/participation-entry'),
        ('GET', f'{_PART}/pseudonym-suggestions'),
    ]), f'The SIGNED_IN set changed: {signed_in}'


@pytest.fixture
def world(app):
    """Consultations A (public), B (public, has its own code account and organizer),
    G (gated by access code) and P (practice), and one caller of each kind."""
    app.config['PROPAGATE_EXCEPTIONS'] = False  # a crash past the guard is a 500, not a raise
    app.config['PARTICIAPI_BASE'] = 'http://127.0.0.1:9'  # nothing listens; fail fast
    conv_a = Conversation(slug='conv-a', polis_id='aaaa111111', title='A', active=True,
                          access_policy='public')
    conv_b = Conversation(slug='conv-b', polis_id='bbbb111111', title='B', active=True,
                          access_policy='public')
    conv_g = Conversation(slug='conv-g', polis_id='gggg111111', title='G', active=True,
                          access_policy='public', gated=True, gating_type='voucher')
    practice = Conversation(slug='practice', polis_id='pppp111111', title='P', active=True,
                            access_policy='demo')
    db.session.add_all([conv_a, conv_b, conv_g, practice])
    db.session.commit()

    def person(username, uid, **kwargs):
        p = Participant(mw_user_id=uid, mw_username=username, xid=_xid(uid), **kwargs)
        db.session.add(p)
        return p

    no_role = person('no-role', 101)
    moderator = person('moderator-a', 102)
    organizer = person('organizer-a', 103)
    organizer_b = person('organizer-b', 104)
    site_admin = person('site-admin', 105, is_global_admin=True)
    joined = person('joined-a', 106)
    code_b = Participant(account_kind=ACCOUNT_KIND_VOUCHER, conversation_id=conv_b.id,
                         xid='c' * 64)
    demo_guest = Participant(mw_user_id=-1_000_000_551, mw_username='Demo-guest-551',
                             xid='d' * 64, is_demo=True)
    db.session.add_all([code_b, demo_guest])
    db.session.commit()
    db.session.add_all([
        AdminRole(participant_id=moderator.id, conversation_id=conv_a.id, role='moderator'),
        AdminRole(participant_id=organizer.id, conversation_id=conv_a.id, role='organizer'),
        AdminRole(participant_id=organizer_b.id, conversation_id=conv_b.id, role='organizer'),
        Participation(participant_id=joined.id, conversation_id=conv_a.id,
                      pseudonym='joined-one'),
        Participation(participant_id=demo_guest.id, conversation_id=practice.id,
                      pseudonym='demo-one'),
    ])
    db.session.commit()
    usernames = {NO_ROLE: 'no-role', AS_MODERATOR: 'moderator-a', AS_ORGANIZER: 'organizer-a',
                 ORGANIZER_OTHER: 'organizer-b', AS_SITE_ADMIN: 'site-admin',
                 JOINED: 'joined-a'}
    return {'a': conv_a, 'g': conv_g, 'practice': practice, 'usernames': usernames,
            'code_b': code_b, 'demo_guest': demo_guest}


def _sign_in(client, world, caller):
    with client.session_transaction() as sess:
        sess.clear()
    g.pop('participant', None)  # the test's app context outlives one request
    if caller == SIGNED_OUT:
        return
    if caller in world['usernames']:
        login(client, world['usernames'][caller])
        return
    with client.session_transaction() as sess:
        if caller == CODE_OTHER:
            sess['xid'] = world['code_b'].xid
            sess['emailable'] = False
        elif caller == PRACTICE:
            sess['xid'] = world['demo_guest'].xid
            sess['demo_conversation_id'] = world['practice'].id
        else:
            raise AssertionError(caller)


def _path(rule, conversation):
    path = (rule.replace('<int:conversation_id>', str(conversation.id))
            .replace('<slug>', conversation.slug))
    path = re.sub(r'<int:[a-z_]+>', '1', path)
    return (path.replace('<side>', 'pro').replace('<output_key>', 'summary')
            .replace('<criterion>', 'question').replace('<feature>', 'arguments'))


def _call(client, world, caller, key, conversation, *, signed_in=False):
    if not signed_in:
        _sign_in(client, world, caller)
    method, rule = key
    response = client.open(_path(rule, conversation), method=method, json=BODIES.get(key),
                           headers=HEADERS.get(key, {}))
    body = response.get_json(silent=True) or {}
    return response.status_code, (body.get('error') or {}).get('code')


def _expectations(key, world):
    """(caller, consultation, expected) for every call this route gets."""
    rule = ROUTE_ACCESS[key]
    calls = []
    if rule == PUBLISHED_REPORT:
        # All consultations in this fixture are open. Published reads are exercised
        # with real versions in test_published_report_stored.py.
        return [(caller, world['a'], LOGOUT_REQUIRED if caller == CODE_OTHER else (404, 'not_found'))
                for caller in (SIGNED_OUT, PRACTICE, NO_ROLE, CODE_OTHER, JOINED, AS_MODERATOR,
                               AS_ORGANIZER, ORGANIZER_OTHER, AS_SITE_ADMIN)]
    if rule == FEATURE_PREFERENCES:
        return [(caller, world['a'], UNAUTHORIZED if caller == SIGNED_OUT else ALLOW)
                for caller in (SIGNED_OUT, PRACTICE, NO_ROLE, CODE_OTHER)]
    # A site-admin act on a participant-facing path (#759, report regeneration) is
    # called as the admin routes are.
    if key[1].startswith(_ADMIN) or rule == SITE_ADMIN:
        for caller in (SIGNED_OUT, PRACTICE, NO_ROLE, CODE_OTHER, ORGANIZER_OTHER,
                       AS_MODERATOR, AS_ORGANIZER, AS_SITE_ADMIN):
            expected = {SIGNED_OUT: UNAUTHORIZED, PRACTICE: UNAUTHORIZED,
                        NO_ROLE: FORBIDDEN, CODE_OTHER: LOGOUT_REQUIRED,
                        AS_SITE_ADMIN: ALLOW, **_ADMIN_EXPECTED[rule]}[caller]
            calls.append((caller, world['a'], expected))
    else:
        for caller, expected in _PARTICIPANT_REFUSED[rule].items():
            calls.append((caller, world['g'], expected))
        calls.append((_PARTICIPANT_ALLOWED[rule], world['a'], ALLOW))
        calls.append((PRACTICE, world['a'], PRACTICE_ON_PUBLIC[rule]))
    overrides = OVERRIDES.get(key, {})
    return [(caller, conv, overrides.get((caller, conv.slug), expected))
            for caller, conv, expected in calls]


@pytest.mark.parametrize('key', RESTRICTED, ids=[f'{m} {r}' for m, r in RESTRICTED])
def test_restricted_route_answers_each_caller_by_its_rule(app, client, world, key):
    wrong = []
    for caller, conversation, expected in _expectations(key, world):
        got = _call(client, world, caller, key, conversation)
        if expected == ALLOW:
            if got[0] in (401, 403):
                wrong.append(f'{caller} on {conversation.slug}: refused {got}, rule lets it through')
        elif got != expected:
            wrong.append(f'{caller} on {conversation.slug}: got {got}, expected {expected}')
    assert not wrong, f'{key[0]} {key[1]} ({ROUTE_ACCESS[key]}):\n  ' + '\n  '.join(wrong)


# ── Wiki-based consultation W (#406 part b) ─────────────────────────────────────

WIKI_ELIGIBLE = 'joined, eligible'
WIKI_INELIGIBLE = 'joined, not eligible'
WIKI_ROUTES = sorted(key for key, rule in ROUTE_ACCESS.items() if rule in (PARTICIPANT, READER))


@pytest.fixture
def wiki_world(app):
    app.config['PROPAGATE_EXCEPTIONS'] = False
    app.config['PARTICIAPI_BASE'] = 'http://127.0.0.1:9'  # nothing listens; fail fast
    app.config['ACCOUNT_ELIGIBILITY_URL'] = 'https://canivote.example'
    conv_w = Conversation(slug='conv-w', polis_id='wwww111111', title='W', active=True,
                          access_policy='invite_only', gated=True, gating_type='wiki_based',
                          eligibility_event_id='nlwiki-stemprocedure')
    db.session.add(conv_w)
    db.session.commit()
    people = {}
    for caller, username, uid in ((WIKI_ELIGIBLE, 'wiki-yes', 201),
                                  (WIKI_INELIGIBLE, 'wiki-no', 202)):
        person = Participant(mw_user_id=uid, mw_username=username, xid=_xid(uid))
        db.session.add(person)
        db.session.commit()
        db.session.add(Participation(participant_id=person.id, conversation_id=conv_w.id,
                                     pseudonym=f'{username}-one'))
        people[caller] = username
    db.session.commit()
    return {'w': conv_w, 'usernames': people}


def _fake_canivote(url, params=None, headers=None, timeout=None):
    resp = MagicMock()
    resp.status_code = 200
    resp.headers = {}
    verdict = 'eligible' if params['user'] == 'wiki-yes' else 'not_eligible'
    resp.json.return_value = {'verdict': verdict, 'criteria': []}
    return resp


def test_every_access_lost_read_is_a_participant_route():
    # A misspelled entry would silently stop covering its route.
    assert ACCESS_LOST_READS <= set(WIKI_ROUTES)


@pytest.mark.parametrize('key', WIKI_ROUTES, ids=[f'{m} {r}' for m, r in WIKI_ROUTES])
def test_wiki_based_route_answers_by_the_verdict(app, client, wiki_world, key):
    # Joined and not eligible is "joined, access lost" (#405 part c): the listed reads load
    # read-only, every other route is refused with the access reason.
    lost = ALLOW if key in ACCESS_LOST_READS else ACCESS_REQUIRED
    wrong = []
    with patch('services.eligibility.requests.get', side_effect=_fake_canivote):
        for caller, expected in ((WIKI_ELIGIBLE, ALLOW), (WIKI_INELIGIBLE, lost)):
            with client.session_transaction() as sess:
                sess.clear()
            g.pop('participant', None)
            login(client, wiki_world['usernames'][caller])
            got = _call(client, wiki_world, None, key, wiki_world['w'], signed_in=True)
            if expected == ALLOW:
                if got[0] in (401, 403):
                    wrong.append(f'{caller}: refused {got}, the verdict lets it through')
            elif got != expected:
                wrong.append(f'{caller}: got {got}, expected {expected}')
    assert not wrong, f'{key[0]} {key[1]} ({ROUTE_ACCESS[key]}):\n  ' + '\n  '.join(wrong)
