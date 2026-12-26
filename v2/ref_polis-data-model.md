# Polis Data Model (reference)

> **Source:** [compdemocracy/polis PR #2556](https://github.com/compdemocracy/polis/pull/2556)
> by @lgelauff — pending upstream merge. This copy is temporary; remove once the PR lands
> and link to the upstream doc instead.

This document is an orientation to the core PostgreSQL data model — the tables a
developer touches when working on conversations, comments, votes, and participants. It
is not an exhaustive column-by-column reference; the **source of truth is always the SQL
in `server/postgres/migrations/`** (the `000000_initial.sql` file plus the numbered
migrations applied on top of it). The goal here is to make the schema *legible*: how
the pieces relate, and the handful of conventions that surprise people.

---

## wiki-polis integration notes

These notes document where wiki-polis's assumptions need to agree with the Polis schema.

### Vote sign convention

The Polis `votes` table stores:

```
vote SMALLINT   -- -1 = Agree, 1 = Disagree, 0 = Pass/Unsure
```

This is **opposite to the intuitive sign**. The CSV export negates every vote so that
Agree = +1 in exports, but the raw table and the vote API use -1 = Agree.

wiki-polis sends the **raw Polis sign** — `value: -1` for Agree, `value: 1` for Disagree,
`0` for Pass — via Particiapi's `PUT /api/conversations/{id}/votes/{tid}`. **Particiapi does
not translate it**; the value is written to `votes.vote` unmodified. `polis_admin.py` counts
`-1` as agree, which only reconciles under pass-through. Both write paths agree: the Explore
vote (`app.py:2838`) and the informed vote (`app.py:3002`) each build
`{'agree': -1, 'pass': 0, 'disagree': 1}`, and `services/explore.py:151` puts the value on
the wire as given.

Until #328 the informed-vote route sent agree as `+1`, disagreeing with the Explore path in
the same file. Rows stored under that inversion on production were repaired 2026-09-02 —
both `votes` and `votes_latest_unique`, excluding author rows.

The **only** sign flip anywhere in the system is Polis's own CSV export (see above). If vote
data looks inverted, that export flip is the explanation to check first — see the callout
in `guide_runbook.md` under the Polis Postgres tables. Do not go looking for a translation
layer inside Particiapi; there isn't one, and assuming there was is what caused the Phase 6
inversion fixed in #328.

### tid and pid start at 0

`tid` (statement ID) and `pid` (participant ID) are **per-conversation** and assigned by
database triggers (`tid_auto`, `pid_auto`). **The first statement in a conversation gets
`tid = 0`.** Any code that treats `tid` or `pid` as truthy will incorrectly exclude the
first statement or participant.

wiki-polis fix: template guards use `{% if item.phase6_stmt_id is not none %}` not
`{% if item.phase6_stmt_id %}`. The same care applies anywhere a Polis integer ID is
checked for presence.

### Submitting a statement casts a vote

Submitting a statement through the participant endpoint
(`POST /api/conversations/{id}/statements/`) writes a `votes` row for the author: an
**agree (`-1`)** on their own `tid`, from the author's own `pid`. No client asks for it,
and nothing in wiki-polis casts it — Polis records it as part of accepting the statement.

The **moderator seed path** also writes an author row, but a **pass (`0`)** rather than
an agree — its explicit `'vote': 0` takes effect. Both of its entry points behave this
way: `add_seed` for an ordinary seeded statement and `add_seed_return_id` for a derived
one, since both go through `_post_seed`. So the two paths differ:

| path | author row |
|------|------------|
| participant `POST …/statements/` | agree (`-1`) |
| moderator `add_seed_return_id` | pass (`0`) |

Both leave one row per statement from the author's own `pid`. So a conversation's vote
count is *participant votes + one per statement*, and on the participant path every
statement starts with one agree it did not earn. Any count, tally or turnout figure
derived from `votes` has to decide whether to exclude author votes; a per-participant
average silently includes them. Identify them by joining `comments` on `(zid, tid)` and
comparing `pid` — there is no flag.

Reproduced on the local stack (2026-09-02): a fresh conversation with 0 votes, one
statement submitted through `POST /api/conversations/{id}/statements/` and no vote call
made, leaves exactly one row — `pid=0, tid=0, vote=-1` — whose `pid` equals the author's
in `comments`. This is also why a simulated Phase 6 round of 30 voters over 5 statements
lands 155 rows in `votes`, not 150.

The moderator half was confirmed on production the same day: the one Phase 6 round there
carried exactly 11 author rows, one per seeded statement, every one `pid=0, vote=0`.

Proto seeds through the moderator path with its one Polis system account, the owner of
every conversation it creates, so each seeded statement adds one pass from the owner's
`pid`. Proto's reports leave that account out entirely (owner decision Q173, 2026-12-12;
see spec_results-access.md, "The system account"). It is found by
`participants.uid = conversations.owner` for the round's `zid`, never by assuming `pid=0`.
Polis's math still counts and clusters it, so `math_main` figures are corrected after the
read (`services/polis_math.py`); the clustering and repness cannot be.

**This is a live divergence between the simulator and production.**
`simulate_cats_vs_dogs.py` seeds **both** rounds through the *participant* endpoint — it
has no Polis admin credentials — so every locally seeded statement, Phase 2 as well as
Phase 6, carries a `-1` author row where production carries `0`. Anything counting or
clustering over a simulated round sees agrees that production would not have, and the
count is one per statement in each round, not just the featured five.

### zinvite vs zid

wiki-polis stores and uses the `zinvite` (the opaque string like `6tpsckec8u`), not the
internal `zid`. The `zinvites` table maps between them. Particiapi accepts the `zinvite`
in its API paths, translating to `zid` internally.

### vis_type gates results

`vis_type = 0` (the default) means the results endpoint returns nothing even when votes
exist. wiki-polis sets `vis_type = 1` via the admin API when `phase_public_results` or
`phase_personal_results` is enabled. This is the most common cause of an empty Results tab.

---

## Keys and conventions

- **`zid`** — conversation id. `SERIAL`, globally unique. Internal; never shown to users.
- **`tid`** — comment (statement) id. **Per-conversation**, starts at 0 in every conversation. Real key is `(zid, tid)`.
- **`pid`** — participant id. **Per-conversation**, starts at 0 per conversation. Real key is `(zid, pid)`.
- **`uid`** — user (account) id. `SERIAL`, globally unique.
- **`zinvite`** — public opaque conversation identifier (string in URLs). Maps to `zid` via `zinvites` table.
- **Timestamps are `BIGINT` epoch-milliseconds** (`created`, `modified`, …). Use `to_timestamp(created / 1000.0)` to read.
- **`-1` is not "no"** — several columns use `-1` as a specific enum state (vote = Agree, mod = rejected). Read column comments before assuming.

---

## Core tables

### `conversations` (keyed by `zid`)

One row per conversation. Key operational columns:

- `is_active`, `is_public`, `is_draft` — lifecycle/visibility.
- `strict_moderation` — new comments must be approved before voting.
- `vis_type` — **0 = results off (default), 1 = on.** Empty results tab = check this first.

### `comments` (keyed by `(zid, tid)`)

One row per statement. `txt` is the statement text.

- `mod` — `-1` rejected, `0` unmoderated, `1` accepted.
- `is_seed` — seeded by moderator vs submitted by participant.
- `active` — false hides regardless of `mod`.

### `votes` and `votes_latest_unique` (keyed by `(zid, pid, tid)`)

- `votes` is **append-only** (vote changes insert new rows).
- `votes_latest_unique` is the **authoritative current vote** — a `RULE` upserts it on every `votes` insert. Query this for current state.
- `vote` value: **-1 = Agree, 1 = Disagree, 0 = Pass/Unsure** (opposite of the data export sign).

**Explore and informed voting use the same vote queries.** Pass the round's own
`zinvite` to `get_round_vote_counts` and `get_round_participant_count`. Each
Polis conversation has its own statement and participant IDs. The queries read
`votes_latest_unique`, as does `get_personal_votes`, so changing a vote replaces
the earlier response in the counts. Statement totals use the caller's visible
statement IDs. The participation denominator counts distinct voters across the
round. Both queries omit the system account. Bans leave prior votes in the report.

The informed-voting deck reads the participant's own answers the same way
(`get_own_votes`, #327): by the participant's own subject for that consultation
(`particiapi_users` → `participants` → `votes_latest_unique`), for one request, with a
2 second limit on the statement and no retry. The answers go into that response and are
not stored or logged; a failed read logs the exception class only, never the error text.
The results do the same for the marks of a participant's own answers (#229).

The results' table of two statements (`get_answer_pair_counts`, #229) joins
`votes_latest_unique` with itself on the pid within one conversation and returns only the
number of participants per combination of answers. No participant row leaves Postgres.
The table of answers kept or changed (`get_answer_change_counts`, #229) joins the two
rounds on the Polis uid a person has in both (`participants.uid`, as the matched-round
count does) and returns only the number of people per (Explore answer, informed answer)
for each statement.

### `participants` (keyed by `(zid, pid)`)

One row per (user, conversation). Tracks `vote_count`, `last_interaction`.

### `users` (keyed by `uid`)

Accounts. Both registered owners and ephemeral participants are users.

### `xids`

Maps an external identifier (`xid`, from an embedding site) to a `uid`, scoped to an `owner`. This is how wiki-polis attaches Wikimedia user identity to Polis participants. `UNIQUE (owner, xid)`.

### `math_main`

The headline clustering/PCA result. `data jsonb` holds opinion groups and comment stats. Written by the math service; the server only reads it. Empty = math hasn't run yet, or `vis_type = 0`.

---

## Full upstream document

The complete document (including the "everything else at a glance" table of all 61 tables, legacy social login notes, and references to other docs) is in [compdemocracy/polis PR #2556](https://github.com/compdemocracy/polis/pull/2556). Once merged it will live at `server/docs/data-model.md` in the Polis repo.
