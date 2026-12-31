#!/usr/bin/env bash
# One-off jobs run on the shared home mount with Toolforge envvars injected.
set -euo pipefail

case "$1" in
  build)
    # Not into static/spa, which the running site serves: deploy.sh moves it there.
    SPA_OUT_DIR=dist/spa-next bash "$HOME/wiki-polis/v2/bin/build-spa.sh"
    ;;
  check)
    cd "$HOME/wiki-polis/v2"
    status=0
    MIGRATION_MODE=1 "$HOME/www/python/venv/bin/python" -m ops.check_migrations || status=$?
    # deploy.sh cannot see the exit code of a job, only files.
    if [[ "$status" == 3 ]]; then touch "$HOME/$2/pending"; fi
    if [[ "$status" != 0 ]]; then exit "$status"; fi
    ;;
  migrate)
    cd "$HOME/wiki-polis/v2"
    MIGRATION_MODE=1 "$HOME/www/python/venv/bin/flask" --app app db upgrade
    ;;
  *)
    echo "Unknown deployment step" >&2
    exit 2
    ;;
esac
# A completed Kubernetes job is not by itself proof that the command succeeded.
touch "$HOME/$2/success"
