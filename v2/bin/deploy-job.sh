#!/usr/bin/env bash
# One-off jobs run on the shared home mount with Toolforge envvars injected.
set -euo pipefail

case "$1" in
  build)
    bash "$HOME/wiki-polis/v2/bin/build-spa.sh"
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
