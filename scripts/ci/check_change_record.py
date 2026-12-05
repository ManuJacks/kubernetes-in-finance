#!/usr/bin/env python3
"""A pull request that changes the platform carries its change record.

Five of the fifteen change records up to 2026-12-05 were written after the
change ("recorded retroactively"). This check makes the record part of the
same pull request as the change, so it is reviewed with it and exists before
the change merges.

    check_change_record.py <base-ref> [<head-ref>]

Fails when the diff base...head touches a controlled path but adds or edits
no docs/changes/CHG-*.md, unless a commit in the range carries a trailer
"No-Change-Record: <reason>" (for refactors, comments, tests: anything that
changes nothing that runs).
"""

import re
import subprocess
import sys

CONTROLLED = ("ansible/", "terraform/", "monitoring/", "kubernetes/", "vault/", "scripts/dr/")
RECORD = re.compile(r"^docs/changes/CHG-\d{4}-\d{2}-\d{2}-[a-z0-9-]+\.md$")
EXEMPT = re.compile(r"(?m)^No-Change-Record: *\S.*$")


def git(*args, cwd=None):
    return subprocess.run(("git",) + args, cwd=cwd, check=True, capture_output=True, text=True).stdout


def verdict(changed, messages):
    """Return (ok, explanation) for a list of changed paths and commit messages."""
    controlled = sorted(p for p in changed if p.startswith(CONTROLLED))
    if not controlled:
        return True, "no controlled path changed"
    records = sorted(p for p in changed if RECORD.match(p))
    if records:
        return True, "change record(s): " + ", ".join(records)
    reasons = [m.group(0) for msg in messages for m in EXEMPT.finditer(msg)]
    if reasons:
        return True, "exempt: " + "; ".join(reasons)
    return False, (
        "these controlled paths changed with no docs/changes/CHG-*.md in the same pull request:\n  "
        + "\n  ".join(controlled)
        + "\nAdd the change record, or a commit trailer 'No-Change-Record: <reason>' "
        "if nothing that runs changes."
    )


def main(argv):
    if len(argv) not in (2, 3):
        print(__doc__, file=sys.stderr)
        return 2
    base, head = argv[1], argv[2] if len(argv) == 3 else "HEAD"
    changed = git("diff", "--name-only", f"{base}...{head}").split()
    messages = git("log", "--format=%B%x00", f"{base}..{head}").split("\x00")
    ok, explanation = verdict(changed, messages)
    print(("ok: " if ok else "FAIL: ") + explanation)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
