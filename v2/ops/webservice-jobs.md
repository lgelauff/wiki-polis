# Move a Python webservice to Toolforge jobs

Use [Toolforge's webservice job](https://wikitech.wikimedia.org/wiki/Help:Toolforge/Running_jobs#Creating_webservice_jobs)
for a tool that has completed this cutover. This keeps the Python 3.13 image, shared
home, WSGI entry point and venv. It does not require the separate buildservice pilot.
See also [Toolforge Web](https://wikitech.wikimedia.org/wiki/Help:Toolforge/Web).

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

With the marker present, `deploy.sh` checks for the serving job, runs the
SPA build in a Node 22 job and, only with `--migrate`, runs the migration in
a Python job with injected envvars. It requires a success file on the shared
home mount for each step. On failure check `toolforge jobs logs proto-deploy-build`
or `toolforge jobs logs proto-deploy-migrate` promptly. A timeout does not
prove the job stopped. Check job state and migration revision before retrying.
A fresh receipt directory is created for each attempt.

## Roll back the service

If a trial fails, check whether the new job exists. Delete only that webservice
job if present and verify that the domain is free. Move the marker aside if it
exists. Restore the saved template and start the previous Python service from
the tool home with its original options, for example
`toolforge webservice python3.13 start`. Verify health, logs and scheduled jobs.
Roll back the service before deploying a revision that predates marker support.
These steps do not undo a database migration.
