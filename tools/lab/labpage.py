"""Parse runnable handbook pages: units, directives, hashes and the verification block."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

try:
    import yaml
except ModuleNotFoundError:
    sys.exit("the lab tool needs PyYAML for this python3: install python3-yaml or PyYAML")

TOOL = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("HANDBOOK_ROOT", TOOL.parents[1])).resolve()
CONTENT_REL = "src/content/docs/zh-tw"
CONTENT = ROOT / CONTENT_REL
# The state directory, which lab.sh and the hooks share: images, VMs and transcripts. It is
# outside the repository, because transcripts are not published.
STATE = Path(os.environ.get("HANDBOOK_LAB_DIR") or "/var/tmp/handbook-lab").resolve()
TRANSCRIPTS = STATE / "transcripts"
LEDGER = TRANSCRIPTS / "scans.tsv"

COMMAND_LANG = "sh"
# Other names of the same language. The site uses one, so a block with these is a mistake.
OTHER_SHELL_LANGS = {"bash", "shell"}
SKIP_REASONS = {"other-distro", "external-service", "destructive", "alternative"}
CHECKERS = {"actionlint", "gitlab-ci-lint", "compose-config", "nix-parse"}
PARSE_MODES = {"expr", "attrs", "let"}
BLOCK_KEYS = {
    "at",
    "as",
    "exit",
    "id",
    "file",
    "show",
    "check",
    "parse",
    "free",
    "stdin",
    "skip",
    "mode",
    "replace",
    "distro",
}
# Distributions that lab profiles run. A distro= block runs only on its distribution.
DISTROS = {"debian", "arch"}
CLEANUP_HEADING = "清理"
VERIFY_OPEN = ":::note[驗證]"

FENCE = re.compile(r"^(?P<indent>[ \t]*)(?P<fence>`{3,}|~{3,})(?P<lang>[\w+-]*)(?P<meta>.*)$")
DIRECTIVE = re.compile(r"^(?P<indent>[ \t]*)\{/\*\s*lab:(?P<body>.*?)\*/\}\s*$")
HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
TITLE = re.compile(r'title="([^"]*)"')


class PageError(Exception):
    pass


@dataclass
class Unit:
    kind: str  # command, file, show, snippet, hook
    line: int
    lang: str = ""
    text: str = ""
    title: str = ""
    directives: dict = field(default_factory=dict)
    expect: list[str] = field(default_factory=list)
    section: str = ""

    @property
    def cleanup(self) -> bool:
        return self.section == CLEANUP_HEADING

    def hashable(self) -> dict:
        return {
            "kind": self.kind,
            "lang": self.lang,
            "text": self.text,
            "directives": dict(sorted(self.directives.items())),
            "expect": self.expect,
            "cleanup": self.cleanup,
        }

    def public(self) -> dict:
        data = self.hashable()
        data["line"] = self.line
        if self.title:
            data["title"] = self.title

        return data


@dataclass
class Page:
    path: Path
    page_id: str
    text: str
    front: dict
    units: list[Unit]
    problems: list[str]
    counterexamples: list[int]
    verify: str | None

    @property
    def lab(self) -> dict:
        return self.front.get("lab") or {}

    @property
    def exec_hash(self) -> str:
        return exec_hash(self.lab, self.units)

    @property
    def body_hash(self) -> str:
        return body_hash(self.text)

    def command_units(self) -> list[Unit]:
        return [u for u in self.units if u.kind == "command"]


def parse_directive(body: str, line: int) -> dict:
    result: dict = {}
    for token in shlex.split(body):
        key, sep, value = token.partition("=")
        if not sep:
            result[key] = True
        else:
            result[key] = value

    return result


def split_front(text: str) -> tuple[dict, int]:
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return {}, 0

    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            front = yaml.safe_load("\n".join(lines[1:index])) or {}
            return front, index + 1

    raise PageError("unterminated frontmatter")


def verify_span(lines: list[str]) -> tuple[int, int] | None:
    """Line index range [start, end] of the verification block, outside code."""
    in_fence = None
    for index, line in enumerate(lines):
        fence = FENCE.match(line)
        if in_fence is None and fence:
            in_fence = fence.group("fence")
            continue

        if in_fence is not None:
            if line.strip().startswith(in_fence) and line.strip().strip(in_fence[0]) == "":
                in_fence = None

            continue

        if line.strip() == VERIFY_OPEN:
            for end in range(index + 1, len(lines)):
                if lines[end].strip() == ":::":
                    return index, end

            raise PageError(f"line {index + 1}: unterminated verification block")

    return None


def verify_text(text: str) -> str | None:
    lines = text.split("\n")
    span = verify_span(lines)
    if span is None:
        return None

    return "\n".join(line.strip() for line in lines[span[0] + 1 : span[1]]).strip()


def strip_verify(text: str) -> str:
    lines = text.split("\n")
    span = verify_span(lines)
    if span is None:
        return text

    start, end = span
    # Drop the block and one blank line after it, so inserting a block keeps the hash.
    if end + 1 < len(lines) and not lines[end + 1].strip():
        end += 1

    return "\n".join(lines[:start] + lines[end + 1 :])


def body_hash(text: str) -> str:
    return hashlib.sha256(strip_verify(text).encode()).hexdigest()


def exec_hash(lab: dict, units: list[Unit]) -> str:
    payload = {"lab": lab, "units": [unit.hashable() for unit in units]}
    data = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))

    return hashlib.sha256(data.encode()).hexdigest()


def dedent(lines: list[str], indent: str) -> str:
    out = []
    for line in lines:
        if line.startswith(indent):
            out.append(line[len(indent) :])
        elif not line.strip():
            out.append("")
        else:
            out.append(line.lstrip())

    return "\n".join(out)


def parse_text(text: str, page_id: str = "", path: Path | None = None) -> Page:
    front, start = split_front(text)
    lines = text.split("\n")
    units: list[Unit] = []
    problems: list[str] = []
    counterexamples: list[int] = []
    section = ""
    pending: tuple[int, str, dict] | None = None  # line, indent, directives
    last_command: Unit | None = None
    last_command_end = -1
    index = start
    while index < len(lines):
        line = lines[index]
        directive = DIRECTIVE.match(line)
        if directive:
            if pending is not None:
                problems.append(f"line {pending[0] + 1}: directive is not followed by a block")

            values = parse_directive(directive.group("body"), index + 1)
            if "hook" in values:
                units.append(Unit("hook", index + 1, directives=values, section=section))
                last_command = None
            elif "counterexample" in values:
                counterexamples.append(index + 1)
            elif "numbers" in values:
                pass  # names the unit behind the next table; verdict.py reads it
            else:
                pending = (index, directive.group("indent"), values)

            index += 1

            continue

        fence = FENCE.match(line)
        if fence:
            indent, marker = fence.group("indent"), fence.group("fence")
            end = None
            for at in range(index + 1, len(lines)):
                candidate = lines[at]
                if (
                    candidate.startswith(indent)
                    and candidate[len(indent) :].rstrip()
                    == marker[0] * len(candidate[len(indent) :].rstrip())
                    and len(candidate[len(indent) :].rstrip()) >= len(marker)
                ):
                    end = at
                    break

            if end is None:
                raise PageError(f"line {index + 1}: unterminated code block")

            lang = fence.group("lang")
            title_match = TITLE.search(fence.group("meta"))
            title = title_match.group(1) if title_match else ""
            body = dedent(lines[index + 1 : end], indent)
            directives: dict = {}
            if pending is not None:
                # One blank line may separate a directive from its block, so formatters can keep
                # blocks apart; a second blank line or any text breaks the binding.
                adjacent = pending[0] == index - 1 or (
                    pending[0] == index - 2 and not lines[index - 1].strip()
                )
                if adjacent and pending[1] == indent:
                    directives = pending[2]
                else:
                    problems.append(f"line {pending[0] + 1}: directive is not followed by a block")

                pending = None

            between = lines[last_command_end + 1 : index]
            if (
                lang == "text"
                and not directives
                and last_command is not None
                and not any(b.strip() for b in between)
            ):
                last_command.expect = [line.rstrip() for line in body.split("\n") if line.strip()]
                last_command = None
            else:
                if "file" in directives:
                    kind = "file"
                elif "show" in directives:
                    kind = "show"
                elif lang == COMMAND_LANG:
                    kind = "command"
                else:
                    kind = "snippet"

                # Only runnable pages bind titled blocks to files; other pages are not run.
                if title and kind not in ("file", "show") and front.get("lab"):
                    problems.append(f"line {index + 1}: block with a title needs file= or show=")

                unit = Unit(
                    kind,
                    index + 1,
                    lang,
                    body if kind != "file" else body + "\n",
                    title,
                    directives,
                    section=section,
                )
                units.append(unit)
                last_command = unit if kind == "command" else None
                last_command_end = end

            index = end + 1

            continue

        heading = HEADING.match(line)
        if heading and len(heading.group(1)) == 2:
            section = heading.group(2).strip()

        if pending is not None and line.strip():
            problems.append(f"line {pending[0] + 1}: directive is not followed by a block")
            pending = None

        index += 1

    if pending is not None:
        problems.append(f"line {pending[0] + 1}: directive is not followed by a block")

    problems.extend(validate(units, front))

    return Page(
        path or Path(page_id),
        page_id,
        text,
        front,
        units,
        problems,
        counterexamples,
        verify_text(text),
    )


def validate(units: list[Unit], front: dict) -> list[str]:
    problems = []
    lab = front.get("lab")
    for unit in units:
        where = f"line {unit.line}"
        d = unit.directives
        # A hook takes its own arguments; block directives are checked by name.
        unknown = set() if unit.kind == "hook" else set(d) - BLOCK_KEYS
        if unit.kind == "hook" and not (TOOL / "hooks" / str(d["hook"])).is_file():
            problems.append(f"{where}: unknown hook {d['hook']!r}")

        if unknown:
            problems.append(f"{where}: unknown directive {sorted(unknown)}")

        if "distro" in d and d["distro"] not in DISTROS:
            problems.append(f"{where}: distro {d['distro']!r} is not one of {sorted(DISTROS)}")

        if "skip" in d and d["skip"] not in SKIP_REASONS:
            problems.append(
                f"{where}: skip reason {d['skip']!r} is not one of {sorted(SKIP_REASONS)}"
            )

        if "check" in d and d["check"] not in CHECKERS:
            problems.append(f"{where}: unknown checker {d['check']!r}")

        if "parse" in d and d["parse"] not in PARSE_MODES:
            problems.append(f"{where}: unknown parse mode {d['parse']!r}")

        if "exit" in d and not (d["exit"] == "nonzero" or str(d["exit"]).isdigit()):
            problems.append(f"{where}: exit must be a number or nonzero")

        if d.get("at") == "host":
            problems.append(f"{where}: at=host is not a location; a page with env: host runs there")
        elif "at" in d and not re.fullmatch(
            r"guest:[a-z0-9-]+|container:[A-Za-z0-9_.-]+", str(d["at"])
        ):
            problems.append(f"{where}: bad location {d['at']!r}")

        if unit.kind == "snippet" and unit.lang in OTHER_SHELL_LANGS:
            problems.append(
                f"{where}: a {unit.lang} block does not run; mark a command block {COMMAND_LANG}"
            )

        on_host = isinstance(lab, dict) and lab.get("env") == "host"
        # Quoted text, such as the command of ssh, runs in the guest. A quoted sudo that runs on
        # the host meets bin/sudo of the host profile, which refuses it.
        unquoted = re.sub(r"'[^']*'|\"(?:[^\"\\]|\\.)*\"", "''", unit.text)
        if on_host and unit.kind == "command" and re.search(r"(^|[\s;&|(/])sudo\b", unquoted):
            problems.append(f"{where}: a block that runs on the host must not use sudo")

        if "stdin" in d and not re.fullmatch(r"@secret:[A-Za-z0-9_.-]+", str(d["stdin"])):
            problems.append(f"{where}: stdin must be @secret:<name>")

        if "replace" in d:
            values = str(d["replace"]).split()
            if not values or len(values) % 2:
                problems.append(f'{where}: replace must list pairs "<page value> <VM value> ..."')
            elif unit.kind not in ("command", "file"):
                problems.append(f"{where}: replace applies to command and file blocks")
            else:
                for old in values[0::2]:
                    if old not in unit.text:
                        problems.append(f"{where}: replace value {old!r} is not in the block")

        if unit.kind == "snippet" and unit.lang == "nix" and "parse" not in d and "skip" not in d:
            problems.append(f"{where}: nix block needs file= with check=nix-parse, or parse=")

        if unit.kind == "show" and unit.lang == "nix" and "parse" not in d:
            problems.append(f"{where}: a nix excerpt needs parse=")

        if unit.kind == "file" and unit.lang == "nix" and d.get("check") != "nix-parse":
            problems.append(f"{where}: nix file needs check=nix-parse")

    if lab and not isinstance(lab.get("env"), str):
        problems.append("frontmatter: lab.env must be a profile name")

    return problems


def page_path(arg: str | Path) -> tuple[Path, str]:
    """Return the working-tree file and the page ID for a path or an ID."""
    p = Path(arg)
    if p.suffix not in (".mdx", ".md"):
        p = CONTENT / f"{arg}.mdx"

    p = p.resolve()
    try:
        rel = p.relative_to(CONTENT)
    except ValueError as error:
        raise PageError(f"{arg}: not under {CONTENT}") from error

    return p, str(rel.with_suffix(""))


def load(arg: str | Path) -> Page:
    path, page_id = page_path(arg)
    return parse_text(path.read_text(encoding="utf-8"), page_id, path)


def git_show(rev: str, rel: str) -> str | None:
    result = subprocess.run(["git", "-C", str(ROOT), "show", f"{rev}:{rel}"], capture_output=True)
    if result.returncode != 0:
        return None

    return result.stdout.decode("utf-8")


def load_rev(page_id: str, rev: str = "HEAD") -> Page | None:
    for suffix in (".mdx", ".md"):
        text = git_show(rev, f"{CONTENT_REL}/{page_id}{suffix}")
        if text is not None:
            return parse_text(text, page_id, CONTENT / f"{page_id}{suffix}")

    return None


def requires_chain(page: Page, loader=load) -> list[Page]:
    """Prerequisite pages in run order, without duplicates."""
    order: list[Page] = []
    seen: set[str] = set()

    def visit(p: Page, stack: tuple[str, ...]) -> None:
        for req in p.lab.get("requires") or []:
            if req in stack:
                raise PageError(f"requires cycle: {' -> '.join((*stack, req))}")

            if req in seen:
                continue

            dep = loader(req)
            if dep is None:
                raise PageError(f"{p.page_id}: required page {req} not found")

            visit(dep, (*stack, req))
            seen.add(req)
            order.append(dep)

    visit(page, (page.page_id,))

    return order


def transcript_dir(page_id: str) -> Path:
    return TRANSCRIPTS / page_id.replace("/", "__")


def transcripts(page_id: str) -> list[Path]:
    """Runs on the page's own profile. Runs with run --env are named env-<profile>-<n>.json."""
    d = transcript_dir(page_id)
    if not d.is_dir():
        return []

    return sorted((p for p in d.glob("*.json") if p.stem.isdigit()), key=lambda p: int(p.stem))


def env_transcripts(page_id: str, profile: str) -> list[Path]:
    d = transcript_dir(page_id)
    if not d.is_dir():
        return []

    prefix = f"env-{profile}-"
    runs = (p for p in d.glob(f"{prefix}*.json") if p.stem[len(prefix) :].isdigit())

    return sorted(runs, key=lambda p: int(p.stem[len(prefix) :]))


def next_number(runs: list[Path]) -> int:
    """One more than the highest number, so a removed transcript leaves its number unused."""
    return int(runs[-1].stem.rpartition("-")[2]) + 1 if runs else 1


def latest_transcript(page_id: str) -> dict | None:
    runs = transcripts(page_id)
    if not runs:
        return None

    data = json.loads(runs[-1].read_text(encoding="utf-8"))
    data["_file"] = str(runs[-1])

    return data


def insert_verify(text: str, block: str) -> str:
    """Replace the verification block, or insert it after the frontmatter and imports."""
    lines = text.split("\n")
    span = verify_span(lines)
    new = [VERIFY_OPEN, block, ":::"]
    if span is not None:
        return "\n".join(lines[: span[0]] + new + lines[span[1] + 1 :])

    _, start = split_front(text)
    at = start
    while at < len(lines) and (not lines[at].strip() or lines[at].startswith("import ")):
        at += 1

    # Keep one blank line before and after the block.
    head = lines[:at]
    while head and not head[-1].strip():
        head.pop()

    return "\n".join([*head, "", *new, "", *lines[at:]])


def replace_pairs(unit: Unit) -> list[tuple[str, str]]:
    values = str(unit.directives.get("replace", "")).split()
    return list(zip(values[0::2], values[1::2], strict=False))


def replaced(unit: Unit, text: str) -> str:
    """Text with the block's replace= pairs applied: what the lab runs or expects."""
    for old, new in replace_pairs(unit):
        text = text.replace(old, new)

    return text


def replaced_text(unit: Unit) -> str:
    return replaced(unit, unit.text)


def split_commands(text: str) -> list[str]:
    """Split a shell block into complete commands, as a reader would paste them. Raises
    ValueError for an incomplete command."""
    commands, buffer = [], []
    for line in text.split("\n"):
        if not buffer and (not line.strip() or line.lstrip().startswith("#")):
            continue

        buffer.append(line)
        joined = "\n".join(buffer)
        if line.rstrip().endswith("\\"):
            continue

        check = subprocess.run(
            ["bash", "-n"],
            input=joined,
            text=True,
            capture_output=True,
            env={**os.environ, "LC_ALL": "C"},
        )
        # bash only warns about a here-document without its end line.
        if check.returncode != 0 or "here-document" in check.stderr:
            continue

        commands.append(joined)
        buffer = []

    if buffer:
        raise ValueError(f"incomplete command: {buffer[0][:60]}")

    return commands
