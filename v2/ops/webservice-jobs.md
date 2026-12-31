# Move a Python webservice to Toolforge jobs

Use [Toolforge's webservice job](https://wikitech.wikimedia.org/wiki/Help:Toolforge/Running_jobs#Creating_webservice_jobs)
for a tool that has completed this cutover. This keeps the Python 3.13 image, shared
home, WSGI entry point and venv. It does not require the separate buildservice pilot.
See also [Toolforge Web](https://wikitech.wikimedia.org/wiki/Help:Toolforge/Web).

These commands and image names were checked against Wikitech on 2026-12-26.
A published job has the default name `webservice`, its image supplies the
command and port, and its logs use the jobs CLI. A restart of a missing job
can report success. Always verify its presence and health. The live trial
and any change to the serving backend remain with the tool owner.

## First trial on wiki-polis-dev

The owner should plan a brief interruption. The two services would claim the same
public domain. Never try to publish both. Run the entire trial on staging first,
with a known-good revision, and keep the database schema unchanged during cutover.

1. Become `wiki-polis-dev` on the bastion. Check `whoami` and the domain.
   Record the serving revision, `service.template`, image, memory, CPU and any
   custom options. Save the original start command. Check `toolforge jobs images`
   for Python 3.13 and Node 22, `toolforge jobs quota` for space to run a build
   alongside the service and `toolforge jobs list` for existing jobs. Check that
   there is no other job called `webservice`, `proto-deploy-build` or
   `proto-deploy-migrate`. Check that the venv and built SPA already work.
2. Copy [webservice.yaml](webservice.yaml) into the tool home and carry over
   the service's resource limits and options in that copy. For example, use
   `mem: 2Gi` and `cpu: 1` only if those match the intended allocation. The job
   uses the image's default command and port. Keep this configuration separate
   from the scheduled jobs in `jobs.yaml`. Compare the redacted uWSGI logging
   configuration with [uwsgi.ini](uwsgi.ini).
3. In an agreed window, from the tool home, release the legacy domain and
   load the prepared file. Stop if any command fails.

```bash
cd ~
test "$(whoami)" = tools.wiki-polis-dev || exit 1
toolforge webservice stop && toolforge jobs load ~/webservice.yaml
toolforge jobs show webservice
toolforge jobs logs webservice
```

4. Verify the published URL and the running container. On staging, check each
   URL and confirm the page renders in a browser with styles and no failed
   asset requests. Inspect the log with a dummy query as in
   [Add uwsgi.ini](../guide_deployment.md#add-uwsgiini). Never use a real code.

```bash
for path in /health / /api/v1/session; do
  curl -fsS -o /dev/null -w '%{http_code} %{time_starttransfer} %{time_total}\n' \
    "https://wiki-polis-dev.toolforge.org$path" || break
done
```

5. Only after these checks pass, run `touch ~/.wiki-polis-jobs-webservice`.
   The marker belongs to this tool account. Redeploy a reviewed revision
   containing jobs support with the normal `--expect` guard. Check
   `toolforge jobs list` for both the webservice and scheduled jobs. Repeat the
   health and browser checks after restart. Test `--migrate` separately with a
   reviewed change and a backup. Record step times, time to the first healthy
   response and first page load. Restart command duration alone does not measure
   readiness. Compare a warm deploy of the same revision.
6. Review the staging results before repeating on a production tool. Adapt the
   account guard and URL to that tool and verify the independent marker there.

## Operations after cutover

| Task | Command from the tool home |
| --- | --- |
| Check status and published URL | `toolforge jobs show webservice` |
| Inspect logs | `toolforge jobs logs webservice` |
| Restart an existing service | `toolforge jobs restart webservice`, then check status and health |
| Recreate or change the service | `toolforge jobs load ~/webservice.yaml` after reviewing the diff |
| Stop the service and release its domain | `toolforge jobs delete webservice` during an approved outage |

Loading a changed definition may replace the job. Keep a copy of the active file.
Never flush all jobs to restart one. Interactive setup commands using
`toolforge webservice python3.13 shell` remain the legacy debug shell. The jobs
CLI has no corresponding interactive shell.

The marker changes only the serving job checks and restart. In either mode
`deploy.sh` runs the SPA build in a Node 22 job and, only with `--migrate`,
runs the migration in a Python job with injected envvars. Without `--migrate` a Python job
first compares the database with the code and stops the deploy when migrations are pending. It requires a success file on the shared
home mount for each step. On failure read `~/proto-deploy-build.err` and `.out`, or
`~/proto-deploy-migrate.err` and `.out`, as the script says. These jobs log to files, so
`toolforge jobs logs` does not work for them. Older runs are in the same files. A timeout does not
prove the job stopped, and `deploy.sh` refuses to start while a `proto-deploy-*` job
exists. Check job state and migration revision before retrying.
A fresh receipt directory is created for each attempt.

## Roll back the service

If a trial fails, check whether the new job exists. Delete only that webservice
job if present and verify that the domain is free. Move the marker aside if it
exists. Restore the saved template and start the previous Python service from
the tool home with its original options, for example
`toolforge webservice python3.13 start`. Verify health, logs and scheduled jobs.
Roll back the service before deploying a revision that predates marker support.
These steps do not undo a database migration.

## Timing a staging deploy

The owner should record the old staging timings before changing the service.
Keep the account, resource limits and migration workload comparable. Once
the tool has the new script, use the same reviewed revision for a cold and
a warm run. Supply a branch and full SHA and add `--migrate` only after
reviewing and backing up the database.

```bash
# On the bastion after becoming wiki-polis-dev
bash ~/wiki-polis/deploy.sh "$branch" --expect "$sha" --verify-staging
```

The account guard rejects this option outside `tools.wiki-polis-dev`. After the
restart command, the probe polls for up to two minutes plus the last request
timeouts. It reports the first observed healthy `/health` and a successful
`/api/v1/session` with the expected short Git SHA. A previously running worker
may answer first. On an unchanged revision the SHA cannot distinguish workers.
Use job status and timestamped worker logs to confirm the new process.
The probe exits nonzero on timeout, with the restart already requested.
Check status and logs before retrying. It never rolls back the database.
Compare elapsed time with `WSGI startup imports_ms=… create_app_ms=…` from
the worker log. The difference includes scheduling, container start, routing
and polling. It cannot isolate Kubernetes scheduling time.

From a **local** checkout with Python Playwright and Chromium installed,
run the following as soon as the target revision is ready and again when warm.

```bash
python v2/ops/measure_staging.py browser --staging
```

Omit `--staging` to test loopback on port 5000 or set `--local-port`.
Use `--chromium /path/to/chromium` for an existing browser. Each run uses a
fresh anonymous browser context and requests the homepage. Record first
byte and completion for the shell, session and message bundle, and time to
the visible consultations link. On a timeout (45 s), check the pending
or failed request categories before attributing the delay to startup.
Do not publish HAR files, session responses, cookies or raw logs.

| Stage | Before cutover | After cutover | Warm repeat |
| --- | --- | --- | --- |
| Resolve + checkout, Python dependencies, SPA build (s) | pending | pending | pending |
| Migration, scheduled jobs, restart command (s) | pending | pending | pending |
| First healthy response, matching revision (s) | pending | pending | pending |
| Worker imports, application setup (ms) | pending | pending | pending |
| Browser shell, session, messages, visible action (ms) | pending | pending | pending |

### Local baseline for #536

Medians from 11 alternating runs per revision on one shared Linux runner
with CPython 3.12.14, SQLite in memory and identical built assets, after
a warm-up. Every run used a fresh interpreter. No Toolforge timings are
implied.

| Step (ms) | Local baseline | Web-only startup |
| --- | ---: | ---: |
| WSGI import including app setup | 1136 | 944 |
| CPU used during that import | 1031 | 901 |
| First Flask test client and shell request | 34.0 | 36.3 |
| Session request | 1.7 | 1.8 |

To reproduce locally with a built SPA, run
`v2/.venv/bin/python v2/ops/measure_startup.py --runs 11` from the repository root.
For the import breakdown in a development checkout, use
`FLASK_DEBUG=1 PYTHON_DOTENV_DISABLED=1 DATABASE_URL=sqlite:///:memory: SECRET_KEY=$(printf '%040d' 0) v2/.venv/bin/python -X importtime -c 'import wsgi'`.
The web worker skips Alembic and loads Markdown and name dictionaries on
first use. Startup still validates production configuration before serving.
One local fresh Chromium run reached the homepage action in 1.22 s. Repeat
on staging to investigate the reported 45 s delay.
