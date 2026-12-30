#!/usr/bin/env bash
# Deploy wiki-polis v2 on Toolforge.
# Run from anywhere: bash ~/wiki-polis/deploy.sh [branch] [options]
#
# Examples:
#   bash ~/wiki-polis/deploy.sh main --migrate   # deploy main + run migrations
#   bash ~/wiki-polis/deploy.sh main             # deploy main, skip migrations
#   bash ~/wiki-polis/deploy.sh feat/my-branch   # deploy a specific branch
#   bash ~/wiki-polis/deploy.sh --pr 303 --expect 94fda38
#   bash ~/wiki-polis/deploy.sh 94fda38          # deploy one commit, e.g. to roll back
#   bash ~/wiki-polis/deploy.sh --migrate        # re-deploy CURRENT branch + migrate
#
# Without a branch argument the script stays on whatever branch is currently
# checked out on the server — always pass "main" explicitly to deploy main.

set -euo pipefail

# Kept for the self-restart below: the argument loop consumes "$@".
ORIG_ARGS=("$@")
SELF_PATH=$(readlink -f "${BASH_SOURCE[0]}")

BRANCH=""
PULL_REQUEST=""
DEPLOY_COMMIT=0
EXPECTED_REV=""
MIGRATE=0
VERIFY_STAGING=0

usage() {
  cat <<'EOF'
Usage: deploy.sh [branch|commit] [--pr NUMBER] [--expect SHA] [--migrate] [--verify-staging]

Deploy a live origin branch, a commit (7-40 character SHA) that is on one, or a
GitHub pull-request head via --pr.
Use --expect with a 7-40 character commit SHA to prevent deploying a moved ref.
On wiki-polis-dev only, --verify-staging waits for health and the checked-out revision.
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --verify-staging)
      VERIFY_STAGING=1
      shift
      ;;
    --migrate)
      MIGRATE=1
      shift
      ;;
    --pr)
      [ "$#" -ge 2 ] || { echo "!!  ERROR: --pr requires a number." >&2; exit 2; }
      PULL_REQUEST="$2"
      shift 2
      ;;
    --expect)
      [ "$#" -ge 2 ] || { echo "!!  ERROR: --expect requires a commit SHA." >&2; exit 2; }
      EXPECTED_REV="${2,,}"
      shift 2
      ;;
    --help|-h)
      usage
      exit 0
      ;;
    --*)
      echo "!!  ERROR: unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
    *)
      [ -z "$BRANCH" ] || { echo "!!  ERROR: pass only one branch." >&2; exit 2; }
      BRANCH="$1"
      shift
      ;;
  esac
done

if [ -n "$BRANCH" ] && [ -n "$PULL_REQUEST" ]; then
  echo "!!  ERROR: pass either a branch or --pr, not both." >&2
  exit 2
fi
if [ -n "$PULL_REQUEST" ] && [[ ! "$PULL_REQUEST" =~ ^[1-9][0-9]*$ ]]; then
  echo "!!  ERROR: --pr must be a positive integer." >&2
  exit 2
fi
if [ -n "$EXPECTED_REV" ] && [[ ! "$EXPECTED_REV" =~ ^[0-9a-f]{7,40}$ ]]; then
  echo "!!  ERROR: --expect must be a 7-40 character commit SHA." >&2
  exit 2
fi

# Check the Toolforge context before fetching, checking out, installing, or restarting.
DEPLOY_SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$DEPLOY_SCRIPT_DIR/v2/ops/toolforge-account-guard.sh"
wiki_polis_require_tool_account 'deploy.sh' || exit 1
if [[ "$VERIFY_STAGING" == 1 ]]; then
  [[ "$(whoami)" == tools.wiki-polis-dev ]] || {
    echo "--verify-staging is restricted to tools.wiki-polis-dev" >&2
    exit 1
  }
  command -v python3 >/dev/null || { echo "--verify-staging requires python3" >&2; exit 1; }
fi

# One deploy at a time: two concurrent runs would fight over the checkout, and
# one could write a dependency stamp for the other's install. The lock is an
# open file descriptor (9) on a file in the tool's home. The self-restart below
# uses exec, which keeps fd 9 and so the lock; the new run checks that it
# still holds it instead of opening the file again.
DEPLOY_LOCK="$HOME/.wiki-polis-deploy.lock"
if ! command -v flock >/dev/null 2>&1; then
  echo "!!  ERROR: flock is not available; cannot make sure no other deploy is running." >&2
  exit 1
fi
if [ -z "${DEPLOY_REEXEC:-}" ] || ! { true >&9; } 2>/dev/null; then
  exec 9>>"$DEPLOY_LOCK"
fi
if ! flock -n 9; then
  echo "!!  ERROR: another deploy.sh is running (lock: $DEPLOY_LOCK). Wait for it to finish; nothing was changed." >&2
  exit 1
fi

# The owner switches each tool independently after moving its published domain.
# Never infer the backend from a failed API call or silently start a second service.
USE_JOBS=0
if [[ -f "$HOME/.wiki-polis-jobs-webservice" ]]; then
  USE_JOBS=1
  toolforge jobs show webservice >/dev/null
fi

# A step that timed out keeps running after deploy.sh has stopped.
if ! JOB_NAMES=$(toolforge jobs list --output name); then
  echo "!!  ERROR: cannot list the Toolforge jobs." >&2
  exit 1
fi
if EARLIER_JOBS=$(grep '^proto-deploy-' <<<"$JOB_NAMES"); then
  echo "!!  ERROR: a job of an earlier deploy still exists: ${EARLIER_JOBS//$'\n'/ }." >&2
  echo "!!  A finished job disappears within a minute. Wait for a running one; never delete a running migration." >&2
  exit 1
fi

run_deploy_job() {
  local step=$1 image=$2 receipt
  shift 2
  receipt=$(mktemp -d "$HOME/.wiki-polis-deploy.XXXXXXXX")
  # Only the generated basename is passed to the container. No credentials in
  # command arguments, logs or files. Do not retry a failed migration.
  if ! toolforge jobs run "proto-deploy-$step" --image "$image" --mount all \
      --command "bash ./wiki-polis/v2/bin/deploy-job.sh $step ${receipt##*/}" \
      --retry 0 "$@" --wait 1200 || [[ ! -f "$receipt/success" ]]; then
    if [[ -f "$receipt/pending" ]]; then
      echo "!!  ERROR: this revision has database migrations that have not run. The website was not changed." >&2
      echo "!!  Make a database dump, then run the same command again with --migrate." >&2
      rm -rf -- "$receipt"
      return 1
    fi
    echo "!!  Deploy step $step failed. Its log is in two files (newest lines last, older runs above):" >&2
    echo "!!    tail -50 ~/proto-deploy-$step.err ~/proto-deploy-$step.out" >&2
    echo "!!  After a timeout (20 minutes) the job may still be running: toolforge jobs show proto-deploy-$step" >&2
    echo "!!  Wait until it is gone before deploying again. Never delete a running migration." >&2
    return 1
  fi
  rm -f -- "$receipt/success"
  rmdir -- "$receipt"
}

# The build job writes SPA_NEXT. The live files change only after every other step
# succeeded, by renaming folders on the same mount.
SPA_LIVE="$HOME/wiki-polis/v2/static/spa"
SPA_NEXT="$HOME/wiki-polis/v2/frontend/dist/spa-next"
SPA_PREVIOUS="$HOME/wiki-polis/v2/frontend/dist/spa-previous"

publish_frontend() {
  local file
  if [[ ! -f "$SPA_NEXT/index.html" ]]; then
    echo "!!  ERROR: the build left no $SPA_NEXT/index.html. The website was not changed." >&2
    return 1
  fi
  # Pages that are open during the deploy still load files of the build they came from,
  # so carry those over: only that build's own files, or they would pile up.
  ls "$SPA_NEXT/assets" > "$SPA_NEXT/.own-assets"
  if [[ -d "$SPA_LIVE" ]]; then
    while IFS= read -r file; do
      if [[ -f "$SPA_LIVE/assets/$file" && ! -e "$SPA_NEXT/assets/$file" ]]; then
        cp -p -- "$SPA_LIVE/assets/$file" "$SPA_NEXT/assets/"
      fi
    done < <(cat "$SPA_LIVE/.own-assets" 2>/dev/null || ls "$SPA_LIVE/assets")
    rm -rf -- "$SPA_PREVIOUS"
    mv -T -- "$SPA_LIVE" "$SPA_PREVIOUS"
  fi
  if ! mv -T -- "$SPA_NEXT" "$SPA_LIVE"; then
    mv -T -- "$SPA_PREVIOUS" "$SPA_LIVE"
    return 1
  fi
}

restart_webservice() {
  if [[ "$USE_JOBS" == 1 ]]; then
    # Restart alone silently succeeds for a missing job.
    toolforge jobs restart webservice && toolforge jobs show webservice >/dev/null
  else
    toolforge webservice --backend=kubernetes python3.13 restart
  fi
}

step_started=$SECONDS
record_time() {
  echo "    $1 took $((SECONDS - step_started))s"
  step_started=$SECONDS
}

echo "==> Resolving deployment revision..."
cd ~/wiki-polis
if [ -n "$PULL_REQUEST" ]; then
  git fetch --prune origin "refs/pull/$PULL_REQUEST/head"
  TARGET_REV=$(git rev-parse --verify 'FETCH_HEAD^{commit}')
  DEPLOY_LABEL="PR #$PULL_REQUEST"
else
  if [ -z "$BRANCH" ]; then
    BRANCH=$(git symbolic-ref --quiet --short HEAD) || {
      echo "!!  ERROR: detached HEAD; pass a branch or --pr." >&2
      exit 2
    }
  fi
  git fetch --prune origin
  REMOTE_REF="refs/remotes/origin/$BRANCH"
  if git show-ref --verify --quiet "$REMOTE_REF"; then
    TARGET_REV=$(git rev-parse --verify "$REMOTE_REF^{commit}")
    DEPLOY_LABEL="origin/$BRANCH"
  elif [[ "${BRANCH,,}" =~ ^[0-9a-f]{7,40}$ ]]; then
    # A commit, for a rollback. Only one that a branch on GitHub contains.
    TARGET_REV=$(git rev-parse --verify --quiet "${BRANCH,,}^{commit}") || TARGET_REV=""
    if [[ "$TARGET_REV" != "${BRANCH,,}"* ]] \
        || [[ -z "$(git for-each-ref --contains "$TARGET_REV" refs/remotes/origin)" ]]; then
      echo "!!  ERROR: $BRANCH is not a branch, nor one commit on an origin branch." >&2
      exit 1
    fi
    # After the checkout that revision's own deploy.sh takes over (see below).
    if ! git grep -q 'DEPLOY_COMMIT=' "$TARGET_REV" -- deploy.sh; then
      echo "!!  ERROR: the deploy.sh of $BRANCH is too old to deploy a commit. Create a branch at" >&2
      echo "!!  $TARGET_REV on GitHub and deploy that branch. Nothing was changed." >&2
      exit 1
    fi
    DEPLOY_COMMIT=1
    DEPLOY_LABEL="commit $TARGET_REV"
  else
    echo "!!  ERROR: origin/$BRANCH does not exist after fetch --prune." >&2
    exit 1
  fi
fi

if [ -n "$EXPECTED_REV" ] && [[ "$TARGET_REV" != "$EXPECTED_REV"* ]]; then
  echo "!!  ERROR: $DEPLOY_LABEL resolved to $TARGET_REV, expected $EXPECTED_REV." >&2
  echo "!!  No dependencies were installed and the webservice was not restarted." >&2
  exit 1
fi

# Files the frontend build rewrites in place (package.json "api:generate").
# Restore them so a previous build cannot block the checkout; any other
# local modification still aborts the deploy with git's own message.
GENERATED_FILES="v2/frontend/src/api/schema.ts"
for path in $GENERATED_FILES; do
  if git ls-files --error-unmatch -- "$path" >/dev/null 2>&1 && ! git diff --quiet -- "$path"; then
    echo "    Restoring generated file $path (rewritten by the previous build)"
    git checkout -- "$path"
  fi
done

SELF_HASH_BEFORE=$(git hash-object "$SELF_PATH")
if [ -n "$PULL_REQUEST" ] || [ "$DEPLOY_COMMIT" = 1 ]; then
  git checkout --detach "$TARGET_REV"
else
  # Recreate the local branch at the verified remote commit. This also handles
  # first-time deployments and force-pushed development branches consistently.
  git checkout -B "$BRANCH" "$TARGET_REV"
fi

# bash keeps reading the copy of this script it started with, so a deploy.sh
# change in the new revision would only take effect on the next run (it bit the
# production deploy of 2026-10-10). If the checkout changed this file, start
# again with the new version, pinned to the revision just verified.
if [ -z "${DEPLOY_REEXEC:-}" ] && [ "$(git hash-object "$SELF_PATH")" != "$SELF_HASH_BEFORE" ]; then
  echo "==> deploy.sh changed in this revision; restarting with the new version..."
  REEXEC_ARGS=(${ORIG_ARGS[@]+"${ORIG_ARGS[@]}"})
  [ -n "$EXPECTED_REV" ] || REEXEC_ARGS+=(--expect "$TARGET_REV")
  DEPLOY_REEXEC=1 exec bash "$SELF_PATH" "${REEXEC_ARGS[@]}"
fi

CURRENT_BRANCH=$(git rev-parse --abbrev-ref HEAD)
LAST_HASH=$(git log -1 --format="%h")
LAST_MSG=$(git log -1 --format="%s")
LAST_AGO=$(git log -1 --format="%cr")
echo "    Branch : $CURRENT_BRANCH"
echo "    Source : $DEPLOY_LABEL"
echo "    Last   : $LAST_HASH $LAST_MSG ($LAST_AGO)"

record_time "Resolve and check out"
echo "==> Syncing dependencies (v2)..."
# Skip both pip installs when requirements-deploy.txt, pyproject.toml, the
# venv's Python and what is installed in the venv are all unchanged since the
# last successful install. The editable install is metadata only
# ([tool.setuptools] packages = []), hence pyproject in the hash. The installed
# state catches a venv changed by something other than this script (an older
# deploy.sh after a rollback or --pr deploy, a manual pip step). The stamp lives
# in the venv, so a new venv gets a full install; delete the stamp to force one.
# See v2/ops/deps-stamp.sh.
source ~/wiki-polis/v2/ops/deps-stamp.sh
PIP_VENV=~/www/python/venv
PIP_STAMP="$PIP_VENV/.wiki-polis-deps.sha256"
PIP_INPUTS=(~/wiki-polis/v2/requirements-deploy.txt ~/wiki-polis/v2/pyproject.toml)
if wiki_polis_stamp_matches "$PIP_STAMP" "$(wiki_polis_pip_hash "$PIP_VENV" "${PIP_INPUTS[@]}")"; then
  echo "    requirements unchanged; skipping pip install"
else
  rm -f -- "$PIP_STAMP"
  ~/www/python/venv/bin/pip install -r ~/wiki-polis/v2/requirements-deploy.txt
  ~/www/python/venv/bin/pip install --no-deps -e ~/wiki-polis/v2
  # Hash again: the stamp records the installed state after this install.
  wiki_polis_write_stamp "$PIP_STAMP" "$(wiki_polis_pip_hash "$PIP_VENV" "${PIP_INPUTS[@]}")"
fi

record_time "Python dependencies"
if [[ "$MIGRATE" == 0 ]]; then
  echo "==> Checking that the database needs no migration..."
  # Asks the database itself, so it also holds after a failed or a manual migration.
  # The job gets the database settings; this shell never sees them.
  run_deploy_job check python3.13
  record_time "Migration check"
fi
echo "==> Building React frontend..."
# Both service generations use one-off jobs. The shared mount carries the
# built assets, and the migration gets its configuration without a secrets loop.
run_deploy_job build node22 --mem 2Gi
record_time "Frontend build"
if [[ "$MIGRATE" == 1 ]]; then
  echo "==> Running database migrations in a Toolforge job..."
  run_deploy_job migrate python3.13
fi

record_time "Migration step"
echo "==> Reconciling scheduled jobs (Toolforge jobs framework)..."
# Idempotent: re-asserts the schedule defined in jobs.yaml on every deploy.
# Non-fatal (a jobs failure must not block the web deploy) but LOUD — an earlier soft
# "WARNING" let a failed load slide past unnoticed, leaving the scheduler unregistered.
if toolforge jobs load ~/wiki-polis/jobs.yaml; then
  toolforge jobs list   # echo what's now registered so a silent no-op is visible
else
  echo "!!  ERROR: 'toolforge jobs load' FAILED — scheduled jobs (phase-scheduler) are NOT registered." >&2
  echo "!!  Web deploy will still finish, but scheduled phase transitions will NOT fire until you" >&2
  echo "!!  run 'toolforge jobs load ~/wiki-polis/jobs.yaml' manually and check 'toolforge jobs list'." >&2
fi

# Warning only, it installs nothing: without v2/ops/uwsgi.ini in place, uWSGI's default
# request line logs coded links (/c/<slug>/v?v=<code>) in ~/uwsgi.log.
if ! cmp -s "$HOME/wiki-polis/v2/ops/uwsgi.ini" "$HOME/www/python/uwsgi.ini"; then
  echo "!!  ~/www/python/uwsgi.ini differs from v2/ops/uwsgi.ini: uWSGI may log access codes. Copy it (guide_deployment.md 'Add uwsgi.ini') before handing out links." >&2
fi

record_time "Scheduled jobs"
restart_started=$SECONDS
echo "==> Putting the new frontend in place and restarting web service..."
publish_frontend
cd ~
if ! restart_webservice; then
  if [[ -d "$SPA_PREVIOUS" ]]; then
    mv -T -- "$SPA_LIVE" "$SPA_NEXT"
    mv -T -- "$SPA_PREVIOUS" "$SPA_LIVE"
  fi
  echo "!!  ERROR: the restart failed. The previous frontend is back in place." >&2
  echo "!!  The code and any migration are already the new ones: check the service, then deploy again." >&2
  exit 1
fi
record_time "Restart command"
if [[ "$VERIFY_STAGING" == 1 ]]; then
  python3 "$HOME/wiki-polis/v2/ops/measure_staging.py" readiness "$TARGET_REV" \
    --elapsed "$((SECONDS - restart_started))"
fi

echo "==> Done."
