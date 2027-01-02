# Logging guide (contributor reference)

How logging works in wiki-polis and the rules for adding log statements. This is the
Phase 1 (foundation) slice; audit logging (Plan 2) and engagement instrumentation
(Plan 4) are documented separately when they land. The design rationale was captured in
an internal planning doc that was never committed to the repo.

## Where logs go

- **Dev / tests:** human-readable text on stderr, e.g.
  `2026-06-11 12:00:00 INFO [a1B2c3 pid=None] app: GET / -> 200 (4.1ms)`
- **Production (Toolforge):** one JSON object per line on stderr → `uwsgi.log`, e.g.
  `{"timestamp": "...", "level": "INFO", "service": "wiki-polis", "logger": "app", "message": "...", "request_id": "...", "participant_id": 42}`
  Format is chosen by `_on_toolforge` (the `TOOL_TOOLFORGE_API_URL` env var) — **not** by
  debug mode, so tests always get text.
- **Optional central aggregation:** set `LOKI_URL` to also send the same redacted JSON
  line to Loki through an async queue. The handler uses `RedactingJsonFormatter`, so the
  network copy has the same redaction backstop as `uwsgi.log`.

Configuration is in `logging_setup.py` (`configure_logging`), called once in `create_app`
before extensions init. It configures the **root** logger imperatively (no `dictConfig`),
so every logger — `app.logger`, `polis_admin`'s module logger, `werkzeug` — flows through
the same handler. Don't add per-module handlers.

## Central log aggregation (#49)

The supported aggregation path is additive:

- VPS containers: Fluent Bit tails Docker stdout and forwards to Loki.
- Toolforge Flask: the app posts already-redacted JSON records directly to Loki.
- Grafana reads Loki for a single time-ordered diagnostics view.

Configure Toolforge with:

| Variable | Purpose |
|---|---|
| `LOKI_URL` | HTTPS endpoint ending at either the Loki base URL or `/loki/api/v1/push` |
| `LOKI_USERNAME` / `LOKI_PASSWORD` | basic-auth credentials for the VPS nginx Loki endpoint |
| `LOKI_LABELS` | optional comma-separated low-cardinality labels, e.g. `stack=toolforge` |
| `LOKI_QUEUE_SIZE` | optional async queue size; default `1000` |
| `LOKI_TIMEOUT` | optional POST timeout in seconds; default `2.0` |
| `WIKI_POLIS_ENV` | optional environment label, e.g. `staging` or `prod` |

The Loki stream label `service="wiki-polis"` is forced by code and cannot be overridden.
Do not put `request_id`, `participant_id`, usernames, `xid`, statement text, or vote
values in Loki labels; `request_id` and `participant_id` stay inside the JSON line only.
Loki is diagnostic only with short retention. Audit events remain in the app DB and
engagement instrumentation must not be routed to Loki for convenience.

VPS sample config lives in `ops/logging/`:

- `docker-compose.loki.yaml`
- `loki-config.yaml` (30-day retention)
- `fluent-bit.conf` / `parsers.conf`
- `nginx-loki-grafana.conf`

## Levels — use them consistently

| Level | When | Example |
|-------|------|---------|
| `DEBUG` | Dev-only detail; never relied on in prod | tracing a value while developing |
| `INFO` | Normal operation worth a record | `request complete`, `startup`, a phase transition |
| `WARNING` | Soft failure / degraded but handled | a non-fatal external call failed and we fell back |
| `ERROR` / `logger.exception` | Hard failure | an unhandled exception (Flask logs these for you) |

Prefer `current_app.logger` in request code. Unhandled exceptions are logged by Flask
itself — **don't** add your own catch-all 5xx logger (it would double the stack).

## Request correlation

Every record automatically carries:
- `request_id` — minted per request (`secrets.token_urlsafe(8)`). An inbound `X-Request-Id`
  is honoured **only** behind a trusted proxy (`TRUST_PROXY_HEADERS`) and only if it matches
  `^[A-Za-z0-9_-]{1,64}$`; otherwise a fresh one is minted. It is echoed in the response
  `X-Request-Id` header.
- `participant_id` — the internal participant id, **best-effort** (only present when the
  request already resolved `g.participant`; the logging path never issues a query). This is
  how an error log ties back to the user who hit it.

Both are injected by a `LogRecord` factory, so they appear on *every* record (including
Flask's exception logs and pytest's `caplog`).

## Privacy — hard rules

- **Never log** statement text, vote values/direction, raw `xid`, `mw_user_id`,
  Wikimedia username, email, session contents, secrets, or tokens.
- Reference a participant by **internal `participant_id` only** — never their username/xid.
- A minimal `RedactingFormatter` scrubs URL-embedded credentials, sha256/`xid`-shaped hex,
  voucher codes (any `?v=`/`&v=` query value and any `/v/<segment>` path), and
  `key: value` secrets (authorization / cookie / token / password / api-key) from the
  final line **including tracebacks**. This is a backstop, **not** a licence to log
  sensitive data — the full redaction catalogue is Plan 3. See `tests/test_logging.py`.
- **Access codes stay out of every log we control (#663).** A code arrives in a link
  (`/c/<slug>/v?v=<code>`, `/c/<slug>?v=<code>`) or in the form on the code page. Either
  way the page sends it in the JSON body of
  `POST /api/v1/conversations/<slug>/access-code`. Three things keep it out:
  - The app logs `request.path` only. No log call, error handler or audit row may use
    `request.url`, `request.full_path`, the query string, or a form or JSON value that
    can be a code. This holds for every route, not only the code page.
  - The formatter rule above takes a `v=` value out of any line that still carries one,
    for example the request line of the development server.
  - uWSGI writes its own request line, outside the app. `ops/uwsgi.ini` sets a
    `log-format` with the path and without the query string. It also switches off
    uWSGI's report of a failed write to a client that went away, which prints the full
    address. The SIGPIPE report prints the address only when a worker has fewer than
    2 threads; we run 20, and it is off as well so that a lower `threads` cannot bring
    it back. The request line counts failed writes instead (`werr`, `ioerr`). The file
    takes effect only after it is copied to the tool (see `guide_deployment.md`,
    "Add uwsgi.ini").
  - `/login?next=` is kept in the session until the Wikimedia login is done. A code
    link given as `next` is kept without its code, so no stored session holds one.

  `tests/test_codes_out_of_logs.py` sends a code through every route that takes one and
  fails if it reaches a log record of any logger, stdout or stderr, a row of any table,
  or a stored session. A new route that takes a code gets one line in `CODE_ROUTES`
  there.

  The uWSGI request line is not a trusted record. Its path is percent-decoded and
  written as it is, so a `%0a` in a path starts a new line in `uwsgi.log`. A code sent
  in the path (`/c/<slug>/v/<code>`, not a link we hand out) is written there in full;
  only the app's own lines redact it. The app's JSON line is the record to rely on.

  Not covered: the Toolforge front proxy logs the full address. It is run by Wikimedia
  Cloud Services; that is accepted.
- The startup fingerprint logs only the DB **scheme** (`make_url(...).drivername`) and
  booleans — never a URL with a password or any credential.

## Audit events (#135)

Admin/moderation **write** actions are recorded in the append-only `audit_events` table
(durable governance trail) via `record_audit(...)`, which also emits a correlated
`audit <operation>` log line.

- **Call it after the action commits** — so a rolled-back action leaves no audit row.
- **Privacy contract — ids / enums / counts ONLY.** Never put statement text, vote values,
  usernames, `xid`, or any PII in `target_id` or `detail`. The audit *row* is not run through
  the RedactingFormatter (that only scrubs the log line) — this discipline is the control, and
  `tests/test_audit.py` enforces it. Reference participants by internal `participant_id`.
- **The app acting by itself is not the requester's action.** When a participant's submission sets
  an older consultation's moderation setting up, the rows are written with `system=True`: no actor,
  `actor_kind: system`. Staff changes of that setting carry `decided_by: staff`; the logs name an
  actor for `statement.moderation_policy.set` and `statement.moderation.baseline` only with it.
- **Admin identity is recorded openly** (`actor_participant_id`): an admin acting in an official
  capacity has a reduced expectation of privacy (privacy-statement disclosure #2). This is the
  one place a name-resolvable id is deliberately retained long-term.

Canonical operation names (keep stable; add here when you add a route):
`conversation.create|duplicate|settings.update|pause|close|archive|reopen|delete`,
`conversation.new_statements_closed.set`, `conversation.reminder_channels.set`, `conversation.beta_feature.set`,
`recommendations.set`, `phase.set`, `phase.advance`, `phase.route.shorten`,
`phase.schedule.set|cancel|abort|fire`, `phase6.init`, `report.preview|regenerate`, `report.version.withdraw`,
`global_admin.grant|revoke`, `role.grant|revoke`, `invite.add|remove`,
`access_code.generate|import|withdraw_batch|withdraw_code|withdraw_participant`,
`participant.ban|unban`, `content_flag.create|resolve`,
`statement.moderate|seed|seed_import|meta|creation_moderation`,
`statement.moderation_policy.set`, `statement.moderation.baseline`,
`featured.select|correct|remove`, `argument.add|moderate|delete`,
`explore.family_order`, `explore.pack_completed|pack_review|pack_results` (written by the participant's own
action, in the audit table only, without a log line),
`reminder.test|talk_check|staff_dry_run|staff_send|participant_queue|participant_run`, `updates.download` (a site admin
downloaded who agreed to updates, #323: `target_id` is the file kind, `detail` holds counts).

## Adding a log statement — checklist

1. Right level (table above)?
2. No PII / secrets / vote content in the message or its `%`-args?
3. Reference participants as `participant_id`, not username/xid?
4. In the request path, no DB query just to enrich a log line.

## Measuring inconclusive canivote replies (#409)

For system operators only. In a private environment, select one bounded UTC
window of the production JSON logs from **one** source, including INFO records.
Use complete, non-overlapping windows from after the call counter was deployed.
Never upload source logs or share small groups with organizers.

```bash
cd v2
python -m tools.indeterminate_checks < /path/to/private-window.jsonl
```

The `live` rows group by policy and the consultation that made the call.
The `wiki-polis.eligibility.calls` logger drops request and account identifiers.
Each live call adds one record. Cache hits, backoff waits, concurrent callers
that lost the claim, and read-only views add none. A person can trigger
several calls, and other consultations may later reuse a result.

- `attempts = answered + failed`. HTTP errors, timeouts and malformed replies
  count as failed. Check this count first when investigating an outage.
- `indeterminate_rate = indeterminate / answered`, a fraction from zero to one,
  or JSON `null` when no valid reply arrived. Conclusive replies combine both
  possible decisions. To compare policies, sum numerator and denominator
  across their consultations before dividing.
- `metrics` counts calls with each unmeasured metric among inconclusive replies.
  A repeated metric counts once per call. Several metrics can apply to one call.
  Missing or malformed identifiers appear as `unknown`.
- `kept_eligible` counts inconclusive rechecks that preserved the prior stored
  verdict. The existing limit on how long that verdict can grant access still
  applies.

The older `groups` section counts only warning messages. Those private warnings
include an internal participant ID for diagnosis. The summary strips it.
Warnings overlap with `live` records and cannot be used to calculate rates.
A window containing only warnings has an empty `live` list. Investigate
`unparsed` records and missing or dropped logs before drawing conclusions.
Use recurrent unmeasured rules to prioritize work with canivote. The figures
cannot establish account demographics, invitation frequency or a case for
changing the gate without further review.
