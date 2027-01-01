# Rate limits on `/api/v1`

> **Class: tracks-code reference.** Snapshot, verified against `3a2348d6` (2026-12-09) by enumerating
> the live `app.url_map` and reading each view's declared limits through
> `declared_rate_limits(app)` in `app.py`.
> Draft check limits were reviewed separately for #694.
> Guarded by `tests/test_api_rate_limits.py::test_every_api_route_has_a_row`: a route under
> `/api/v1` with no row, a row for a route that is gone, or a Limit cell that differs from the
> code fails it. When a route is added, removed, or gains or loses a limit, update its row and
> the stamp. Reread the reasons in the "no limit" rows when a route's behaviour changes.

An endpoint-by-endpoint inventory, from part a of
[#350](https://github.com/lgelauff/wiki-polis/issues/350). The owner decided R1 to R5 on
2026-11-29 (see "Decided by the owner" at the end); #350 part b built those limits and the
guard test.

Authorization per route is in [`route_authorization_matrix.md`](route_authorization_matrix.md);
this file does not restate it beyond the few words a reason needs.

---

## How limiting works today

- **Opt-in.** `limiter = Limiter(key_func=_ratelimit_identity_key, default_limits=[])` in
  `app.py`. A route without `@limiter.limit(...)` has no limit at all. There is no
  application-wide or blueprint-wide limit on `/api/v1`.
- **One bucket per view.** An unscoped decorator is scoped to its view function, so each
  endpoint has its own budget; spending one never spends another
  (`tests/test_api_rate_limits.py::test_each_endpoint_gets_its_own_budget`).
- **Who a bucket belongs to.** On Toolforge the key is the signed-in account (xid), or the
  browser's random CSRF secret before login (falling back to the session ID). Toolforge's
  forwarding headers do not identify a visitor. Elsewhere it is the client address (the
  first `access_route` entry when `TRUST_PROXY_HEADERS` is on). The key is always a keyed
  hash. So on the deployed site, authenticated routes are **already** keyed per
  participant, not per IP.
  Before login a client that drops its cookies gets a fresh bucket on every request.
  Anonymous per-route limits (for example `GET /api/v1/conversations`, 120 per minute)
  therefore hold only for clients that keep their cookie. Signed-in limits key on the
  account and hold whatever the client does with its cookie.
- **Storage.** Redis in production (`RATELIMIT_STORAGE_URI`, Toolforge `TOOL_REDIS_URI`);
  production refuses to start without it.
- **Breach.** A breach on `/api/v1` answers 429 with the JSON error envelope
  (`code: rate_limited`) and `Cache-Control: no-store`.
- **Tests run with the limiter off** (`RATELIMIT_ENABLED: False` in `tests/conftest.py`).
  Only `tests/test_api_rate_limits.py` turns it on.
- **Body size is a separate control, and it exists.** `MAX_CONTENT_LENGTH` is 2 MB
  (`create_app`), so a larger body is refused before `request.get_json()` buffers it
  (`tests/test_request_size_limit.py`). The issue text predates that setting.
- **The site-wide ceiling for unauthenticated entry.** `/login` and `/oauth-callback`
  (outside `/api/v1`, not inventoried here) and the two access-code routes of the code
  page (`GET` and `POST /api/v1/conversations/<slug>/access-code`) share a `600 per minute` ceiling (the
  default; an `UNAUTHENTICATED_SITE_RATE_LIMIT` app-config key overrides it, but nothing in
  `app.py` reads it from the environment), plus their own per-route limits.

Counted on `3a2348d6` (a snapshot, 2026-12-09; the counts drift when a route changes):
**70** method + path pairs under `/api/v1` (4 bootstrap and public, 22 participant, 44
admin). **25** carry a limit; **45** do not. Added since that count: the two access-code
routes of the code page (#454), both with a limit. Added after those: the access-code
routes of the admin console (#544), listed in the Admin table. HEAD and OPTIONS are left
out: Flask answers HEAD with the GET view.

How to read the **Limit** column: `limit: <value>` is the decorator's value, written
exactly as in the code (the guard test parses it). A route with two limits lists both,
separated by `;`. `no limit, because <reason>` is a reason
that holds today. A route whose row would say **none was ever set** is one nobody decided
about; the five such gaps found in part a (R1 to R5) are decided and built, see the end.

---

## Bootstrap and public

| Method | Route | Limit | What a call costs |
|---|---|---|---|
| GET | `/api/v1/session` | no limit, because every SPA page load calls it, and during maintenance every open tab rechecks it every 30 s; it reads the session and a few local rows, with no upstream call | local |
| GET | `/api/v1/openapi.json` | no limit, because it returns a JSON document already held in memory | none |
| GET | `/api/v1/i18n/<locale>` | limit: 120 per minute | local catalogue |
| GET | `/api/v1/conversations` | limit: 120 per minute | public; remembers the real or practice lane in a signed cookie for anonymous visitors and in the server session for participants; local queries over every listed consultation, plus one Polis Postgres query for a signed-in participant with a consultation in its statement phase |

## Own account

| Method | Route | Limit | What a call costs |
|---|---|---|---|
| GET | `/api/v1/feature-preferences` | limit: 120 per minute | local read of the caller's optional feature settings (#677) |
| PUT | `/api/v1/feature-preferences` | limit: 30 per minute | local write for one optional feature on the caller's account |
| POST | `/api/v1/consultation-requests` | limit: 3 per hour | local request for a consultation |
| PUT | `/api/v1/admin/consultation-requests/<int:request_id>` | limit: 60 per minute | local site administrator review |
| GET | `/api/v1/contributions/<slug>/recognition` | limit: 30 per minute | Review the caller’s featured statements and grants. |
| PUT | `/api/v1/contributions/<slug>/recognition` | limit: 30 per minute | Create or withdraw one grant after authentication. |
| GET | `/api/v1/recognition` | limit: 30 per minute | Only the current, verified statement matching the bearer link. |
| GET | `/api/v1/contributions` | limit: 30 per minute | Private counts across the caller’s joined consultations, with one two-second Polis aggregate query. |
| GET | `/api/v1/reminder-settings` | limit: 120 per minute | local; the signed-in person's own participations and reminder choices (#576 part b) |
| PUT | `/api/v1/reminder-settings/<slug>` | limit: 30 per minute | local write of the caller's own reminder choices for one consultation; each tick on the page is one call |
| POST | `/api/v1/reminder-mail-check` | limit: 3 per minute | the "check again" button for the caller's own paused wiki-mail (#580): for a paused person, one read at the MediaWiki API of each wiki they joined a consultation on, then Meta (two wikis today, up to 10 s each); for anyone else a local read and no upstream call |

## Participant — `/api/v1/conversations/<slug>/*`

| Method | Route | Limit | What a call costs |
|---|---|---|---|
| GET | `/api/v1/conversations/<slug>/about` | limit: 120 per minute | local; Polis Postgres read for a signed-in participant |
| GET | `/api/v1/conversations/<slug>/workspace` | limit: 120 per minute | Polis Postgres and Particiapi reads |
| GET | `/api/v1/conversations/<slug>/moderation-log` | limit: 120 per minute | local read of the log; Polis moderation reads for statement and argument text, including the informed round where applicable (#549) |
| GET | `/api/v1/conversations/<slug>/outputs/<output_key>` | limit: 120 per minute | local; the argument map after the Arguments phase also makes a Polis Postgres read (which statements are hidden) and loads every argument with its votes |
| GET | `/api/v1/conversations/<slug>/identity-reveal` | no limit, because it needs a signed-in participant who joined, and it is a local read | local |
| POST | `/api/v1/conversations/<slug>/identity-reveal` | limit: 5 per minute | local write |
| GET | `/api/v1/conversations/<slug>/participation-entry` | limit: 30 per minute | local; canivote eligibility check on a wiki-based consultation when no fresh verdict is stored. Keyed per account, because it may ask canivote for an account that has not joined (#406 part b) |
| GET | `/api/v1/conversations/<slug>/pseudonym-suggestions` | limit: 30 per minute | local; canivote eligibility check on a wiki-based consultation when no fresh verdict is stored |
| POST | `/api/v1/conversations/<slug>/participation` | limit: 10 per minute | local write; canivote eligibility check |
| GET | `/api/v1/conversations/<slug>/access-code` | limit: 120 per minute; 600 per minute | public; a local read of one consultation's title, for the code page. 404 unless the consultation takes access codes. The second value is the site-wide ceiling for unauthenticated entry (see above): one shared count, so dropping the session cookie does not reset it |
| POST | `/api/v1/conversations/<slug>/access-code` | limit: 3 per minute; 600 per minute | public; a local lookup, and a local write when the code signs someone in. The first value is the failed-attempt budget: only a wrong or unusable code spends it, per browser session (or signed-in account) and consultation, so people with a valid code never meet it (`VOUCHER_SESSION_FAILURE_LIMIT` overrides the value). Its breach answers 429 `access_code_throttled` with `Retry-After`. The second value is the site-wide ceiling for unauthenticated entry, shared with `/login` and `/oauth-callback` |
| POST | `/api/v1/conversations/<slug>/practice-consent` | limit: 10 per minute | local write, once per conversation (the practice consultation's licence tick) |
| POST | `/api/v1/conversations/<slug>/explore/packs` | limit: 60 per minute | Private pack review or comparison |
| GET | `/api/v1/conversations/<slug>/explore` | limit: 180 per minute | Particiapi read |
| PUT | `/api/v1/conversations/<slug>/statements/<int:statement_id>/vote` | limit: 180 per minute | two Particiapi calls (statement list, then the vote) |
| POST | `/api/v1/conversations/<slug>/statement-checks/<criterion>` | limit: 120 per minute; 30 per minute | All checks share the first budget per client. The second applies only to the optional similarity comparison (#694). See [draft checks](#draft-checks). |
| POST | `/api/v1/conversations/<slug>/statements` | limit: 20 per minute | Particiapi write; may call Polis moderation |
| GET | `/api/v1/conversations/<slug>/arguments` | limit: 120 per minute | Particiapi read |
| POST | `/api/v1/conversations/<slug>/featured-statements/<int:featured_statement_id>/arguments` | limit: 20 per minute | local write |
| PUT | `/api/v1/conversations/<slug>/featured-statements/<int:featured_statement_id>/contributions/<side>/skip` | no limit, because it is a local write of one state row per featured statement and side, and repeating it changes nothing | local write |
| PUT | `/api/v1/conversations/<slug>/arguments/<int:argument_id>/priority` | no limit, because it is a local toggle bounded by the participant's priority budget, with no upstream call | local write |
| GET | `/api/v1/conversations/<slug>/reasons` | limit: 120 per minute | Particiapi read |
| PUT | `/api/v1/conversations/<slug>/reasons/<int:reason_id>` | limit: 120 per minute | local write; ticks in the Arguments beta have no budget (#400) |
| PUT | `/api/v1/conversations/<slug>/featured-statements/<int:featured_statement_id>/reasons-done` | limit: 120 per minute | local write |
| GET | `/api/v1/conversations/<slug>/informed-voting` | limit: 120 per minute | local; Particiapi read; one Polis Postgres read of the participant's own answers when a card is answered (2 second statement limit, 5 second connect limit, no retry, not stored; a Polis database that stops answering on an open connection holds the request about 10 seconds, up to about a minute if it stops after receiving the query) |
| PUT | `/api/v1/conversations/<slug>/featured-statements/<int:featured_statement_id>/informed-vote` | limit: 30 per minute | Phase 6 vote through Particiapi |
| GET | `/api/v1/conversations/<slug>/results` | limit: 120 per minute | Polis and Particiapi reads; public once results are published. For someone who joined, also their own answers from the Polis database: one read, 2 second limit, never stored. In a consultation of 25 or more, the full view adds one aggregate read of answer combinations (5 second limit, cached with the other aggregates; a failed read is not repeated for 10 seconds); the final report after close adds one of answers kept or changed between the rounds, for every reader (cached the same way), and for someone who joined their own Explore answers |
| POST | `/api/v1/conversations/<slug>/results/regeneration` | limit: 10 per minute | site admins only (#759): Polis and Particiapi reads as for building the report twice (organizers' and public copy), the moderation snapshot taken again, one local write and one audit row |
| GET | `/api/v1/conversations/<slug>/results/versions/<int:version_id>` | limit: 60 per minute | public after close (#766): local reads of one stored report version, no Polis read |
| POST | `/api/v1/conversations/<slug>/results/versions/<int:version_id>/withdrawal` | limit: 10 per minute | site admins only: one local write and one audit row, then a read of the current report |
| GET | `/api/v1/conversations/<slug>/results/versions/<int:version_id>/pdf` | limit: 30 per minute | public after close (#766), reads a stored PDF attachment |
| GET | `/api/v1/conversations/<slug>/intermediate-results` | limit: 120 per minute | Polis and Particiapi reads; may queue a Polis math recompute |
| POST | `/api/v1/conversations/<slug>/flags` | limit: 10 per minute | local write |

### Draft checks

Draft checks run in parallel. The browser allows **four seconds for the whole group**,
keeps completed hints and drops timed-out or refused checks. Submit has a separate
budget of 20 requests per minute. English, Dutch and French offer up to five checks
(question, framing, contact details, topic and optional similarity). The shared 120
requests allow 24 complete passes per minute, or 30 when similarity is disabled.
Only similarity reads other statements. Its own ceiling of 30 per minute prevents
one client spending the entire 120 on comparisons (#694).

The text-only checks work on one validated draft (280 characters, 1,000 code points).
Similarity stays off unless its threshold is set. It uses up to 2,000 recent approved
or waiting texts, newest first. For rewordings the app selects up to 2,000 recent sibling
IDs before the moderation filter. A hidden sibling can therefore reduce that set.
The draft never goes to the statistics database. The query reads no votes.

- PostgreSQL gets a 500 ms statement timeout without retry, leaving most of the browser
  budget for network and request handling. This is a query limit. Connecting, returning
  data and looking up sibling IDs in the app database can take longer. A rare parent
  with many unrelated rewordings in the same consultation can still require a scan.
- Local comparison gets 150 ms, roughly twice the typical time for the synthetic
  near-matches below. The clock is checked between candidates, so one comparison can
  finish after the deadline. A timeout drops the hint. A perfect score ends the search
  immediately because an older statement cannot win a tie.

From `v2`, run `python -m tools.benchmark_draft_checks`. The table shows median CPU
milliseconds over three runs on one development machine using Python 3.12. The
historical measurements predate the topic check. Current English runs include four
local checks. Inputs are synthetic. Near-matches differ in the last seven characters of a 280-character
draft. The benchmark includes generating the candidate rows but excludes HTTP and
database time. It does not measure concurrent production capacity.

| Case | Before #694 | With bounded comparisons |
|---|---:|---:|
| 100 drafts, three local checks each | 4.57 | 3.72 |
| 32 near-matches | 5.41 | 0.99 |
| 2,000 near-matches | 327.92 | 73.75 |
| 20,000 near-matches | 365.19 | 67.71 |
| 20,000 unrelated statements | 29.18 | 3.35 |

The old comparison sorted every candidate before taking the first 2,000.
The new one consumes only the newest 2,000 and skips full scoring when the
similarity upper bound cannot beat the newest matching statement.

Both columns were measured while the comparison still ignored common letters in texts of
200 characters or more (`autojunk`), which made long near-matches score far too low. With
that switched off, a run on another machine (2026-12-30) gave 2.5 ms for 32 near-matches,
89 ms for 2,000 and 94 ms for 20,000, against 1.6, 92 and 91 ms before on the same machine:
no real difference, and still within the 150 ms.

## Admin — `/api/v1/admin/*`

Every route here needs a role: site admin, or a moderator or organizer role on that
consultation (see the authorization matrix). The reason "staff only" below means: the
caller must hold that role, and the console's traffic is a handful of staff people, so
volume from normal use is small. It does not cover a staff account that is scripted or
taken over; R3, R4 and R5 are where that matters most.

Many admin writes answer with the consultation's lifecycle payload, which reads Polis
stats and Particiapi results; "plus a lifecycle read" marks those.

| Method | Route | Limit | What a call costs |
|---|---|---|---|
| GET | `/api/v1/admin` | no limit, because staff only (site admin), and it is a local read | local |
| GET | `/api/v1/admin/tasks` | limit: 30 per minute | local and one bulk count of pending statements in Polis |
| GET | `/api/v1/admin/home` | no limit, because staff only (any role), and it runs once per console visit | local; Polis Postgres count of pending statements |
| GET | `/api/v1/admin/eligibility-policies` | no limit, because staff only (organizer), and canivote's list is cached per process | canivote on a cache miss |
| POST | `/api/v1/admin/conversations` | no limit, because staff only (site admin), and each call is a deliberate create | creates a Polis conversation |
| GET | `/api/v1/admin/conversations/<int:conversation_id>/audit` | limit: 60 per minute | Filtered consultation log. Read from the audit and account tables, 50 events per page. |
| GET | `/api/v1/admin/conversations/<int:conversation_id>/activity` | limit: 60 per minute | Organizer Overview history. Local daily join totals and management events, plus a two-second PostgreSQL aggregate query per visible voting round. |
| GET | `/api/v1/admin/conversations/<int:conversation_id>` | no limit, because staff only (moderator) | Polis stats and Particiapi results |
| DELETE | `/api/v1/admin/conversations/<int:conversation_id>` | no limit, because staff only (site admin), and it deletes only an empty consultation | Polis vote count; closes and hides the Polis conversation |
| GET | `/api/v1/admin/conversations/<int:conversation_id>/termination` | no limit, because staff only (site admin) | Polis Postgres vote count |
| PUT | `/api/v1/admin/conversations/<int:conversation_id>/archive` | no limit, because staff only (site admin), and it is an idempotent flag | local write, plus a lifecycle read |
| PUT | `/api/v1/admin/conversations/<int:conversation_id>/pause` | no limit, because staff only (site admin), and it is an idempotent flag | local write, plus a lifecycle read |
| PUT | `/api/v1/admin/conversations/<int:conversation_id>/schedule` | no limit, because staff only (organizer), and it stores dates | local write, plus a lifecycle read |
| PUT | `/api/v1/admin/conversations/<int:conversation_id>/phases` | no limit, because staff only (site admin), and it stores the phase set | local write, plus a lifecycle read |
| PUT | `/api/v1/admin/conversations/<int:conversation_id>/phase` | limit: 3 per minute | local write; may set the Polis visualisation type or create the Phase 6 Polis conversation; plus a lifecycle read |
| POST | `/api/v1/admin/conversations/<int:conversation_id>/phase6-initialization` | limit: 3 per minute | creates a Polis conversation and seeds it; refused once initialised |
| POST | `/api/v1/admin/conversations/<int:conversation_id>/publication` | no limit, because staff only (site admin), and it publishes one report | local write, plus a lifecycle read |
| POST | `/api/v1/admin/conversations/<int:conversation_id>/participation-end` | no limit, because staff only (organizers and site admins), and it ends participation in one consultation once | local write, a Polis visibility sync, and a lifecycle read |
| GET | `/api/v1/admin/conversations/<int:conversation_id>/report-preview` | limit: 60 per minute | Polis and Particiapi reads |
| PUT | `/api/v1/admin/conversations/<int:conversation_id>/recommendation-tier` | no limit, because staff only (organizer), and it stores one value | local write |
| PUT | `/api/v1/admin/conversations/<int:conversation_id>/reminder-channels` | no limit, because staff only (organizer), and it stores one value | local write |
| PUT | `/api/v1/admin/conversations/<int:conversation_id>/new-statements` | no limit, because staff only (organizer), and it stores one value | local write |
| PUT | `/api/v1/admin/conversations/<int:conversation_id>/beta-features/<feature>` | no limit, because staff only (organizer), and it stores one value | local write |
| GET | `/api/v1/admin/conversations/<int:conversation_id>/configuration` | no limit, because staff only (organizer) | local and Polis database read |
| GET | `/api/v1/admin/conversations/<int:conversation_id>/settings` | no limit, because staff only (moderator), and it is a local read | local |
| PUT | `/api/v1/admin/conversations/<int:conversation_id>/settings` | no limit, because staff only (organizer), and it stores settings | local write; canivote list on a cache miss |
| GET | `/api/v1/admin/conversations/<int:conversation_id>/roles` | no limit, because staff only (moderator), and it is a local read | local |
| PUT | `/api/v1/admin/conversations/<int:conversation_id>/roles/<int:participant_id>` | no limit, because staff only (site admin), and it replaces one person's roles | local write |
| GET | `/api/v1/admin/conversations/<int:conversation_id>/participants` | no limit, because staff only (moderator) | local; Polis Postgres progress per participant; never a request to canivote (the wiki-based labels read stored checks, and name a rule only from an already cached policy list) |
| PUT | `/api/v1/admin/conversations/<int:conversation_id>/participants/<int:participant_id>/access` | no limit, because staff only (moderator), and it sets one participant's ban state | local write |
| GET | `/api/v1/admin/conversations/<int:conversation_id>/invitations` | no limit, because staff only (moderator), and it is a local read | local |
| PUT | `/api/v1/admin/conversations/<int:conversation_id>/invitations` | no limit, because staff only (organizer), and it adds invitations to the local list | local write |
| DELETE | `/api/v1/admin/conversations/<int:conversation_id>/invitations/<int:invite_id>` | no limit, because staff only (organizer), and it removes one row | local write |
| GET | `/api/v1/admin/conversations/<int:conversation_id>/access-code-batches` | no limit, because staff only (moderator), and it is a local read of counts | local |
| POST | `/api/v1/admin/conversations/<int:conversation_id>/access-code-batches` | limit: 5 per minute | local write: one row per new code, at most 20000 a request (the command line's cap). The answer holds the new codes, once, with `no-store` |
| POST | `/api/v1/admin/conversations/<int:conversation_id>/access-code-imports` | limit: 5 per minute | local write: one row per imported code (at most 20000 lines a request), after one lookup per 500 lines. The body holds codes: no refusal repeats it. The answer counts duplicates, so an organizer can learn from it whether a code exists here (each code not yet there is added by the try); the limit bounds requests, not codes tried |
| POST | `/api/v1/admin/conversations/<int:conversation_id>/access-code-batches/<int:batch_id>/withdrawal` | limit: 10 per minute | local write: one update over the batch's unused codes |
| POST | `/api/v1/admin/conversations/<int:conversation_id>/access-code-withdrawals` | limit: 10 per minute | local lookup and at most one row written. The body holds a code. Every code gets the same answer, apart from whether somebody had joined with it, and a try that hits a code withdraws it. This limit does not bound finding out whether a code exists: the import route above answers that for many codes a request |
| POST | `/api/v1/admin/conversations/<int:conversation_id>/participants/<int:participant_id>/access-withdrawal` | limit: 30 per minute | local write: at most one row |
| GET | `/api/v1/admin/conversations/<int:conversation_id>/statements` | no limit, because staff only (moderator) | Particiapi and Polis reads |
| POST | `/api/v1/admin/conversations/<int:conversation_id>/statements` | limit: 30 per minute | Polis write (adds and approves a seed statement) |
| POST | `/api/v1/admin/conversations/<int:conversation_id>/statement-imports` | limit: 10 per minute | Polis writes, one per imported row. A list that gets advice takes two requests: the review, which writes nothing, and the import |
| PUT | `/api/v1/admin/conversations/<int:conversation_id>/statement-moderation-policy` | no limit, because staff only (organizer), and it stores one mode | Polis write (strict moderation on or off) |
| PUT | `/api/v1/admin/conversations/<int:conversation_id>/statements/<int:statement_id>/moderation` | no limit, because staff only (moderator), and a moderator works through a queue one click at a time, which a tight limit would interrupt | Particiapi and Polis reads, then a Polis write |
| PUT | `/api/v1/admin/conversations/<int:conversation_id>/statements/<int:statement_id>/meta` | no limit, because staff only (moderator), and it sets one flag | Particiapi and Polis reads, then a Polis write |
| GET | `/api/v1/admin/conversations/<int:conversation_id>/featured-statements` | no limit, because staff only (moderator) | Polis Postgres read |
| PUT | `/api/v1/admin/conversations/<int:conversation_id>/featured-statements/<int:statement_id>` | no limit, because staff only (moderator), and selecting the same statement again returns the existing selection | Particiapi read, local write |
| DELETE | `/api/v1/admin/conversations/<int:conversation_id>/featured-selections/<int:featured_id>` | no limit, because staff only (moderator), and it removes one row | local write |
| PUT | `/api/v1/admin/conversations/<int:conversation_id>/featured-selections/<int:featured_id>/text` | no limit, because staff only (organizer), and it corrects one row | Polis Postgres approval check and local write |
| PUT | `/api/v1/admin/conversations/<int:conversation_id>/statements/<int:statement_id>/text` | no limit, because staff only (organizer), and it corrects one row | Polis Postgres approval check and local write |
| PUT | `/api/v1/admin/conversations/<int:conversation_id>/featured-arguments/<int:argument_id>` | no limit, because staff only (moderator), and it sets one flag | local write |
| POST | `/api/v1/admin/conversations/<int:conversation_id>/featured-selections/<int:featured_id>/reasons` | no limit, because staff only (organizer), and it stores one reason | local write |
| DELETE | `/api/v1/admin/conversations/<int:conversation_id>/featured-arguments/<int:argument_id>` | no limit, because staff only (moderator), and it clears one flag | local write |
| GET | `/api/v1/admin/conversations/<int:conversation_id>/flags` | no limit, because staff only (moderator) | local; Particiapi read for statement text |
| PUT | `/api/v1/admin/conversations/<int:conversation_id>/flags/<int:flag_id>/resolution` | no limit, because staff only (moderator), and it resolves one flag | local write |
| GET | `/api/v1/admin/conversations/<int:conversation_id>/reminder-dry-run` | no limit, because staff only, and it is a local read | local |
| POST | `/api/v1/admin/conversations/<int:conversation_id>/reminder-dry-runs` | limit: 6 per minute | builds reminder messages |
| POST | `/api/v1/admin/conversations/<int:conversation_id>/reminder-staff-sends` | limit: 6 per minute | sends messages to a wiki |
| GET | `/api/v1/admin/conversations/<int:conversation_id>/participant-reminders` | no limit, because staff only (site admin), and it is a local read | local; counts only |
| POST | `/api/v1/admin/conversations/<int:conversation_id>/participant-reminders` | limit: 6 per minute | local write: queues one reminder for a day |
| POST | `/api/v1/admin/conversations/<int:conversation_id>/participant-reminders/<int:reminder_id>/runs` | limit: 6 per minute | runs the reminder batch for one reminder, in dry run; takes the run lock |
| GET | `/api/v1/admin/conversations/<int:conversation_id>/updates-download` | no limit, because staff only (site admin), and it is a local read of two counts | local |
| POST | `/api/v1/admin/conversations/<int:conversation_id>/updates-downloads` | limit: 6 per minute | local read; hands out usernames and writes an audit row per download (#323) |
| GET | `/api/v1/admin/labels` | no limit, because site admins only read the local label library | local |
| POST | `/api/v1/admin/labels` | no limit, because only site admins create labels | local write |
| PUT | `/api/v1/admin/labels/<int:label_id>` | no limit, because only site admins edit labels | local write |
| DELETE | `/api/v1/admin/labels/<int:label_id>` | no limit, because only site admins delete labels | local write |
| PUT | `/api/v1/admin/conversations/<int:conversation_id>/labels` | no limit, because only site admins assign labels | local write |
| PUT | `/api/v1/admin/conversations/<int:conversation_id>/listing` | no limit, because a site admin sets a personal preference | local write |
| POST | `/api/v1/admin/global-admin-grants` | no limit, because staff only (site admin), and it grants one person | local write |
| PUT | `/api/v1/admin/global-admins/<int:participant_id>` | no limit, because staff only (site admin), and it sets one person | local write |
| GET | `/api/v1/admin/reminder-test` | no limit, because staff only (site admin), and it is a local read | local |
| POST | `/api/v1/admin/reminder-test-sends` | limit: 6 per minute | sends a message to a wiki |

---

## Decided by the owner (2026-11-29)

R1 to R5 were do-or-drop gaps. The owner decided all five: do. They are built in #350
part b, and the rows above state them.

| Gap | Route | Decided limit |
|---|---|---|
| R1 | `PUT /api/v1/conversations/<slug>/statements/<int:statement_id>/vote` | 180 per minute per participant (matches the explore read next to it) |
| R2 | `GET /api/v1/conversations` | 120 per minute |
| R3 | `POST /api/v1/admin/conversations/<int:conversation_id>/statements` (single seed-statement add) | 30 per minute |
| R4 | `POST /api/v1/admin/conversations/<int:conversation_id>/phase6-initialization` | 3 per minute |
| R5 | `PUT /api/v1/admin/conversations/<int:conversation_id>/phase` | 3 per minute |

Why each gap mattered, kept from the inventory:

- **R1.** The highest-volume write in the product; each call makes two Particiapi requests.
- **R2.** Public, called on every home page view; adds a Polis Postgres query for a signed-in
  participant. Before login the Toolforge key is the browser session, so a client that
  drops its cookie gets a fresh bucket each time; the limit mainly stops one signed-in
  account or one session from looping.
- **R3.** Adds one seed statement to Polis per call, and moderators can call it. The bulk
  import next to it is limited to 5 per minute, so the single add was the unlimited way to
  write many statements.
- **R4.** Creates and seeds a Polis conversation. An attempt that fails after the Polis
  conversation is created (for example a seed is refused, or the save fails) leaves it behind,
  so retrying such a failure leaves one per try. An attempt refused before that leaves none.
- **R5.** The phase move into Phase 6 runs the same init as R4
  (`advance_conversation_phase` calls `_init_phase6` when no Phase 6 Polis conversation
  exists yet), so the same failure leaves the same orphan.

Also decided for part b:

- **Guard test.** It comes back: every route under `/api/v1` needs a row in this file. The
  test reads the limits through a small public helper, not Flask-Limiter internals.
- **No `default_limits` switch.** Opt-in stays; `default_limits=[]` is not replaced by a
  default value plus overrides.
- Per-participant keying is already in place on Toolforge (see "Who a bucket belongs to");
  off Toolforge the key stays the client address.
