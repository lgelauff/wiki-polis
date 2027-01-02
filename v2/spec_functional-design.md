# Wiki-Polis Functional Design

> **Status — current spec.** This specifies how wiki-polis is *meant to work* — the
> agreed design for the current version. Where the implementation diverges, that's a
> tracked bug/gap (flagged inline with a `pending` marker), not a change to this spec.
> Phase 6 (informed voting) was adopted and implemented (PR #115, 2026-06-04) and is
> described in the Results section below.

A deliberation tool for the Wikimedia community. Participants vote on atomic statements, clusters of opinion emerge, and curated debate layers can be added on top.

---

## User roles

**Visitor** — not logged in. Can view public conversation landing pages and the public report after a consultation closes. Cannot vote or submit.

**Participant** — signed in via a Wikimedia account or a single-consultation access code. Can join conversations they can access, vote, submit statements, and read and vote on arguments.

**Moderator** — a participant with elevated trust for one *specific* consultation, there to keep its content in order: statements, arguments, flags and participants. Reads the consultation's phases and settings but changes neither, and sees the Participants page by pseudonym only *(the owner may revisit Participants)*; the roles list shows usernames, and so does the invitation list, except for people who were put on it because they joined: of those a moderator sees the number only (#556). The way in is the **You moderate** list on the participant home, whose Admin link opens the consultation's admin pages, or Admin home in the console (`/admin`, [#538](https://github.com/lgelauff/wiki-polis/issues/538)), which lists the consultations where you hold a role.

**Organizer** — a consultation-scoped role above moderator, there to run one consultation: everything a moderator may do, plus its settings and access, and moving it through its phases. The way in is the same as a moderator's.

**Site admin** (global) — runs the site: creates consultations, grants roles and site-admin access, and pauses, archives or deletes consultations. Passes every consultation's admin checks with or without a role there. On a consultation's participant pages (the full moderation log before close, an About page its access policy refuses) a site admin without a role is treated like anyone else, and can give themselves one. The way in is the site admin dashboard (`/site-admin`) and the admin link in the participant header. In the [end state](#rights-by-role) a site admin acts inside a consultation only as its organizer. The three consultation-facing tiers surface in the UI as *Site admin*, *Organizer*, and *Moderator*.

What each role may do is in the table below.

### Rights by role

Any PR that changes who may do what updates this table. Per route: [`docs/route_authorization_matrix.md`](docs/route_authorization_matrix.md); per admin page: [`docs/admin_site_map.md`](docs/admin_site_map.md).

Moderator and organizer rights hold for their own consultation only. Today a site admin passes every consultation's checks with or without a role there, except where a note says otherwise. "Site admin (now)" is what the code does today. "Site admin (end state)" is the goal for a mature system: not built, and no work on it is planned. In the end state a site admin takes part in nothing specific to a consultation unless they first become its organizer, so a dash (—) in that column means: only as its organizer, after giving themselves that role.

| Action | Moderator | Organizer | Site admin (now) | Site admin (end state) |
|---|---|---|---|---|
| **Moderation** | | | | |
| Approve or hide statements, or send them back to the queue | yes | yes | yes | — |
| Mark community flags as handled | yes | yes | yes | — |
| Feature statements; hide, unhide or delete arguments | yes | yes | yes | — |
| Block and unblock participants | yes | yes | yes | — |
| See usernames and eligibility labels on the Participants page | no (pseudonyms only; the roles and invitation lists do show usernames, without people invited because they joined) | yes | yes | — |
| Withdraw the access of a participant who joined with an access code | no | yes | yes | — |
| Read the full moderation log before close without joining | yes | yes | no, unless they hold a role on it (they can give themselves one) | — |
| **Content and seeds** | | | | |
| Add and import seed statements, before any phase and during Explore | yes | yes | yes | — |
| Tag a seed statement as meta, in any phase (never a featured statement) | yes | yes | yes | — |
| Correct the spelling of an approved statement, in any phase (#600, #757) | no | yes | yes | — |
| Close or reopen new participant statements | no | yes | yes | — |
| **Phases and schedule** | | | | |
| Phase stepper and statistics | read-only | yes | yes | — |
| Move on to the next phase | no | yes | yes | — |
| Schedule the next phase | no | yes | yes | — |
| Initialise Phase 6 | no | yes | yes | — |
| Pause and resume | no | no (end state: yes) | yes | — |
| Advanced (non-linear) phase controls | no | no (end state: yes) | yes | — |
| **Settings** | | | | |
| Basics and Access: strict moderation, eligibility policy, reminder channels, recommendation tier and the rest | read-only | yes | yes | — |
| Move a consultation into or out of the Practice Environment | no | no | yes, until the round has started | yes |
| Invitations: add and remove | read-only | yes | yes | — |
| Access codes: make, import, withdraw | read-only (counts, never a code) | yes | yes | — |
| **Access and roles** | | | | |
| See the roles list | yes | yes | yes | yes |
| Grant or remove moderators | no | no (end state: yes) | yes | yes |
| Grant or remove organizers | no | no (end state: yes) | yes | yes |
| Grant or remove site admins | no | no | yes | yes |
| **Report and publishing** | | | | |
| Full report after close, with the meta statements overall | no, unless they joined as a participant | yes | yes | — |
| Meta statements per opinion group in the report after close | no, even when they joined | yes | yes | — |
| Preview the report before it is published | no | yes | yes | yes |
| Preview the report as participants would see it | no | no | yes | yes |
| Regenerate the published report (#759) | no | no | yes | yes |
| Publish the report at the end (this closes the consultation) | no | yes | yes | yes |
| End participation early (from Featured selection or Cleanup, onto a shorter route to the Report phase; publishes nothing) | no | yes *(decided 2026-12-20, in [#738](https://github.com/lgelauff/wiki-polis/issues/738); as End participation 2026-12-24, in [#770](https://github.com/lgelauff/wiki-polis/issues/770))* | yes | yes |
| **Danger section** | | | | |
| See the danger section ("Ending the consultation") | no | yes | yes | yes |
| Archive and reopen | no | no | yes | yes |
| Delete a consultation that has no responses in either round, no arguments and no argument votes | no | no | yes | yes |
| **Site-wide** | | | | |
| Admin home (the consultations where you hold a role) | yes | yes | yes | yes |
| Site admin dashboard; create or duplicate consultations | no | no | yes | yes |
| Participant reminders: queue, run, dry runs, test sends | no | no | yes | yes |
| Download who agreed to updates | no | no | yes, logged in with a Wikimedia account (a practice session is refused) | yes |

### Job descriptions

What each role is for, as a few principles for agents and developers (not a help page). The rights in detail are in the table above.

**Moderator: implements the moderation policy**
- Applies the consultation's moderation policy to statements, arguments, flags and participants. It does not run the consultation.
- Judges what was written against the policy, not whether an opinion is popular; sees participants by pseudonym.
- Takes no decisions about the consultation itself: no settings, no phases, no report.
- Raises with an organizer what the policy does not settle.

**Organizer: in charge of the consultation**
- Is in charge of one consultation from setup to report: who takes part, which phases, when it moves on, and the report.
- A consultation can have several organizers. Each can take almost every decision alone; there is no vote or second sign-off between them.
- Can also do everything a moderator does.
- *End state (goal, not built):* runs the consultation without a site admin, including pausing, the advanced phase controls, and granting moderators and organizers.

**Site admin: maintains the system as a whole**
- Is responsible for the platform as a whole, not for any one consultation: creates consultations, gives people their roles, and takes the decisions that reach beyond one consultation or cannot be undone (archive, delete, the Practice Environment, reminders).
- Helps organizers when they need it.
- Deals with orphaned consultations and processes: one whose organizers are gone or no longer act, or a process left running or stuck.
- *Now:* can do everything in every consultation.
- *End state (goal, not built, no work planned):* steps into a consultation only by first becoming its organizer, except to publish the report and for the decisions above.

---

## Conversations

A conversation is a deliberation space on a specific topic. It has a title, an introductory text explaining the topic and purpose, and an optional closing text shown after a participant has voted on all available statements.

Conversations have three status states:
- **Active** — open for participation
- **Paused** — temporarily suspended; voting is disabled and the conversation is hidden from public listings, but the admin can resume it at any time. The identity reveal clock does not start.
- **Closed** — permanently ended; the conversation is hidden from available listings, voting is disabled, and the identity reveal timeline begins. Closing is irreversible. *(pending — closed conversations should surface the reveal-window end date and what happens next, [#70](https://github.com/lgelauff/wiki-polis/issues/70))*

Who can take part is one of five choices on Settings › Access:
- **Anyone with a Wikimedia account**
- **Only people on the invitation list** — explicitly invited Wikimedia usernames
- **Anyone with an access code** — see *Vouchers* under [Login and identity](#login-and-identity)
- **A policy based on wiki activity** — at join time the app asks an external eligibility service (canivote) whether the account meets the chosen policy (`eligibility_event_id` holds its id) and admits people who do. Anyone on the invitation list is admitted too, without that check. The last answer per participant and policy is kept in `eligibility_verdicts`. `eligibility_label` names the requirement for prospective participants. The gate applies only under this choice.
- **Anyone, including people who are not logged in** (demo, the Practice Environment) — a demonstration conversation; joining participants are marked as demo accounts and kept out of real analysis. Only a site admin can move a consultation into or out of it.

Organizers can change this answer at any stage, opening up or restricting (#556). People who have joined keep their access:
- When the answer or the wiki-activity policy changes, everyone with a Wikimedia account who has joined and has access at that moment is put on the invitation list, in the same transaction. This is decided from stored data; nobody is sent to canivote. Only a known refusal counts as no access; "could not confirm" keeps it. The audit log records how many were added.
- An invitation of someone who has joined admits them under every answer, access codes included. An invitation of someone who has not joined admits them only under the invitation list and wiki activity.
- Someone who joined with an access code keeps access while that code is valid, and signs back in with it. A withdrawn code is refused under every answer.
- Someone whose access was withdrawn is not invited again by a later change, also when the consultation was open to everyone in between. While it is open to everyone, they can take part like anyone else. A wiki-activity policy that they meet does admit them, and they then count as having access.
- Removing an invitation still withdraws access from one person, unless the consultation is open to everyone, they meet the wiki-activity policy, or (under the invitation list) they are one of its moderators or organizers.
- The Practice Environment is outside this: nobody is invited by moving a consultation out of it.

Participants must explicitly accept a conversation before entering it. The acceptance screen shows the intro text and asks for confirmation. This is a deliberate friction point — participants should understand what they are joining.

---

## Statements

A statement is an atomic claim: one idea, one sentence. Examples: *"Wikipedia's sourcing policy is too restrictive for recent events"* or *"Administrators should be subject to community re-confirmation every three years."*

Anyone who has joined a conversation can submit a statement. By default, statements go into a moderation queue before appearing to other participants. Moderators (scoped to their conversation) and admins approve or hide them. An organizer can switch this off (**strict moderation**, Settings › Basics); new statements are then approved at once.

Statement moderation maps to three Polis `mod` values:

| `mod` | State | Visible to participants |
|---|---|---|
| `1` | Approved | Yes — appears in the vote queue |
| `0` | Pending | No — back in the moderation queue (default for new statements under strict moderation) |
| `-1` | Hidden | No — removed from view; effectively rejected |

Moving an approved statement to **pending** (`mod=0`) or **hidden** (`mod=-1`) removes it from participants' vote queues. Both actions are equivalent from the argument mapping perspective — if the statement is the last featured statement and argument mapping is active, both are blocked.

Statements are presented to participants one at a time, in an order the app sets: meta statements first, then seed statements, then the rest. Within each of these the order is random but fixed per participant, and rewordings of the same statement are kept apart. Polis's own routing ([`ref_polis-routing.md`](ref_polis-routing.md)) is not used. *(pending — an order chosen to maximise the information gained from each vote is not implemented)*

---

## Voting

The core loop:

1. A statement appears.
2. The participant selects **Agree**, **Disagree**, or **Pass** — the vote is submitted immediately.
3. A three-option triad appears below: **Suggest different wording**, **Next statement**, **Propose a new statement**.
4. The participant picks one, or does nothing (Next statement is the main action).
5. The UI resets for the next statement.

During Explore, **Your responses** lists earlier answers to currently visible statements.
It expands automatically when there are no cards left. A participant can replace a
response without advancing the queue or increasing the response count. The list reads
only the participant's own choices from Polis on demand. A missing choice is shown as
unavailable and a participant's own statements have no voting controls.

There is no discussion on the voting screen. No visible vote counts. No indication of how others voted. The experience is fast and private.

After voting on all available statements, the participant is shown a brief completion screen. The "Propose a new statement" option remains available there if quota permits. If new statements are added by others after the participant finishes, those appear on the next session.

Statements submitted by a participant never appear in their own voting queue. Polis rejects self-votes (403); the app pre-emptively marks submitted statement IDs as voted in the web component so they are silently skipped.

### State machine

The voting interaction is a small state machine: see a statement, vote, then optionally act on it via a post-vote triad before moving to the next.

#### Post-vote triad

After every vote, a three-card triad appears below the statement. The three options are:

1. **Suggest different wording** — open a composer pre-filled with the statement text; submit a rephrased version into the same statement pool. No quota; available after every vote.
2. **Next statement** — proceed immediately to the next statement.
3. **Propose a new statement** — open a blank composer to submit an entirely new statement. Subject to unlock condition and per-participant quota (see below). May move to a different location in a future iteration.

#### Explore packs

Each ten first responses form a pack. A pass counts. An automatic vote on a statement you wrote does not. The order follows the statements you actually answered, including any switch between mixed and grouped order. When there are no more cards, a shorter pack finishes too. Later arrivals start a fresh pack.

At each checkpoint you can continue, finish the deck or review those responses. The review is read-only. You can still change an answer from the card or “Your responses”. Your answer keeps its original place in its pack. Intermediate results let you compare each pack with others once Explore voting ends, under the [results access rules](spec_results-access.md). Both views require a trusted participant binding and access to Polis Postgres.

The audit trail records when a participant completes a pack (`explore.pack_completed`, with its starting offset and size), first reviews it (`explore.pack_review`) and first opens its comparison (`explore.pack_results`). Each event identifies the consultation, participant and pack number. The answers and their order remain in Polis.

**Results of each pack during Explore (beta).** Organizers and site admins can switch this on per consultation under Settings › Beta; moderators see the answer. It is off by default, in a duplicate too, and fixed once Explore has started in that round, so that everyone in a round answers under the same conditions. Then:

- The last card of a pack works like any other. **Next statement** leads to a stop in place of the next card, with two actions: see how others responded, or go on. After looking, the participant goes on from the same screen. A stop lasts until the next answer, so a reload or another device comes back to it.
- The results list the statements of that pack only, in the order answered, each with the participant's own response and everyone's, under the [results access rules](spec_results-access.md). There are no vote buttons. Hidden statements are left out.
- Opening the results fixes the answers in that pack. The screen says so first. From then on the server refuses a change to them (409 `answer_locked`), from the card, “Your responses”, another tab or another device. Going on without looking fixes nothing, and neither does the read-only review of one's own answers.
- A statement that was hidden when the results were opened, and comes back later, belongs to the same pack and is fixed too.
- If the voting service can't be read, no results open and nothing is fixed. A change to an earlier answer is then refused (503) for someone who opened results before, because the server can't tell whether it is fixed. New answers go on.

The first opening during Explore is recorded as `explore.pack_results` with `locked`. Together with the times of the answers in Polis, this separates answers given before and after seeing results.

#### Propose new statement — unlock and quota rules

"Propose a new statement" is locked until the participant has seen enough of the existing statement pool. The unlock threshold is:

> **min(10, total statements currently available)**

So if there are 6 statements, unlock requires 6 votes (100%). If there are 20, unlock requires 10 votes. The threshold can be configured per conversation (`new_stmt_unlock_at`, default 10).

Once unlocked, each participant may submit at most **3 new statements** per conversation (default; configurable per conversation as `new_stmt_max`). The remaining count is shown on the card (e.g. "2 of 3 remaining"). Once the quota is exhausted, the card is permanently disabled for that participant in that conversation.

Wording suggestions ("Suggest different wording") do not count against this quota.

Quota slots are consumed at submission time and are never returned. If a moderator hides, rejects, or removes a proposed statement, the participant does not get that slot back. Once used, it is used.

#### States

- **Idle** — statement visible, Agree/Pass/Disagree buttons shown, triad dimmed below with label "After you vote, you can…"
- **Voted: below threshold** — vote submitted, statement frozen with badge, vote buttons hidden, triad active with two live cards: "Suggest different wording" and "Next statement". "Propose new statement" card is present but locked, showing the unlock condition.
- **Voted: above threshold** — same as above but "Propose new statement" card is also live (if quota > 0) or permanently disabled (if quota = 0). Quota remaining shown on the card.
- **Composing: suggest** — triad hidden, suggest-wording textarea open, pre-filled with the statement text
- **Composing: new** — triad hidden, blank new-statement textarea open
- **Submitted** — confirmation shown ("Proposed — heading to moderation"); **auto-advances to the next statement after a brief pause long enough to read the confirmation**; a Next button is also available to advance immediately
- **All done** — no more statements to vote on; completion message shown. "Propose new statement" becomes available (threshold is met by definition — you've voted on everything). Quota rules still apply.

The threshold for moving from "below" to "above" is `min(new_stmt_unlock_at, total_statements_currently_available)`, where `new_stmt_unlock_at` defaults to 10.

#### Transitions

| From | Trigger | To | Side effect |
|---|---|---|---|
| Idle | Click Agree / Pass / Disagree (threshold not yet met) | Voted: below threshold | Vote → API; vote counter +1; voted badge shown |
| Idle | Click Agree / Pass / Disagree (threshold already met) | Voted: above threshold | Vote → API; vote counter +1; voted badge shown |
| Voted: any | Click "Next statement" | Idle | Next statement loads |
| Voted: any | Click "Suggest different wording" | Composing: suggest | — |
| Voted: above threshold | Click "Propose new statement" (quota > 0) | Composing: new | — |
| Voted: any | Click "change" in voted badge | Idle (same statement, re-votable) | Vote buttons re-enabled for this statement; selecting a new option **resubmits the changed vote** to Polis; vote counter unchanged *(pending — [#69](https://github.com/lgelauff/wiki-polis/issues/69))* |
| Composing: suggest | Click Cancel | Voted: (same threshold state) | Returns to triad for the same statement |
| Composing: suggest | Click Submit (success) | Submitted | Statement sent to pool |
| Composing: new | Click Cancel | Voted: above threshold | Returns to triad for the same statement |
| Composing: new | Click Submit (success) | Submitted | Statement sent to pool; participant quota decremented |
| Submitted | Pause elapses, or click "Next statement" | Idle | Next statement loads |
| Any | All statements voted | All done | — |
| Any | Own submitted statement appears in queue | Idle (skipped) | Statement ID added to web component votes Set; no vote submitted |
| All done | Click "Propose new statement" (quota > 0) | Composing: new | — |
| Composing: new (from All done) | Click Cancel | All done | Returns to completion screen |
| Composing: new (from All done) | Click Submit (success) | All done | Statement sent to pool; participant quota decremented |

---

## Results

Phase flags govern when people can contribute and which stage the organizer is working on. [Results access and reporting](spec_results-access.md) defines when results become available, who can see them, and which figures can be shown. Those rules apply equally in guided and Advanced mode.

**Toggle 1 — Submission open**
Participants can vote on statements and submit new ones. This is the data collection phase.

**Toggle 2 — Featured selection (`phase_personal_results`)**
Marks the stage when the organizer curates featured statements. Once Explore voting has ended, joined participants can see its intermediate results. The personal results lens waits for its own privacy rules.

**Toggle 3 — Report (`phase_public_results`)**
Marks the Report stage. After informed voting has ended, joined participants can see preliminary results. The public report becomes available when the organizer closes the consultation.

**Toggle 4 — Argument mapping**
The pro/con argument layer becomes visible on featured statements. Participants can read, submit, and vote on short arguments. When this toggle is off, the argument tab is hidden entirely — the voting loop and results are unaffected.

**Toggle 5 — Informed voting**
A second, independent voting round on the featured statements only. Arguments from Toggle 4 are shown inline so participants deliberate before casting an Agree / Disagree / Pass vote. Explore votes do not carry over. Participants can enter the informed round even if they skipped Explore. This toggle requires a one-time admin initialisation step (creates a dedicated Polis conversation and seeds the featured statements) before the tab becomes visible to participants. See the organizer guide for the initialisation flow.

Results surfaces follow the consultation lifecycle:

- **Intermediate results tab** — after Explore voting ends and until the consultation closes, joined participants see Phase 2 results. Opinion groups require at least 25 participants and at least 10 people in every group.
- **Preliminary results tab** — after informed voting ends and before close, joined participants see provisional consensus and contention from that round. Aggregate cross-round comparisons belong in the final Report.
- **Final report** (`/c/<slug>/report`) — at close, the full report is available to joined participants, organizers and site admins. Everyone else can see eligible percentages and shifts. The server withholds figures that fall below the reporting floor.
- **Report preview** (site admins and the consultation's organizers, `/admin/conversations/<id>/report-preview`, the per-group table of the meta statements included) — before publication, a provisional view of finished phases using the live moderation filter. A second one, **Preview final report** (`?mode=final`), shows the report as Publish would publish it now, with whole percentages, exact counts and shifts. Opening the preview is audited as `report.preview`. After publication, the link opens the published report.

**The published report is a stored copy** ([#759](https://github.com/lgelauff/wiki-polis/issues/759)). Publishing builds the report once and stores it (`published_reports`); the report page is served from that copy, so moderation after publication does not change what readers see. Only a site admin can regenerate it from the current data. A regeneration adds a new version, which replaces the published one and carries its date, and it is listed in the public moderation log. Everyone can read the earlier versions, unless a site admin has withdrawn one. A participant's own answers are never stored: they are added per request. A report published before copies were stored, or whose copy failed, is computed live, and the page tells organizers and site admins so.

**Without an informed vote** ([#760](https://github.com/lgelauff/wiki-polis/issues/760)) the report lists every approved Explore statement except the meta statements, not only the featured ones.

These toggles default to off. The guided "Move on" flow follows the selected route in *Phase control* below. Advanced controls can set flags independently without changing the audience or timing rules for results.

---

## Featured statements

Featured statements are the statements that appear in the argument mapping tab. They are not surfaced anywhere else in the conversation.

An organizer chooses statements from the approved Explore statements or adds one by number. Nothing is selected automatically. Three optional views rank the statements using Explore responses, including no opinion (#726).

- **Is there a clear majority?** List statements whose agree or disagree share is within 10 percentage points of the report’s 70% line, closest first.
- **Aim for a strong majority.** List the highest agree shares first.
- **Learn why people disagree.** List the smallest gaps between agree and disagree shares first.

Each list requires at least 10 responses and a visible breakdown under the reporting floor. The system account’s automatic seed response does not count. Ties follow Explore statement number. Confirmed statements stay in their own list.

---

## Argument layer

The argument layer is a separate tab on the conversation page. It does not appear during the voting loop.

Within the argument mapping tab, participants see the featured statements curated by the admin from system suggestions. For each, they can read short pro and con arguments submitted by other participants, and vote on each argument as **useful** or not.

Participants can submit their own arguments. An argument is:
- Tied to one featured statement
- Either pro or con
- Maximum one or two sentences — short and atomic
- Visible to all participants regardless of which cluster they are in

There are no replies to arguments. No threading. Arguments are sorted by usefulness votes.

Moderators can hide arguments that are off-topic, abusive, or redundant.

### State machine — current implementation

The argument phase has two independent per-side state machines (one for pro, one for con) that gate access to a shared voting layer.

#### Per-side contribute states

Each side (pro, con) tracks the participant's contribution independently.

**States:**

- **idle** — no action taken; contribute affordance visible. No DB record.
- **composing** — textarea open. Client-only; no DB state. Navigating away returns to `idle`.
- **submitted** — participant submitted an argument for this side. `Argument` row exists for this participant + featured statement + side.
- **skipped** — participant declined to contribute. `ArgumentSideState.skipped = True`.

**Transitions:**

| From | Event | To |
|---|---|---|
| `idle` | click affordance | `composing` |
| `composing` | cancel / close | `idle` |
| `composing` | submit (valid body, ≤ 280 chars) | `submitted` |
| `idle` | click "Nothing to add" | `skipped` |
| `composing` | click "Nothing to add" | `skipped` |
| `skipped` | click "change my mind" | `composing` (client-only — see note) |

> **Bug:** "change my mind" reopens the composer client-side but there is no server route to clear `ArgumentSideState.skipped`. On page reload, the server re-renders the skipped state from the DB, undoing the client reset.

#### Cross-side gate

Voting only opens once the participant has reached a terminal state (`submitted` or `skipped`) on **both** sides.

| Pro state | Con state | Gate |
|---|---|---|
| `idle` or `composing` | any | `one-side-open` — voting locked |
| `submitted` or `skipped` | `idle` or `composing` | `one-side-open` — voting locked |
| `submitted` or `skipped` | `submitted` or `skipped` | `both-gated` — voting unlocks (if enough arguments exist) |

Voting also requires the argument pool on each side to exceed K (the configured importance-vote quota, default 2) before that side's checkboxes activate.

#### Argument voting states

Once `both-gated`, each argument card on each side is in one of three states. The state is driven by the live count of votes the participant has cast on that side relative to K.

**States (per argument card, per side):**

- **vote-eligible** — card can be voted on (not own, not hidden, count < K)
- **vote-picked** — participant has voted for this argument; `ArgumentVote` row exists
- **vote-cap-reached** — participant has cast K votes on this side; card is eligible but blocked

**Transitions:**

| From | Event | To | Side-effect on other cards |
|---|---|---|---|
| `vote-eligible` | vote | `vote-picked` | if this was the K-th vote: all remaining `vote-eligible` → `vote-cap-reached` |
| `vote-picked` | unvote (count was < K) | `vote-eligible` | no change to others |
| `vote-picked` | unvote (count was = K) | `vote-eligible` | all `vote-cap-reached` → `vote-eligible` |
| `vote-cap-reached` | — | — | no direct action; unvoting a `vote-picked` card is required first |

The dial for a given side therefore moves: `vote-eligible ↔ vote-picked ↔ vote-cap-reached`, where the cap boundary shifts every time a vote is cast or retracted.

#### Navigation between featured statements

Participants can move to any featured statement at any time, regardless of their contribute state on the current one. Navigation does not require completing or skipping either side first.

Each featured statement panel has a **Previous / Next** button pair. Previous is disabled on the first statement; Next is disabled on the last. The numbered circles allow jumping to any statement.

**Composing state across navigation:** Navigating away from a panel while in `composing` silently preserves the open composer and its text — the panel is hidden but not reset. On returning, the composer is still open. This behaviour is incidental; no warning or indicator is shown when leaving an unfinished composer.

### The beta: one open list of reasons

A trial version of this step ([#400](https://github.com/lgelauff/wiki-polis/issues/400)), next to the current one above, which stays the default. Organizers and site admins switch it on or off per consultation under Settings › Beta, the Practice Environment included; moderators see the answer. It is fixed once Arguments has started in that round: also later in the round, after close, and when the round is moved back to an earlier stage. A change is audited as `conversation.beta_feature.set`. A duplicate starts with the beta off.

- **Reading.** Reasons in favour and against are visible at once. There are no writing gates.
- **Ticking.** One question covers both sides: which points should be taken into account? People tick any number of reasons, and can untick them. As in the current version, a person can tick their own reason, and it is not ticked for them.
- **Adding** is always offered and never required. Each person can add one reason per side of a statement, as in the current version.
- **Order.** Most ticks first, the newest first when tied. The order is read when the tab opens and after adding a reason. A tick does not move the list the person is looking at.
- **No numbers while the step runs.** No payload a participant can get holds a tick count, a percentage or a date. The informed opinion cards leave out `helpfulVotes` while the beta runs beside that round (Advanced mode). Once the step has ended, [the usual rules](spec_results-access.md) apply.
- **Done.** A statement is done when the person ticked a reason, added one, or chose **Done with this statement**. Removing the last tick reopens it if nothing else made it done. Done closes nothing: ticking and adding stay possible.
- **Organizers' reasons.** Organizers and site admins can add reasons under Content › Arguments, before Arguments starts and while it runs (audited as `argument.add`). Admin lists mark them as written by the organizers. Participants get no sign of it until the final report: the About page then counts the reasons in the list and leaves out the number of writers. The beta can't be switched off while such reasons are there, because the current version would show them unmarked.

Grouping duplicates and choosing the best version are not built yet.

---

## Admin panel

Admins can:

**Conversations:**
- Create a conversation (title, intro text, outro text, access policy)
- **Pause / Resume** — temporarily suspend a conversation without starting the identity reveal clock; reversible
- **Publish the final report** — closes the conversation permanently; irreversible; immediately starts the identity reveal timeline. A checklist and a confirmation distinguish this from Pause. Organizers can do this too.
- **Archive** — ends the conversation without publishing a report; can be reopened

**Participants:**
- Assign and revoke moderator or admin roles, either globally or for a specific conversation. Global admin is granted by typing the Wikimedia username — the account must already have logged in at least once.
- Invite specific Wikimedia usernames to an invite-only conversation
- Remove invites

**Statements:**
- Mark statements as featured
- Add seed statements individually, or **bulk-import** them by pasting text (one statement per line; max 20 lines, ≤280 chars each; the whole paste is rejected if over limit; wiki-polis skips statements the consultation already has). Moderators can add seed statements too. Seeding is open before the first phase and during Explore only, for every role.

**Phases:** see *Phase control* below.

Statement and argument moderation happens in the wiki-polis admin UI, not the Polis interface: moderators approve or hide items from the moderation queue, participants can **flag** a statement or argument (categories: personal attack, privacy, off-topic, other) into a per-consultation review queue that moderators resolve (mark as handled), and a consultation's moderators can **block** a participant from it and unblock them. The moderation log is visible to joined participants before close and becomes public at close with participant pseudonyms and event times removed. Whether new statements wait for approval (**strict moderation**, on Settings › Basics) is a setting: only an organizer or site admin can change it; moderators see it read-only.

**Moderation and content lists** ([#664](https://github.com/lgelauff/wiki-polis/issues/664)). The queue measures waiting time from submission or the most recent return to waiting. Content › Arguments lists every featured statement’s arguments and shares the moderation controls with Featured. Both participant lists show the day of joining in UTC, except for access-code accounts. A voucher batch or redemption date could identify the person behind a pseudonym. Only viewers already entitled to see usernames receive local role badges. For access-code consultations the two lists link to totals by batch, without any account or batch in the link.


**Consultation log** ([#549](https://github.com/lgelauff/wiki-polis/issues/549)). Organizers can filter staff actions by category and account and export the current page as CSV. Statement IDs are zero-based in exports and one-based on screen. The log shows item identifiers only and never includes submissions, votes, flag reports or private notes. Site administrators without a local organizer role can read changes to roles, settings, access and phases. After close, they can select Moderation to read the published decisions separately, without event times or affected account IDs. The moderation log is available at both `/c/<slug>/log` and `/c/<slug>/moderation-log`. Individual access-code withdrawals remain in the internal audit trail. The console hides those rows from the staff log, its filters, CSV exports and the dashboard’s last action. Even a record of whether the withdrawal changed anything could link a code to a participant. Both Log and Settings › Basics explain automatic publication at close under [the results-access rules](spec_results-access.md).


---

## Phase control

A conversation moves through a linear sequence of phases, each backed by a boolean flag on the conversation. The default (7-step) route is:

| Order | Phase (UI label) | Flag | What it enables |
|---|---|---|---|
| 1 | Preparation | *(none)* | setup only; participants can't act yet |
| 2 | Explore | `phase_submission` | participants submit statements and vote on them |
| 3 | Featured selection | `phase_personal_results` | the organizer curates featured statements, and joined participants can see finished Explore results |
| 4 | Arguments | `phase_argument_mapping` | pro/con argument layer on featured statements |
| 5 | Cleanup | `phase_cleanup` | a quiet pause — participants are idle while the organizer moderates the arguments before the informed vote ([#163]) |
| 6 | Informed opinion | `phase_informed_voting` (+ `phase6_polis_conversation_id`) | second clean vote round on featured statements; requires a one-time **initialise** |
| 7 | Report | `phase_public_results` | joined participants can see preliminary results after informed voting ends |

**Phase routes.** The sequence above is one of three named routes, chosen at conversation creation (`phase_route`). It cannot be edited afterward, but it can be shortened later from the danger section (see *Ending participation early* below); a longer route is never possible:
- `default_7` — the full 7-step path above.
- `no_informed_vote` — Explore → Featured selection → Arguments → Cleanup → Report (skips the informed vote).
- `short_results` — Explore → Featured selection → Report (a short path with no argument layer).

**Cleanup and preliminary results.** In Cleanup, the organizer moderates arguments before the informed vote. After informed voting ends, the preliminary view remains available to joined participants until close. At close, the final report at `/c/<slug>/report` is published and the `Phase6ResultsFilter` (excluded statements and participants) is snapshotted.

**Scheduled transitions.** An organizer or site admin can schedule a future phase advance (`scheduled_transition_at` / `scheduled_transition_target`); a Toolforge cron job (`phase-scheduler`, running `flask process-phase-schedules`) applies it. A pending schedule can be frozen or cancelled. An archived consultation has no schedules: archiving cancels a pending one, and a schedule cannot be set or frozen while the consultation is archived.

When scheduling the end of Explore, the organizer can choose to close new participant
statements 24 hours early. This is off by default. The first scheduler run in the final day
sets the same flag as Settings → Basics. Votes and rewording suggestions stay open. A frozen
or cancelled schedule cannot trigger the closure. The closure runs once, so an organizer
can reopen submissions by hand without changing the phase schedule.

**Closing is irreversible** and starts the identity-reveal clock. It does not happen automatically — an organizer or a site admin explicitly publishes the final report as a deliberate action.

**Ending participation early** ([#770](https://github.com/lgelauff/wiki-polis/issues/770); owner, 2026-12-24). Publishing is only offered in the Report phase: every route is end participation, review in Report, publish. In Featured selection and in Cleanup, "End participation" in the danger section ("Ending the consultation") takes the shorter route that ends at the current phase: from Featured selection `short_results`, from Cleanup `no_informed_vote`, and only when that route is shorter than the current one (`POST /api/v1/admin/conversations/{id}/participation-end`). The row names the rounds that will be dropped and the confirmation warns that they can't be added back. It sets `phase_route` to the shorter route and moves to the Report phase, publishing nothing: the consultation stays active and unpublished with the Report window open, and the team publishes from there as at the end. From Featured selection it needs no featured statement: the phases that use them are dropped (owner, 2026-12-31). The preliminary report preview linked from the Publish row (`?route=`) shows the report on that shorter route. The audit log records `phase.route.shorten`, then `phase.advance` to the Report phase. It is open to the consultation's organizers and to site admins; a moderator gets neither the row nor the action. The publication API publishes only from the Report window (owner, 2026-12-24): its request has no `phaseRoute`, a request with one is refused as invalid (400 `validation_failed`), and a publish from any other phase answers 409 `publication_unavailable`. Nothing changes either way.

Two control surfaces:

- **Simple / guided ("Move on").** Advances one step forward through the sequence. Renders a consequence summary plus a **readiness checklist** (per-phase preconditions); the submit button is gated client-side until every item is confirmed, and the server re-validates on POST. Machine-checked preconditions (currently only "≥1 confirmed featured statement" before argument mapping) show a met / not-met badge.
- **Advanced toggles (global admin only).** Each phase flag as an independent on/off control, including backward moves and non-linear states. Opens automatically when the conversation is already in a non-linear state.

Consultation moderators (non-organizers) see the phase control and statistics read-only, as text with no controls: they cannot move on, pause, schedule, initialise Phase 6 or publish. Pause/Resume and Close are separate conversation-status actions (see above), not phases.

### Phase-control and transition guards

Transitions and phase-critical mutations are protected by **hard guards** (block the action server-side) and **soft guards** (warn but allow). Catalogue as implemented:

**Hard guards** (the JSON API refuses the request with an error code; the page shows its own text for it):

| Guard | Trigger | Message / effect |
|---|---|---|
| Featured required for argument mapping | "Move on" to Arguments with no confirmed featured statement (the Advanced toggles do not check this yet; *decided 2026-12-21: they should refuse too, pending*) | 409 `readiness_blocked` |
| Readiness checklist | "Move on" POST with any unchecked / unmet precondition | 409 `readiness_unconfirmed` / `readiness_blocked` |
| Non-linear state in simple mode | Simple advance while multiple flags are on | 409 `nonlinear_phase_state` |
| Already final | Simple advance at public results | 409 `final_phase` |
| Phases changed since the page was read | "Move on" or an Advanced save from a page that shows older phases | 409 `transition_conflict` |
| Publishing — window | Publish outside the Report window: there is no early publish (owner, 2026-12-24) | 409 `publication_unavailable`; a request with a `phaseRoute` is 400 `validation_failed` |
| Publishing — status | Publish on a closed or archived conversation | 409 `conversation_closed` |
| Publishing — readiness | Publish with an unconfirmed readiness check | 409 `readiness_unconfirmed` |
| Ending participation early — route | End participation with a `phaseRoute` other than the shorter route offered now: outside Featured selection and Cleanup, a route that is not shorter, or a non-linear state | 409 `route_not_shorter` |
| Publishing — role | Publish or end participation as a moderator or as an organizer of another consultation | HTTP 403 (the consultation's organizers and site admins only) |
| Report preview — role | Open the report preview as a moderator or as an organizer of another consultation | HTTP 403 (the consultation's organizers and site admins only; an unknown id is 404 for site admins only) |
| Phase 6 init — status | Initialise on a closed or paused conversation | 409 `conversation_inactive` |
| Phase 6 init — toggle | Initialise without informed-voting enabled | 409 `phase_disabled` |
| Phase 6 init — once | Re-initialise | 409 `already_initialized` |
| Last featured — remove | Remove the last featured statement while argument mapping is active | 409 `last_featured_statement_protected` (row-locked) |
| Last featured — hide/pending | Hide or move-to-pending the last featured statement while argument mapping is active | 409 `last_featured_statement_protected` (not row-locked — best-effort count check) |
| Participant submission | Submit a statement while closed/paused or submission off | HTTP 403 |
| Participant argument | Propose/skip an argument while closed/paused or argument mapping off | HTTP 403 |
| Argument-vote gate | Vote on an argument before contributing-or-skipping both sides | HTTP 403 / `{ok:false, reason:"gate"}` |
| Phase 6 vote | Vote while closed/paused, or informed voting off / not initialised | HTTP 403 / 404 |

**Soft guards** (confirm dialog, disabled control + tooltip, warning banner, inline hint):

- Guided checklist: submit disabled until all boxes ticked and no unmet machine checks.
- Moderators: no phase controls, only the line "Only an organizer or site admin can change phases."
- Consequence banners in the Move-on box explain the next phase. The Close action has its own warning about permanent closure and the identity-reveal window.
- Confirmation dialogs on publishing the report and on argument delete.

---

## Home page

The home page (`/`) is an explicit **fork** between two spaces, shown every visit: *Try out the platform* (demo) and *Participate in real consultations* (real). It carries no conversation listing itself — picking a lane routes to it.

The **real lane** (`/consultations`) shows:

- **Your conversations — active** — conversations the participant has joined where there is still something to do: open submission, unread arguments, or results to explore
- **Your conversations — archived** — inactive conversations the participant joined. After a closed consultation is archived, its results stay available to the same audiences as at close.
- **Your contributions** (#483, #484) opens on demand for multi-consultation Wikimedia accounts only. It replaces the list of pseudonyms with the caller’s own real consultations, the active phases and personal counts. The selection never persists. Each deliberate reaction counts once per statement in each voting round, including passes. Changes replace earlier reactions and automatic author votes are excluded. The other counts are original submissions plus completed rewordings, and authored arguments on both sides. A missing reaction count suppresses that consultation’s reaction total and the combined reaction total.
- The browser shows milestones already reached, per consultation and across all real consultations. Reactions have milestones at 1, 10, 25, 50 and 100. Submitted statements have them at 1, 3 and 5, and arguments at 5, 10 and 20. No milestones are stored, timed or published.
- A [private acknowledgement](docs/spec_private-recognition.md) appears when one of the person’s own submissions is confirmed, approved and featured in the current published report (#486).
- **Available conversations** — conversations the participant is eligible to join but has not yet accepted
- **You moderate** — shown only to participants who are moderator, organizer or admin on one or more consultations. Lists those consultations regardless of their active or archived status, each with an **Admin** link to its admin pages (a moderator's way in, besides Admin home at `/admin`). Hidden entirely if the participant has no such role.

The real lane never lists demo conversations. Visitors who are not logged in see a brief explanation of the platform and a login prompt.

The **demo lane** (`/demo`) lists only demo conversations and is available logged in or out.

---

## Demo & real spaces (state model)

A **demo** conversation (`access_policy = 'demo'`) is a genuine *demonstration* conversation: it runs the full flow and **records votes as usual**, so a newcomer experiences how the platform actually works. It is not a throwaway sandbox. The point of separating it from real consultations is **safety** — someone who only wants to try things must not accidentally act on a live consultation.

Demo conversations are open to anonymous visitors: a logged-out participant gets a synthetic, per-conversation guest identity so they can try without logging in. Real conversations require a Wikimedia login, or, on a voucher-gated conversation, a voucher (see [Login and identity](#login-and-identity)).

### States

`Empty` (no space chosen yet) · `Landing` (the fork at `/`) · `Demo` · `Real` · `Admin`. The chosen space is held in the session; visiting `/demo` sets it to demo, `/consultations` sets it to real.

### Transitions and warnings

- **Expected, silent:** `Empty → Landing ↔ Demo ↔ Landing ↔ Real`. Moving between spaces *through the Landing fork* (or the header switch), and roaming freely **between demo conversations**, never warns.
- **Direct arrival warns once:** landing on a conversation whose space you did **not** explicitly choose — a deep link from `Empty`, or crossing `Demo → Real` (or `Real → Demo`) directly without going through the fork — shows a one-time banner acknowledged with **"I understand"**: *these ballots are live* (real) or *these are demonstration ballots* (demo), with a link to the demo space. Viewing then adopts that conversation's space, so the warning fires once and subsequent navigation within it stays silent. This arrival banner is the **single** live/demo warning — there is no separate per-vote confirmation.
- **Admin is exempt:** users with admin access (global admin, or any organizer/moderator role) are never shown the banner — we expect them to know what they are doing.

Leaving a demo for a real consultation is never forbidden: the demo (synthetic) identity is dropped and the normal login-required flow for the real conversation proceeds, with the direct-arrival banner carrying the *this is live* warning.

---

## Login and identity

Participants can sign in with a Wikimedia account or use an access code for a single-consultation account. Wiki-polis requires neither a password nor an email address.

**Other login methods** ([#418](https://github.com/lgelauff/wiki-polis/issues/418); owner, 2026-10-08, confirmed 2027-01-01). Proto will need OpenID Connect for people without a Wikimedia account, but it is built only when a consultation needs it. Until then, Wikimedia accounts and access codes are the only ways to sign in.

**Vouchers (#368, #412).** On screen these are **access codes**: every page a participant or organizer sees says "access code" (an account made from one is a "single-consultation account"); "voucher" stays the internal name, in routes, query parameters, message keys, database and API fields. A conversation gated by voucher admits people who hold a code the organizers handed out — generated by the app (12 characters) or imported from the organizers' own list, so the same codes can serve several processes — typed at `/c/<slug>/v` or opened as a link — `/c/<slug>?v=<code>` or `/c/<slug>/v?v=<code>`, which behave the same. The first use creates a **voucher account** — a pseudonymous identity with no Wikimedia account behind it, valid for that one conversation only — and every later use of the same code, on any device, signs back into that account. Whoever holds the code is that participant; revoking the code is the escape hatch for a leaked one.

- **Entry.** Case, spaces and hyphens are ignored; nothing else is rewritten, and any code shape of 5 to 64 letters and digits is looked up, since imported codes can be anything in that range. Anything shorter is answered "codes are at least 5 characters" without a lookup. A wrong, revoked, expired-unused or in-flight code gets one indistinguishable "not valid" answer; when the typed code contains I, L, O or U (which generated codes never use) that answer adds a hint about 1 and 0. A redeemed code is not "used up": it keeps signing its holder back in. After a code is accepted the browser goes to `/c/<slug>`, so the code leaves the address bar; a linked code that is answered in place (not valid, the question before switching accounts, or the wait after too many wrong codes) stays on that page, which takes the code out of the address with `history.replaceState` and keeps the other parameters (#412). A batch can have a last day for links: after it, a link to a code already in use asks for the code to be typed, which still signs the holder back in (#412). The join step tells a code account that whoever has its link or code can take part as it, and the usual join step follows (pseudonym and consent, without email or talk-page notifications).
- **Guessing.** Wrong codes lock out the guesser, never the conversation. Wrong codes are counted, and so are answers that reveal a code is valid without using it (the switch prompt, `voucher-already-joined`): after 3 in a minute a browser session on that conversation gets `voucher-throttled` (429 with `Retry-After`, "wait N seconds", with what was typed kept in the field) until the minute is up. Everyone else keeps getting in, and no code is locked or invalidated. The blank form is never throttled, and inputs too short to be a code, unknown conversations and requests refused by CSRF are not counted. The limit is not keyed on the client address (#411); an IP-based lockout is tracked in #458. Operators can change it (`VOUCHER_SESSION_FAILURE_LIMIT`). The count is approximate under concurrent requests.
- **One identity per browser.** Signing in with a voucher clears the session first. If a Wikimedia or other voucher account is already signed in, the page asks before replacing it — also when arriving by link. A second code for the same conversation in one session is refused (`voucher-already-joined`) and stays unused. A browser with no session is signed in by a link without asking; that is the trade-off #412 accepts.
- **Access.** Only a redeemed, unrevoked code of that conversation admits the account. A voucher account can read other consultations’ public About pages, published results and public moderation logs. Taking part elsewhere, using practice or visiting pages requiring a Wikimedia account returns `403 logout_required` (#514). The visitor can return to their consultation or confirm logout and continue to the requested page. The choice can name a different consultation only when its About page returns the public title to this account. It ignores descriptions, earlier sessions and refusal details. The choice explains how to return with the original code or link and why to keep it private. Only the hash is stored, so the app cannot display that code again. A Wikimedia account is refused on a voucher conversation (`access-voucher-needed`), unless it has joined and is on the invitation list (#556). When the conversation stops asking for codes, the code page keeps working for codes that somebody joined with, and for no others. Revoking puts a joined account in "joined, access lost" (`access-voucher-revoked`). Expiry stops unused codes only; it never ends an account that already redeemed.
- **Never staff.** A voucher session has no username, so it never matches `ADMIN_USERS`, invites or roles. Identity reveal, Wikimedia notifications and the Wikimedia eligibility check (#146) do not apply; holding the voucher is the admission.

## Participant identity

**Default: per-conversation pseudonym**
At the accept screen, participants are offered 5 pseudonyms to choose from, generated by combining dictionary words (e.g. "wandering-prism", "quiet-delta"). They pick one; it is stored for that conversation only and does not carry over.

Pseudonyms are generated using the `coolname` Python library (random adjective+noun combinations from a curated word list). This ensures names are readable, memorable, and not traceable to any other participant or external identifier.

Pseudonyms are unique across the entire platform — a name chosen in one conversation cannot be chosen by any participant in any other conversation. Once assigned, a pseudonym is permanently retired: the same pseudonym will never appear in any other conversation, for any participant.

Participants' statements and arguments can appear under their pseudonyms. Results show aggregate opinions and omit voter pseudonyms, individual votes and group membership lists.

**Opt-in identity reveal (post-close)**
After a conversation has closed and a cooldown period has elapsed, participants may choose to publicly associate their Wikimedia username with their pseudonym for that conversation. This is voluntary and irreversible.

When a participant reveals their identity:
- Their Wikimedia username is stored directly in the participation record alongside the pseudonym (not as a replacement — both are retained permanently, ensuring older exports of the data remain valid)
- The Wikimedia username can appear alongside the pseudonym where the participant is identified
- The pseudonym is never deleted, for backwards compatibility with any snapshot of the data taken before the reveal

Participants must be shown a clear, prominent warning before confirming: this action cannot be undone. Once a username is attached to a participation record it stays there.

Cross-conversation tracking via pseudonym is structurally impossible — each conversation gets a different pseudonym, and old pseudonyms are never reused. Voluntary self-disclosure across conversations (e.g. a participant publicly stating they were a given pseudonym in two different conversations) is always possible and is the participant's own choice.

**Identity reveal & internal-link retention timeline:**

Two separate things run after a conversation closes: a participant's *voluntary, permanent* reveal, and the *removal* of the internal account↔pseudonym link the platform holds.

- **Cooldown** (`REVEAL_COOLDOWN_DAYS`, currently 30) — days after close before the reveal window opens. Gives time for any post-close review before participants attach their name.
- **Internal-link retention** — the intention is to remove the internal account↔pseudonym link **7 days after the reveal window ends** (owner, 2027-01-01; replaces the earlier limit of 180 days). *Pending: the removal is not built yet ([#570](https://github.com/lgelauff/wiki-polis/issues/570)).* Removal applies to participants who did **not** reveal. This internal-link removal is a separate data-minimisation workflow and is not the same as removing a voluntary public reveal.

| Day (current defaults) | Event |
|---|---|
| 0 | Conversation closes |
| 0 – 30 | Cooldown — reveal not yet available |
| 30 – 60 (`REVEAL_WINDOW_DAYS`, currently 30) | Reveal window open — a participant may *voluntarily and permanently* attach their Wikimedia username to their pseudonym. A reveal is never undone. |
| 67 (pending, #570) | The internal account↔pseudonym link is removed for participants who did **not** reveal (data minimisation). Reveals already made remain — they are public by the participant's own choice. |

A reveal is **permanent**: once a username is attached to a pseudonym it stays, and is never nullified. Removal at the retention deadline affects only the *internal* link of participants who did not reveal; the pseudonym itself remains (for export compatibility), but its connection to a Wikimedia account is dropped.

The app no longer nullifies `public_username` / `revealed_at` after the reveal window. A separate internal-link removal workflow is still needed to implement this data-minimisation commitment for participants who did not reveal.

**Planned timing, not a promise to participants:** day 67 with the window above. Once the window opens at publication ([#770](https://github.com/lgelauff/wiki-polis/issues/770), pending) it is day 37 after the report is first published; consultations already closed by then keep day 67. Voluntary reveals are permanent and sit outside this clock.

**No individual early disconnection.** Participants cannot request early removal of the internal link. Reason: someone could attempt to influence the process and then erase the evidence, so the platform must retain the ability to investigate for the retention period. The platform-wide removal at the deadline is the only mechanism. (Revealing your name, by contrast, is voluntary and permanent.)

---

## Notifications

At the accept screen, participants are asked whether they want to receive updates about the consultation. Two channels are offered:
- **Email** — only shown if the participant has a confirmed email address on their Wikimedia account.
- **Talk page** — a post to their Wikimedia user talk page.

Both are opt-in checkboxes. Neither is pre-ticked. The platform makes clear that these are best-effort notifications and cannot be guaranteed to be sent.

The preference is stored at join time and can be changed later on the participant's reminder settings page.

What is sent today:
- **Reminders to participants** (`reminders`; a phase opened, a phase is closing, the results are out, unanswered statements) are queued by a site admin and run as a **dry run only**: nothing is sent to participants yet.
- **Reminders to a consultation's own staff** can be sent for real by a site admin.
- **An update sent by hand.** A site admin downloads who agreed to updates (Overview › *Who agreed to updates*) and sends the message with [`tools/mail_from_updates_csv.py`](tools/mail_from_updates_csv.py), by wiki-mail or on talk pages.

The bot, its passwords and the emergency stop are described in [`guide_deployment.md`](guide_deployment.md#environment-variables-reference) and [`docs/guide_reminder-run.md`](docs/guide_reminder-run.md).

---

## Help in the app (#750)

The app owns the instructions needed to use its controls. Public help at `/help` answers
questions independently of any one consultation. A wiki can link to these pages and add
local policy, organizer checklists, timelines and examples specific to that community.

| Audience and moment | Question | Public page |
|---|---|---|
| Prospective participant, before joining or practising | How do I take part and respond? | `/help/participation` |
| Participant returning after a phase change | What happens when? | `/help/phases` |
| Participant rewording or proposing an idea | What makes a statement easy to answer? | `/help/statements` |
| Participant weighing reasons for and against a statement | How do I contribute and prioritize arguments? | `/help/arguments` |
| Reader looking at results | What does the report tell me? | `/help/reports` |
| Organizer planning a consultation | How do I prepare and run the consultation? | `/help/organizing` |
| Moderator reviewing submissions | What should I consider when reviewing a contribution? | `/help/moderating` |

Short cards point to these pages from the participant workspace. Each card has its own
account switch (#677), on by default. Switching off a tip leaves the action available.
The same switch restores it when the card is relevant. The public pages and reports
do not need the account settings.

| Card | When and what | Guide |
|---|---|---|
| `nextStatementTip` | After the first response in Explore, continue without adding anything. | Taking part |
| `rewordTip` | On a later response with rewording available, keep the same idea. | Statements |
| `proposeTip` | Once Propose is usable, add a missing idea. | Statements |
| `writingTips` | In either composer, open the writing tips without leaving the draft. | Statements |
| `argumentsTip` | On the Arguments tab with selected statements, contribute or skip either side. | Arguments |
| `reportTip` | On the closed workspace with a final report link, interpret the counts. | Reports |

Explore shows a single tip on each response. Next statement comes first. If Propose
unlocks on the same response as a later tip, the unlock takes priority. A finished pack
takes the tip's place, and the tip waits for the next response. A retry or a
changed vote stays on the same step. An explicit dismissal (switch or Escape on an
Explore action) saves the preference. Simply voting or moving on saves no preference.
Only the open Explore panel remembers its position in the walkthrough. No record of
which tips someone has seen, or in which consultation, is stored. The old browser setting
for the Arguments banner is ignored because a browser may serve several accounts.

---

## Feature categorisation

### Natively supported
Provided by Polis and Particiapi out of the box — no custom development needed.

- Voting loop (agree / disagree / pass)
- Semi-random statement routing
- Statement submission by participants
- Immediate vote on a newly submitted statement
- Opinion clustering (PCA-based)
- Points of consensus and contention
- Vote changes (Polis default behaviour)
- Statement moderation via Polis admin UI

### Necessary extensions
We must build these. Without them the platform cannot function as designed.

- Inline "propose a better alternative" prompt after every vote — UI only; submits to the standard Polis statement pool
- Wikimedia OAuth and single-consultation access-code accounts (Flask handles auth; Particiapi runs with auth disabled on internal network)
- Conversation creation and management (title, intro, outro, access policy)
- Accept flow — deliberate opt-in before a participant enters a conversation
- Access policies — Wikimedia account, invitation list, access code and wiki-activity enforcement
- Per-conversation invite management
- Per-conversation moderator roles; global admin roles
- Phase controls for submissions, featured selection, arguments, cleanup, informed voting and report preparation
- Featured statement curation — system suggests candidates from cluster analysis; admin confirms
- Argument layer — submission, voting, display; visibility controlled by conversation-level argument mapping toggle
- Home page with active, archived, available, and moderating conversation sections

### Nice to have
Valuable for long-term engagement but not required for a first community test.

- Notifications to Wikimedia talk page or email on new statements or arguments
- "New since last visit" indicators on conversations and statements
- Results export for external analysis
- Custom clustering visualisation beyond Polis native display
- Multilingual UI

---

## What this platform is not

- Not a discussion forum. There are no threads, no replies, no quote chains.
- Not a voting system for decisions. Results surface opinion structure; they do not produce binding outcomes.
- Not a social network. Participants do not follow each other, see each other's vote histories, or accumulate reputation scores.
- Not a replacement for on-wiki processes. It is a complementary tool for understanding where a community stands before or during a formal process.
