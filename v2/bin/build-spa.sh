#!/usr/bin/env bash
# Build the React SPA from any runtime that provides Node and npm.
# `npm ci` is skipped when package.json, package-lock.json and the Node version are unchanged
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
# package.json too: npm ci refuses a package.json that disagrees with the lock
# file, and that check must not be skipped.
NPM_HASH=$(wiki_polis_deps_hash "$(node --version 2>/dev/null || true)" package.json package-lock.json)
if wiki_polis_stamp_matches "$NPM_STAMP" "$NPM_HASH"; then
  echo "    package.json and package-lock.json unchanged; skipping npm ci"
else
  # A failed `npm ci` may leave the old node_modules (and its stamp) behind.
  rm -f -- "$NPM_STAMP"
  npm ci
  wiki_polis_write_stamp "$NPM_STAMP" "$NPM_HASH"
fi
npm run build
