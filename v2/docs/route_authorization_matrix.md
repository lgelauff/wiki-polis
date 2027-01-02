# Route authorization matrix

> **Class: tracks-code reference.** Cite helpers by name so references survive edits.
> The Class column gives the access rule from `tests/test_route_access.py` (#551).
> CI compares each method, Flask rule and class with the tables in that test, including
> conditional routes. The remaining columns describe exceptions and finer checks that
> need human review.

This is the security reference for reviewing route additions and authorization
changes. Which admin page lives at which address, and what each role sees
there, is in [`admin_site_map.md`](admin_site_map.md). It is a *reference to the code*, not a design document — for why the system
is shaped this way see [`../spec_architecture.md`](../spec_architecture.md) and
[`../adr/0004-versioned-browser-api-and-spa.md`](../adr/0004-versioned-browser-api-and-spa.md).

---

## How authorization works in this codebase

The thing to know before reading the tables: **there are no per-view authorization
decisions left in the route layer.** The React SPA owns every page, so Flask serves
three kinds of thing, and only two of them carry an authorization decision:

1. **The SPA shell.** Canonical paths (`_SPA_ROUTE_PATTERNS` in `app.py`) plus the
   `/app/*` mirror are answered by the `_serve_canonical_spa_request` before-request hook
   and the `spa_shell` view. The shell is **public** —
   it is one static document with no user data in it. The `before_request` hook touches
   `request.host` on purpose, so `TRUSTED_HOSTS` validation still applies.
2. **The JSON API.** All `/api/v1/*` routes. This is where authorization actually
   happens. `v2/api/v1.py` and `v2/api/admin_routes.py` are **thin adapters**: they
   validate the request body and translate exceptions into the error envelope, and they
   contain no authorization logic at all. Every decision is made by the app-layer
   function each adapter delegates to, wired by keyword in `create_app`.
3. **A handful of non-API routes** — OAuth, health and logout.
   These do carry their own checks, and they are listed separately below.

The consequence worth internalising: **adding a shell path grants no access.** A page at
`/admin/conversations/1/statements` is reachable by anyone; what is not reachable is the
data on it, because the SPA has to call `GET /api/v1/admin/conversations/1/statements`,
and that route requires a conversation role. The `before_request` SPA table is therefore
not an authorization surface, and it is checked by a different mechanism —
`tests/test_spa_canonical_routes.py` parses every `<Route path=…>` out of the SPA's
`frontend/src/**/*.tsx` and asserts the allowlist covers it, so a React route with no
server counterpart fails the suite.

### The five authorization helpers

Every classification in the tables reduces to one of these. They are defined in
`app.py` and are the only places an authorization decision is made.

| Helper | Location | Grants |
|---|---|---|
| `_is_global_admin()` | `app.py` | `Participant.is_global_admin`, or a username in `ADMIN_USERS` |
| `_require_organizer_for_conv(conv_id)` | `app.py` | the above, or `AdminRole(role='organizer')` for **that** conversation |
| `_require_mod_for_conv(conv_id)` | `app.py` | the above, or any `AdminRole` for **that** conversation |
| `_check_conversation_access(conv, participant)` | `app.py` | passes when the conversation's own access policy allows this participant; raises `AccessRequired` (403 `access_required`) otherwise. The policy is one provider per gating type (`services/access.py`): the invitation list (which also admits the consultation's own moderators and organizers at every stage, invited or not; a site admin without a role there is not), an access code (or an invitation of someone who joined, #556), or **wiki-based** (#406 part b): an invitation, or the account's stored canivote verdict for the consultation's policy. canivote is asked only for someone who has joined, or on the entry page, pseudonym suggestions and the join; every other read uses a fresh stored verdict, and "could not confirm" without one. Access-code and practice accounts are never sent, nor are invited accounts. With `allow_access_lost_read=True` (the read endpoints: workspace, About, Explore, arguments, informed vote, results, outputs, moderation log, identity-reveal page) a known refusal of someone who joined ("joined, access lost", #405 part c) still passes, read-only; never for a voucher account, and every write stays refused with the access reason |
| `_require_{explore,argument,informed_voting}_api_context(slug)` | `app.py` | access policy **plus** a current participation **plus** the phase being open, **plus** not banned |

Two properties these preserve, both worth keeping in mind when reviewing a change:

- **Roles are conversation-scoped and non-transitive.** `_require_mod_for_conv` looks up
  `AdminRole` filtered on `conversation_id`, so a moderator of conversation A gets 403 on
  conversation B. There is no "moderator of a conversation can see the admin index" path:
  the admin catalog (`_admin_catalog_api_payload`) is `_is_global_admin()` only.
- **A participation is not an access shortcut.** The docstring of `_check_conversation_access` states this
  explicitly: the access decision is made from the conversation's policy, and an existing
  participation is checked separately by the `_require_*_api_context` helpers.

### Error codes

`403 logout_required` is checked before dispatch for an access-code account (#514).
It applies to practice, the admin console, Wikimedia-only actions and private endpoints
outside the account's own consultation. Public introductions, public reports and public
moderation logs remain readable under the same rules as for a signed-out visitor.
Code entry has its own account-switch confirmation. A direct login request goes to
`/switch-account` for the same choice. The session remains active until the user confirms.

`401 unauthorized` means no Flask session. `403 forbidden` means a role check failed.
On the admin API the two are told apart by `_refuse_admin()`: every admin guard above
(`_is_global_admin()` checks in the admin payloads, `_require_mod_for_conv`,
`_require_organizer_for_conv`) refuses with 401 when the caller is signed out (no session
username, and no participant or only a practice session's demo participant:
`_admin_caller_signed_out()`) and with 403 for a signed-in user without the role, so the
console sends a signed-out visitor to the login (`?next=`) instead of its access page.
`GET /api/v1/admin/home` treats a practice session the same way.
`403 access_required` means the conversation's access policy refused you. `409 conflict`
means you passed the checks but the conversation is not in a phase that permits the
action. The distinction between these 403s is deliberate and the SPA depends on it:
`access_required` is what triggers the join flow rather than an error.

**Ordering caveat for security review:** the API blueprints validate the request body
*before* delegating, so on a malformed body an unauthenticated caller gets
`400 validation_failed` rather than `401`/`403`. This is visible on the write endpoints
that take a body. It leaks nothing beyond "this request shape is or is not well formed",
but it does mean a naive "does an anonymous caller get 401?" probe returns a misleading answer
on those routes — send a schema-valid body when sweeping.

---

## Participant API — `/api/v1/conversations/*`

All are same-origin JSON, CSRF-protected by the global `CSRFProtect`
(`csrf` in `app.py`), and the SPA passes the token it reads from `GET /api/v1/session`.

| Route | Method | Class | Authorization | Enforced by |
|---|---|---|---|---|
| `/api/v1/conversations` | GET | public | public; personalised when logged in | `_conversation_lane_api_payload` (app.py) |
| `/api/v1/conversations/<slug>/about` | GET | reader | conversation access policy before close, except that the consultation's own moderators and organizers (a role on this consultation) open it even when the policy would not admit them (a site admin without one does not); figures require participation; the moderation-log count requires participation or a moderator or organizer role on this consultation (a site admin without one does not get it). After close everyone can read the round participation totals | `_conversation_about_api_payload` |
| `/api/v1/conversations/<slug>/workspace` | GET | participant | conversation access policy + logged-in participant | `_conversation_workspace_api_payload` (app.py) |
| `/api/v1/conversations/<slug>/moderation-log` | GET | participant | before close: staff of the consultation (its moderators and organizers; a site admin only with a role on it) without joining, everyone else by the conversation access policy and participation. After close: staff keep the full log; everyone else reads it publicly, with participant pseudonyms and event times removed (the moderator and the event order stay). Statement rows never name the author; their text is shown to staff for every statement and to everyone else only while the statement is approved. Argument rows never name the author and show text only for visible arguments on approved featured statements | `_moderation_log_api_payload` |
| `/api/v1/conversations/<slug>/outputs/<output_key>` | GET | participant | conversation access policy + logged-in participant | `_conversation_output_api_payload` (app.py) |
| `/api/v1/conversations/<slug>/participation-entry` | GET | signed in | any signed-in caller, also on a gated consultation (recorded as answered today; open question, #551) | `_participation_entry_api_payload` (app.py) |
| `/api/v1/conversations/<slug>/pseudonym-suggestions` | GET | signed in | any signed-in caller, also on a gated consultation; 409 unless the caller can join (recorded as answered today; open question, #551) | `_pseudonym_suggestions_api_payload` (app.py) |
| `/api/v1/conversations/<slug>/participation` | POST | participant | conversation access policy; runs the join-eligibility check, which on a wiki-based consultation reuses the access check's verdict and on any other checks no policy (#406 part b). Rate-limited 10/min | `_join_conversation_api_payload` (app.py) |
| `/api/v1/conversations/<slug>/practice-consent` | POST | participant | logged-in caller + conversation access policy, and 409 until the caller has a participation (opened a practice consultation, or joined). Records the consent tick once on a participation without a consent record (#518, Q73). Rate-limited 10/min | `_practice_consent_api_payload` |
| `/api/v1/conversations/<slug>/results` | GET | participant | conversation access policy and participation before close; 409 until informed voting ends. Public report after close, with full view for participants, organizers and site admins. The reader's own answers are marked only for someone who joined (the participation of the session's account), never for a role alone, and for nobody while the report excludes any participant. The table of two statements (`answerPairs`) is in the full view only, and only when at least 25 people took part in the informed opinion round. The flows of who changed their response (`answerChanges`) are in every final report after close, for every reader, signed in or not: aggregate counts, each statement withheld below 10 people in both rounds, otherwise exact (the page shows a move of 1 to 4 people as "fewer than 5", a display choice); never in the preliminary results or the preview. The reader's own two answers (`personalDelta`) only in a joined reader's own response. After close the payload carries the meta statements per opinion group for organizers and site admins only (`_can_organize`); every other response leaves that key out. After close it is served from the copy stored at publication (#759), the same rules applied per request: organizers' copy for organizers and site admins, the same without the per-group table for participants, the public copy for everyone else; own answers, pseudonym and reveal state added per request, never stored | `_results_report_api_payload`, `_stored_report_payload` |
| `/api/v1/conversations/<slug>/results/regeneration` | POST | site admin | **global admin only** (#759; 401 signed out, 403 otherwise, organizers too), checked before the 404; 409 while the report is not published. Rebuilds the stored published report from today's moderation and data, replaces the copy, one audit row `report.regenerate` (ids only), listed in the public moderation log. Adds a new version; the earlier ones remain available to readers. Rate-limited 10/min | `_regenerate_results_report_api_payload` (app.py) |
| `/api/v1/conversations/<slug>/results/versions/<int:version_id>` | GET | published report | Public after close (#766). Returns 404 before publication, for a version outside this consultation, and for a withdrawn version unless the caller is a site admin. Organizers and site admins get the organizers' copy. Everyone else, including joined participants and moderators, gets the public copy. Neither includes personal answers, a pseudonym or identity-reveal state. Rate-limited 60/min | `_results_report_version_api_payload` (app.py) |
| `/api/v1/conversations/<slug>/results/versions/<int:version_id>/withdrawal` | POST | site admin | **global admin only** (401 signed out, 403 otherwise, organizers too), checked before the 404 (not published, or no such version); 409 for the current version. Sets `withdrawn_at`; from then on only site admins can list or read that version. No undo. One audit row `report.version.withdraw` (ids only), listed in the public moderation log. Rate-limited 10/min | `_withdraw_results_report_version_api_payload` (app.py) |
| `/api/v1/conversations/<slug>/results/versions/<int:version_id>/pdf` | GET | published report | One public PDF for every reader after close (#766). A disabled, missing, unpublished or unrelated version returns 404, and so does a withdrawn one unless the caller is a site admin. Unsupported cohorts return 503. No rendering on request. Rate-limited 30/min | `_results_report_pdf` (app.py) |
| `/api/v1/conversations/<slug>/intermediate-results` | GET | participant | conversation access policy and participation after Explore ends and before close | `_intermediate_results_api_payload` |
| `/api/v1/conversations/<slug>/flags` | POST | participant | logged-in participant + access policy + joined, flags open, not banned. Category must be in the allowlist; the note is HTML-stripped and cut to 1000 characters | `_submit_content_flag_api_payload` (app.py) |
| `/api/v1/conversations/<slug>/identity-reveal` | GET | participant | conversation access policy + logged-in participant who joined; 409 until the conversation is closed | `_identity_reveal_api_payload` (app.py) |
| `/api/v1/conversations/<slug>/identity-reveal` | POST | participant | as the GET, plus: body must be exactly `{"confirm": true}`, accepted only while the reveal window is open, rate-limited 5/min | `_reveal_identity_api_payload` (app.py) |
| `/api/v1/conversations/<slug>/explore/packs` | POST | participant | own completed pack only. Private review while Explore is open. Comparisons only under the Intermediate results access rules after Explore ends, and during Explore in a consultation with the results of each pack switched on (beta, #505): that fixes the answers in the pack. | `_explore_pack_api_payload` (app.py) |
| `/api/v1/conversations/<slug>/explore` | GET | participant | participation + explore phase open | `_explore_api_payload` (app.py) |
| `/api/v1/conversations/<slug>/statements/<int:statement_id>/vote` | PUT | participant | participation + explore phase open; 409 `answer_locked` for an answer in a pack whose results the participant opened during Explore (beta, #505) | `_explore_vote_api_payload` (app.py) |
| `/api/v1/conversations/<slug>/statement-checks/<criterion>` | POST | participant | participation + explore phase open, as for a statement; 1–280 characters; framing and topic advice run in English, Dutch and French only, [contact advice](statement-advice.md) in all languages, a paused or unsupported criterion is 404, and `similar` is 404 while both similarity thresholds are 0; `similar` returns the text of an approved or waiting statement (owner B9-7), without saying which, never a rejected one; nothing is stored or logged | `_statement_check_api_payload` |
| `/api/v1/conversations/<slug>/statements` | POST | participant | participation + explore phase open; 1–280 characters; per-participant quota (`new_stmt_max`, default 3) | `_statement_api_payload` (app.py) |
| `/api/v1/conversations/<slug>/arguments` | GET | participant | participation + argument phase open | `_argument_mapping_api_payload` (app.py) |
| `/api/v1/conversations/<slug>/reasons` | GET | participant | participation + argument phase open, in a consultation on the Arguments beta (#400; 409 otherwise, as `/arguments` answers there). No counts, dates or authors, and no sign of the organizers' reasons | `_reasons_api_payload` (app.py) |
| `/api/v1/conversations/<slug>/featured-statements/<int:featured_statement_id>/arguments` | POST | participant | participation + argument phase open | `_submit_argument_api_payload` (app.py) |
| `/api/v1/conversations/<slug>/featured-statements/<int:featured_statement_id>/contributions/<side>/skip` | PUT | participant | participation + argument phase open | `_skip_argument_api_payload` (app.py) |
| `/api/v1/conversations/<slug>/arguments/<int:argument_id>/priority` | PUT | participant | participation + argument phase open; the argument must not be hidden, and the per-side contribution gate and priority budget apply | `_set_argument_priority_api_payload` (app.py) |
| `/api/v1/conversations/<slug>/reasons/<int:reason_id>` | PUT | participant | participation + argument phase open, Arguments beta only (#400); the reason must not be hidden to tick it | `_set_reason_tick_api_payload` (app.py) |
| `/api/v1/conversations/<slug>/featured-statements/<int:featured_statement_id>/reasons-done` | PUT | participant | participation + argument phase open, Arguments beta only (#400) | `_finish_reasons_api_payload` (app.py) |
| `/api/v1/conversations/<slug>/informed-voting` | GET | participant | participation + informed-voting phase open | `_informed_voting_api_payload` (app.py) |
| `/api/v1/conversations/<slug>/featured-statements/<int:featured_statement_id>/informed-vote` | PUT | participant | participation + informed-voting phase open | `_informed_vote_api_payload` (app.py) |

The public bootstrap routes — `/api/v1/session`, `/api/v1/i18n/<locale>`,
`/api/v1/openapi.json` — are listed under "Public routes" below, with the two access-code
routes.

---

## Own-account API

The private contributions view (#483, #484) only accepts the current account and takes no
parameters. Only the person who joined a consultation can see their contributions in it.
The browser calculates milestones from the returned counts without storing a profile.

The three reminder routes (#576 part b, #580) cover a person's own choices per consultation,
channel and message type, and whether their own wiki-mail is paused. Same-origin JSON, CSRF-protected by the global `CSRFProtect` like every other
write. No route takes a participant or participation id: the consultation is named by its
slug and the participation is looked up for the signed-in caller only, so another person's
choices can be neither read nor changed. Nothing is recorded about who changed what (no
audit row). Nobody but the person sees their choices, with one exception: the super-admin
staff dry run (`/api/v1/admin/conversations/<int:conversation_id>/reminder-dry-run` and `-dry-runs`) shows
staff members' own choices for the message type it is run for, as it did before per channel;
its counts cover only the message types that are due. Organizers and moderators see none.
Whether a person's wiki-mail is paused (#579) is shown to that person only, in the GET
below; no staff route or view reads it.

A second exception, for site admins only (#323): the download of who agreed to updates for
one consultation (`/api/v1/admin/conversations/<int:conversation_id>/updates-download` and `-downloads`, in
the admin table below) lists, by username, the accounts that have every message type ticked
on a channel for that consultation. It never shows which types a person ticked, and never a
pseudonym.

| Route | Method | Class | Authorization | Enforced by |
|---|---|---|---|---|
| `/api/v1/consultation-requests` | POST | own account | Wikimedia account, one pending request | `consultation_requests.submit` |
| `/api/v1/admin/consultation-requests/<int:request_id>` | PUT | site admin | Site administrators review requests | `_review_consultation_request` |
| `/api/v1/contributions/<slug>/recognition` | GET | own account | Review the caller’s featured statements and grants. | `_recognition_api_payload` |
| `/api/v1/contributions/<slug>/recognition` | PUT | own account | Create or withdraw one grant after authentication. | `_recognition_api_payload` |
| `/api/v1/recognition` | GET | public | Only the current, verified statement matching the bearer link. | `_recognition_api_payload` |
| `/api/v1/contributions` | GET | own account | Multi-consultation Wikimedia accounts only. No target parameter or staff override. Private counts for the caller’s own real consultations, without usernames, pseudonyms, or answers. | `_own_contributions_api_payload` → `own_contributions` |
| `/api/v1/reminder-settings` | GET | own account | signed in with a Wikimedia account (401 signed out; 403 for an access-code or practice account, which gets no reminders). Lists only the consultations the caller joined, without practice consultations; no pseudonym, no username. `mailPaused` says whether the caller's own wiki-mail is paused (#580). Rate-limited 120/min | `_reminder_settings_api_payload` |
| `/api/v1/reminder-settings/<slug>` | PUT | own account | as the GET. The body gives true or false for every channel and message type. 404 when the caller has no participation in a consultation with that slug: "no such consultation" and "not joined" answer alike. No consultation access check: a person who lost access can still stop their reminders. Refused under maintenance mode like every write. Rate-limited 30/min | `_set_reminder_settings_api_payload` → `reminder_settings.own_participation` |
| `/api/v1/reminder-mail-check` | POST | own account | as the GET. "Check again" for the caller's own paused wiki-mail (#580): the route takes no id, no name and no body, so the account asked about is always the caller's own. A wiki is asked only while the caller is paused. The pause ends only when a wiki answers that the account can receive wiki-mail; any other answer, an error, or no bot login configured leaves it. The answer is one word (`not_paused`, `resumed`, `still_paused`, `check_failed`). Nothing is posted, mailed or recorded, and no state row is created. Refused under maintenance mode like every write. Rate-limited 3/min | `_reminder_mail_check_api_payload` → `reminder_mail_check.check_again` |

---

## Optional features — `/api/v1/feature-preferences`

Both routes use only the current session's account (#677). A Wikimedia account carries
choices across consultations. Access codes and practice guests each have their own account.
No participant identifier, consultation, pseudonym or draft is accepted or returned.
The routes send `Cache-Control: no-store` and the write requires a CSRF token.

| Route | Method | Class | Authorization | Enforced by |
|---|---|---|---|---|
| `/api/v1/feature-preferences` | GET | feature preferences | Any signed-in account, including practice and access codes. Signed out gets 401. Rate-limited 120/min | `_feature_preferences_actor` → `feature_preferences.read` |
| `/api/v1/feature-preferences` | PUT | feature preferences | Same as GET. Sets one known feature to true or false. Rate-limited 30/min | `_feature_preferences_actor` → `feature_preferences.set_preference` |

---

## Admin API — `/api/v1/admin/*`

Note the tiering: this is **not** a flat "admin" surface. Site-wide acts are
global-admin-only, except two reads: the admin home (any role in at least one consultation)
and the eligibility policies (organizer of at least one). Conversation-scoped acts are
moderator-or-better, and some routes are organizer-or-better: moving the phase on and
scheduling that move, recommendation tier, reminder channels, closing new statements,
settings, statement-moderation policy, statement corrections, Phase 6 initialization,
adding or removing invitations, the five access-code writes, publishing the final report (only from the Report window, 2026-12-24)
and the report preview (owner, 2026-12-20). Scheduling a transition is a phase control
like moving on, so an organizer may do it (`_set_admin_schedule_api_payload`; the
lifecycle's `canSchedule` is true only for a caller who can organize). Pausing, archiving
and setting the phase set are deliberately *not* available to a conversation organizer. The
termination read, deleting an empty consultation, the staff reminder runs and the participant reminders are global-admin-only
as well, and the updates download needs a signed-in participant row as its actor (a
practice session is refused).

The Overview loads its history separately. Moderators have no access to the management
events or actors. The numbers are cumulative operational totals, without individual
responses, opinion breakdowns, join times or reminder recipients.

| Route | Method | Class | Authorization | Enforced by |
|---|---|---|---|---|
| `/api/v1/admin/conversations/<int:conversation_id>/audit` | GET | organizer | consultation **organizer** or global admin. Without a local organizer role, only settings, roles, access and phases, plus separately filtered public moderation after close. | `_admin_audit_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/activity` | GET | organizer | conversation **organizer** or global admin | `_admin_activity_api_payload` (app.py) |

One row carries a clarification a table of routes cannot know: role *grant* is
global-admin-only even though role *listing* is moderator-gated
(`_replace_admin_roles_api_payload` calls `_require_mod_for_conv` and then
`_is_global_admin()` itself).

Nothing prevents the last app-granted site admin from being removed (two app-granted site
admins can remove each other). The way back in is the `admin-users` secret (`ADMIN_USERS`):
a username named there is a site admin regardless of the database, and the app cannot remove it.

| Route | Method | Class | Authorization | Enforced by |
|---|---|---|---|---|
| `/api/v1/admin` | GET | site admin | **global admin only** | `_admin_catalog_api_payload` (app.py) |
| `/api/v1/admin/tasks` | GET | site admin | Site-wide moderation counts and phase actions, without participant data | `_site_tasks_api_payload` (app.py) |
| `/api/v1/admin/home` | GET | any role | a role in at least one consultation, or global admin (401 signed out or a practice session, 403 signed in without either). Lists only the caller's own consultations, with role, status and open flags; a site admin without a role gets an empty list | `_admin_home_api_payload` (app.py) |
| `/api/v1/admin/conversations` | POST | site admin | **global admin only**; `eligibilityEventId` and `eligibilityLabel` are ignored (a new consultation is never wiki-based, #406 part b) | `_create_admin_conversation_api_payload` (app.py) |
| `/api/v1/admin/labels` | GET | site admin | Both shared and private labels | `_require_admin_labels` |
| `/api/v1/admin/labels` | POST | site admin | Create a label and optionally apply it | `_require_admin_labels` |
| `/api/v1/admin/labels/<int:label_id>` | PUT | site admin | Sharing a private label requires confirmation | `_require_admin_labels` |
| `/api/v1/admin/labels/<int:label_id>` | DELETE | site admin | Delete a label and its assignments | `_require_admin_labels` |
| `/api/v1/admin/conversations/<int:conversation_id>/labels` | PUT | site admin | Replace manual labels | `_require_admin_labels` |
| `/api/v1/admin/conversations/<int:conversation_id>/listing` | PUT | site admin | Only the caller's own dashboard listing preference. Requires an account. | `_set_dashboard_listing` |
| `/api/v1/admin/global-admin-grants` | POST | site admin | **global admin only**; a username set in the server configuration (`ADMIN_USERS`, the `admin-users` secret) is refused with 409 `already_configured_site_admin`, nothing granted, no audit row | `_grant_global_admin_api_payload` (app.py), `set_global_admin` (services/admin_catalog.py) |
| `/api/v1/admin/global-admins/<int:participant_id>` | PUT | site admin | **global admin only**; refused with 409, nothing changed, no audit row: removing a site admin set in the server configuration (`configured_site_admin_protected`, checked first), removing the caller's own access (`own_site_admin_protected`), or granting a configured username (`already_configured_site_admin`) | `_set_global_admin_api_payload` (app.py), `set_global_admin` (services/admin_catalog.py) |
| `/api/v1/admin/reminder-test` | GET | site admin | **global admin only** (#577). The wikis, the configured test accounts and whether each channel's bot login is set; never a credential | `_reminder_test_api_payload` (app.py) |
| `/api/v1/admin/reminder-test-sends` | POST | site admin | **global admin only**, as the GET. Sends one test message from the bot, only to a configured test account, on a wiki and channel the bot knows (400 otherwise). Rate-limited 6/min. One audit row per request, never the recipient's name | `_send_reminder_test_api_payload`, `_run_reminder_test` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>` | DELETE | site admin | **global admin only**; deletes only when Polis reports zero valid votes (`delete_empty_conversation`), otherwise refuses | `_delete_admin_conversation_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/termination` | GET | site admin | **global admin only** | `_admin_termination_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/pause` | PUT | site admin | **global admin only** | `_set_admin_pause_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/archive` | PUT | site admin | **global admin only** | `_set_admin_archive_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/schedule` | PUT | organizer | conversation **organizer** or global admin | `_set_admin_schedule_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/phases` | PUT | site admin | **global admin only** | `_set_admin_phases_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/participation-end` | POST | organizer | conversation **organizer** or global admin, as Publish: ends participation early on the shorter route, nothing published (#770) | `_end_admin_participation_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/publication` | POST | organizer | conversation **organizer** or global admin (owner, 2026-12-20); only from the Report window, no early publish (owner, 2026-12-24) | `_publish_admin_report_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/report-preview` | GET | organizer | conversation **organizer** or global admin (owner, 2026-12-20); refused before the 404, so an unknown id is 404 for a global admin only. The conversation access check is skipped on purpose (it has no site-admin exception); the organizer check replaces it. Read-only apart from its audit row; built as a non-participant sees the report, plus the meta statements per opinion group. 409 once the report is published. Rate-limited 60/min | `_admin_report_preview_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/phase` | PUT | organizer | conversation **organizer** or global admin | `_advance_admin_phase_api_payload` (app.py) |
| `/api/v1/admin/eligibility-policies` | GET | any organizer | global admin, or **organizer** of at least one conversation (401 signed out, 403 otherwise); a moderator reads the chosen policy from the settings GET instead | `_admin_eligibility_policies_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/recommendation-tier` | PUT | organizer | conversation **organizer** or global admin | `_update_admin_recommendation_tier_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/reminder-channels` | PUT | organizer | conversation **organizer** or global admin | `_update_admin_reminder_channels_api_payload` |
| `/api/v1/admin/conversations/<int:conversation_id>/new-statements` | PUT | organizer | conversation **organizer** or global admin | `_update_admin_new_statements_closed_api_payload` |
| `/api/v1/admin/conversations/<int:conversation_id>/beta-features/<feature>` | PUT | organizer | conversation **organizer** or global admin; 409 once the feature can no longer change (`arguments`, #400: once Arguments has started in this round, `explore_packs`, #505: once Explore has; also later and after close), and when switching `arguments` off while the organizers' reasons are there | `_update_admin_beta_feature_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/configuration` | GET | organizer | conversation **organizer** or global admin | `_admin_configuration_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/settings` | PUT | organizer | conversation **organizer** or global admin; moving a consultation into or out of the Practice Environment (`demo`) is global-admin only ; `eligibilityEventId` must be on canivote's policy list or be the stored id unchanged (#530), and is cleared unless the gating type is `wiki_based` (or a legacy gated row has none yet) (#406 part b) | `_update_admin_settings_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/settings` | GET | moderator | moderator or global admin | `_admin_settings_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>` | GET | moderator | moderator or global admin | `_admin_lifecycle_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/roles` | GET | moderator | moderator or global admin; role grant/revoke is global-admin only | `_admin_role_roster_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/roles/<int:participant_id>` | PUT | site admin | **global admin only** (checked after the moderator check, so a site admin without a role passes) | `_replace_admin_roles_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/participants` | GET | moderator | moderator or global admin | `_admin_participant_roster_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/participants/<int:participant_id>/access` | PUT | moderator | moderator or global admin | `_set_admin_participant_access_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/invitations` | GET | moderator | moderator or global admin; a moderator reads the roster with `capabilities.manageInvitations=false` (adding and removing invitations is organizer-only), without the people who were invited because they joined: only their number, `withheld` (#556) | `_admin_invitation_roster_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/invitations` | PUT | organizer | conversation **organizer** or global admin | `_add_admin_invitations_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/invitations/<int:invite_id>` | DELETE | organizer | conversation **organizer** or global admin | `_remove_admin_invitation_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/access-code-batches` | GET | moderator | moderator or global admin; counts per batch, never a code. A moderator reads them with `capabilities.manage=false` (making, importing and withdrawing codes is organizer-only) | `_admin_access_code_batches_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/access-code-batches` | POST | organizer | conversation **organizer** or global admin; the answer holds the new codes, and no later answer does | `_generate_admin_access_codes_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/access-code-imports` | POST | organizer | conversation **organizer** or global admin; the body holds the codes, the answer lists only lines that were not saved | `_import_admin_access_codes_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/access-code-batches/<int:batch_id>/withdrawal` | POST | organizer | conversation **organizer** or global admin; the batch must belong to this consultation (404 otherwise); only codes nobody joined with | `_withdraw_admin_access_code_batch_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/access-code-withdrawals` | POST | organizer | conversation **organizer** or global admin; one answer for an unknown, a withdrawn and a valid code, plus whether an account was logged out, never which | `_withdraw_admin_access_code_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/participants/<int:participant_id>/access-withdrawal` | POST | organizer | conversation **organizer** or global admin; for an account that joined this consultation with a code (404 not joined here, 409 not a code account); the answer holds nothing about the code | `_withdraw_admin_participant_access_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/statements` | GET | moderator | moderator or global admin | `_admin_statements_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/statements` | POST | moderator | moderator or global admin | `_add_admin_seed_statement_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/statements/<int:statement_id>/moderation` | PUT | moderator | moderator or global admin | `_moderate_admin_statement_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/statements/<int:statement_id>/meta` | PUT | moderator | moderator or global admin, like adding seed statements (#322). Seed statements only (409 `meta_not_seed`); audit row `statement.meta` | `_set_admin_statement_meta_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/statement-moderation-policy` | PUT | organizer | conversation **organizer** or global admin | `_set_admin_statement_policy_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/statement-imports` | POST | moderator | moderator or global admin | `_import_admin_seed_statements_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/featured-statements` | GET | moderator | moderator or global admin | `_admin_featured_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/featured-statements/<int:statement_id>` | PUT | moderator | moderator or global admin | `_select_admin_featured_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/featured-selections/<int:featured_id>` | DELETE | moderator | moderator or global admin | `_remove_admin_featured_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/featured-selections/<int:featured_id>/text` | PUT | organizer | organizer or site admin, approved statement in this consultation, any phase | `_correct_admin_statement_text_api_payload` |
| `/api/v1/admin/conversations/<int:conversation_id>/statements/<int:statement_id>/text` | PUT | organizer | organizer or site admin, approved statement in this consultation, any phase. Requires verified moderation status. No edits to votes or stored reports | `_correct_admin_statement_text_api_payload` |
| `/api/v1/admin/conversations/<int:conversation_id>/featured-arguments/<int:argument_id>` | PUT | moderator | moderator or global admin | `_set_admin_featured_argument_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/featured-selections/<int:featured_id>/reasons` | POST | organizer | conversation **organizer** or global admin; Arguments beta only (#400), before Arguments starts and while it runs | `_add_admin_reason_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/featured-arguments/<int:argument_id>` | DELETE | moderator | moderator or global admin | `_delete_admin_featured_argument_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/flags` | GET | moderator | moderator or global admin | `_admin_flag_queue_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/flags/<int:flag_id>/resolution` | PUT | moderator | moderator or global admin | `_resolve_admin_flag_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/updates-download` | GET | site admin | **site admin** (`_is_global_admin()`: the database flag `Participant.is_global_admin` or a username in `ADMIN_USERS`), signed in with a participant row so the audit row has an actor; a practice session is refused even when its participant holds the flag or a configured username. Two counts (wiki-mail, talk page), no names, no audit row | `_updates_download_state_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/updates-downloads` | POST | site admin | as the GET, and checked before the consultation is looked up and before the body is read (so a caller who is not a site admin gets 401/403 whatever it sends). A POST so that the CSRF check applies. Returns one file, built in memory and never stored: a CSV (username, agreed to wiki-mail, agreed to talk page, consultation, time made) or a plain `User talk:Name` list of talk-page opt-ins. One consultation per file; access-code, practice and banned accounts are never in it; usernames only, no pseudonym and no id. `Cache-Control: no-store`, `Content-Disposition: attachment`. An `updates.download` audit row (who, consultation, file, counts; no usernames) is written before the file is handed out; if it cannot be written, there is no file. Rate-limited 6/min | `_updates_download_file` (app.py), `services/updates_download.py` |
| `/api/v1/admin/conversations/<int:conversation_id>/phase6-initialization` | POST | organizer | conversation **organizer** or global admin | `_initialize_admin_phase6_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/reminder-dry-run` | GET | site admin | **global admin only** (the hardcoded reminder check, `can_send_reminders`; an organizer or moderator gets 403). What a staff reminder for this consultation would reach, and whether a real send is available | `_staff_reminder_state_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/reminder-dry-runs` | POST | site admin | **global admin only**, as the GET. Dry run of one message type to this consultation's staff only (#576); nothing is sent. Rate-limited 6/min. Audit row `reminder.staff_dry_run` with counts per channel and outcome | `_run_staff_reminder_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/reminder-staff-sends` | POST | site admin | **global admin only**, as the GET. Sends one message type for real to this consultation's staff only (#576 part a); the body names the type and the counts the admin confirmed, the recipients are decided by the service. Rate-limited 6/min. Audit row `reminder.staff_send` with counts, never a recipient | `_send_staff_reminder_api_payload` (app.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/participant-reminders` | GET | site admin | **global admin only** (the hardcoded reminder check, `can_send_reminders`; an organizer or moderator gets 403). Returns counts only: how many participants asked for each due message per channel, and the consultation's queued reminders with counts per outcome. Never a username or pseudonym | `_participant_reminders_api_payload` (app.py), `state` (services/reminder_participant_run.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/participant-reminders` | POST | site admin | **global admin only**, as the GET. Queues one reminder (message type and UTC day); records nobody and hands out nothing. Audit row `reminder.participant_queue`: who queued, consultation, type, day, counts per channel; never a recipient | `_queue_participant_reminder_api_payload` (app.py), `queue` (services/reminder_participant_run.py) |
| `/api/v1/admin/conversations/<int:conversation_id>/participant-reminders/<int:reminder_id>/runs` | POST | site admin | **global admin only**, as the GET. Hands out one of this consultation's reminders now, always with the dry-run sender (the service takes no sender; `run_batch` refuses the real sender without an audience). 404 for a reminder of another consultation. Returns and audits (`reminder.participant_run`) counts per channel and outcome only | `_run_participant_reminder_api_payload` (app.py), `run_by_hand` (services/reminder_participant_run.py) |

`/phase6-initialization` is the highest-consequence organizer route: it creates a second
Polis conversation and seeds the confirmed featured statements into it. It has dedicated
integration coverage in `tests/test_admin_lifecycle_api.py` (three tests, including the
unknown-outcome path); a change here should keep it.

---

## Public routes

| Route | Method | Class | Authorization | Notes |
|---|---|---|---|---|
| `/api/v1/session` | GET | public | **public** | Login state, the CSRF token, enabled locales, `capabilities.administerSite`, the `developerLogins` list and the build's `gitVersion`. Served `no-store`. |
| `/api/v1/i18n/<locale>` | GET | public | **public** | Message catalogue. Rate-limited 120/min. Any locale may be requested, not only enabled ones — `?uselang=` is the deliberate translator/QA door. Cacheable for a week when the caller pins `?v=<gitVersion>`, `no-store` otherwise. |
| `/api/v1/openapi.json` | GET | public | **public** | The contract at `v2/openapi.json`, `servers[0].url = /api/v1`. 19 `test_openapi*` tests assert parts of it; none of them is an exhaustive route-vs-spec diff, so a new route with no spec entry would not fail the suite. |
| `/health` | GET | public | **public**, limiter-exempt | Reports only `SELECT 1` and a Particiapi reachability probe. No version, no config, no secrets. |
| `/login` | GET | public | **public**, rate-limited 20/min + per-site unauthenticated limit | Starts PKCE (S256) OAuth. The `state` and `code_verifier` are written to the Flask session here. |
| `/oauth-callback` | GET | public | **public**, rate-limited 30/min | Compares `?state=` against the session value, then exchanges the code with the session's verifier. |
| `/logout` | POST | public | Requires a valid CSRF token. | Clears the session. A stale token redirects home without clearing it. |
| `/api/v1/conversations/<slug>/access-code` | GET | public | **public** | What the code page (`/c/<slug>/v`) shows before a code is entered: the consultation's title. 404s unless the conversation exists, is gated, and is `gating_type='voucher'`. Rate-limited 120/min. |
| `/api/v1/conversations/<slug>/access-code` | POST | public | **public** | Access-code entry (`_enter_access_code_api_payload`): redeems a code or signs its holder back in. The code is in the JSON body, never in the address, and no answer repeats it. 404s as the GET does. CSRF-protected; rate-limited on a per-session failed-attempt budget and the site-wide unauthenticated ceiling. One answer (`access_code_invalid`) covers every code that cannot be used. |
| `/app` | GET | public | **public** | SPA shell only. |
| `/app/<path:spa_path>` | GET | public | **public** | SPA mirror, see below. |
| `/static/<path:filename>` | GET | public | **public** | `Cache-Control: public, max-age=604800` on 200s. The SPA bundle's own URLs carry Vite's content hash, so a new build changes them; the git SHA is shown in the SPA footer and served by `/api/v1/session`. |

---

## SPA shell paths — no authorization decision

Served by `_serve_canonical_spa_request` from `_SPA_ROUTE_PATTERNS`
(`app.py`), plus the `/app/*` mirror served by `spa_shell`.
Anchored with `fullmatch`, so nothing else 404s into the shell.

```
/  /demo  /consultations  /switch-account  /help/statements  /help/arguments  /privacy  /reminders
/accept/<slug>  /c/<slug>  /c/<slug>/about  /c/<slug>/moderation-log  /c/<slug>/log
/help  /help/participation  /help/phases  /help/reports  /help/organizing  /help/moderating
/c/<slug>/outputs/<output_key>  /c/<slug>/report  /c/<slug>/reveal  /c/<slug>/v
/admin  /site-admin  /admin/conversations/<int:conversation_id>
.../log  .../settings  .../settings/basics  .../settings/access  .../settings/invitations
.../settings/vouchers  .../settings/roles  .../settings/beta  .../termination  .../report-preview
.../statements  .../featured  .../participants  .../content  .../content/statements
.../content/arguments  .../content/participants  .../flags  .../moderation  .../moderation/queue
.../moderation/flags  .../moderation/featured  .../moderation/people  .../invites  .../roles
/app  /app/<path>
```

An allowlist rather than a catch-all, deliberately: a catch-all would make the branded
404 page unreachable for HTML and return 200 for every typo (the comment above `_SPA_ROUTE_PATTERNS` in `app.py`).
`tests/test_spa_canonical_routes.py` enforces the allowlist against the React router.

Note on a **linked access code**: `_linked_voucher_redirect()` sends
`/c/<slug>?v=<code>` on to the code page, `/c/<slug>/v?v=<code>`, which is the shell like
any other page. No GET redeems a code. The page takes the code out of the address at once
and sends it in the body of `POST /api/v1/conversations/<slug>/access-code`. The code page
is served `no-store` with `X-Robots-Tag: noindex, nofollow`, and
`Referrer-Policy: strict-origin` is applied on exactly those paths.

---

## Dev-login routes (conditionally registered)

Neither route exists in a production deployment, and the conditions are `and`ed — not
`or`ed — so setting the env var alone on Toolforge does not register them.

| Route | Method | Class | Registered when | Authorization |
|---|---|---|---|---|
| `/dev-login` | GET | public | Flask debug **and** `DEV_LOGIN_USER` set **and not** on Toolforge | debug-only; logs in as `DEV_LOGIN_USER`. 20/min |
| `/dev/login/<username>` | GET | public | `(debug and DEV_FAKE_LOGIN=1 and not on Toolforge)` **or** (on the staging Toolforge app **and** a `staging-dev-token` secret of ≥32 chars) | local path: open. Staging path: requires a per-username HMAC `?token=`, else 403. Rate-limited 30/min. |
| `/dev/error-page-check/<int:code>` | GET | site admin | same as `/dev/login/<username>` | `@login_required` **and** `@admin_required`; 403/404/500 only; 20/min |

The staging path is why `guide_testing-tiers.md` can say dev-login is "disabled on
staging" and still be accurate: it is disabled *for unauthenticated callers*, and the
token gate is what stands in for a real OAuth session. `_derive_xid`
is called with a `dev-fake:` prefix for these accounts (in the `/dev/login/<username>` view) and
the `mw_user_id`s are negative, so they can never collide with a real Wikimedia account.

---

## What is no longer here

Recorded because the previous revision of this document described all of it, and
searching git history or an old branch should not be the way to discover that these
routes are gone. They were removed with the Jinja frontend (ADR 0004, #351).

- **The Particiapi proxy routes** `/proxy/particiapi/<path>` and
  `/c/<slug>/proxy/particiapi/<path>`. The SPA now talks to `/api/v1/*`, and Flask
  talks to Particiapi server-side. There is no browser-facing proxy to leave open.
- **Every HTML form route**: `/admin/conversations/new`, `/admin/roles/add`,
  `/c/<slug>/statements/new`, `/c/<slug>/featured-statements/<id>/arguments`,
  `/c/<slug>/reveal`, `/c/<slug>/outputs/<key>`, and the rest. All are SPA paths now.
- **`/c/<slug>/phase6/vote`** and its hand-rolled auth. The informed vote is
  `PUT /api/v1/conversations/<slug>/featured-statements/<id>/informed-vote`, with
  authorization via `_require_informed_voting_api_context`.
- **The legacy argument-vote and unvote POST routes**, and the 307 compatibility
  redirects to them.

---

## Coverage

`tests/test_route_access.py` (#551) runs with the rest of pytest. Its `ROUTE_ACCESS` table
gives every route the app registers one access rule. A route the app registers that the
table does not place fails the suite, and so does a row for a route the app no longer has.
Every restricted route is then called; what is checked differs per half.

**Optional feature routes** are called signed out (401) and with a Wikimedia, access-code
or practice account (allowed). `tests/test_feature_preferences.py` checks isolation.

**Admin routes** (`/api/v1/admin/...`) are called on consultation A by eight callers:
signed out, a practice session, logged in without a role, an access-code account of
consultation B, an organizer of B, the moderator of A, the organizer of A, and a site admin.
Writes are sent schema-valid bodies. A refusal must match the status and error code exactly
(401 `unauthorized`, 403 `forbidden` or 403 `logout_required`). A caller the rule lets through is only checked for
"not 401 and not 403".

**The three own-account routes** are called signed out (401), as a practice session (403 `forbidden`),
as an access-code account (403 `logout_required`), and as a joined participant (let through).
That one person never reaches another's settings is tested in
`tests/test_reminder_settings.py`; that "check again" only ever acts on the caller's own
pause is tested in `tests/test_reminder_mail_check.py`.

**Participant routes** (`/api/v1/conversations/<slug>/...`) are called on gated consultation
G (access-code gate) by the callers who may not enter it: signed out, a practice session,
logged in without a role, an access-code account of B, and a site admin. The two signed-in
routes (`participation-entry`, `pseudonym-suggestions`) are called on G by the signed-out
caller and the access-code account of B. Refusals must match exactly (401 `unauthorized`,
403 `access_required` or 403 `logout_required`). On public consultation A, one
allowed caller per rule (the joined participant, a signed-in caller without a role, or a
signed-out reader) is checked for "not 401 and not 403", and a practice session is checked
against its answer as recorded today. Four answers are recorded as answered today, with the
owner question still open (#551): the two signed-in routes accepting Wikimedia callers, a
practice session on a public consultation, a site admin refused on G's participant routes,
and a signed-out visitor of G's workspace getting `access_required` rather than 401. An API
route may be placed as `PUBLIC` or `LOGIN_REQUIRED` only if it is one of the six listed in
`OPEN_API_ROUTES`, and the `SIGNED_IN` set is fixed at the two routes it has today.

**Not covered:**
- the participation, phase and ban parts of the participant guard (no non-joined, banned or
  phase-closed caller on an open consultation);
- an existing participation on a gated consultation without access;
- gate types other than the access code (`invite_only`, and the legacy
  `access_policy='invite_only'` row);
- object ids from another consultation (every `<int:...>` id in the path is 1);
- what an allowed caller gets past the guard (a 404, 409 or 500 passes);
- moderators and organizers as callers on participant routes;
- the dev-only routes (never registered in the test app), and the `PUBLIC` and
  `LOGIN_REQUIRED` routes (placed in the table, not called);
- signed-in callers on the two signed-in routes of gated consultation G;
- a new `PUBLIC` or `LOGIN_REQUIRED` route outside `/api/` (placed in the table, not called);
- CSRF and rate limiting, which are off in the test app.

A one-off probe on 2026-09-28 (not in the repo) had found the same for the 36 admin routes
of that time: every non-privileged call denied, and an organizer of conversation A denied
on conversation B.
