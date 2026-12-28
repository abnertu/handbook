"""Credential masking and scanning for lab transcripts and observations."""

from __future__ import annotations

import datetime
import hashlib
import re
import sys
from pathlib import Path

# The guest imports this module too, so the VM and the host mask the same values.
# A prefix that stays readable, and the token characters after it. A masked value reads "[masked]".
# The prefix can follow any character, as in TOKEN_ghs_….
# A GitHub installation token can hold a JWT, with dots and dashes.
TOKENS = {
    "runner token": (r"(?:glrt|glrtr|glpat|glcbt|gldt)-", r"[A-Za-z0-9_.\-]{8,}"),
    "GitHub token": (r"(?:gh[oprsu]_|github_pat_)", r"[A-Za-z0-9_.\-]{20,}"),
    "JWT": ("", r"eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
}

FINDINGS = [
    *((name, re.compile(prefix + value)) for name, (prefix, value) in TOKENS.items()),
    ("private key", re.compile(r"PRIVATE KEY-----")),
    ("session cookie", re.compile(r"_gitlab_session=(?!\[masked\])[^;\s\"']{6,}")),
    ("private token header", re.compile(r"PRIVATE-TOKEN:\s*(?!\[masked\]|\$)[^\s\"'\\]{6,}")),
    (
        "authorization header",
        re.compile(r"Authorization:\s*(?!\[masked\]|\$)(?:\w+\s+)?(?!\[masked\]|\$)[^\s\"'\\]{6,}"),
    ),
]

MASKS = [
    *((re.compile(f"({prefix}){value}"), r"\1[masked]") for prefix, value in TOKENS.values()),
    (
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
        "[masked key]",
    ),
    (re.compile(r"(_gitlab_session=)[^;\s\"']+"), r"\1[masked]"),
    (re.compile(r"(PRIVATE-TOKEN:\s*)(?!\$)[^\s\"'\\]+"), r"\1[masked]"),
    (re.compile(r"(Authorization:\s*)(?!\$)(?:\w+\s+)?[^\s\"'\\]+"), r"\1[masked]"),
]


def mask(text: str) -> str:
    for pattern, replacement in MASKS:
        text = pattern.sub(replacement, text)

    return text


def findings(text: str) -> list[str]:
    return [name for name, pattern in FINDINGS if pattern.search(text)]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def record(ledger: Path, path: Path, root: Path, values: str) -> str:
    """Scan one file and append its result to the ledger. Returns the prefix result."""
    found = findings(path.read_text(encoding="utf-8", errors="replace"))
    prefix = "clean" if not found else "found:" + ",".join(found)
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with ledger.open("a", encoding="utf-8") as out:
        rel = path.resolve().relative_to(root.resolve())
        out.write(
            f"{rel}\t{sha256(path)}\t{prefix}\t{values}\t{datetime.date.today().isoformat()}\n"
        )

    return prefix


def ledger_entry(ledger: Path, path: Path, root: Path) -> tuple[str, str] | None:
    """The newest ledger row for the file's current content: (prefix, values)."""
    if not ledger.exists():
        return None

    rel = str(path.resolve().relative_to(root.resolve()))
    digest = sha256(path)
    match = None
    for line in ledger.read_text(encoding="utf-8").splitlines():
        cells = line.split("\t")
        if len(cells) >= 4 and cells[0] == rel and cells[1] == digest:
            match = (cells[2], cells[3])

    return match


def main(argv: list[str]) -> int:
    if argv[:1] == ["mask"]:
        sys.stdout.write(mask(sys.stdin.read()))
        return 0

    if argv[:1] == ["scan"]:
        bad = 0
        for name in argv[1:]:
            for path in [Path(name)] if Path(name).is_file() else sorted(Path(name).rglob("*")):
                if not path.is_file():
                    continue

                found = findings(path.read_text(encoding="utf-8", errors="replace"))
                if found:
                    bad = 1
                    print(f"FAIL  {path}: {', '.join(found)}")

        if not bad:
            print("PASS  no credential pattern")

        return bad

    if argv[:1] == ["record"] and len(argv) >= 4:
        # record <ledger> <values> <file...>: values is "clean" after a scan against the VM's
        # value files, "n/a" for a file that never held VM output.
        ledger, values = Path(argv[1]), argv[2]
        root = ledger.resolve().parents[1]
        bad = 0
        for name in argv[3:]:
            prefix = record(ledger, Path(name), root, values)
            print(f"{prefix:6} {name}")
            bad |= prefix != "clean"

        return bad

    print(
        "usage: labscan.py mask|scan <file-or-dir...> | record <ledger> <values> <file...>",
        file=sys.stderr,
    )

    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
