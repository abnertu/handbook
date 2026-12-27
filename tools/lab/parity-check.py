#!/usr/bin/env python3
"""Check the manual-vs-runnerctl comparison page against runnerctl and two state snapshots.

  parity-check.py table <page.mdx> <matrix.tsv>
      every row P01..P23 appears once, has a verdict, a link to a handbook section and a
      link to the runnerctl source at the pinned commit; the linked line holds the symbol
  parity-check.py diff <state-a> <state-b> <page.mdx>
      the keys that differ between the snapshots equal the keys in the page's difference
      table; each snapshot was taken from the page's current execution hash

Environment: RUNNERCTL_REPO (a clone of gitlab-runnerctl), RUNNERCTL_TAG (default v0.4.6).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import labpage as lp

TAG = os.environ.get("RUNNERCTL_TAG", "v0.4.6")
VERDICTS = ("等同", "手動可達成", "不涵蓋")
# The proof cell of a row: the guide's check passed in the lab, or the row rests on reading only.
PROOFS = {"lab": "lab 實測", "read": "只以閱讀為據"}
SOURCE = re.compile(
    r"https://github\.com/[\w.-]+/gitlab-runnerctl/blob/([0-9a-f]{40})/([^)#\s]+)(?:#L(\d+))?"
)
SECTION = re.compile(r"\]\((/handbook/zh-tw/ci/gitlab-runner/[^)\s]+)\)")
DIFF_HEADING = "## 差異"


def git(*args: str) -> str:
    repo = os.environ.get("RUNNERCTL_REPO")
    if not repo:
        raise SystemExit("set RUNNERCTL_REPO to a clone of gitlab-runnerctl")

    return subprocess.run(
        ["git", "-C", repo, *args], check=True, capture_output=True, text=True
    ).stdout


def table_rows(text: str) -> list[list[str]]:
    rows = []
    for line in text.splitlines():
        if line.startswith("|") and not re.fullmatch(r"\|[\s|:-]+\|?", line.strip()):
            rows.append([cell.strip() for cell in line.strip().strip("|").split("|")])

    return rows


def cmd_table(page_path: Path, matrix_path: Path) -> list[str]:
    failures = []
    matrix = {}
    for line in matrix_path.read_text().splitlines()[1:]:
        if line.strip():
            ident, path, symbol, proof, _page = line.split("\t")
            matrix[ident] = (path, symbol, PROOFS["read" if proof == "read" else "lab"])

    sha = git("rev-parse", f"{TAG}^{{commit}}").strip()
    text = page_path.read_text()
    seen: dict[str, int] = {}
    for row in table_rows(text):
        ident = row[0].strip("`")
        if ident not in matrix:
            continue

        seen[ident] = seen.get(ident, 0) + 1
        joined = " | ".join(row)
        if not any(cell.startswith(VERDICTS) for cell in row[1:]):
            failures.append(f"{ident}: no verdict ({' or '.join(VERDICTS)})")

        proof_cells = [cell for cell in row[1:] if cell in PROOFS.values()]
        if proof_cells != [matrix[ident][2]]:
            failures.append(
                f"{ident}: proof cell {proof_cells or 'missing'}, matrix says {matrix[ident][2]!r}"
            )

        if not SECTION.search(joined):
            failures.append(f"{ident}: no link to a handbook section")

        sources = SOURCE.findall(joined)
        if not sources:
            failures.append(f"{ident}: no runnerctl source link")
            continue

        path, symbol, _proof = matrix[ident]
        for link_sha, link_path, line_no in sources:
            if link_sha != sha:
                failures.append(f"{ident}: source link pins {link_sha[:12]}, {TAG} is {sha[:12]}")
                continue

            if link_path != path:
                failures.append(f"{ident}: source link points to {link_path}, matrix says {path}")
                continue

            try:
                content = git("show", f"{sha}:{link_path}").splitlines()
            except subprocess.CalledProcessError:
                failures.append(f"{ident}: {link_path} does not exist at {sha[:12]}")
                continue

            if not any(symbol in line for line in content):
                failures.append(f"{ident}: {symbol!r} is not in {link_path} at {sha[:12]}")
            elif line_no and (
                int(line_no) > len(content) or symbol not in content[int(line_no) - 1]
            ):
                failures.append(f"{ident}: line {line_no} of {link_path} does not hold {symbol!r}")

    for ident in matrix:
        if seen.get(ident, 0) != 1:
            failures.append(f"{ident}: appears {seen.get(ident, 0)} times in the table")

    return failures


def load_state(directory: Path) -> dict:
    data = json.loads((directory / "state.json").read_text())
    if not isinstance(data.get("items"), dict) or not data.get("page") or not data.get("exec_hash"):
        raise SystemExit(f"{directory}/state.json needs page, exec_hash and items")

    return data


def cmd_diff(a: Path, b: Path, page_path: Path) -> list[str]:
    failures = []
    states = [load_state(a), load_state(b)]
    for directory, state in zip((a, b), states, strict=True):
        page = lp.load_rev(state["page"])
        if page is None:
            failures.append(f"{directory}: page {state['page']} is not in HEAD")
            continue

        current = page.exec_hash
        if state["exec_hash"] != current:
            failures.append(
                f"{directory}: snapshot of {state['page']} is stale "
                f"({state['exec_hash'][:12]}, HEAD is {current[:12]})"
            )

    left, right = states[0]["items"], states[1]["items"]
    differing = {key for key in left.keys() | right.keys() if left.get(key) != right.get(key)}
    text = page_path.read_text()
    if DIFF_HEADING not in text:
        return [*failures, f"{page_path}: no {DIFF_HEADING!r} section"]

    section = text.split(DIFF_HEADING, 1)[1].split("\n## ", 1)[0]
    listed = set()
    for row in table_rows(section)[1:]:
        match = re.fullmatch(r"`([^`]+)`", row[0])
        if match:
            listed.add(match.group(1))

    for key in sorted(differing - listed):
        failures.append(f"difference {key!r} is not listed in {DIFF_HEADING}")

    for key in sorted(listed - differing):
        failures.append(f"{DIFF_HEADING} lists {key!r}, but the snapshots agree on it")

    return failures


def main() -> int:
    args = sys.argv[1:]
    if len(args) == 3 and args[0] == "table":
        failures = cmd_table(Path(args[1]), Path(args[2]))
    elif len(args) == 4 and args[0] == "diff":
        failures = cmd_diff(Path(args[1]), Path(args[2]), Path(args[3]))
    else:
        print(__doc__, file=sys.stderr)
        return 2

    for failure in failures:
        print(f"FAIL  {failure}")

    if not failures:
        print("PASS")

    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
