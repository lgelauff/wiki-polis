# Testing tiers (for agents)

Three tiers, in increasing fidelity and cost. **Use the lowest tier that can actually
exercise the change** — and escalate only when that tier genuinely can't reach the path.

| Tier | What runs | Backend | Shared state? | Skill |
|---|---|---|---|---|
| 1. Unit | `v2/tests/` | mocked / absent | no (SQLite, per-test) | — (just run; `pr-check` gates it) |
| 2. Local integration | full stack on **your** machine | **real**, local Docker | no (private, torn down) | **`local-e2e`** |
| 3. Staging | a deployed branch on `wiki-polis-dev` | **real**, shared | **yes** | **`staging-chrome-test`** |

Pick the lowest tier that can actually exercise the change; escalate only when the tier below
genuinely can't reach the path (real backend, Toolforge proxy, OAuth, Polis-math timing). The
detail that matters for agents is **how to use tier 3 responsibly**, below.

## Tier 1 — Unit tests (pytest)

- **What:** `v2/tests/` against SQLite, with Polis/Particiapi mocked or absent.
- **When:** pure logic, helpers, routes that don't need the real backend.
- **How:** the canonical CI command is `cd v2 && uv sync && uv run pytest`, but that only
  works once the environment is set up. `v2/app.py` calls `create_app()` at **import**
  time (the last lines of the file) and `v2/tests/conftest.py` imports it, so merely *collecting* the
  suite runs the production startup guards. From a clean checkout, set three variables
  first:

  ```bash
  cd v2
  export DATABASE_URL="sqlite:///:memory:"
  export SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
  export FLASK_DEBUG=1
  uv sync          # or: uv run pytest, which syncs for you
  uv run pytest -q
  ```

  `FLASK_DEBUG=1` is the one that is not obvious: it is the only thing that satisfies the
  four `not app.debug and not app.testing and not _migration_mode` startup guards
  (`TRUSTED_HOSTS`, Redis-backed rate-limit storage, the rate-limit key prefix, and the
  rate-limit identity secret — all in `create_app()`). Without it you get three consecutive
  `RuntimeError`s naming whichever variable is missing first — `DATABASE_URL`, then
  `SECRET_KEY`, then `TRUSTED_HOSTS` — none of which
  mention that the fix is a debug flag. `app.testing` does not help: it is only true
  inside the per-test app, which is built too late to help collection.
- **Install path:** `uv sync` only. The dev tools are in the PEP 735 `[dependency-groups]`
  `dev` group in `v2/pyproject.toml`, which is a uv concept — `pip install -e ".[dev]"`
  exits 0 with a `does not provide the extra 'dev'` warning and silently installs no
  `pytest` at all. If you use pip, install the test tools explicitly.
- **Also run before pushing:** `uvx ruff check .` from `v2/` (pyflakes only — undefined
  names, unused imports), and the frontend gate in `v2/frontend/`:
  `npm ci && npm run typecheck && npm test && npm run build`. `typecheck` regenerates
  `src/api/schema.ts` from `v2/openapi.json`, so a spec change that the SPA has not
  absorbed fails here rather than in the browser.
- **Limits:** can't exercise real voting / results / clustering / featured-statement text —
  those degrade to fallbacks. A bug in a live-backend path **passes here**. That's the
  reason tiers 2 and 3 exist.

## Tier 1½ — Migration check on MariaDB (cheap pre-staging gate)

Tier 1 runs on SQLite, which does **not** enforce the FK/index, `ENUM`, or `JSON` DDL rules
that Toolforge's **MariaDB** does. A migration can pass `pytest` yet fail `flask db upgrade`
on deploy — e.g. err 1553, *"cannot drop index needed in a foreign key constraint"*. Until now
that only surfaced at tier 3 (staging), where a half-applied migration leaves the shared DB
broken for everyone (see `guide_runbook.md` → *Migration fails with "Duplicate column"
(alembic drift)*).

- **What:** runs the migration chain against a real, throwaway MariaDB — bootstraps the base
  schema, then applies the current branch's migrations exactly as a deploy would.
- **When:** any change that adds or edits a file under `v2/migrations/versions/`.
- **How (local):** `bash migration-check.sh` from the repo root (needs Docker; spins and tears
  down its own MariaDB). Pass a base ref as `$1` (defaults to `origin/main`).
- **CI:** the `migrations-mariadb` job in `.github/workflows/test.yml` runs the same script
  against a MariaDB service on every PR — so "SQLite-only CI" no longer misses this class of bug.
- **Known limitation:** the base schema is bootstrapped with SQLAlchemy's `create_all()` (from
  the current models) rather than by replaying the base ref's actual migration history from
  empty. This won't catch a bug that only depends on schema state produced by an intermediate
  historical migration rather than the final shape — a narrower gap than the SQLite-vs-MariaDB
  one above, but still a gap.

## Tier 2 — Local integration (you launch the whole platform)

- **What:** the full stack on your machine — Particiapi + Polis server + Polis math +
  Postgres (Docker) **plus** the Flask v2 app — driven end to end.
- **When:** the change touches paths mocked tests can't cover (voting, results, arguments,
  phase transitions, Phase-6 init, identity reveal) and you want to verify **before** staging.
- **How:** the **`local-e2e`** skill. It takes an exclusive lock, brings the stack up, asks
  which flows to drive, exercises them, and **always tears the containers down + releases the
  lock** when finished. State is private to your machine — nothing shared, nothing to clean up
  afterward.
- **Limits:** not the Toolforge front proxy, not multi-worker uwsgi, not real OAuth, not the
  shared staging data. For those, go to tier 3.

## Tier 3 — Staging (deploy any branch to `wiki-polis-dev`)

- **What:** deploy **any branch** to the shared Toolforge staging tool (`wiki-polis-dev`) and
  try it against the real backend. Confirm everything still works end to end.
- **When:** live-backend behaviour local can't reproduce (Toolforge proxy, multi-worker, real
  OAuth, real Polis-math timing), or a human-style smoke before merge.
- **Freedom — staging is a sandbox.** You may deploy any branch, **create new issues**, fix or
  change anything, and mutate data (the `test` conversation is throwaway). You don't need to ask
  permission to experiment on staging the way you would on prod.
- **Deploy:** present the commands for the user to run (you don't have SSH) — see
  `staging-chrome-test` skill, Step 0. `bash ~/wiki-polis/deploy.sh <branch> [--migrate]`;
  restore with `deploy.sh main` when done.
- **Login:** staging has two kinds of identity (#118 is resolved).
  - **A real Wikimedia account** through OAuth, for site admin and organizer checks. The user
    logs in once in the browser profile; an agent reuses the session and never completes OAuth
    or handles a password.
  - **The signed staging dev-login** for the built-in test users `dev-user-1`, `dev-user-2` and
    `dev-user-3`. They have no Wikimedia account, so a session as one of them reaches nothing
    outside staging. See `guide_runbook.md` → *Logging in to staging* for the link recipe. The
    user generates the link. The user may paste it in the chat, and the agent may then open it,
    as long as it is for staging. The agent does not repeat the link or the token, and does not
    put them in a file, a commit or GitHub.

### Test identities and roles (standard for every staging check)

Check each changed screen as every role that can reach it, not only as the user's own account:

| Role | Identity | How it gets the role |
|---|---|---|
| Site admin, organizer | the user's own Wikimedia account | already configured |
| Moderator only | `dev-user-3` | joins the consultation once, then gets Moderator under Settings › Roles from a site admin |
| Participant | `dev-user-1`, `dev-user-2` | join the consultation |

- Plan the identities per check up front and ask the user to switch logins in batches.
- Confirm the deployed commit before trusting a result: the short hash is in the footer of the
  participant pages (for example `/consultations`), not in the admin console's footer.
- Addresses: Admin home is `/admin`, the site admin dashboard is `/site-admin` (see
  `v2/docs/admin_site_map.md`).
- A browser extension limited to the staging site cannot read other sites or the OAuth page. If
  every page times out when a script runs, check the extension's site access before suspecting
  the app.
- Staging screenshots show real usernames and pseudonyms: never post them publicly. Use
  screenshots from a local run with seeded data for PRs and issues.

### Database hygiene on staging (hard rule)

**Leave the staging database in a decent state for the next user.** Staging is shared, so a
broken DB blocks everyone after you.

- If you **cause or hit a database error** — a half-applied or failed migration, a phantom
  `alembic_version`, a schema/column mismatch, corrupt rows — **fix it before you leave.** Do
  not walk away from a broken staging DB.
- Recovery moves are documented in `v2/guide_runbook.md` → *Migration fails with "Duplicate
  column" (alembic drift)* (query staging MySQL via SQLAlchemy, repair a phantom
  `alembic_version`, re-run `flask db upgrade`).
- If the DB is broken **beyond a clean fix**, say so explicitly and stop — don't leave it
  silently broken or paper over it. Staging is meant to be rebuildable from the runbook; flag it
  so it can be reset, rather than letting the next user discover it the hard way.
- When you're done, **restore the deployed branch** (`bash ~/wiki-polis/deploy.sh main`) unless
  the user wants your branch left up.

### Test-data isolation (shared environment)

Standard practice for a shared test environment — don't clash with whatever else is there:

- **Namespace what you create.** New conversations / statements / arguments should carry a
  unique, identifiable marker (e.g. a slug like `test-<PR#>-<id>` plus a `[<PR#> staging test]`
  tag) so your data is distinguishable, removable, and not mistaken for someone else's.
- **Prefer the throwaway `test` conversation** for messy or destructive actions; spin up a fresh
  uniquely-named one only when you need isolation from it.
- **No real or sensitive data.** Staging is not anonymised production — never enter real personal
  data, credentials, or anything you wouldn't put in a public test fixture.

## Choosing the tier

- Logic only → **tier 1**.
- Touches the real backend, want a private check first → **tier 2** (`local-e2e`).
- Needs the real deployed/shared environment or a human-style smoke → **tier 3** (`staging-chrome-test`).
- Typical pre-merge flow: **tier 1 always → tier 2 if backend-touching → tier 3 only when needed.**
  `pr-check` orchestrates tier 1 + targeted verification and tells you when a tier-3 human smoke
  is warranted.
