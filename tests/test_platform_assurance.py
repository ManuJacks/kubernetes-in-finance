"""The platform assurance table stays honest: counts match, and every state
beyond Designed links its evidence (docs/assurance/PLATFORM_ASSURANCE.md)."""

import collections
import os
import re

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DOC = os.path.join(ROOT, "docs", "assurance", "PLATFORM_ASSURANCE.md")
STATES = ["Proven", "Tested", "Implemented", "Designed", "Not started", "Boundary"]


def text():
    with open(DOC) as f:
        return f.read()


def capability_rows():
    body = text().split("## Capabilities", 1)[1].split("## Next", 1)[0]
    rows = []
    for line in body.splitlines():
        if not line.startswith("| ") or line.startswith("| Capability |"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        state = re.match(r"\*\*([A-Za-z ]+)\*\*", cells[1])
        assert state, f"no state in row: {line}"
        rows.append((cells[0], state.group(1), cells[2]))
    return rows


def test_every_row_has_a_known_state():
    for name, state, _ in capability_rows():
        assert state in STATES, f"{name}: unknown state {state}"


def test_summary_matches_the_tables():
    summary = text().split("## Summary", 1)[1].split("## Capabilities", 1)[0]
    stated = {m.group(1): int(m.group(2)) for m in re.finditer(r"^\| ([A-Za-z ]+) \| (\d+) \|$", summary, re.M)}
    counted = collections.Counter(state for _, state, _ in capability_rows())
    assert {s: stated.get(s, 0) for s in STATES} == {s: counted.get(s, 0) for s in STATES}
    total = re.search(r"\*\*Total\*\* \| \*\*(\d+)\*\*", summary)
    assert total and int(total.group(1)) == len(capability_rows())


def test_states_beyond_designed_link_their_evidence():
    for name, state, evidence in capability_rows():
        if state in ("Not started",):
            continue
        assert "](" in evidence or "`" in evidence, f"{name} is {state} without linked evidence"
        if state == "Proven":
            assert "](" in evidence, f"{name} is Proven without a linked record"


def test_relative_links_resolve():
    base = os.path.dirname(DOC)
    for target in re.findall(r"\]\((?!https?://)([^)#]+)", text()):
        assert os.path.exists(os.path.normpath(os.path.join(base, target))), target
