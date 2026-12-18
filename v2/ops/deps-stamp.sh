# Sourced by deploy.sh and v2/bin/build-spa.sh (#536 part a).
#
# A stamp file records the hash of the lock files plus the runtime version that
# the last successful install used (for pip, also what is installed in the venv
# after that install). When the hash still matches, the install is
# skipped. Any doubt (no sha256sum, an unreadable file, an empty runtime tag)
# yields an empty hash, which never matches, so the deploy does a full install.
# To force a full install by hand, delete the stamp file.

# wiki_polis_deps_hash <runtime-tag> <file>...
# Prints the sha256 of the runtime tag followed by the files' contents, or
# nothing if any part of that fails. A numbered separator line goes before each
# file, so moving bytes from the tag into a file (or between files) changes the
# hash.
wiki_polis_deps_hash() {
  local tag="${1:-}" out
  shift || true
  [ -n "$tag" ] && [ "$#" -gt 0 ] || return 0
  command -v sha256sum >/dev/null 2>&1 || return 0
  # pipefail is set inside the substitution, so a failed cat (an unreadable
  # file) fails the hash whether or not the caller set it.
  out=$(
    set -o pipefail
    {
      printf '%s\n' "$tag" || exit 1
      i=0
      for f in "$@"; do
        i=$((i + 1))
        printf '\n--- wiki-polis deps-stamp file %d ---\n' "$i" && cat -- "$f" || exit 1
      done
    } 2>/dev/null | sha256sum 2>/dev/null
  ) || return 0
  out="${out%% *}"
  if [[ "$out" =~ ^[0-9a-f]{64}$ ]]; then
    printf '%s\n' "$out"
  fi
  return 0
}

# wiki_polis_venv_state <venv-dir>
# Prints the sorted names of the venv's *.dist-info and *.egg-info entries. The
# names carry the installed versions, so any pip install that changes what is
# installed changes this list, including one this script did not run (an older
# deploy.sh, a manual pip step). Prints nothing if there are none.
wiki_polis_venv_state() {
  local venv="${1:-}"
  [ -n "$venv" ] || return 0
  (
    shopt -s nullglob
    for entry in "$venv"/lib/python*/site-packages/*.dist-info \
                 "$venv"/lib/python*/site-packages/*.egg-info; do
      printf '%s\n' "${entry##*/}"
    done
  ) | LC_ALL=C sort
  return 0
}

# wiki_polis_pip_hash <venv-dir> <file>...
# The pip stamp hash: the venv's `python -VV`, what is installed in the venv
# (wiki_polis_venv_state) and the given files. Prints nothing if the venv's
# Python or installed state cannot be read, so the install is never skipped
# then. deploy.sh computes it before the install to decide, and again after
# the install for the stamp it writes.
wiki_polis_pip_hash() {
  local venv="${1:-}" python_version state
  shift || true
  [ -n "$venv" ] || return 0
  python_version=$("$venv/bin/python" -VV 2>/dev/null) || return 0
  state=$(wiki_polis_venv_state "$venv")
  [ -n "$python_version" ] && [ -n "$state" ] || return 0
  wiki_polis_deps_hash "$python_version"$'\n--- installed ---\n'"$state" "$@"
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
