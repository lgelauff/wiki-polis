#!/usr/bin/env bash
# Deploy wiki-polis v2 on Toolforge.
# Run from anywhere: bash ~/wiki-polis/deploy.sh [branch] [options]
#
# Examples:
#   bash ~/wiki-polis/deploy.sh main --migrate   # deploy main + run migrations
#   bash ~/wiki-polis/deploy.sh main             # deploy main, skip migrations
#   bash ~/wiki-polis/deploy.sh feat/my-branch   # deploy a specific branch
#   bash ~/wiki-polis/deploy.sh --pr 303 --expect 94fda38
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
EXPECTED_REV=""
MIGRATE=0

usage() {
  cat <<'EOF'
Usage: deploy.sh [branch] [--pr NUMBER] [--expect SHA] [--migrate]

Deploy a live origin branch, or a GitHub pull-request head via --pr.
Use --expect with a 7-40 character commit SHA to prevent deploying a moved ref.
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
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

run_deploy_job() {
  local step=$1 image=$2 receipt
  shift 2
  receipt=$(mktemp -d "$HOME/.wiki-polis-deploy.XXXXXXXX")
  # Only the generated basename is passed to the container. No credentials in
  # command arguments, logs or files. Do not retry a failed migration.
  if ! toolforge jobs run "proto-deploy-$step" --image "$image" --mount all \
      --command "bash ./wiki-polis/v2/bin/deploy-job.sh $step ${receipt##*/}" \
      --retry 0 "$@" --wait 1200 || [[ ! -f "$receipt/success" ]]; then
    echo "!!  Deploy step $step failed. Check toolforge jobs logs proto-deploy-$step before retrying." >&2
    return 1
  fi
  rm -f -- "$receipt/success"
  rmdir -- "$receipt"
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
  if ! git show-ref --verify --quiet "$REMOTE_REF"; then
    echo "!!  ERROR: origin/$BRANCH does not exist after fetch --prune." >&2
    exit 1
  fi
  TARGET_REV=$(git rev-parse --verify "$REMOTE_REF^{commit}")
  DEPLOY_LABEL="origin/$BRANCH"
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
if [ -n "$PULL_REQUEST" ]; then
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
echo "==> Building React frontend..."
if [[ "$USE_JOBS" == 1 ]]; then
  run_deploy_job build node22 --mem 2Gi
elif command -v npm >/dev/null 2>&1; then
  # Same script as the Node pod below: it skips `npm ci` when the lock file is unchanged.
  bash ~/wiki-polis/v2/bin/build-spa.sh
elif command -v toolforge >/dev/null 2>&1; then
  # Toolforge bastions intentionally do not provide application runtimes. Run
  # the build in an ephemeral Node pod; the shared home mount makes the output
  # immediately available to the Python webservice after it restarts.
  # The default shell pod is too small for `tsc -b` + `vite build` (Node ran out of
  # heap at ~256 MB on 2026-10-10), so ask for more memory explicitly.
  # node20 is end-of-life and below the patched Node releases; it only builds. See
  # v2/guide_deployment.md, "Node 20 build shell (2026-10-23)".
  echo "    npm is unavailable on the bastion; using a Toolforge Node 20 shell (2Gi)..."
  toolforge webservice --backend=kubernetes --mem 2Gi node20 shell -- \
    "$HOME/wiki-polis/v2/bin/build-spa.sh"
else
  echo "!!  ERROR: npm is required to build v2/frontend (Toolforge CLI fallback unavailable)." >&2
  exit 1
fi

# Existing Toolforge secrets (secret-key, database-url, oauth-*, admin-users) are reused unchanged.
# Only new secret needed: particiapi-base-url
#   read -rsp "particiapi-base-url: " V && printf '%s' "$V" | toolforge secrets create wiki-polis-particiapi-base-url --from-file=value=/dev/stdin
# Set the public Polis URL so result links point to this deployment, not pol.is:
#   toolforge envvars create POLIS_PUBLIC_URL 'https://wiki-polis.toolforge.org'

record_time "Frontend build"
if [[ "$MIGRATE" == 1 && "$USE_JOBS" == 1 ]]; then
  echo "==> Running database migrations in a Toolforge job..."
  run_deploy_job migrate python3.13
elif [ "$MIGRATE" -eq 1 ]; then
  echo "==> Running database migrations..."
  # Load all Toolforge envvars so the app can start. Envvars are the single
  # source of truth — no manual list to maintain here.
  echo "    Loading Toolforge envvars..."
  while IFS= read -r name; do
    [[ -z "$name" || "$name" == "name" ]] && continue
    value=$(toolforge envvars show "$name" 2>/dev/null | tail -1 | awk '{print $NF}')
    [[ -n "$value" ]] && export "$name=$value"
  done < <(toolforge envvars list | awk 'NR>1 {print $1}')
  # MIGRATION_MODE=1 skips web-server-only startup checks (Redis, TRUSTED_HOSTS)
  # that require Kubernetes-injected vars unavailable on the bastion.
  # Has no effect on which code runs — migrations only touch the DB.
  # shellcheck disable=SC1090
  source ~/www/python/venv/bin/activate
  cd ~/wiki-polis/v2
  MIGRATION_MODE=1 flask --app app db upgrade
  echo "    Migrations done."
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
echo "==> Restarting web service..."
cd ~
if [[ "$USE_JOBS" == 1 ]]; then
  toolforge jobs restart webservice
  # Restart alone silently succeeds for a missing job.
  toolforge jobs show webservice >/dev/null
else
  toolforge webservice --backend=kubernetes python3.13 restart
fi
record_time "Restart command"

echo "==> Done."
