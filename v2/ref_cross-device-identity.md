# Cross-device participant identity (xid → Particiapi)

How a logged-in Wikimedia user keeps **one stable Polis participant** across devices,
browsers, and sessions — and why it didn't before.

> **Reading this now (2026-12-21):** the sections up to "Session expiry" record the fix of
> June 2026. Since then the browser proxy (`_proxy_to_particiapi`, `/proxy/particiapi/…`,
> `/c/<slug>/proxy/particiapi/…`) has been removed. Flask now binds the identity itself, in
> `ExploreGateway` (`services/explore.py`), with the same headers and the same per-conversation
> subject. The xid is no longer `sha256(mw_user_id)` but a keyed HMAC for new accounts
> (see [`ref_data-model.md`](ref_data-model.md)).

## The bug (found 2026-06-23, on production)

Particiapi identifies a participant by the per-browser `pa_session` cookie. The Flask
proxy forwarded only that cookie and **never told Particiapi who the user was**, so every
new session — a second device, another browser, a cleared cookie — became a *brand-new
anonymous Polis participant* (`create_uid()`). One human fragmented into many participants,
which silently corrupts the clustering the whole tool depends on.

Reproduced on conversation `66zmvkuner` (zid 9): one person voting laptop → phone produced
**5 separate participants** with split vote counts; the Polis `xids` table was empty (the
xid never reached Polis).

### Root cause, precisely
- `xid = sha256(mw_user_id)` is stable per user and stored in our app DB, but was **never
  forwarded** to Particiapi.
- **Particiapi has no `xid` concept.** It is *not* vanilla Polis — it's a separate Flask
  API in front of Polis Postgres. It identifies participants only via **Keycloak/OIDC**
  (`get_or_create_uid(issuer, subject)`) or, when `AUTHENTICATION_DISABLED=true`, an
  **anonymous** path that mints a fresh uid per session (`create_uid()`). wiki-polis used
  the anonymous path.
- The xid-JWT mechanism that *does* exist in upstream Polis (`server/src/auth/`, e.g.
  compdemocracy/polis #2540) lives in the Polis server layer wiki-polis does **not** use
  for voting — so "upgrade the Polis engine" would not have fixed it.

## The fix

Give Particiapi a **stable subject** for the logged-in user so it uses
`get_or_create_uid("wiki-polis", xid)` instead of `create_uid()`.

**wiki-polis proxy** (`v2/app.py`, `_proxy_to_particiapi`) — on **`POST /api/session`**
only, when the user is logged in and `PARTICIAPI_SUB_SECRET` is set:
- sends `X-Particiapi-Sub: <xid>` + `X-Particiapi-Sub-Secret: <secret>`, and
- **drops any forwarded `pa_session` cookie** so a stale anonymous session can't pin the
  user to a throwaway uid (forces a clean re-bind to the xid).

**Particiapi** (companion change, on the fork — see below) — in `session_()`, when an
unauthenticated request presents `X-Particiapi-Sub` and `X-Particiapi-Sub-Secret` matches
`TRUSTED_SUB_SECRET` (constant-time compare):
`session["uid"] = get_or_create_uid("wiki-polis", trusted_sub)`. It warns (no false
positives — browsers can't set the header) when a sub is presented but rejected, so a
mis-set secret can't silently re-fragment participants.

Net: every device for the same user resolves to **one stable uid** (issuer `"wiki-polis"`,
subject = xid) via Particiapi's `particiapi_issuers` + `users` tables → one participant,
votes follow the user.

### Properties
- **No-op until the shared secret is configured on both sides.** Safe to merge/deploy the
  code before enabling.
- **Gated by the shared secret** + the existing network restriction (only the proxy can
  reach Particiapi). The proxy builds request headers fresh and never forwards client
  headers, so a browser cannot inject `X-Particiapi-Sub`.

## Configuration

| Side | Var | Notes |
|---|---|---|
| wiki-polis (Flask) | `PARTICIAPI_SUB_SECRET` | Toolforge secret/envvar. Unset → old anonymous behaviour. |
| Particiapi | `PARTICIAPI_TRUSTED_SUB_SECRET` | `from_prefixed_env("PARTICIAPI")` → config `TRUSTED_SUB_SECRET`. Unset (`None`) → feature off. |

Both must hold the **same** value (`python3 -c "import secrets; print(secrets.token_hex(32))"`).
A one-sided/mismatched secret degrades silently to anonymous — Particiapi logs a WARN when
a sub is presented but rejected, which is the signal to check.

## The Particiapi fork

Particiapi upstream is `gitlab.com/particiapp/particiapi`. The change is **not upstreamed**;
it lives on a fork: **`github.com/lgelauff/particiapi`**, branch `feat/trusted-sub-identity`
(PR lgelauff/particiapi#1). Two files: `particiapi/api.py` (`session_()`),
`particiapi/config_defaults.py` (`TRUSTED_SUB_SECRET = None`).

## Deploying to staging (no source build)

The VPS runs Particiapi from the **registry image**
`registry.gitlab.com/particiapp/particiapi/particiapi:latest` (not a local source build),
and the box is memory-tight (no swap, shared with prod) — so **do not build on the VPS**.
For a staging test we **bind-mount the two patched files over the image's copies** (the
running `:latest` image was verified byte-identical to the patch base, so the overlay is
clean).

### How we actually got the patched image running (the working recipe)
The image installs the package at `/app/particiapi` and runs it via
`uwsgi --module=particiapi:create_app()` (see the Particiapi `Dockerfile`). So overlaying
two files and recreating the container is enough — no rebuild.

0. **Confirm capacity first** — `df -h /`, `docker system df`, `free -h`. Disk was fine;
   memory was the constraint (no swap, prod on the same box) → which is *why* we don't build.
1. **Version gate** — confirm the running image's files match the patch base, so the overlay
   doesn't clobber newer upstream code:
   `docker exec wiki-polis-staging_particiapi_1 sed -n '40,62p' /app/particiapi/api.py`
   and `… cat /app/particiapi/config_defaults.py`. They were byte-identical → safe to mount.
2. **Copy the patched files to the VPS** (`scp` the fork's `api.py` + `config_defaults.py`
   into `~/particiapi-patch/`).
3. **Override file** `docker-compose.patch.yaml` (below) — bind-mounts the two files
   read-only over `/app/particiapi/...` and adds `PARTICIAPI_TRUSTED_SUB_SECRET`.
4. **Recreate only the staging particiapi** with all three `-f` files + `-p wiki-polis-staging`
   (command below). Scoped to the staging project → prod is untouchable.
5. **Apply the auth-table DDL** to the staging Polis Postgres (the `particiapi_issuers` /
   `particiapi_users` + trigger — see the prerequisite below; the bind alone 500s without it).
6. **Verify in-container**: patched code present + secret set + healthy:
   `docker exec … grep -c trusted_sub /app/particiapi/api.py` (>0),
   `docker exec … sh -c '[ -n "$PARTICIAPI_TRUSTED_SUB_SECRET" ] && echo set'`,
   `docker ps --filter name=wiki-polis-staging_particiapi_1` (`healthy`), and no tracebacks in
   `docker logs`.

The override and the two files:

In `~/particiapp-docker-staging`, an extra override `docker-compose.patch.yaml`:
```yaml
services:
  particiapi:
    environment:
      PARTICIAPI_TRUSTED_SUB_SECRET: "<secret>"
    volumes:
      - /home/<user>/particiapi-patch/api.py:/app/particiapi/api.py:ro
      - /home/<user>/particiapi-patch/config_defaults.py:/app/particiapi/config_defaults.py:ro
```
Recreate only that service, scoped to the staging project (never touches prod). The VPS has
**Compose v1**, so it's `docker-compose` (hyphenated), not `docker compose`:
```
docker-compose -p wiki-polis-staging \
  -f docker-compose.yaml -f docker-compose.staging.yaml -f docker-compose.patch.yaml \
  up -d particiapi
```
Roll back by deleting the override and re-running without it. (Staging
`wiki-polis-staging_particiapi_1` and prod `particiapp-docker_particiapi_1` are separate
containers / projects / databases.)

A durable deploy (prod) should instead build the fork into an image off-VPS (e.g. ghcr)
and pull it, rather than rely on the bind-mount.

### Prerequisite: Particiapi auth tables must exist in Polis Postgres
`get_or_create_uid` writes to `particiapi_issuers` / `particiapi_users` and relies on the
`insert_new_uid` trigger → `create_user()`. A stack that has only ever run the **anonymous**
path (`AUTHENTICATION_DISABLED=True`) **never created these** — `session_()` will 500 with
`relation "public.particiapi_issuers" does not exist`. Apply the DDL from the Particiapi
`schema.sql` (function + two tables + trigger) to the Polis Postgres before enabling the
secret. This was missing on staging and is **almost certainly missing on prod too**.

## Verify (the case no unit test covers)
On a second device that **already holds a stale anonymous `pa_session`**, log in and
confirm you land on the **same uid/pid with the prior votes** — not a fresh anonymous
split. Check `particiapi_users` has the `wiki-polis` issuer resolving **one** uid for the xid,
and that a second browser's votes accrue to that uid's single `participant` (no new pid).

## Staging validation — PASSED (2026-06-23)
Verified live on `wiki-polis-dev` against the `wiki-polis-staging` Particiapi, **both** the
bind-mount (code logic) **and** the built ghcr image (the real prod deploy path).
- Same Wikimedia user across incognito-Chrome + phone-Chrome → **one** Polis identity
  (`particiapi_users` uid 24, issuer `wiki-polis`) → **one** participant (`pid 12`), votes
  accumulating on it across browsers (no fragmentation). Pre-fix, each session was a new pid.
- **Built-image dry-run:** swapped staging from the bind-mount to
  `ghcr.io/lgelauff/particiapi:trusted-sub` (linux/amd64, public) — healthy, patch baked in,
  secret wired, and a live vote consolidated onto uid 24's single participant. This is the
  exact build → push → pull → run path prod will use.
- **Gotchas found (now in this doc):** (1) the missing `particiapi_*` auth tables (above);
  (2) testing on the **`#236` branch** (which bundles the #96 HMAC xid change) while a browser
  still held a session from a **main-based** deploy → the xid differed across the two schemes
  and produced a transient second identity (uid 23). Not a flaw in the binding — it's the
  xid-version transition (see below). Clearing sessions / re-login resolved it.
- Note: staging had to run the proxy change **on top of `#236`** (`test/identity-on-236`),
  because the staging DB was already migrated to `#236`'s schema and main-based code 500s on
  the dropped `arguments.proposer_id`.

## Production rollout (step-by-step)

> **Status: rolled out & verified on production 2026-06-23.** DDL applied to the prod
> Polis Postgres, prod Particiapi swapped to `ghcr.io/lgelauff/particiapi:trusted-sub`,
> `PARTICIAPI_TRUSTED_SUB_SECRET`/`PARTICIAPI_SUB_SECRET` set, `main` deployed, all
> sessions cleared. Bind confirmed: a logged-in vote produced a single `wiki-polis`
> issuer → uid → one participant. The steps below are the runbook (re-usable / for a
> rebuild).

Prod is **live** and shares the VPS with the box's memory limit, so the staging bind-mount
trick is not the right move here — build a real image. Order matters: get the plumbing in
place **before** the secret, so nothing changes behaviour until the last step.

### Which xid regime is prod in? (read this first)
**Update (post-#236 merge):** `#236` has merged to `main`, so prod now runs the
**HMAC-keyed xid** (`_derive_xid` = `HMAC(secret, subject)`, `_XID_HMAC_VERSION = 2`), not
plain `sha256(mw_user_id)`. Verify with:
`git show origin/main:v2/app.py | grep -nE "_derive_xid|_XID_HMAC_VERSION"`.

Because the xid is now keyed by the server secret, the **"don't rotate `SECRET_KEY`" caveat
below applies**: rotating the secret changes every xid and re-fragments participants. The
one-time #96 transition (every existing user's xid changed → re-fragmentation, mandatory
session clear) happened as part of the `#236` merge; the rollout playbook below is retained
as the record of how that transition was carried out.

- **The unavoidable one-time effect (either regime):** before the patch, prod users were
  *anonymous* Polis participants (no xid sent). After enabling, each becomes a **new** Polis
  participant on first contact; their old anonymous votes orphan under the old uid. The fix is
  **prospective**; already-fragmented data (e.g. prod zid 9) stays as-is.

1. **Build the Particiapi image off-VPS.** Build the fork
   (`github.com/lgelauff/particiapi` `feat/trusted-sub-identity`) into an image somewhere
   other than the VPS (local / CI) and push to a registry the VPS can pull. Do **not** build
   on the box (tight memory, no swap, prod alongside). The staging dry-run used
   **`ghcr.io/lgelauff/particiapi:trusted-sub`** (public, `linux/amd64` — the VPS is x86_64;
   build with `docker buildx build --platform linux/amd64 … --push` from an arm64 Mac).
   Rebuild a fresh tag for prod (CI workflow is a TODO) rather than reusing a hand-built one.
2. **Point the prod stack at it + pull.** Update the prod `particiapp-docker` particiapi
   service `image:` to the built tag; `docker-compose -p particiapp-docker … pull particiapi`.
   Do **not** recreate yet.
3. **Apply the auth-table DDL** to the **prod** Polis Postgres (`particiapi_issuers` /
   `particiapi_users` + `create_user()` + `insert_new_uid` trigger — see prerequisite above;
   it is missing on prod too). Idempotent; safe to run ahead of time.
4. **Set the secrets** (still a no-op until both sides have it):
   - prod Particiapi env `PARTICIAPI_TRUSTED_SUB_SECRET = <value>`
   - prod tool `wiki-polis` envvar `PARTICIAPI_SUB_SECRET = <same value>`
5. **Deploy the proxy change to prod** (`deploy.sh` of the merged identity branch on the
   `wiki-polis` tool) and **recreate prod particiapi** with the new image.
6. **Clear ALL sessions = log everyone out** (the step we needed on staging too). Delete the
   Flask `sessions` table on the prod tool so every session re-derives the xid under the
   current scheme and re-binds:
   ```
   python3 -c "import os;from sqlalchemy import create_engine,text;e=create_engine(os.environ['DATABASE_URL']);c=e.connect();print('cleared',c.execute(text('DELETE FROM sessions')).rowcount);c.commit()"
   ```
   **Do NOT** "log out" by rotating `SECRET_KEY` — it is the xid HMAC fallback key, so rotating
   it changes every xid *again*. Clear the session store, leave the key alone.
7. **Verify** as in staging: a user across two devices → one `particiapi_users` row (issuer
   `wiki-polis`) → one `participant` per conversation; `/api/session` 200s; no tracebacks.

### When clearing sessions is mandatory vs optional
Mandatory **only when the xid derivation changes** (e.g. the #236 HMAC switch): surviving
pre-cutover sessions carry a stale xid value and bind to a **different** uid than fresh logins
— the exact uid 23 vs uid 24 split we saw on staging. Clearing all sessions forces every browser
to re-derive the current xid, so everyone converges on one identity.
On a **stable-xid** rollout (today's prod, plain `sha256`) it is **optional** — handy for a
clean uniform cutover, but users would re-bind on their own next visit anyway. Either way, expect
a one-time blip where users are asked to log in again.

## The xid-version transition (#96) — read before enabling on real data

Start with the [local counts-only inventory](docs/identity-inventory.md) to
identify legacy account totals and dependencies shared across consultations.

Because the xid is now the **Polis identity key**, **any change to the xid derivation makes
every existing user a brand-new Polis participant** (their prior votes orphan under the old
uid). The bare-`sha256` → HMAC change (#96) is exactly such a change. Two options:
- **Simple (testing / pre-launch, disposable data):** flip the scheme and **log everyone out**
  — clear the Flask `sessions` table so all sessions re-derive under the new scheme. Do **not**
  rotate `SECRET_KEY` to log people out: it's the xid HMAC fallback key, so rotating it changes
  every xid *again*. Old votes are abandoned; everyone restarts as a fresh participant.
- **Preserving (real deliberation data):** keep both xid versions resolvable (a mapping or a
  dual-lookup) so a user's old and new xids resolve to the same Polis uid. Larger change; tracked
  with [#96](https://github.com/lgelauff/wiki-polis/issues/96).

## Not addressed
- **Backfill** of already-fragmented data (e.g. prod zid 9) — the fix is **prospective only**;
  there is no anon-uid → Wikimedia-identity mapping to merge pre-cutover votes.
- The xid (even HMAC-keyed) is stored in Polis (`particiapi_users.subject`) — the store now
  holds a per-deployment-stable link to the user; the brute-force exposure is reduced by the
  key but not eliminated. Coordinate with [#96](https://github.com/lgelauff/wiki-polis/issues/96).

## Privacy posture & its limits
Making identity stable across devices necessarily creates a **stable per-person identifier**,
so it's worth being honest about what that does and does not protect.

**Why it's acceptable here:**
- The subject resolves to the **Wikimedia account**, which is itself a **pseudonym** for most
  users — so the identification ceiling is a pseudonym, not a legal identity. Cross-conversation
  linkage under a stable pseudonym is consistent with how Wikimedia already works (edits are
  publicly linked under a username).
- The `uid`/`subject` linkage lives **only in the Polis DB**. The *visible* layer stays
  per-conversation **coolname pseudonyms**, which are not linked across conversations and not
  tied to the Wikimedia name. Voting stays pseudonymous to other participants.

> **Superseded by #246 (conversation-scoped identity) — see the section below.** The "stable
> per-person identifier across all conversations" described here was the #245 behaviour. #246
> scopes the subject **per conversation**, so the cross-conversation linkage at the Polis layer
> no longer exists. The Wikimedia-account *confirmation* limit (subject recomputable from an
> enumerable `mw_user_id`) still applies **per conversation**.

**But it is not perfect — this is operational protection, not cryptographic unlinkability:**
- An operator / anyone with **DB or exported-dataset access can still confirm participation**
  at the Polis layer. The subject is now **HMAC-keyed** (#236, live), so it is **not**
  recomputable from an enumerable `mw_user_id` without the secret — which makes
  `TRUSTED_SUB_SECRET` a deanonymisation key that must be guarded like PII. (The old plain
  `sha256(mw_user_id)` subject was directly recomputable — #96.) Because #246 scopes the
  subject **per conversation**, cross-conversation linkage no longer exists at the Polis
  layer, though a DB holder who also holds the secret could recompute per-conversation subjects.
- The pseudonymity of the *visible* layer therefore depends on a **guardrail being maintained**:
  the dataset/report export and any public results MUST exclude `uid`/`subject`/`issuer`
  (tracked on #226). If that ever slips, the cross-conversation + Wikimedia-pseudonym link
  becomes public, not operator-internal.

In short: acceptable given the Wikimedia-pseudonym model and internal-only handling, but it
trades away cross-conversation unlinkability at the operator level and leans on export hygiene
and secret handling rather than on a structural guarantee.

## Conversation-scoped identity (#246, PR #247) — removes the cross-conversation chain

> **Status: rolled out & verified on production 2026-06-23.** `main` (`8ebeb4b`) deployed to the
> `wiki-polis` tool via `deploy.sh --migrate` (the only schema change in that deploy was #221's
> `last_engagement` migration `f4a5b6c7d8e9`; #246 itself adds none), and all sessions cleared. No
> Particiapi change and no Polis-Postgres DDL — the trusted-sub plumbing from #245 is reused as-is.
> Behaviour confirmed on staging (below); prod runs the identical server-side code path.

#245 above used the **bare xid** as the trusted subject, giving one person **one uid across all
conversations**. That is a cross-conversation linkage chain at the Polis layer. #246 scopes the
subject **per conversation** so the chain no longer exists, while keeping the cross-device
stability #245 bought.

**Mechanism (wiki-polis side only — no Particiapi change):**
- `_conversation_subject(xid, conv)` = `HMAC(PARTICIAPI_SUB_SECRET or SECRET_KEY, "{xid}:{conv.id}")`.
  Deterministic per `(person, conversation)`: same person + same conversation → same subject →
  same `uid` (across devices); different conversation → different subject → different `uid`.
  `conv.id` (not the zid) keys it, so a conversation's P2/P6 zids share one uid.
- New route `/c/<slug>/proxy/particiapi/<path>`; the participant client's proxy root points at it.
  The `pa_session` cookie is **path-scoped** to `/c/<slug>/proxy/particiapi`, so the browser only
  returns it on that conversation's calls — each conversation gets its own Polis session/uid with
  no extra client logic. Legacy root route kept for back-compat (`conv=None` → bare-xid).

**What it changes about the privacy posture above:**
- The operator can **no longer link a person across conversations** at the Polis layer (different
  `uid` + `subject` per conversation). The export-hygiene guardrail (#226) still matters, but a
  leak now exposes per-conversation identity, not a cross-conversation chain.
- Within a single conversation the Wikimedia-account *confirmation* limit is unchanged: the
  subject is `HMAC(secret, "{xid}:{conv.id}")` and the xid is recomputable from an enumerable
  `mw_user_id` only by a holder of both the xid scheme and `PARTICIAPI_SUB_SECRET`.
- Side effect: admin-authored statements are no longer distinguishable by a stable
  cross-conversation `uid` — acceptable / desirable.

**Staging validation — PASSED (2026-06-23).** Combined branch `test/246-on-236` on `wiki-polis-dev`
(staging DB is at #236 schema). One Wikimedia user: *dogs vs cats* on laptop **and** mobile both
bound to the same participant (one uid, identical subject `32b6…`); *test1* bound to a **different**
uid + subject. Two independent sessions deriving the identical subject confirms determinism.

**Prod cutover (clean, no grandfather) — DONE 2026-06-23.** Deployed PR #247 (as part of the `main`
deploy) and cleared sessions exactly as in the [Production rollout](#production-rollout-step-by-step)
recipe above (`DELETE FROM sessions` on the app DB — run with the venv interpreter inside the
webservice shell so `sqlalchemy`/`DATABASE_URL` are present), so everyone re-binds per-conversation.
The per-person uid minted by #245 on prod (uid 57, subject `480f…`) orphans the same way the stale
staging rows did — acceptable (~1 day of test data, no anon→identity merge exists anyway).

## Session expiry (7 days) and the re-bind

Particiapi rejects its session cookie after `PERMANENT_SESSION_LIFETIME` (7 days upstream), but
wiki-polis caches that cookie in its own 30-day session; an expired session reads as a 200 with an
empty participant, so the deck re-showed answered statements and a re-answer overwrote the
earlier vote (production, 2026-10-02). `ExploreGateway` (`v2/services/explore.py`) now stores
`boundAt` with the cookie and re-binds when it is missing (state from before this change) or
6 days old (`SESSION_MAX_AGE_SECONDS`), and re-binds once when a cached session reads as an
all-empty participant; each re-bind logs its reason, phase and conversation id only. The progress
queries in `v2/polis_admin.py` map the conversation-scoped subject through `particiapi_users`
(issuer `wiki-polis`) instead of `xids`, which nothing writes under trusted-sub.

For the exposure of stored credentials alongside account identity, see the
[session risk assessment and proposed isolation](docs/prop_session-isolation.md).

## A stored session belongs to one participant (#354)

The cached Particiapi sessions (Explore and Informed voting) are keyed by conversation in the
wiki-polis session. The state also stores `owner`, the xid it was bound for, and
`ExploreGateway` uses a state only for that participant: a state owned by someone else is
dropped and bound afresh, and its cookie is never sent on (staging, 2026-09-05: after a dev-login
switch the second test user voted under the first one's Polis uid). Both dev logins now empty
the session like a real login. State stored before `owner` existed has none: the first
participant to use it adopts it once (it is stamped and kept, not re-bound), so an unbound
session keeps its anonymous uid across the deploy; from then on it is theirs alone. The owner is
never logged.

Whose an unowned state is cannot be read from it. In production every identity change (Wikimedia
login, logout, access code) already emptied the session before #354, so an unowned state was
stored for the participant holding that session. On staging one case differs: a browser that
switched dev-login users before the #354 deploy, and is still the second user after it, holds
the first user's unowned state and adopts it. Staging testers log in again through the dev login
after the deploy, which empties the session.

Unowned states are only used up, never made: each is stamped on first use, and an unused one
goes when its wiki-polis session expires. That session lives 30 days from its last request
(`PERMANENT_SESSION_LIFETIME`, renewed on every request), not 30 days from the deploy, so a
session that stays in use can keep an unowned state for a conversation its holder has not
reopened. The adoption in `ExploreGateway._adopt_unowned` has nothing left to do once no such
session remains.
