#!/usr/bin/env bash
# Stop a deployment from a checkout that lacks deployed-code changes already
# merged to main. Twice (2026-12-23, 2026-12-30) playbook 13 ran from such a
# checkout, deployed the old version and reported success with changed=0.
#
# Usage: scripts/check-checkout-current.sh <path>...
# Counts the commits on origin/main, not in HEAD, that touch the given paths.
# Commits of your own on top of main are fine. If origin cannot be reached,
# it warns and compares with the last origin/main it knows, so an offline host
# can still be repaired.

set -euo pipefail

[[ $# -gt 0 ]] || { echo "usage: $0 <path>..." >&2; exit 2; }
cd "$(git rev-parse --show-toplevel)"

GIT_TERMINAL_PROMPT=0 timeout 30 git fetch --quiet origin main:refs/remotes/origin/main 2>/dev/null ||
  echo "WARNING: could not fetch origin; comparing with the last known origin/main" >&2

missing="$(git log --oneline --no-merges HEAD..refs/remotes/origin/main -- "$@")"
if [[ -n "$missing" ]]; then
  {
    echo "STALE CHECKOUT: $(git rev-parse --abbrev-ref HEAD) lacks these commits from origin/main:"
    echo "$missing"
    echo "Merge origin/main into this branch (or pull), then run again."
  } >&2
  exit 1
fi
echo "current: nothing on origin/main is missing here for: $*"
