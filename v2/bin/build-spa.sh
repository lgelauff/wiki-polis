#!/usr/bin/env bash
# Build the React SPA from any runtime that provides Node and npm.
# `npm ci` is skipped when package-lock.json and the Node version are unchanged
# since the last successful install (stamp in node_modules, see
# v2/ops/deps-stamp.sh). `npm run build` always runs.

set -euo pipefail

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=../ops/deps-stamp.sh
source "$SCRIPT_DIR/../ops/deps-stamp.sh"
cd "$SCRIPT_DIR/../frontend"

# Inside node_modules: `npm ci` deletes it, and a missing node_modules means a full install.
NPM_STAMP=node_modules/.wiki-polis-lock.sha256
# The Node version is in the hash because native binaries depend on it.
NPM_HASH=$(wiki_polis_deps_hash "$(node --version 2>/dev/null || true)" package-lock.json)
if wiki_polis_stamp_matches "$NPM_STAMP" "$NPM_HASH"; then
  echo "    package-lock.json unchanged; skipping npm ci"
else
  npm ci
  wiki_polis_write_stamp "$NPM_STAMP" "$NPM_HASH"
fi
npm run build
