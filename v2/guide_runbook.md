# Operator runbook

> **Status — operational.** Production is **live** at `wiki-polis.toolforge.org` (VPS
> backend up). This is the day-2 operations guide — people follow it to actually run
> things, so anything not yet live or unverified in production is flagged inline with a
> **not live yet** tag. Unmarked procedures are live. First-time provisioning lives in
> [`guide_deployment.md`](guide_deployment.md); env vars are in its Environment variables reference.

## Routine procedures

These already live in the deployment guide; this runbook is the day-2 entry point to
them:

- **Deploy a new version** → [Ongoing deploys](guide_deployment.md#ongoing-deploys) (or `bash ~/wiki-polis/deploy.sh`).
- **Run a database migration** → [Database migrations](guide_deployment.md#database-migrations) (use `deploy.sh --migrate` for a [jobs service](ops/webservice-jobs.md)).
- **Toolforge quirks** → [Toolforge gotchas](guide_deployment.md#toolforge-gotchas).
- **Create voucher codes** → [Voucher codes](#voucher-codes) below (or in the admin console: Settings › Access codes).
- **Check PDF rendering on staging** (**not live yet**) → [Offline WeasyPrint preflight](docs/guide_pdf-preflight.md).

## Copies that show waiting statements

A duplicate of a consultation that approves statements automatically used to get a Polis
conversation that shows waiting statements to participants. New copies are right; list the
older ones inside the webservice shell, and correct them one at a time:

```bash
# Read-only. Tab-separated: slug, approval setting, number of statements waiting now.
flask --app app waiting-visible

# Hide waiting statements in one consultation. Approves or hides nothing itself.
flask --app app waiting-visible --fix <slug>
```

Do not use the approval setting on the console for this: changing it in such a consultation
approves every waiting statement first, including those a moderator sent back to waiting.

## Seeds stored escaped before #616

Until #616, organizer seed statements were HTML-escaped before they were sent to Polis,
so some show "&amp;", "&lt;" or "&nbsp;" there. Deploy #616 with the webservice stopped
during `flask db upgrade`: the old code still escapes, and a row it writes between the
migration and the restart stays escaped. If it was not stopped, check rows created since
the migration for "&amp;", "&lt;" and "&gt;".

After the migration, list the escaped seeds once, inside the webservice shell like a
migration, and correct each one in Polis by hand:

```bash
# Read-only. Tab-separated: slug, place, statement id, text as stored, as it should read.
flask --app app escaped-seeds > escaped-seeds.tsv        # every consultation
flask --app app escaped-seeds <slug>                    # one consultation

# Once those seeds are fixed in Polis (Round 6 copies too): copy the fixed text into
# Proto's own copies.
flask --app app escaped-seeds --refresh-cache
```

Places:

- **polis**: the seed in the consultation's Polis conversation.
- **round6**: its copy in the Round 6 conversation. Fix these too: the Round 6 re-sync
  matches featured statements to Round 6 by text.
- **cache**: Proto's own copy of a featured statement, used by informed voting and the
  results. It only fills while empty, so `--refresh-cache` replaces it.
- **polis-unflagged**, **round6-unflagged**: Polis did not say whether the statement is a
  seed. Check by hand; it may be a participant's own text.

Tabs, newlines and other unprintable characters in the text are printed as escapes
(`\t`, `\n`, `\xa0`). `--refresh-cache` only copies a seed that is no longer escaped
in Polis and whose own Round 6 copy is fixed too; other Round 6 statements don't matter.
It refreshes nothing for a consultation whose Round 6 conversation could not be read. It
says why on stderr for each row it leaves.

## Voucher codes

Organizers make and import codes in the admin console (Settings › Access codes, #544).
The same can be done from the shell; setting a link end date can only be done there. On Toolforge, run these inside the webservice shell, like a migration
([Database migrations](guide_deployment.md#database-migrations)): the database settings
only exist there.

```bash
# Generate 200 codes and save them. They are printed once and cannot be shown again:
# only their HMACs are stored.
flask --app app vouchers generate <slug> 200 --label "Workshop Utrecht 12 Oct" > codes.txt

# Import the organizers' own codes, one per line (a file, or - for stdin).
flask --app app vouchers import <slug> organizer-codes.txt --label "Printed cards"

# Optional: the last day (UTC) on which a link signs a returning holder back in (#412).
# Set it when creating a batch, or change it later; never-ends removes the date.
flask --app app vouchers generate <slug> 200 --label "Event" --link-resume-until 2026-12-01
flask --app app vouchers set-link-resume <slug> 2026-12-01 --label "Event"
flask --app app vouchers set-link-resume <slug> never-ends
```

- **Links and their last day (#412).** Every code works as a link (`/c/<slug>/v?v=<code>`)
  and typed. Without a date, a link signs its holder back in for as long as the code
  lives. After the batch's last day, a link to a code that is already in use opens the
  code page and asks for the code to be typed; typing it still signs the holder back in,
  and a first use by link still joins. `set-link-resume` without `--label` changes every
  batch of the process.

- **Same codes in several processes:** import the same list into each process. Each
  process stores its own HMACs, and each code makes a separate account per process.
  Generated codes cannot be copied afterwards, so for shared codes, import.
- **Import rules:** capitals, spaces and hyphens are ignored; a code must then be 5–64
  letters and digits (entry tells anyone typing fewer than 5 that codes are longer).
  Lines that are not valid are listed so the file can be fixed; a code already in the
  process is skipped and counted. The import warns, without printing them, about codes
  that are digits only or shorter than 8 characters.
- **Wrong codes lock out the guesser, never the process.** After 3 wrong codes in a
  minute, that browser session waits until the minute is up ("That was too many wrong
  codes. Wait N seconds"). Everyone else keeps getting in. The limit is the Toolforge
  envvar `VOUCHER_SESSION_FAILURE_LIMIT` (default `3 per minute`); change it and restart
  the webservice.
- **How guessable codes are.** A guesser who discards their cookie gets a fresh
  budget each time, so the real cap is the site-wide limit on unauthenticated requests,
  600 a minute (shared with Wikimedia login), about 860,000 guesses a day. An IP-based
  lockout would close that gap but depends on what Toolforge passes (#458, #411). And
  because a code signs back into its account (#412), a hit on a code that was already
  used takes over that participant's account. Expected hits, guessing flat out:

  | Codes in the process | Hits |
  |---|---|
  | 200 five-digit numbers | over 1,000 a day |
  | 500 random 5 letters+digits | about 7 a day |
  | 500 random 6 letters+digits | about one every 5 days |
  | 500 random 8 letters+digits | effectively never |
  | generated (12 characters) | never |

  Sequential or patterned lists (`ROOM001`, `ROOM002`) are guessable at any length. For
  organizer-made codes, ask for 8 or more random letters and digits; short codes are
  only safe with IP lockout (#458) or for low-stakes processes.
- **If guessing happens,** it shows as a spike in 429s on
  `POST /api/v1/conversations/<slug>/access-code` and in
  unauthenticated traffic generally. Revoke and reissue the batch with longer codes.
- **Handle the output as credentials.** Whoever holds a code is that participant.
  Delete `codes.txt` from the shell once it has been handed over.
- **Withdrawing** is done in the admin console, by an organizer or a site admin; there is
  no command. Settings › Access codes withdraws the unused codes of a batch, or one code
  typed in (in use or not: an account that joined with it is logged out on its next
  request). Content › Participants withdraws the code a participant joined with, by
  pseudonym. Neither screen links a code to a pseudonym. A withdrawn code cannot be
  brought back; what the participant contributed stays.
- The console also generates and imports codes (same tab). Generated codes are shown once.
  If the connection drops while the new codes are on their way, the batch exists and
  nobody has its codes: withdraw that batch's unused codes and generate again.

## Monitoring & health

- `GET /health` returns `{"db", "particiapi", "status"}`. **Caveat:** it is a
  *reachability* check, not a correctness check — it reports `"particiapi": "ok"` even
  when its upstream probe returns a 404. A green `/health` means "the process answered,"
  not "Particiapi is serving correctly." Treat a non-200 or a connection error as the
  real alarm.
- A scheduled GitHub Actions smoke check (`microservice-smoke.yml`) runs every 6 hours
  against staging by default. It calls `/health` and, when `EMBEDDING_SIDECAR_URL` is
  configured, the embedding sidecar `/health` and `/similarity` endpoints. Configure:
  `WIKI_POLIS_STAGING_URL` (repo variable, optional),
  `EMBEDDING_SIDECAR_URL` (repo variable, optional), and
  `MICROSERVICE_HEALTHCHECKS_URL` (repo secret, optional dead-man ping). Manual run:
  `python v2/ops/microservice_smoke.py --wiki-base-url https://wiki-polis-dev.toolforge.org`.
- Centralised log aggregation across the VPS + Toolforge is configured in code and
  sample VPS files, but **not live yet** until the Loki/Grafana compose stack and
  Toolforge `LOKI_*` envvars are installed. See [Central log aggregation](#central-log-aggregation).
- **Scheduled phase transitions (`phase-scheduler` job).** A Toolforge scheduled job, defined
  in `jobs.yaml` at the repo root, runs `v2/bin/phase-scheduler.sh` →
  `flask --app app process-phase-schedules` on a `*/5 * * * *` cron cadence, applying any
  scheduled phase transition whose time has passed. It also checks for pending closures
  of new statements in the last 24 hours of Explore. The CLI counts those separately.
  `deploy.sh` reconciles it via
  `toolforge jobs load ~/wiki-polis/jobs.yaml` on every deploy, so the schedule is re-asserted
  each time (a failure to load is non-fatal to the web deploy but printed loudly — see
  `deploy.sh`). **If a scheduled transition didn't fire, this job is where to look:**
  `toolforge jobs list` shows whether `phase-scheduler` is registered and its last run; the job
  is configured with `emails: onfailure`, so a crashed run should also show up as an email to
  the tool's maintainers.
- **The reminder run (`process-reminders`).** No job exists yet. The job line to add, its
  timeout, and the steps for a stuck run are in
  [`docs/guide_reminder-run.md`](docs/guide_reminder-run.md).

## Logs

- **Toolforge (Flask):** `/data/project/wiki-polis/uwsgi.log` (staging:
  `/data/project/wiki-polis-dev/uwsgi.log`). The file can contain non-text bytes, so
  **force text mode with `grep -a`** or matches are silently hidden ("binary file
  matches"). Filter rotation noise: `tail -50 …/uwsgi.log | grep -av lseek`. See
  [Investigating a 5xx](#investigating-a-5xx) for reading the status code correctly.
  The file holds two kinds of lines: uWSGI's own request line (method, path, status,
  time; no query string, so no access code from a link, #663) and the app's JSON lines.
  The request-line format comes from `v2/ops/uwsgi.ini`, which is copied to the tool by
  hand (`guide_deployment.md`, "Add uwsgi.ini").
  **A uWSGI request line is not trusted input.** Its path is percent-decoded and
  written as it is: a request with `%0a` in the path starts a new line, which can look
  like any other line in the file. A code sent in the path (`/c/<slug>/v/<code>`, not a
  link we hand out) is written in full. The app's JSON line, with its `request_id`, is
  the record to rely on. `werr` and `ioerr` on the request line count failed writes and
  reads: a client that went away before the answer was sent.
- **VPS (Polis / Particiapi / Postgres):** `docker logs <container>`, or
  `docker-compose logs <service>` from the `particiapp-docker` directory for
  **production**. For **staging** the stack runs under a non-default compose project
  name — use `docker-compose -p wiki-polis-staging logs <service>` (see
  [Staging environment](#staging-environment)).

### Central log aggregation

**not live yet:** these are the install steps for #49. They are additive; logs still
go to `uwsgi.log` and Docker stdout.

1. Copy `v2/ops/logging/` to the VPS, set `GRAFANA_ADMIN_PASSWORD` in an `.env` file,
   and start the stack:

       cd ~/wiki-polis/v2/ops/logging
       docker-compose -f docker-compose.loki.yaml up -d

2. Install the nginx snippet from `nginx-loki-grafana.conf`, create
   `/etc/nginx/wiki-polis-loki.htpasswd`, and reload nginx. Loki must be reachable at
   an HTTPS URL protected by basic auth so Toolforge can push to it.
3. In Grafana, add Loki datasource `http://loki:3100`. Use `{service="wiki-polis"}` for
   Flask logs and the Polis service names for backend logs. The `service` label
   `wiki-polis` is intentionally distinct from the Polis container services.
4. Set Toolforge envvars on both staging and production:

       toolforge envvars create LOKI_URL
       toolforge envvars create LOKI_USERNAME
       toolforge envvars create LOKI_PASSWORD
       toolforge envvars create LOKI_LABELS 'stack=toolforge'
       toolforge envvars create WIKI_POLIS_ENV 'staging'   # or prod

5. Restart the webservice and confirm a startup line appears in Grafana. If Loki is
   down, requests should still complete; the app drops or logs Loki handler errors
   without treating Loki as a request-path dependency.

## Changes not showing up in the browser

If a deployed change to CSS, JS, or fonts isn't visible:

1. **Check the footer SHA.** The git commit hash in the page footer must match what you
   deployed. If it doesn't, the pod is still running the old code — wait for the deploy
   to finish or restart the webservice.
2. **Hard-reload isn't enough.** `/static/` responses are cached for 1 week
   (`Cache-Control: public, max-age=604800`). A normal reload or even `Cmd+Shift+R` may
   still serve the old cached file if the URL hasn't changed.
3. **The URL must change.** What busts the cache is Vite's content hash in the SPA
   bundle filenames (`/static/spa/assets/index-<hash>.js`); the shell document
   `index.html` references them. If the footer SHA matches your deploy but the asset
   still looks wrong, open DevTools → Network → find the file and check its filename
   hash matches the one in the shell's `<script src>`. If it doesn't, something is
   serving stale HTML — check your local browser cache or a proxy/CDN in front.
4. **Force-clear for local testing.** DevTools → Network → check **Disable cache** while
   DevTools is open, then reload. This bypasses the browser cache entirely for that session.

## Investigating a 5xx

When a 5xx is reported (by a soak run, monitoring, or a user), work outside-in:

1. **Did it even reach the Flask app?** Grep the uwsgi log (with `-a`, see above):

       grep -a "<path fragment>" /data/project/<tool>/uwsgi.log | tail -20

   **Read the status correctly.** A uwsgi request line has the status after `=>`:
   `[pid: 12] GET /c/demo => 200 in 41 ms, 5120 bytes, werr 0, ioerr 0 [...]`.
   The path has no query string (#663). Lines from before that format was installed end with the status in
   `(HTTP/1.1 NNN)`; their `req: 503/1521` field near the *start* is uwsgi's request
   counter — **not** an HTTP 503. Don't be fooled by grepping for `503`.
   - request appears with `=> 5xx` (older lines: `(HTTP/1.1 5xx)`) → the app (or a
     backend it proxied to) produced it → go to step 2.
   - request is **absent** (its neighbours are logged, it isn't) → **Toolforge's front
     proxy** returned the 5xx (usually 503) because the webservice pod was momentarily
     unavailable/saturated. The app never saw it. Transient; if frequent, raise the
     uwsgi `processes`/`threads` in `~/www/python/uwsgi.ini`.
2. **App or voting backend?** Flask calls Particiapi and Polis itself. When a vote, a
   submission or a phase change fails there, the API answers with a 5xx and an error code in the
   JSON body (for example `upstream_unavailable`, 502). Some results pages answer 200 and say
   the results are unavailable instead. Look for the traceback or warning with the same
   `request_id` (timestamp must match the incident!). If it shows a failed call to
   Particiapi or Polis → check the backend.
3. **Backend (VPS).** SSH to `wiki-polis-backend`; `docker ps` — anything restarting /
   unhealthy / OOMKilled? For staging remember the project flag:
   `docker-compose -p wiki-polis-staging logs --since 30m particiapi`.
4. **Reproduce** by hand in a browser on staging. `v2/synthetic_traffic.py` can't help at the
   moment: it still calls the `/proxy/particiapi/…` and `/c/<slug>/statements/new` routes that
   were removed with the old frontend ([#130](https://github.com/lgelauff/wiki-polis/issues/130)).

## Inspecting Polis data (votes & statements)

**Statement votes live only in the Polis Postgres on the VPS — never in the wiki-polis
Flask DB.** (The Flask ToolsDB holds `participation`/pseudonyms and *argument* votes
(`argument_vote`); a statement vote goes browser → Flask (`/api/v1/*`) → Particiapi → Polis PG.) So to
verify a vote, query Polis PG directly. Connect with `docker exec` (no password needed)
— note the role/db is **`polis`**, *not* `postgres`:

```bash
CID=wiki-polis-staging_postgres_1        # prod: particiapp-docker_postgres_1
docker exec -it $CID psql -U polis -d polis -c '\d votes'
```

Key tables (Polis schema):
- `zinvites(zinvite, zid)` — maps the conversation's zinvite string (the `polis_id` shown
  on the admin page) to the numeric `zid`.
- `comments(zid, tid, txt, mod, active)` — the statements (`tid` = statement id).
- `votes(zid, pid, tid, vote, created, …)` — **append-only** vote history. `vote` is
  **−1 = agree, 0 = pass, 1 = disagree**; `created` is **epoch-millis** (`to_timestamp(created/1000.0)`
  to read it). There is **no `modified` column** here.
- `votes_latest_unique(zid, pid, tid, vote, modified)` — **the authoritative current vote**
  per (participant, statement). An INSERT rule on `votes` upserts this table on every vote,
  so a re-vote flips `vote` and bumps `modified` here while leaving a second history row in
  `votes`.

> **The raw vote sign is inverted vs the Polis CSV export — don't "correct" it.**
> In these raw tables (and in our app's vote API) `vote = -1` is **agree**, `+1` is
> **disagree**, `0` is pass — matching the web component's `Vote` enum (`Agree:-1,
> Disagree:1`). Polis's **official `participants-votes` export flips the sign** to the
> intuitive `agree = +1, disagree = -1`: it negates every vote in
> `math/src/polismath/darwin/export.clj` (`get-corrected-conversation-votes` →
> `(partial * -1)`), with the comment *"Flip the signs on the votes XXX (remove when we
> switch)"*. So both are "right" at different layers: reading raw PG, **`-1` = agree**.
> The flip is undocumented upstream and flagged as tech-debt, so it could change in a
> future Polis bump — re-check after upgrades.

```bash
# Current (authoritative) vote per participant+statement in a conversation:
docker exec -it $CID psql -U polis -d polis -c \
  "SELECT pid, tid, vote, to_timestamp(modified/1000.0) AS modified_at
     FROM votes_latest_unique
    WHERE zid = (SELECT zid FROM zinvites WHERE zinvite='<ZINVITE>')
    ORDER BY modified DESC LIMIT 20;"

# Full vote history (a vote *change* shows as two rows for the same pid+tid):
docker exec -it $CID psql -U polis -d polis -c \
  "SELECT pid, tid, vote, to_timestamp(created/1000.0) AS voted_at
     FROM votes
    WHERE zid = (SELECT zid FROM zinvites WHERE zinvite='<ZINVITE>')
    ORDER BY created DESC LIMIT 20;"
```

## Diagnosing unavailable intermediate results

The intermediate-results page reads the saved initial-round snapshot in Polis
Postgres. It shows "Intermediate results are currently unavailable" when there is
no snapshot or when the snapshot has no positions that satisfy the
[reporting rules](pub_privacy.md#how-your-opinions-stay-private).

If the admin stats panel is also blank, check `POLIS_DATABASE_URL` first. Toolforge
pods require the VPS private IP directly because they cannot resolve WMCS internal
hostnames. Use port `5442` for staging.

Check how many participants responded and when Polis last processed the round:

```bash
CID=wiki-polis-staging_postgres_1 # Use particiapp-docker_postgres_1 for production.
docker exec -it "$CID" psql -U polis -d polis -c "
  SELECT count(DISTINCT v.pid) AS voters,
         to_timestamp(max(v.created) / 1000.0) AS latest_vote
  FROM votes v JOIN zinvites z ON z.zid = v.zid
  WHERE z.zinvite = '<ZINVITE>';

  SELECT m.math_tick, to_timestamp(m.last_vote_timestamp / 1000.0) AS processed_vote
  FROM math_main m JOIN zinvites z ON z.zid = m.zid
  WHERE z.zinvite = '<ZINVITE>' AND m.math_env = 'prod';"
```

The deployed math worker refreshes snapshots through its vote and moderation
pollers. If math lags after votes or an operator needs to rebuild a snapshot, use
the manual recompute procedure in
[phase6-vote-sign-repair.md](ops/phase6-vote-sign-repair.md) step 5b.

### Did a repair actually reach the clusters?

**Look at the results page.** That is the ground truth — the same artifact a participant
sees — and it is the only check that cannot mislead you.

`math_tick` is a tempting proxy and a poor one. It advances whenever a recompute runs,
including one that read a cached vote matrix rather than the repaired rows, so it can
report success while the groups on screen stay wrong. `worker_tasks.finished_time` and
`attempts` are worse: neither is ever written for `update_math` on any deployment.

So after a repair: open the Phase 6 results and read one opinion group against a statement
whose direction you know. If it reads correctly, you are done. If not, work through the
routes in [`ops/phase6-vote-sign-repair.md`](ops/phase6-vote-sign-repair.md) step 5b and
look again after each — the page, not the tick.

## Migration fails with "Duplicate column" (alembic drift)

**First: did a migration stop halfway?** MariaDB keeps each table change a migration made before
it stopped, but the revision is recorded only at the end. Then **do not stamp**: the changes after
the stop are still missing. The migrations from `ab304e3a79cd` on skip what already exists, so run
`deploy.sh --migrate` again. An older migration does not: compare the schema with its `upgrade()`,
undo the part that was applied, and run it again. The rest of this section is about drift, where
the whole migration is already in the schema.

**Symptom:** `deploy.sh --migrate` fails with e.g. `(1060, "Duplicate column name 'phase6_card_order'")` while "Running upgrade `<old>` -> `<rev>`". The migration is trying to ADD a column that already exists.

**Cause:** the DB's `alembic_version` lags behind the actual schema. This happens when a column reached the DB some other way than its migration — most often because the schema was built (or extended) with SQLAlchemy `create_all()`, which creates *all* current model columns, while `alembic_version` stayed stamped at an older revision. Alembic then replays a migration whose column is already present.

**Fix — verify, then stamp the already-applied revision, then upgrade.** Do NOT blindly stamp to head: that would skip migrations whose changes are genuinely missing. Confirm the specific column exists first.

```bash
# On the bastion, with Toolforge envvars loaded + venv active (see deploy.sh), in v2/:
MIGRATION_MODE=1 flask --app app db current        # the lagging revision

# Confirm that EVERYTHING the failing migration changes ALREADY exists: each table, column,
# index and changed column in its upgrade() (so stamping skips nothing):
MIGRATION_MODE=1 flask --app app shell <<'PY'
from db import db
from sqlalchemy import inspect
insp = inspect(db.engine)
print('participations:', [c['name'] for c in insp.get_columns('participations')])
print('conversations :', [c['name'] for c in insp.get_columns('conversations')])
PY

# If (and only if) all of that is present and the NEXT migration's changes are absent:
MIGRATION_MODE=1 flask --app app db stamp <revision-whose-column-already-exists>
MIGRATION_MODE=1 flask --app app db upgrade        # applies the genuinely-missing ones
MIGRATION_MODE=1 flask --app app db current        # expect: <head> (head)
```

`stamp` marks a revision as applied **without running it** — safe only because you verified that all its schema changes are already present. After this the version table tracks true head and `--migrate` works normally again.

**Prevention:** add a migration for every model column (don't rely on `create_all()` to extend a live DB), and keep `alembic_version` in lockstep with the schema. (Historically the `phase_*` toggle columns were added to the model without migrations — the root of this drift.)

## Backups & restore

- **Backups:** `v2/ops/backups/backup_polis_postgres_b2.sh` dumps production and
  staging Polis Postgres from the VPS containers, uploads to Backblaze B2 via `rclone`,
  deletes the local copy, and pings a dead-man URL. `backup_toolsdb_b2.sh` does the same
  for ToolsDB from Toolforge using `mysqldump` and a MySQL option file.
- **Status:** **not live yet** until cron jobs, B2 bucket, rclone config, and
  Healthchecks URLs are installed and the first restore drill succeeds.
- **Daily verification:** check the dead-man dashboard first. If it missed a run, SSH to
  the relevant host and run the backup script manually with the same envvars.
- **List remote dumps:**

      rclone lsf b2:wiki-polis-postgres-backups/prod
      rclone lsf b2:wiki-polis-postgres-backups/staging
      rclone lsf b2:wiki-polis-postgres-backups/toolsdb

- **Restore drill** (rehearse before you need it):
  1. Copy the latest dump to the VPS and verify gzip integrity:

         rclone copyto b2:wiki-polis-postgres-backups/prod/<dump>.sql.gz /tmp/<dump>.sql.gz
         gzip -t /tmp/<dump>.sql.gz
         gunzip -c /tmp/<dump>.sql.gz > /tmp/polis-restore.sql

  2. Restore into a scratch database first:

         docker exec particiapp-docker_postgres_1 createdb -U polis polis_restore_test
         docker exec -i particiapp-docker_postgres_1 \
           psql -U polis -d polis_restore_test < /tmp/polis-restore.sql

  3. Sanity-check row counts against production:

         docker exec particiapp-docker_postgres_1 psql -U polis -d polis_restore_test -c \
           "SELECT COUNT(*) FROM conversations; SELECT COUNT(*) FROM votes;"

  4. Only restore into the live DB with the stack stopped and after taking a fresh
     pre-restore dump. Record the drill date and dump name in the password manager.
- **Secrets backup:** export Toolforge envvar names/values and copy the VPS `.env` values
  into the password manager whenever they change. Database dumps without these secrets are
  not enough to restore service.

## Staging environment

`wiki-polis-dev.toolforge.org` is a **permanent** staging tool (decision D-MON) with its
own backend stack — **fully isolated from production**. Validate changes here before
deploying to the `wiki-polis` production tool.

**Topology.** One VPS host (`wiki-polis-backend`) runs **two complete particiapp stacks**
side by side; staging and production never share a database:

| Stack | particiapi | polis-server | postgres | compose project |
|---|---|---|---|---|
| **production** | 8000 | 8001 | 5432 | `particiapp-docker` (dir default) |
| **staging** | 8010 | 8011 | 5442 | `wiki-polis-staging` |

Each stack runs our patched Polis server image (`wiki-polis/polis-server:fd440c3e-594`,
#594) once it has been switched; the image is set per stack in its `docker-compose.yaml`,
so check there which one a stack runs. To build it, switch a stack or undo, see
`guide_deployment.md` → *Polis server: our patched image (#594)*.

`wiki-polis-dev`'s `PARTICIAPI_BASE_URL` points at `…:8010` (the staging particiapi), so
staging conversation/vote data lives in the **staging** Polis Postgres. Mutating staging —
e.g. synthetic traffic on the `test` conversation — never touches production.

**Gotcha — the staging compose project name.** The staging stack was brought up under
project name **`wiki-polis-staging`**, not its directory name (`particiapp-docker-staging`).
So `docker-compose ps` *inside that directory shows nothing*. Manage it with the project
flag (or `docker ps`, which always shows the truth — staging containers are
`wiki-polis-staging_*`):

    docker-compose -p wiki-polis-staging ps
    docker-compose -p wiki-polis-staging logs --since 30m <service>
    # or export COMPOSE_PROJECT_NAME=wiki-polis-staging

**Logging in to staging (headless or browser).** Browser checks should use Wikimedia
OAuth. For headless staging checks, `wiki-polis-dev` may enable the signed dev-login
route by setting `STAGING_DEV_TOKEN` as a Toolforge envvar. The route is intentionally
limited to the staging tool (`TOOL_NAME=wiki-polis-dev`, `WIKI_POLIS_ENV=staging`, or
`TRUSTED_HOSTS` containing `wiki-polis-dev.toolforge.org`) and does not register on
production.

Generate a per-user login token on the bastion without putting the secret in the shell
history:

```bash
read -rsp "STAGING_DEV_TOKEN: " STAGING_DEV_TOKEN; echo; export STAGING_DEV_TOKEN
python3 - <<'PY'
import hashlib, hmac, os
for username in ("dev-user-1", "dev-user-2", "dev-user-3"):
    token = hmac.new(os.environ["STAGING_DEV_TOKEN"].encode(),
                     username.encode(), hashlib.sha256).hexdigest()
    print(f"{username}: {token}")
PY
unset STAGING_DEV_TOKEN
```

Or print one ready login link without the secret ever appearing on screen or in history:

```bash
STAGING_DEV_TOKEN=$(toolforge envvars show STAGING_DEV_TOKEN | tail -1 | awk '{print $NF}') python3 -c 'import hmac,hashlib,os;print("https://wiki-polis-dev.toolforge.org/dev/login/dev-user-3?token="+hmac.new(os.environ["STAGING_DEV_TOKEN"].encode(),b"dev-user-3",hashlib.sha256).hexdigest())'
```

The link works as a password for that test user, on staging only. You may paste it into the chat
with your own agent, which can then open it; don't put it in an issue, a pull request or any
other public place. To check that the route is switched on without a token, request
`/dev/login/dev-user-1?token=x`: 403 means it is on (wrong token), 404 means it is off.
For role checks see `guide_testing-tiers.md` → *Test identities and roles*.

Then open `/dev/login/dev-user-1?token=<token>` in a browser. (`synthetic_traffic.py` can use
the same route, but it doesn't work against the current app, see [#130](https://github.com/lgelauff/wiki-polis/issues/130).) The single-user
`/dev-login` variant remains local-debug-only.

**Deploying to staging.** `become wiki-polis-dev`, then
`bash ~/wiki-polis/deploy.sh <branch>` (add `--migrate` only for schema changes). Confirm
the printed commit hash is what you intended; it also appears in the page footer.

**Load note.** Under sustained synthetic load (~6 req/s) staging occasionally returns a
single ingress `503` (~1 in 3000) — Toolforge's front proxy when the pod is briefly
saturated, **not** the app (see [Investigating a 5xx](#investigating-a-5xx)). For a
prototype this is harmless; raise uwsgi `processes`/`threads` only if real bursty traffic
is expected.

**Cold-pod latency.** Staging receives little traffic so its Kubernetes pod is frequently
reaped by Toolforge. The first request after a cold start pays ~30 s while the pod
schedules, the container starts, and the Django app boots. Subsequent requests are fast.
Production is unaffected as long as it receives regular traffic. There is no fix short of
a keepalive cron job (`curl -s -o /dev/null https://wiki-polis-dev.toolforge.org/ ` every
10 min from a Toolforge cron).


## Sending an update to people who agreed to it

For site admins. There is no button that sends an update to participants; you do it from your
own computer, through the bot account.

1. In the admin console, open the consultation's Overview and find **Who agreed to updates**.
   Download the table (CSV). Each download is recorded. Only a site admin logged in with a
   Wikimedia account can do this.
2. Write the message in a plain-text file.
3. From a checkout of the repository, do a dry run. It sends nothing:

   ```bash
   python3 v2/tools/mail_from_updates_csv.py --csv who.csv --message msg.txt --subject "..."
   ```

4. Send a test to yourself with `--to YourName` in place of `--csv who.csv`, plus `--send`.
5. Send for real by adding `--send` to the command of step 3. It asks for the bot password and
   makes you type `SEND`.

- **Mail or talk page.** The default is wiki-mail, to people who agreed to wiki-mail.
  `--channel talk` posts on the user talk pages of people who agreed to that instead. A talk
  page is public.
- **Which wiki.** The default is `nlwiki`; set another with `--wiki`.
- **Only people who still have statements to answer:** add `--skip-finished`.
- **If a run stops,** start the same command again, with the CSV in the same folder and the
  subject and message unchanged. The log beside the CSV (`updates-….log`) records who was
  handled, and those people are skipped. If the script says some sends have no outcome, check
  by hand whether those people got the message: they are not sent it again.
- The CSV and the log both hold usernames. Don't open and re-save the CSV in a spreadsheet
  program (that changes usernames), don't share either file, and delete both when the whole
  send is finished.

All options are explained at the top of `v2/tools/mail_from_updates_csv.py`.

## Secrets rotation

`toolforge envvars` has no `update` — rotate by delete + recreate:
`toolforge envvars delete <NAME>` then `toolforge envvars create <NAME>` (use the
interactive prompt; never pass a secret as a CLI argument). Restart the webservice
afterward. Candidates to rotate on a schedule or on suspected compromise: `SECRET_KEY`,
`OAUTH_CLIENT_SECRET`, `RATELIMIT_IDENTITY_SECRET`, `POLIS_ADMIN_PASSWORD`, and the
`wiki_polis_ro` Postgres password. *(pending — rotation cadence)*

## Responding to an outage

**not live yet:** these steps are standard but have not been exercised against a real
production incident — treat them as a starting point, not a tested procedure.

- **App down (Toolforge):** check `/health`; `tail` the uwsgi log; restart from the
  home directory. Use `toolforge jobs restart webservice` after the [cutover](ops/webservice-jobs.md), or `toolforge webservice restart` on a legacy service.
- **Particiapi / Polis unreachable:** SSH to the VPS; `docker ps` (are all services
  healthy?); restart with `docker-compose restart polis-server` or the whole stack.
  While Particiapi is unreachable the app stays up, but voting fails with a 5xx.
- **Postgres trouble:** see Backups & restore above; check disk space on the VPS data
  volume first (`df -h`).
