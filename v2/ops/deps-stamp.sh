# Sourced by deploy.sh and v2/bin/build-spa.sh (#536 part a).
#
# A stamp file records the hash of the lock files plus the runtime version that
# the last successful install used. When the hash still matches, the install is
# skipped. Any doubt (no sha256sum, an unreadable file, an empty runtime tag)
# yields an empty hash, which never matches, so the deploy does a full install.
# To force a full install by hand, delete the stamp file.

# wiki_polis_deps_hash <runtime-tag> <file>...
# Prints the sha256 of the runtime tag followed by the files' contents, or
# nothing if any part of that fails.
wiki_polis_deps_hash() {
  local tag="${1:-}" out
  shift || true
  [ -n "$tag" ] && [ "$#" -gt 0 ] || return 0
  command -v sha256sum >/dev/null 2>&1 || return 0
  out=$( { printf '%s\n' "$tag" && cat -- "$@"; } 2>/dev/null | sha256sum 2>/dev/null ) || return 0
  out="${out%% *}"
  if [[ "$out" =~ ^[0-9a-f]{64}$ ]]; then
    printf '%s\n' "$out"
  fi
  return 0
}

# wiki_polis_stamp_matches <stamp-file> <hash>
# True only for a non-empty hash equal to the stamp's content.
wiki_polis_stamp_matches() {
  local stamp="$1" hash="${2:-}"
  [ -n "$hash" ] && [ -f "$stamp" ] && [ "$(cat -- "$stamp" 2>/dev/null)" = "$hash" ]
}

# wiki_polis_write_stamp <stamp-file> <hash>
# Writes the stamp through a temporary file. Call it only after the install
# succeeded. A failure to write only costs a full install next time.
wiki_polis_write_stamp() {
  local stamp="$1" hash="${2:-}" tmp
  [ -n "$hash" ] || return 0
  tmp="$stamp.tmp.$$"
  if ! { printf '%s\n' "$hash" > "$tmp" && mv -f -- "$tmp" "$stamp"; } 2>/dev/null; then
    rm -f -- "$tmp" 2>/dev/null || true
    echo "    (could not write $stamp; the next deploy does a full install)" >&2
  fi
  return 0
}
