# Data model reference

> **Tracks-code reference — derived from `v2/db.py`; tables and columns last compared with it
> on 2026-12-21 (migration head `b759c0de0001`).**
> Regenerate whenever the schema changes (a new migration or model edit). This is the
> app's own database — the **identity + argument-mapping layer**. Votes, statements, and
> clusters live in Polis/Postgres, *not* here; see
> [`spec_architecture.md`](spec_architecture.md) for the full data-ownership split.

## Conventions

- **Datetimes are naive UTC.** Every `DateTime` stores UTC with no tzinfo
  (`datetime.now(timezone.utc)` on write); SQLite and MySQL both ignore
  `DateTime(timezone=True)`.
- **Enumerations:** `ACCESS_POLICIES = ('public', 'invite_only', 'demo')`;
  `ADMIN_ROLES = ('moderator', 'organizer')` — conversation-scoped only, site-wide admin is
  `Participant.is_global_admin`; `ARGUMENT_SIDES = ('pro', 'con')`.
- **Store:** MariaDB (ToolsDB) in production, SQLite in dev.

## Tables

### `participants` — one row per account (Wikimedia or voucher)
`id` PK · `mw_user_id` int nullable unique · `mw_username` str(255) nullable ·
`account_kind` str(32)=`wikimedia` · `conversation_id` FK→conversations (CASCADE) nullable ·
`xid` str(64) not-null unique · `xid_key_version` int=2 · `is_demo` bool=F ·
`is_global_admin` bool=F · `created_at`.
- **`account_kind`** is `wikimedia` or `voucher` (#368), an open string so a new login
  method needs no migration. Wikimedia accounts carry `mw_user_id`/`mw_username` and no
  `conversation_id`. Voucher accounts carry neither Wikimedia field and set
  `conversation_id` to the one conversation they may enter; the shared access check
  refuses them everywhere else. Their xid subject is `voucher:<random 128-bit id>`, never
  in the `mw:` space.
- **`xid` = `HMAC(secret, subject)`, versioned by `xid_key_version`** — the opaque token
  passed to Particiapi. Version 1 was `sha256(mw_user_id)` (legacy, plain and
  enumerable — MW user IDs are sequential); version 2 (current default) is a keyed HMAC
  and is not recomputable without the deployment secret. *(pending — v1 rows predating
  the HMAC scheme still carry the reversible hash; rotating them is tracked at
  [#96](https://github.com/lgelauff/wiki-polis/issues/96).)*
- `is_demo` marks synthetic, session-scoped participants auto-created for `demo`
  access-policy conversations (see `ACCESS_POLICIES`) — no real Wikimedia account behind them.

### `feature_preferences` — optional interface features (#677)
`participant_id` FK→participants (CASCADE) · `feature` str(64) · `enabled` bool.
The primary key is (`participant_id`, `feature`). Only explicit choices have a row.
`services/feature_preferences.py` defines the supported features and their defaults.
No participation, pseudonym, opinion or draft is recorded here.

### `conversations`
`id` PK · `slug` unique · `polis_id` unique (Polis zinvite) · `title` · `short_title`
(nullable; a few words for mails and reminders, #688) · `language`
str(10)='en' (BCP-47) · `intro_text` / `outro_text` (Markdown, nullable; rendered and cleaned when read, #631) ·
`active` bool=T · `paused` bool=F · `access_policy` str(20)='public' · `created_at` ·
`closed_at` (nullable).
- Phase toggles, all bool=F: `phase_submission`, `phase_personal_results`,
  `phase_argument_mapping`, `phase_cleanup`, `phase_public_results`, `phase_informed_voting`.
  - `phase_cleanup`: a passive phase between argument mapping and informed voting
    (#163) — participants do nothing; the organizer moderates arguments before the
    second voting round.
  - `phase_informed_voting`: Phase 6, a second independent voting round on featured
    statements only, with arguments shown inline. Enabling this triggers creation of a
    dedicated Polis conversation (see `phase6_polis_conversation_id`).
- `phase_route` str(32)='default_7' · `recommended_quantities` JSON nullable, default `{}`.
- `scheduled_transition_at` (nullable) · `scheduled_transition_target` str(32) nullable ·
  `scheduled_transition_frozen` bool=F · `scheduled_close_statements` bool=F. The last flag
  marks a pending closure of new statements 24 hours before Explore ends. The scheduler
  clears it when it applies the closure. Clearing the schedule also clears the pending flag.
- `new_statements_closed` bool=F. Set manually or by the scheduler. Blocks new participant
  statements while leaving votes, rewording suggestions and staff seeding available.
- `report_filter_snapshot` JSON nullable. Stores `excluded_tids` and `excluded_pids` for the
  reported Polis round. Explore-only publications add `round: "submission"`. For older
  Explore-only publications without that marker, the report reads the current moderation
  decisions from Explore, since the original snapshot only covered informed voting.
  It also holds `explore_meta`, saved at publication: the Explore meta statements (`tid`,
  `text`), their overall counts and each Explore group's answers to them (`groups` is null
  when Polis had no groups). The published report builds its meta statements from it;
  without it the report reads Polis live (B3-P20 a).
- **Who can take part (#427):** `gated` bool=F · `gating_type` str(32) nullable (the kind of
  gate, e.g. `wiki_based`) · `access_request_text` nullable · `announce` bool=F (lists a gated
  consultation on the home page while people can still join) · `information`, `results_shared`
  and `show_usernames`, all bool=F: stored by the settings endpoint, but nothing reads them.
  They restrict nothing; the final report is public whatever `results_shared` says.
- `statement_moderation_policy` str(20)='moderate' (`moderate`|`auto_approve`; NULL only on
  older rows, which take over the current Polis setting when first reconciled): whether new
  participant statements wait for approval.
- `new_statements_closed` bool=F (#304): participants may no longer submit a new statement;
  rewordings, votes and staff seeding stay open.
- **Join-time eligibility gate (#146):** `eligibility_event_id` str(80) nullable ·
  `eligibility_label` str(255) nullable. The policy is checked only when the consultation's
  access is wiki-based (`gating_type='wiki_based'`); a save under any other access clears
  both (#406 part b). Since #530 the id is a canivote policy id chosen from
  canivote's `GET /policies`; a save refuses any other new value. The label names the
  policy for participants: the policy's title unless the organizer rewords it.
- **Phase 6 Polis mapping:** `phase6_polis_conversation_id` str(50) nullable — the
  dedicated Phase 6 Polis conversation id, set once Phase 6 is initialised by the admin.
  Unique (`uq_conversations_phase6_polis_conversation_id`) — enforces one Phase 6 Polis
  conversation per wiki-polis conversation (a double-init race raises `IntegrityError`
  instead of silently overwriting).
- `argument_vote_method` str='kApproval' · `argument_vote_data` JSON, default `{'K': 2}`.
  The method is the version of the Arguments step: `kApproval` is the current one, `openApproval` the
  beta (#400), which has no limit `K`. Set under Settings › Beta (`services/beta_features.py`).
  `argument_vote_data.explore_pack_results` = `true` shows the results of each Explore pack while
  Explore runs (beta, #505), set in the same place; absent means off. A duplicate does not take it over.
- **Constraint:** `closed_at IS NULL OR (active=0 AND paused=0)` — a permanently closed
  conversation can't be active or paused.
- `paused` is reversible and does **not** start the reveal clock; `closed_at` is set on
  permanent close (irreversible) and drives the reveal timeline.
- **Reminders (#577):** `reminder_wiki` str(32)='metawiki' (the wiki the bot sends from) ·
  `reminder_channels` str(8)='email' (`email`|`talk`|`both`: the channels the organizer allows) ·
  `reminder_talk_names_consultation` bool=F (a talk-page note is public, so it names the
  consultation only when this is on).

### `published_reports` and `published_report_pdfs` (#759, #766)

Each publication or regeneration inserts a version keyed by `id`, linked to
`conversation_id`. The most recent ID is current. The two JSON documents
`full_payload` and `public_payload` hold the organizers' and public snapshots.
Reader-specific answers and names are added per request. `built_at` dates each
version and `regenerated_at` is set only for a regenerated report.

Migration `b84afc5812ad` adds one optional PDF per version. The sole key,
`published_report_pdfs.report_id`, references the version and cascades on deletion.
`content` holds the immutable public file (MEDIUMBLOB on MariaDB). A missing row
means no file is available. Migration `dfc92a465b81` adds the nullable
`published_reports.pdf_last_attempt_at` to rotate failed worker batches.
Migration `c1d766ab40e2` adds the nullable `published_reports.withdrawn_at`.
See [PDF operations](docs/guide_pdf-preflight.md).

### `participations` — one row per (participant, conversation)
`id` PK · `participant_id` FK→participants (**RESTRICT**) · `conversation_id`
FK→conversations (CASCADE) · `pseudonym` str(80) · `accepted_at` · `notify_email`
bool=F (deprecated) · `notify_talk_page` bool=F (deprecated) · `public_username` (nullable) · `revealed_at`
(nullable) · `new_stmt_ids` JSON=[] · `last_engagement` nullable · `phase6_card_order`
JSON nullable · `eligibility_status` str(16) nullable (deprecated) ·
`eligibility_checked_at` nullable (deprecated) · `eligibility_detail` JSON nullable
(deprecated) · `consent_at` nullable · `consent_version` str(80) nullable.
- **Constraints:** unique `(participant_id, conversation_id)`; unique `pseudonym`
  (platform-wide, never reused/deleted); check `pseudonym = LOWER(pseudonym)`.
- `public_username` / `revealed_at` record the opt-in reveal. Per D-PRIV, a reveal is
  **permanent** and is not nullified by the app.
- `new_stmt_ids` = Polis statement IDs of new statements this participant submitted;
  quota used = `len(new_stmt_ids)`, slots consumed at submit time and never returned.
- `last_engagement` records recent meaningful actions only; passive page views are not tracked.
- `phase6_card_order` = list of `FeaturedStatement` IDs in the order shown to this
  participant in the informed-voting tab; set once on first visit and stable across
  reloads (same pattern as `ArgumentSideState.argument_order`).
- `eligibility_status`, `eligibility_checked_at`, `eligibility_detail` are **deprecated**
  (#406): the old join-time eligibility copy (#146). The application no longer reads or
  writes them; new rows leave them NULL, older rows keep their values. The verdict lives
  in `eligibility_verdicts`. A later migration drops them once that table is proven in
  production.
- `consent_at` / `consent_version` record when the participant ticked the join page's
  consent box (which grants the CC0 licence) and to which wording:
  `<message key>@<first 8 hex of the sha256 of the English text>`, e.g.
  `accept-consent@1a2b3c4d` (#517). The key is the one the account kind is shown, chosen
  on the server: `accept-consent` for a Wikimedia account, `accept-consent-voucher` for a
  code account (#454b). NULL on rows from before #517 (no backfill).
  A practice (demo) auto-join stays NULL until the participant ticks the consent in the
  conversation, which is asked once, before the next contribution; until then every
  contribution write is refused (`consent_required`, #518). A row from before #517 in a
  real conversation, including one carried over when a practice conversation became real,
  is asked the same way: what it contributed stands, and the tick is asked once, before
  its next contribution (Q73). A practice guest or code account is recorded against
  `accept-consent-voucher`, which has no Wikimedia-username clause. A NULL row does not
  block switching a practice conversation to a real one.

### `conversation_bans`
`id` PK · `conversation_id` FK (CASCADE) · `participant_id` FK (CASCADE) ·
`banned_by_id` FK→participants (**SET NULL**) · `summary` · `created_at` ·
`lifted_at` nullable · `lifted_by_id` FK→participants (**SET NULL**) ·
`lift_summary`.
- Active ban = `lifted_at IS NULL`. Bans are conversation-scoped; existing content
  remains and is handled separately by moderation.

### `content_flags`
`id` PK · `conversation_id` FK (CASCADE) · `participant_id` FK→participants
(**SET NULL**) · `content_type` enum(`statement`, `argument`) · `statement_tid`
nullable · `argument_id` FK→arguments (CASCADE) nullable · `category`
enum(`personal_attack`, `privacy`, `off_topic`, `other`, `unclear`) · `detail` nullable ·
`status` enum(`open`, `resolved`) · `created_at` · `resolved_at` nullable ·
`resolved_by_id` FK→participants (**SET NULL**) · `resolution_note` nullable.
- Target invariant: statement flags store `statement_tid` and no `argument_id`;
  argument flags store `argument_id` and no `statement_tid`.
- A statement can be flagged as `unclear` before voting or after any choice. This is
  independent of the vote, and does not populate `statement_pass_signals`.
- The admin queue does not display flagger identity; moderators review the target,
  reason, optional note, and timestamp.

### `voucher_batches` (#368)
`id` PK · `conversation_id` FK (CASCADE) · `label` str(255) nullable · `created_at` ·
`link_resume_until` nullable (#412: after this time a used code's link no longer signs its
holder back in, and the code must be typed; NULL = no end).

### `voucher_codes` (#368)
`id` PK · `batch_id` FK→voucher_batches (CASCADE) · `code_hmac` str(64) unique ·
`status` str(16)=`unused` · `participant_id` FK→participants (**SET NULL**) nullable unique ·
`reserved_until` · `redeemed_at` · `revoked_at` · `expires_at` (all nullable) · `created_at`.
- **The raw code is never stored.** `code_hmac = HMAC-SHA256(VOUCHER_HMAC_SECRET or
  SECRET_KEY, "voucher:{conversation_id}:{normalised code}")`, so the same string in two
  conversations gives two rows — which is how one organizer-made list is imported into
  several processes. Codes are either generated (12 characters of Crockford base32, no
  I, L, O, U) or imported (5–64 ASCII letters and digits, as the organizers made them;
  a code already in the conversation is skipped). Normalising only upper-cases and strips
  spaces and hyphens; entry accepts any shape and just looks the code up.
- **`status`** is one of `unused` · `reserved` · `redeemed` · `revoked` (CHECK constraint).
  Redemption claims an `unused` row (or one whose reservation lapsed) with a conditional
  UPDATE, and links the new voucher account in the same transaction. Nothing sets
  `reserved` yet; it is kept for a reserve-until-joined step.
- **A redeemed code keeps authenticating its account** (#412): entering it again resumes
  that account. `expires_at` limits redemption only. A redeemed row whose participant was
  deleted (`participant_id` now NULL) can never be claimed again.
- **Access** is granted only through a `redeemed` row of the same conversation pointing
  at the account; `revoked` refuses with `access-voucher-revoked`, whatever the gating type.
  Once the account has joined, the code admits it under every gating type (#556).

### `conversation_invites`
`id` PK · `conversation_id` FK (CASCADE) · `mw_username` · `mw_user_id` nullable ·
`invited_by` nullable · `created_at`. Unique `(conversation_id, mw_username)`.
- **The invite-only check matches `mw_user_id`**, the stable Wikimedia id (#405), not the
  username. Names are stored in MediaWiki's canonical form (underscores as spaces, first
  letter upper-case, otherwise exact), and an invitation is bound to an existing account
  only on an exact name match. An invitation without an id is claimed by the first
  account that logs in with exactly that canonical name
  (`services.invites.claim_username_invites`, run on every login); once it has an id it is
  never re-bound. Names are compared in Python, not by the column collation, which on
  MariaDB ignores case and accents ("Alice" and "ALICE" are different accounts).
- **A change of access adds rows** for the people who joined and have access
  (`services.invites.invite_joined_people`, #556), with `invited_by` `access-change`. The
  roster leaves these, and the `migration` rows, out for a moderator who does not organize
  (`services.invites.AUTOMATIC_INVITERS`) and gives their number. The settings
  audit event then carries the count as `invited`; its time is also how a later change tells
  people who were refused at that moment from people who joined since.

### `eligibility_verdicts` — canivote's last answer per (participant, policy) (#406)
`id` PK · `participant_id` FK (CASCADE) · `policy_id` str(80) · `verdict` str(16)
nullable (`eligible`|`not_eligible`|`indeterminate`; NULL while no call has answered) ·
`failed_rules` JSON=[] · `unmeasured_rules` JSON=[] · `checked_at` nullable ·
`attempted_at` · `retry_at` nullable. Unique `(participant_id, policy_id)`; index on
`attempted_at`.
- Written by `services.eligibility.check_eligibility`, called by the wiki-based access
  provider (`services/access.py`): for someone who has joined, and on the entry page,
  pseudonym suggestions and the join for someone who has not; any other read answers from
  a fresh stored row and never calls. Once the consultation is closed (`closed_at` set)
  nobody is called; joined people keep their last verdict (R11). One row serves every consultation with the same
  policy.
- **One call at a time:** a request claims the row (moves `attempted_at`, committed) before
  it calls; another that finds a claim under 15 s old does not call. After a 429, a 5xx or
  no answer, no account is called before the Retry-After (shared per process).
- **Reuse:** `eligible` until the next UTC day; `not_eligible` and `indeterminate` for an
  hour. A failed call (network, HTTP status, unreadable body) keeps the stored verdict and
  sets `retry_at` (60 s, or canivote's Retry-After up to an hour); no call is made before it.
  For someone who has joined and is stored `eligible`, an `indeterminate` answer is a
  failed re-check: `eligible` stays and `retry_at` is set an hour on (R10).
- `failed_rules` / `unmeasured_rules` list `{index, metric}`: the criterion's position in
  canivote's `criteria` list and its metric id. `not_eligible` with both lists empty is
  canivote's "no such account".
- **Not stored:** the username, the observed values, canivote's prose.
- **Retention:** a row that is not `eligible` and whose `attempted_at` is over 30 days old
  is deleted on the next write to the table.

### `admin_roles`
`id` PK · `participant_id` FK (CASCADE) · `conversation_id` FK (CASCADE) · `role`
enum(`moderator`, `organizer`) · `granted_at` · `granted_by` FK→participants (**SET NULL**). Unique
`(participant_id, conversation_id, role)`.

### `consultation_labels` and `conversation_labels` (#499)

Site admins maintain the label library. A name of up to 50 characters has one
Unicode casefolded key across both kinds. The library stores the original spelling,
a palette key, an optional description, creation time and creator. Removing the
creator sets that reference to NULL. Removing a consultation or label removes its
links. Changes to the library and assignments are audited by id without label text.

The site dashboard sees both kinds. Admin home and consultation headers use the
same projection restricted to authorized consultations. Only site admins can see
`site_admin` labels. Shared labels and automatic labels also reach organizers and
moderators of that consultation. No participant screens or exports receive either.

### `consultation_counts` — dashboard size labels (#500)

One row per consultation records the latest attempt time (UTC), a generation
number and three totals. A worker locks the consultation briefly to claim a
refresh and clear old totals. It commits before contacting Polis. Overlapping
scheduler runs recheck the timestamp under the lock. Only the current generation
may write results, so an older request cannot undo a phase change.

Manual phase changes request a refresh after commit. Scheduled changes clear the
timestamp and totals so the job can finish all due transitions before contacting
Polis for counts. With a statistics database configured, each scheduler tick
tries up to 50 missing or due snapshots, oldest attempt first. It stops starting
requests after 20 seconds or two consecutive failures. Attempts, including
failures, are due again after 15 minutes. A phase change can bring this forward.
The dashboard marks counts unavailable while a refresh is pending, after a failed
lookup, when the database is unconfigured or after 20 minutes without a refresh
(one scheduler tick past due). Phase labels always use the current phase flags.

- **Responses** count each participant once per round and statement. Explore and
  informed voting are separate rounds. Agree, disagree and pass all qualify.
  Changing a vote adds nothing. The Arguments round counts a proposal, approval or
  ranking, once even across several arguments or both sides of the same statement.
  A skipped side alone adds nothing. Hiding a statement leaves other people's
  responses intact. The submitting author's automatic vote counts only while their
  statement is active and has not been rejected. The Polis system account never counts.
- **Participants** count each person with any such response once across the three
  rounds. Polis uses the same user within the two voting rounds. A consultation-scoped
  subject joins this to local argument contributors in memory. If the populations
  cannot be matched reliably, sizes are unavailable. No individual identifiers,
  text or vote values are stored in the snapshot.
- **Statements** count active, approved statements in Explore, including seeds.
  Copies made for the informed vote do not increase this count.

Dashboard, Admin home and the console header all display the highest threshold
reached in each group. A size filter includes larger consultations. Below ten the
group has no chip. A missing snapshot is distinct from a successful zero count.

### `dashboard_preferences` and dashboard activity (#664)

A site admin with a local account can follow or hide a consultation on their own
dashboard. Following sorts it first within its group. Hiding moves it to the
collapsible “Hidden by me” group. Restoring the default deletes the preference.
A choice has no effect on access, notifications or another admin's view. The
composite key references the account and consultation with cascading deletion.

Joined is the live count of participations. Respondents and responses use the
same snapshot as the automatic labels. Last action is the UTC calendar day of the
latest recorded join, participant engagement or successful consultation audit
event. Engagement updates are throttled, so this date can lag a recent action.
The API returns only the date. It omits the time of day and the actor's identity.
Organizers are listed separately by assignment.

The access code summary distinguishes lifetime issued and ever-redeemed codes
(including later withdrawals) from entry counters, which start at zero on deployment.
`conversations.code_entries_accepted` increments for successful code sign-ins,
including repeat sign-ins. `code_entries_invalid` increments for the generic invalid
answer, including revoked, expired-unused or unavailable codes. Empty and too-short
inputs, switch confirmations, expired resume links and requests blocked by the rate
limiter do not count as invalid entries. A successful retry counts once. The service
stores only aggregate totals, without codes, people, addresses or attempt histories.
Counter write failures are logged and never block sign-in.

### `statement_revisions` — spelling and grammar (#600, #757)
One row per correction, ordered by `id`. Each records the consultation, Explore
statement id, old and new wording, organizer and time. The first old wording and
latest new wording supply the report diff. The same history helps find an earlier
informed seed after a corrected statement is removed and selected again. No votes
or voting-service texts are rewritten.

### `featured_statements`
`id` PK · `conversation_id` FK (CASCADE) · `polis_statement_id` int (Phase 2 tid in the
main Polis conversation) · `phase6_polis_statement_id` int nullable (Phase 6 tid in the
dedicated informed-voting Polis conversation; set by `admin_phase6_init`/`_sync_phase6_featured`
and cleared to NULL when the statement is hidden in Phase 6) · `statement_text`
(nullable, follows the latest correction when present) · `suggested_by_system` bool=F · `confirmed_by_admin`
bool=F · `created_at`. Unique `(conversation_id, polis_statement_id)`.

**Phase 6 two-conversation architecture.** Each `Conversation` holds two separate Polis
conversation IDs: `polis_id` (Phase 2, all statements) and `phase6_polis_conversation_id`
(Phase 6, only confirmed featured statements as seeds). These are independent Polis
conversations with distinct zinvites and vote sets. Joining them for comparison uses the
`FeaturedStatement` as the bridge: `polis_statement_id` is the Phase 2 tid,
`phase6_polis_statement_id` is the Phase 6 tid for the same logical statement.

**Joining the two rounds per participant.** `_conversation_subject` is keyed on
`conv.id`, not the zinvite, so one person asserts the *same subject* in both rounds and
therefore resolves to the **same Polis `uid`** — different `zid`, different `pid`, one
`uid`. Matched-round analysis is consequently a join inside Polis alone:

```sql
SELECT count(DISTINCT p2.uid) FROM participants p2
JOIN participants p6 ON p6.uid = p2.uid
WHERE p2.zid = <phase 2 zid> AND p6.zid = <phase 6 zid>
```

Verified on staging 2026-09-06: one participant voting in both rounds appeared once in
`particiapi_users` with participant rows in both zids, as did four earlier participants.
The full report's `matchedRounds` count uses this join inside Polis, restricted to people
with a recorded response in each round. The report's informed-round moderation exclusions
apply to that round's pids. No participant IDs or mapping leave Polis, and the count appears
only in the full report after close (#230).

**Keeping opinions away from identity — a direction, with known exceptions.** The Phase-6
subject mechanism is designed so that no single store links a person to a vote:
`_conversation_subject` is computed per request and stored nowhere, votes live in Polis
under a `uid`, and identity lives here. That holds for the Phase-6 vote path specifically.

**It is not currently a property of the system, and this file should not be read as
claiming it is.** Known places where opinion content or an identity join already lives on
the ToolsDB side:

| where | what | issue |
|---|---|---|
| `statement_pass_signals` | Row presence *is* the vote value — the row is created on a pass and deleted on any other choice (`services/explore_votes.py`) — keyed to `participant_id`, plus a `reason` that exists nowhere else. | #287 |
| `arguments.proposer_pseudonym` | `pub_privacy.md` defines "opinions" to include arguments. `participations.pseudonym` is globally unique, so `arguments → participations → participants.mw_username` completes the join inside ToolsDB alone. | — |
| `argument_votes`, `argument_side_states` | Which argument a participant approved, and which sides they skipped, keyed to `participant_id`. Argument ratings are stored in ToolsDB as a deliberate exception, because Polis has no place for them. Ticks in the Arguments beta (#400) use the same rows, and "Done with this statement" the same skips: no new kind of link. | #359 |
| `participations.new_stmt_ids` | Polis statement ids this participant authored; joins to public statement text. | — |
| `participants.xid` | Stored here **and** in Polis `xids.xid`, and used as a cross-database join key (`polis_admin.py`). So `PARTICIAPI_SUB_SECRET` is not a necessary third factor. `xid_key_version = 1` rows are plain `sha256(mw_user_id)` over a sequential public id space. | #96 |
| server-side `sessions` | ToolsDB sessions can hold account identity together with Particiapi credentials for both Explore and Informed opinion. The 30-day login lifetime and upstream credential expiry are independent. | [Risk assessment and proposed isolation](docs/prop_session-isolation.md) (#360) |

So the rule to apply when adding a column is **directional**: do not add opinion content to
ToolsDB, and do not widen the existing exceptions. Adding one means widening the surface
that a single database dump exposes.

`tests/test_privacy_boundary.py` checks one narrow slice of this: it flags a **newly named
column on a mapped model whose name contains an opinion word**. That is exactly the
mistake that was made and reverted (`phase6_choices` on `participations`), and nothing
adjacent to it. It cannot see:

- a table whose columns are innocuous but whose **rows** are the opinion — every row above
- data written into an **existing JSON column**: `participations.phase6_card_order`,
  `conversations.report_filter_snapshot` and others are already nullable JSON on the right
  tables, so the reverted change could be redone with **no schema change and no signal**
- anything reached by a **join** rather than stored directly
- anything added by a **raw migration** without a model change, since it reads
  `db.metadata.tables`
- anything persisted **outside the ORM** — the `sessions` table, logs, exports, caches

Treat it as a tripwire on one known path, not as enforcement of the property above.

### `arguments`
`id` PK · `featured_statement_id` FK (CASCADE) · `proposer_pseudonym` str(80) nullable
(no FK) · `body` str(1000) (280 characters as displayed, stored as typed, not HTML-escaped; #616) · `side` enum(`pro`/`con`) · `hidden` bool=F · `created_at`.
Unique `(featured_statement_id, proposer_pseudonym, side)` — one argument per side per
pseudonym; a **NULL `proposer_pseudonym` (seeded argument) is exempt** (SQL
`NULL != NULL`), so multiple seeds per side are allowed. In the Arguments beta (#400)
these are the reasons organizers added.
- `proposer_pseudonym` stores the proposing participant's pseudonym directly (no
  `participant_id` FK). It replaced a former `proposer_id` FK→`participants` (#113,
  migration `5c7d8e9f0123`), which is why the foreign-key delete-behaviour table below
  no longer lists a `SET NULL` rule for this column.

### `argument_votes`
`id` PK · `argument_id` FK (CASCADE) · `participant_id` FK (CASCADE) · `value` int
(nullable) · `created_at`. Unique `(argument_id, participant_id)`.
- `value` interpretation depends on `conversation.argument_vote_method`: **kApproval and
  openApproval → `value` is null** (row presence = approval or tick); ranking → rank position. **`(pending)`:**
  the ranking path is unimplemented — only the two approval methods are live, so `value` is currently a
  dead column.

### `argument_side_states` — per (participant, featured_statement, side)
`id` PK · `participant_id` FK (CASCADE) · `featured_statement_id` FK (CASCADE) · `side`
enum · `argument_order` JSON=[] · `skipped` bool=F · `created_at`. Unique
`(participant_id, featured_statement_id, side)`.
- `argument_order` is the participant's stable randomised display order (new arguments
  inserted at a random position on first encounter); `skipped` records the
  "nothing to add" contribute-gate choice.

### `audit_events` — append-only accountability log (#135)
`id` PK · `ts` · `actor_participant_id` FK→participants (**SET NULL**, nullable) ·
`conversation_id` FK→conversations (**SET NULL**, nullable) · `operation` str(64) ·
`target_type` str(32) nullable · `target_id` str(64) nullable · `outcome` str(16)='ok' ·
`detail` JSON=`{}`. Indexed on `(conversation_id, ts)` and `(actor_participant_id, ts)`.
- Records who did what when, for admin/moderation write actions. **Never updated.**
- Holds only ids, enums, and counts — **never** statement text, vote content, usernames,
  xid, or any other PII (the writer's contract; see `record_audit` in `app.py`).
- Explore packs (#505): `explore.pack_completed` (`target_id` the pack number, `detail` its
  `offset` and `size`), `explore.pack_review` and `explore.pack_results`, each with the
  participant and the time. `explore.pack_results` with `detail` `{"locked": true}` means
  opened during Explore (beta): this row is the lock on the answers in that pack, so
  deleting it would unlock them. The statements themselves are not recorded: a pack is a
  range in the order of first answers, which stays in Polis.
- FKs use **SET NULL**, not CASCADE: the trail must outlive a deleted participant or
  conversation (governance durability).

### `statement_provenance` — derivative-statement lineage (#143)
`id` PK · `conversation_id` FK→conversations (CASCADE) · `polis_statement_id` int (the
new/derivative tid) · `derived_from_tid` int (the parent tid it improves on) ·
`provenance_type` str(16)='derivative' (`new`|`derivative`) · `link_method`
str(16)='declared' (`declared`|`detected`) · `created_at`. Unique
`(conversation_id, polis_statement_id)`.
- wiki-polis has no general statement table — statements live in Polis (`comments`),
  keyed by a Polis statement id (`tid`). Provenance is therefore keyed by
  `(conversation_id, polis_statement_id)` of the **new** statement; absence of a row
  means `new` (the default) — a row exists only for derivatives.
- `derived_from_tid` is a parent pointer, so derivatives form a chain/tree that the
  clustering/weighting consumers resolve into lineage groups (see `_lineage_group`).
- The composite unique constraint also serves `conversation_id`-only lookups (leading
  column), so no standalone `conversation_id` index is needed.

### `statement_similarity_scores` — similarity-at-creation scores (#143/#207)
`id` PK · `provenance_id` FK→statement_provenance (CASCADE) · `model` str(64) (scorer
name/version, e.g. `char`, `semantic-v1`) · `value` float (similarity in `[0, 1]`, higher
= more similar) · `scored_at`. Unique `(provenance_id, model)`.
- One row per (provenance link, scoring model), so a link can carry several kinds of
  score without a schema change — e.g. a cheap always-available `char` fallback and a
  `semantic` model score (#207). Re-scoring a metric replaces rather than duplicates the
  row (unique on `(provenance_id, model)`).
- Consumers prefer `semantic` when present and fall back to `char`.

### `copied_statements` — where a duplicated consultation's statements came from (#408)
`id` PK · `conversation_id` FK→conversations (CASCADE; the copy) · `polis_statement_id`
int nullable (the copy's tid; NULL when Polis returned none) · `source_conversation_id` int
(**no FK**) · `source_statement_id` int (the original's tid) · `by_participant` bool ·
`created_at`. Unique `(conversation_id, source_statement_id)`.
- Written when a site admin duplicates a consultation and chooses statements to copy: one
  row per statement created in the copy's Polis conversation, also when its approval
  failed. Every copy is posted there as a seed statement by the system account, so this row
  is the only record of who wrote the original: `by_participant` is true when it was not a
  seed statement in the source (a participant wrote it), false for the organizers' seeds.
- Ids only: no statement text, no usernames. Nothing in the UI reads it.
- `source_conversation_id` has no foreign key on purpose: the provenance outlives a
  deleted source consultation.
- The composite unique constraint also serves the `conversation_id` foreign key's lookups
  (leading column).

### `reminders` — one row per send action (#577)
`id` PK · `conversation_id` FK→conversations (CASCADE) · `reminder_type` str(32)
(`phase_opened`|`phase_closing`|`results`|`unanswered`; a string so a new type needs no migration) ·
`phase_key` str(32)='' (the phase it is about; '' for the final message) ·
`send_day` date (UTC, no time) · `created_by_id` FK→participants (**SET NULL**, nullable) ·
`created_at` · `triggered_by_id` FK→participants (**SET NULL**, nullable) / `triggered_at`
nullable (a super admin's trigger on a wiki where the bot is not approved) · `recorded_at`
nullable (when the batch recorded its deliveries) · `staff_run` bool=F (a run to the
consultation's own staff). Unique
`(conversation_id, reminder_type, phase_key, send_day, staff_run)`: one reminder per moment,
with a staff run beside the participant one.
- A reminder with `recorded_at` set is never recorded again, so unlinking its rows cannot
  lead to a second send.

### `reminder_deliveries` — one row per (reminder, participation, channel) (#577)
`id` PK · `reminder_id` FK→reminders (CASCADE) · `participation_id` FK→participations
(**SET NULL**, nullable) · `channel` (`email`|`talk`) · `status`
(str(32): `pending`|`sent`|`dry_run`|`combined`|`skipped_expired`|`skipped_optout`|`not_sent_limit`|`failed`|`delayed_not_emailable`) ·
`reason` (only on `failed`, then required: `not_emailable`|`refused`|`nobots`|`throttled`|`blocked`|`lagged`|`outcome_unknown`|`api_error`,
the reasons the bot client raises) · `error_code` str(64) nullable, only on `failed` (the wiki's code) · `sent_via` str(32) nullable (the wiki that
sent it) · `claimed_at` / `attempted_at` nullable. Unique `(reminder_id, participation_id, channel)`.
- No username and no message text. The per-person view is for super admins; organizers
  see totals, which are counts over these rows.
- Retention: once the consultation has ended and two weeks have passed since its last
  message, each row is unlinked from the person (`participation_id`, `claimed_at` and
  `attempted_at` cleared) and kept, so the totals stay. Removing a participation clears
  only `participation_id` (the FK's SET NULL). Deleting the consultation deletes its
  reminders and their rows, totals included: the one exception to keeping them.
  An in-flight claim or an unknown outcome still counts toward both daily limits,
  even on a closed consultation. A run can unlink it from the next UTC day onwards.
- `unanswered` reminders (#602): a row exists only for a person who had more statements
  left to answer than the site-wide number when the reminder was recorded. How many they
  had left is never stored, here or anywhere. These rows are unlinked from the person
  earlier than the others: by the next reminder run on a later day than the one they were
  handled on (they stay linked that one day for the daily cap and the one-message-a-day
  rule). A row still waiting unclaimed from an earlier day is first settled as
  `skipped_expired`; a claimed row with no outcome is settled by the stale-claim rule and
  unlinked by the run after that. A paused run unlinks too. The limit: it is a run that
  unlinks, at its end (or at its start when paused), so with no run nothing is unlinked,
  and a run that loses its lock or breaks off leaves it to the next one.
- A staff dry run does not count an `unanswered` row as the person's message of the day:
  its result is shown by username, and "held back" would give the row away.

- `delayed_not_emailable` (#579): a wiki-mail the account could not receive, held back one
  day. It has no `reason`. The next day's run tries it once more (it becomes `pending`
  again when claimed); if no run does, or the consultation has ended and the row is
  unlinked, it is dropped as `skipped_expired`. A miss pauses wiki-mail only on a later
  UTC day than the note and at least 20 hours after it.

### `reminder_mail_states` — one row per person whose account could not receive wiki-mail (#579)
`id` PK · `participant_id` FK→participants (CASCADE), unique · `note_claimed_at` (the first
miss: when the person's one talk-page note was claimed) · `note_wiki` str(32) (the wiki whose
talk page it went to) · `note_status` nullable (`sent`|`dry_run`|`failed`; empty while the
note is being posted) · `note_reason` nullable (only on `failed`, then required; the same
reasons as `reminder_deliveries.reason`) · `paused_at` nullable (set on a miss on a later
day: wiki-mail is paused for the person, for every consultation).
- The row is written and committed before the note is posted and is never removed, so a
  person gets the note once, ever. Clearing `paused_at` ends the pause; the row stays.
- The pause ends in one way: the person presses "check again" on their reminder settings
  page and a wiki answers that the account can receive wiki-mail (#580). Only `paused_at`
  changes then; the date the pause ended is not kept.
- Per person, not per consultation: it names no consultation and holds no username and no
  message text. It is not unlinked by the reminder retention rule (it is what keeps the
  note to one) and goes only with the participant. Nothing shows it to organizers or admins;
  the person sees on their own settings page whether their wiki-mail is paused.

### `reminder_optins` — one row per (participation, channel, message type) a person asked for (#576 part b)
`id` PK · `participation_id` FK→participations (CASCADE) · `channel` (`email`|`talk`) ·
`reminder_type` str(32) (`phase_opened`|`phase_closing`|`results`|`unanswered`; a string, so
a new type needs no migration). Unique `(participation_id, channel, reminder_type)`.
- A row means yes, no row means no. The join ticks create rows for `phase_opened`,
  `phase_closing` and `results` of a ticked channel, never for `unanswered` (#602: only the
  person's own tick on the settings page switches that on, per channel); the person changes
  them on their reminder settings page (`/reminders`).
  The send path reads them when a reminder is recorded and again just before it is sent.
- Replaces `participations.notify_email` / `notify_talk_page`, which the application no
  longer reads or writes (kept until this table is proven in production). They still hold
  their values from the upgrade: rolling the code back needs the migration's downgrade
  first, which writes the choices back (a tick only when all three types are on).
- Nothing else is stored: not who changed a choice or when, and not whether a talk-page
  note names the consultation (the organizer's setting, read when the note is sent).
  Nobody but the person sees these rows, with one exception: the super-admin staff dry
  run shows staff members' own choices for the message type it is run for.
- A practice consultation never has recipients, whatever rows exist (a consultation can
  be switched to practice after people opted in, and the settings page does not list it).

### `command_receipts` — safe retries of browser commands (PR #303)
`id` PK · `participant_id` FK (CASCADE) · `conversation_id` FK (CASCADE) · `command` str(64) ·
`idempotency_key` str(128) · `request_hash` str(64) · `state` str(16)='pending'
(`pending`|`completed`) · `response` JSON nullable · `created_at` · `completed_at` nullable.
Unique `(participant_id, conversation_id, command, idempotency_key)`.
- A pending row blocks a blind retry when the voting service may already have acted; a
  completed row replays the first answer.

### `statement_pass_signals` — why someone passed (#287)
`id` PK · `participant_id` FK (CASCADE) · `conversation_id` FK (CASCADE) · `statement_id`
(Polis tid) · `reason` str(16) (`unsure`|`confusing`) · `created_at` · `updated_at`. Unique
`(participant_id, conversation_id, statement_id)`. Optional: only participants who gave a
reason have a row.

### `statement_revisions` — corrections of a featured statement's text (#600)
`id` PK · `conversation_id` FK (CASCADE) · `polis_statement_id` (Explore tid) · `old_text` ·
`new_text` · `actor_participant_id` FK→participants (**SET NULL**) nullable · `created_at`.
Indexed on `(conversation_id, polis_statement_id)`.
- Belongs to the statement, not to its featured selection, so removing and re-selecting keeps
  it. The text in Polis's first round is never changed.

### `published_reports` — the final report as published (#759)
`id` PK · `conversation_id` FK (CASCADE) · `full_payload` JSON (as an organizer reads it) ·
`public_payload` JSON (as the public reads it) · `built_at` · `regenerated_at` nullable (set on
a version a site admin's regeneration built) · `withdrawn_at` nullable (set when a site admin
withdrew this earlier version).
- The newest row is the published report. Earlier rows are an archive that everyone can read (the full copy: organizers and site admins only), except withdrawn ones, which only site admins can read.
- Aggregates and texts the report shows anyway; never a participant's own answers, a username
  or a vote.

## Foreign-key delete behaviour

- `participations.participant_id` → **RESTRICT** (can't delete a participant who has participations).
- `statement_revisions.actor_participant_id` → **SET NULL**.
- `admin_roles.granted_by`, `audit_events.actor_participant_id`,
  `audit_events.conversation_id` → **SET NULL** (the audit trail must outlive a deleted
  participant or conversation).
- `consultation_labels.created_by` → **SET NULL** (labels outlive the account).
- `reminders.created_by_id` → **SET NULL** (a reminder outlives the account that made it).
- `reminder_deliveries.participation_id` → **SET NULL** (the row keeps counting in the totals).
- `reminder_mail_states.participant_id` → **CASCADE** (the row is about the person only).
- `voucher_codes.participant_id` → **SET NULL** (the code row outlives a deleted account,
  and stays unusable).
- `arguments.proposer_pseudonym` has **no FK** (see `arguments` above).
- `copied_statements.source_conversation_id` has **no FK** (see `copied_statements` above).
- Everything else → **CASCADE**.

## Indexes

FK columns are explicitly indexed (MySQL/MariaDB doesn't auto-index FKs): on
`participations(participant_id, conversation_id)`, `arguments(featured_statement_id,
proposer_pseudonym)`, `argument_votes(argument_id, participant_id)`,
`argument_side_states(participant_id, featured_statement_id)`,
`featured_statements(conversation_id)`, `voucher_batches(conversation_id)`, and
`voucher_codes(batch_id)` / `voucher_codes(status)` (`voucher_codes.participant_id` is
covered by its unique constraint), `reminders(conversation_id)` / `reminders(send_day)`,
`reminder_deliveries(status)` / `reminder_deliveries(participation_id)`
(`reminder_id` columns and `reminder_optins.participation_id` are covered by their unique constraints). (See also the `audit_events` indexes noted in
its own section above.)

## Known discrepancies

- **`argument_vote_data` comment vs default.** The `db.py` comment shows `{'k': 2}`
  (lowercase) but the column default and all readers use `{'K': 2}`. *(pending — fix the comment.)*
- **`ArgumentVote.value` / ranking.** Documented for a ranking method that isn't built;
  only row presence (kApproval, openApproval) is implemented. *(pending — implement or remove.)*
- **Internal-link removal after retention.** Voluntary reveals are permanent; a separate
  workflow is still needed to remove internal account↔pseudonym links for non-revealed
  participations by the retention commitment.

**Phase 6 results moderation.** `Phase6ResultsFilter` (defined in `app.py`) carries two
exclusion sets applied uniformly across all result surfaces:
- `excluded_tids` — Phase 6 Polis tids suppressed post-init (de-featured statements whose
  `phase6_polis_statement_id` was moderated to `mod = -1`).
- `excluded_pids` — Polis participant pids suppressed. **Always empty today, on purpose:**
  blocking someone (`conversation_bans`) does not fill it, because votes already cast by a
  blocked participant keep counting in every figure (owner decision 2026-12-21).

**Result surfaces.** Who may see each one, and when, is in
[`spec_results-access.md`](spec_results-access.md). In `app.py`:
1. **Intermediate results** (`GET /api/v1/conversations/<slug>/intermediate-results`): the
   Explore round, after it ends and before close.
2. **Preliminary results and the final report** (`GET /api/v1/conversations/<slug>/results`,
   `_results_report_api_payload`): the informed round before close; after close the report,
   served from the newest `published_reports` row, or computed live when there is none
   (published before #759, or the copy failed). Figures come from `_build_phase6_results`, or from
   `_build_explore_results` when there was no informed vote.
3. **Report preview** (`/admin/conversations/<id>/report-preview`): for organizers and site
   admins, before publication.
4. **A participant's own answers** are marked on 2 per request (`_with_own_answers`) and never
   stored.
