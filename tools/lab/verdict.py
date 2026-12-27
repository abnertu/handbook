#!/usr/bin/env python3
"""Judge the handbook plans against HEAD: page lists, transcripts, reviews, links and scans.

verdict.py plan <code|all> [--expect run=N,unrun=N,none=N] [--max-deferred N] [--orphans]
verdict.py pages <code|all>
verdict.py reviews <code|all>
verdict.py links <code|all>
verdict.py units <code|all> --require LABEL...
verdict.py units <code|all> --each-file GLOB --followed-by REGEX
    each file unit whose name matches GLOB has a later passing command unit matching REGEX;
    hook:<name> as REGEX means a later passing hook that names the file
verdict.py units <code|all> --workflows-have-check
    each complete GitHub Actions workflow block has check=actionlint, or a later command shows
    its actionlint error
verdict.py links <code|all> --workflow-rules
    each linked workflow file has job time limits and pinned actions
verdict.py scans <dir...>
verdict.py status <code|all>
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import json
import os
import posixpath
import re
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import labpage as lp
import labscan

# The maintainer's plan data is not in the repository, so each directory is an argument.
PLAN_CONTENT = {
    "pages": "page lists: <plan code>.tsv",
    "reviews": "review results: <plan code>.tsv",
    "claims": "fact source tables: <page ID with __ for />.tsv",
    "drafts": "pages that a plan deferred",
}
PLAN_DIRS: dict[str, Path] = {}
RULES = [f"R{i}" for i in range(1, 10)]
CLAIM_TYPES = {"concept", "reference", "executor", "overview"}
UNRUN = re.compile(r"^依官方文件核對: .+，\d{4}-\d{2}-\d{2}，未實機執行: (.+)$")
GITHUB = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/(?:blob|tree)/([^/\s)\"'>]+)/[^\s)\"'>]*")
WORKFLOW_LINK = re.compile(
    r"https://github\.com/([\w.-]+)/([\w.-]+)/blob/([0-9a-f]{40})/(\.github/workflows/[\w.-]+\.ya?ml)"
)
RUNS = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/actions/runs/")


class Entry:
    def __init__(self, code: str, cells: list[str]):
        self.code = code
        self.path, self.type, self.batch, self.method = cells[:4]
        self.status = cells[4] if len(cells) > 4 else ""
        # Other lab profiles the page text claims a run on, such as a second distribution.
        self.envs = [v for v in cells[5].split(",") if v] if len(cells) > 5 else []
        self.page_id = self.path[:-4] if self.path.endswith(".mdx") else self.path

    @property
    def deferred(self) -> bool:
        return self.status == "deferred"

    @property
    def kind(self) -> str:
        return self.method.split(":", 1)[0]


def plan_dir(name: str) -> Path:
    if name not in PLAN_DIRS:
        raise SystemExit(f"this command needs --{name}-dir")

    return PLAN_DIRS[name]


def codes(arg: str) -> list[str]:
    """`all`, one plan code, or plan codes separated by commas, such as the completed plans."""
    if arg == "all":
        return sorted(p.stem for p in plan_dir("pages").glob("*.tsv"))

    out = []
    for code in arg.split(","):
        if not (plan_dir("pages") / f"{code}.tsv").exists():
            raise SystemExit(f"no page list {plan_dir('pages') / (code + '.tsv')}")

        out.append(code)

    return out


def entries(arg: str) -> list[Entry]:
    out = []
    for code in codes(arg):
        for line in (plan_dir("pages") / f"{code}.tsv").read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.startswith("path\t") or line.startswith("#"):
                continue

            cells = line.split("\t")
            if len(cells) < 4:
                raise SystemExit(f"{code}.tsv: bad row {line!r}")

            out.append(Entry(code, cells))

    return out


def head_pages() -> list[str]:
    proc = subprocess.run(
        ["git", "-C", str(lp.ROOT), "ls-tree", "-r", "--name-only", "HEAD", lp.CONTENT_REL + "/"],
        capture_output=True,
        text=True,
        check=True,
    )
    prefix = lp.CONTENT_REL + "/"

    return [p[len(prefix) :] for p in proc.stdout.split() if p.endswith((".mdx", ".md"))]


def report(failures: list[str], ok_message: str) -> int:
    for failure in failures:
        print(f"FAIL  {failure}")

    if not failures:
        print(f"PASS  {ok_message}")

    return 1 if failures else 0


# --------------------------------------------------------------------------- plan


def cmd_plan(arg: str, expect: str | None, max_deferred: int | None, orphans: bool) -> int:
    rows = entries(arg)
    head = set(head_pages())
    if orphans:
        listed = {e.path for e in entries("all")}
        missing = sorted(p for p in head if p not in listed)
        for path in missing:
            print(path)

        return 1 if missing else 0

    failures = []
    seen = set()
    for e in rows:
        if e.path in seen:
            failures.append(f"{e.path}: listed twice")

        seen.add(e.path)
        if not (e.method in ("run", "none") or e.method.startswith("unrun:")):
            failures.append(f"{e.path}: bad method {e.method!r}")

        if e.deferred:
            if e.path in head:
                failures.append(f"{e.path}: deferred but still in HEAD")

            if not (plan_dir("drafts") / e.path).exists():
                failures.append(f"{e.path}: deferred without a draft in {plan_dir('drafts')}")
        elif e.path not in head:
            failures.append(f"{e.path}: not in HEAD")

    listed_all = {x.path for x in entries("all")}
    dirs = {"/".join(e.path.split("/")[:2]) + "/" for e in rows if e.path.count("/") >= 2}
    for path in sorted(head):
        if any(path.startswith(d) for d in dirs) and path not in listed_all:
            failures.append(f"{path}: in a handbook directory of {arg} but in no page list")

    counts = {"run": 0, "unrun": 0, "none": 0}
    for e in rows:
        counts[e.kind] = counts.get(e.kind, 0) + 1

    if expect:
        for item in expect.split(","):
            key, _, value = item.partition("=")
            if counts.get(key, 0) != int(value):
                failures.append(f"{key}: {counts.get(key, 0)} pages, the plan says {value}")

    deferred = sum(1 for e in rows if e.deferred)
    if max_deferred is not None and deferred > max_deferred:
        failures.append(f"{deferred} deferred pages, over the limit of {max_deferred}")

    return report(
        failures,
        f"plan {arg}: run={counts['run']} unrun={counts['unrun']} none={counts['none']} deferred={deferred}",
    )


# -------------------------------------------------------------------------- pages


def check_run_page(e: Entry, page: lp.Page) -> list[str]:
    failures = check_transcript(e, page, lp.latest_transcript(e.page_id), stamp=True)
    for profile in e.envs:
        runs = lp.env_transcripts(e.page_id, profile)
        t = None
        if runs:
            t = json.loads(runs[-1].read_text(encoding="utf-8"))
            t["_file"] = str(runs[-1])

        failures += [f"{f} (env {profile})" for f in check_transcript(e, page, t, stamp=False)]

    return failures


def check_transcript(e: Entry, page: lp.Page, t: dict | None, stamp: bool) -> list[str]:
    failures = []
    if t is None:
        return [f"{e.path}: no transcript"]

    name = Path(t["_file"]).relative_to(lp.STATE)
    if t.get("backend") != "vm" and os.environ.get("HANDBOOK_LAB_ALLOW_LOCAL") != "1":
        failures.append(f"{e.path}: {name} was not run in a lab VM")

    if t["result"] != "PASS":
        failures.append(
            f"{e.path}: {name} result is {t['result']}: {'; '.join(t.get('failures', []))[:300]}"
        )

    if t["exec_hash"] != page.exec_hash:
        failures.append(
            f"{e.path}: code blocks changed after {name} (execution hash differs from HEAD)"
        )

    try:
        chain = lp.requires_chain(page, loader=lambda pid: lp.load_rev(pid))
    except lp.PageError as error:
        return [*failures, f"{e.path}: {error}"]

    want = [(p.page_id, p.exec_hash) for p in chain]
    have = [(p["page"], p["exec_hash"]) for p in t.get("prereqs", [])]
    if want != have:
        changed = [pid for (pid, h) in want if (pid, h) not in have]
        failures.append(
            f"{e.path}: prerequisites changed after {name}: {changed or 'list differs'}"
        )

    commands = 0
    skipped = 0
    for unit in t["units"]:
        if unit["prereq"]:
            continue

        if unit["kind"] == "command":
            commands += 1

        if unit["result"] == "SKIP":
            skipped += 1 if unit["kind"] == "command" else 0
            if unit.get("reason") not in lp.SKIP_REASONS:
                failures.append(
                    f"{e.path}: unit {unit['index']} skipped for {unit.get('reason')!r}"
                )
        elif unit["result"] not in ("PASS", "NONE"):
            failures.append(
                f"{e.path}: unit {unit['index']} (line {unit['line']}) is {unit['result']}"
            )

    if commands and skipped / commands > 0.3:
        failures.append(f"{e.path}: {skipped} of {commands} command blocks skipped, over 30%")

    for item in t.get("files", []):
        # run-page.py records whether each file was used. Older transcripts have only the state.
        used = item["used"] if "used" in item else item["state"] == "read" or item["checked"]
        if not used:
            failures.append(f"{e.path}: file {item['path']} was never read")

    entry = labscan.ledger_entry(lp.LEDGER, Path(t["_file"]), lp.STATE)
    if entry is None:
        failures.append(f"{e.path}: {name} has no scan record for its current content")
    elif entry != ("clean", "clean"):
        failures.append(f"{e.path}: {name} scan result {entry}")

    if stamp and page.verify != t.get("stamp"):
        failures.append(
            f"{e.path}: verification block {page.verify!r} differs from {name} {t.get('stamp')!r}"
        )

    return failures


def cmd_pages(arg: str) -> int:
    sys.path.insert(0, str(lp.TOOL))
    import importlib.util

    spec = importlib.util.spec_from_file_location("run_page", lp.TOOL / "run-page.py")
    assert spec and spec.loader
    run_page = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(run_page)
    failures = []
    count = 0
    for e in entries(arg):
        if e.deferred:
            continue

        count += 1
        page = lp.load_rev(e.page_id)
        if page is None:
            failures.append(f"{e.path}: not in HEAD")
            continue

        failures += [f"{e.path}: {p}" for p in page.problems]
        if e.kind == "run":
            failures += check_run_page(e, page)
        else:
            if e.kind == "unrun":
                reason = e.method.split(":", 1)[1]
                match = UNRUN.match(page.verify or "")
                if not match:
                    failures.append(
                        f"{e.path}: verification block is not the unrun form: {page.verify!r}"
                    )
                elif match.group(1) != reason:
                    failures.append(
                        f"{e.path}: unrun reason {match.group(1)!r} differs from the list {reason!r}"
                    )
            elif page.verify is not None:
                failures.append(f"{e.path}: a {e.type} page must have no verification block")

            found, _parsed = run_page.check_only(page)
            failures += [f"{e.path}: {f}" for f in found]

    return report(failures, f"pages {arg}: {count} pages")


# ------------------------------------------------------------------------ reviews


def review_rows(code: str) -> dict[str, list[dict]]:
    path = plan_dir("reviews") / f"{code}.tsv"
    rows: dict[str, list[dict]] = {}
    if not path.exists():
        return rows

    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("path\t"):
            continue

        cells = line.split("\t")
        if len(cells) < 14:
            continue

        rows.setdefault(cells[0], []).append(
            {
                "body_hash": cells[1],
                "round": cells[2],
                "rules": dict(zip(RULES, cells[3:12], strict=True)),
                "reviewer": cells[12],
                "date": cells[13],
            }
        )

    return rows


def claims_ok(e: Entry) -> list[str]:
    path = plan_dir("claims") / (e.page_id.replace("/", "__") + ".tsv")
    if not path.exists():
        return [f"{e.path}: no fact source table {path}"]

    failures = []
    count = 0
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.startswith("fact\t"):
            continue

        count += 1
        cells = line.split("\t")
        if len(cells) < 3 or not cells[1].strip():
            failures.append(f"{e.path}: claims row {number} has no source")
        elif cells[2].strip() != "ok":
            failures.append(
                f"{e.path}: claims row {number} is not confirmed ({cells[2].strip() or 'empty'})"
            )

    if count == 0:
        failures.append(f"{e.path}: fact source table is empty")

    return failures


def cmd_reviews(arg: str) -> int:
    failures = []
    count = 0
    cache: dict[str, dict] = {}
    for e in entries(arg):
        if e.deferred:
            continue

        count += 1
        if e.code not in cache:
            cache[e.code] = review_rows(e.code)

        page = lp.load_rev(e.page_id)
        if page is None:
            failures.append(f"{e.path}: not in HEAD")
            continue

        rows = [r for r in cache[e.code].get(e.path, []) if r["body_hash"] == page.body_hash]
        if not rows:
            failures.append(f"{e.path}: no review of the HEAD text")
        else:
            bad = [rule for rule, value in rows[-1]["rules"].items() if value != "pass"]
            if bad:
                failures.append(
                    f"{e.path}: review round {rows[-1]['round']} fails {', '.join(bad)}"
                )

        if e.type in CLAIM_TYPES or e.kind == "unrun":
            failures += claims_ok(e)

    return report(failures, f"reviews {arg}: {count} pages")


# -------------------------------------------------------------------------- links


def http_status(url: str) -> str:
    proc = subprocess.run(
        ["curl", "-sS", "-o", "/dev/null", "-L", "--max-time", "30", "-w", "%{http_code}", url],
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip() or "000"


def cmd_links(arg: str) -> int:
    failures = []
    count = 0
    for e in entries(arg):
        if e.deferred:
            continue

        text = lp.git_show("HEAD", f"{lp.CONTENT_REL}/{e.path}")
        if text is None:
            failures.append(f"{e.path}: not in HEAD")
            continue

        if RUNS.search(text):
            failures.append(f"{e.path}: links to an Actions run, which expires")

        for match in GITHUB.finditer(text):
            count += 1
            url, ref = match.group(0), match.group(1)
            if not re.fullmatch(r"[0-9a-f]{40}", ref):
                failures.append(f"{e.path}: {url} is not pinned to a commit")
                continue

            status = http_status(url)
            if status != "200":
                failures.append(f"{e.path}: {url} answers {status}")

    return report(failures, f"links {arg}: {count} GitHub links")


# -------------------------------------------------------------------------- units


def file_of(unit: dict) -> str:
    directives = unit.get("directives") or {}
    if isinstance(directives, str):
        directives = ast.literal_eval(directives)

    return str(directives.get("file") or "")


COMPOSE_DEFAULTS = (
    ("compose.yaml", "compose.yml"),
    ("compose.override.yaml", "compose.override.yml"),
)
COMPOSE_UP = re.compile(r"compose( -f \S+)* up")


def clean_path(path: str) -> str:
    return posixpath.normpath(path.strip("'\"")).removeprefix("./")


def compose_loaded(line: str, files: dict[str, str]) -> set[str]:
    """The `file=` paths that a Compose command line loads: the files that its -f options name,
    or the default files when it has none, and the files that those files include. `files` maps
    each path to the text of its latest version."""
    given = re.findall(r"(?:^|\s)(?:-f|--file)[ =](\S+)", line)
    if given:
        todo = [clean_path(g) for g in given]
    else:
        todo = [next((n for n in names if n in files), names[0]) for names in COMPOSE_DEFAULTS]

    loaded: set[str] = set()
    while todo:
        path = todo.pop()
        if path in loaded or path not in files:
            continue

        loaded.add(path)
        try:
            doc = yaml.safe_load(files[path]) or {}
        except yaml.YAMLError:
            continue

        for item in (doc.get("include") or []) if isinstance(doc, dict) else []:
            targets = item.get("path") if isinstance(item, dict) else item
            for target in [targets] if isinstance(targets, str) else (targets or []):
                todo.append(clean_path(posixpath.join(posixpath.dirname(path), target)))

    return loaded


def succeeded(unit: dict) -> list[str]:
    """The commands of a passing command unit that exited 0. A unit with `exit=` passes when its
    last command fails as expected, so that command does not count."""
    if unit["kind"] != "command" or unit["result"] != "PASS":
        return []

    try:
        commands = lp.split_commands(unit["text"])
    except ValueError:
        return []

    return [c for c, rc in zip(commands, unit.get("rcs") or [], strict=False) if rc == 0]


def directives_of(unit: dict) -> dict:
    directives = unit.get("directives") or {}
    return ast.literal_eval(directives) if isinstance(directives, str) else directives


def files_before(units: list[dict], position: int) -> dict[str, tuple[int, str]]:
    """The latest version of each file= path written before a unit: path -> (position, text)."""
    out: dict[str, tuple[int, str]] = {}
    for pos, unit in enumerate(units[:position]):
        path = file_of(unit)
        if unit["kind"] == "file" and path:
            out[clean_path(path)] = (pos, unit["text"])

    return out


def hook_uses(units: list[dict], later: int, name: str, position: int) -> bool:
    """Whether the passing hook at `later` names the file of `position`, still in this version.
    The hook names the file by its absolute path in the VM, the block often by a relative one."""
    d = directives_of(units[later])
    if units[later]["kind"] != "hook" or units[later]["result"] != "PASS" or d.get("hook") != name:
        return False

    path = clean_path(file_of(units[position]).removeprefix("~/"))
    if files_before(units, later).get(clean_path(file_of(units[position])), (None,))[0] != position:
        return False

    given = [str(d.get("ci", "")), str(d.get("workflow", ""))]
    given += [pair.partition("=")[2] for pair in str(d.get("files", "")).split("|")]

    return any(g == path or g.endswith("/" + path) for g in given if g)


def is_workflow(text: str) -> bool:
    """A complete workflow: a YAML mapping with top-level `on` and `jobs`."""
    return bool(re.search(r"^(on|'on'|\"on\"):", text, re.M) and re.search(r"^jobs:", text, re.M))


def cmd_units_workflows(arg: str) -> int:
    failures, count, broken = [], 0, 0
    for e in entries(arg):
        page = lp.load_rev(e.page_id) if not e.deferred else None
        if page is None:
            continue

        for position, unit in enumerate(page.units):
            if unit.lang not in ("yaml", "yml") or not is_workflow(unit.text):
                continue

            count += 1
            if unit.directives.get("check") == "actionlint":
                continue

            name = PurePosixPath(str(unit.directives.get("file", ""))).name
            shown = any(
                u.kind == "command"
                and u.directives.get("exit") == "nonzero"
                and u.expect
                and "actionlint" in u.text
                and name
                and name in u.text + "\n".join(u.expect)
                for u in page.units[position + 1 :]
            )
            if shown:
                broken += 1
            else:
                failures.append(
                    f"{e.page_id} line {unit.line}: a workflow without check=actionlint"
                )

    if count == 0:
        failures.append(f"{arg}: no workflow block")

    return report(
        failures, f"units: {count} workflow blocks are checked, {broken} of them show an error"
    )


def workflow_problems(text: str) -> list[str]:
    """Jobs without a time limit and actions that are not pinned to a commit."""
    doc = yaml.safe_load(text)
    problems = []
    for name, job in (doc.get("jobs") or {}).items():
        if "runs-on" in job and "timeout-minutes" not in job:
            problems.append(f"job {name} has no timeout-minutes")

        uses = [job["uses"]] if "uses" in job else []
        uses += [step["uses"] for step in job.get("steps") or [] if "uses" in step]
        for ref in uses:
            if not ref.startswith("./") and not re.search(
                r"@(sha256:[0-9a-f]{64}|[0-9a-f]{40})$", ref
            ):
                problems.append(f"job {name}: {ref} is not pinned to a commit")

    return problems


def counterexample_spans(page: lp.Page) -> list[tuple[int, int]]:
    """Line ranges of the paragraphs that follow a counterexample directive."""
    lines = page.text.split("\n")
    spans = []
    for line in page.counterexamples:
        at = line
        while at < len(lines) and not lines[at].strip():
            at += 1

        end = at
        while end < len(lines) and lines[end].strip():
            end += 1

        spans.append((at + 1, end))

    return spans


def cmd_links_workflows(arg: str) -> int:
    failures, seen, counter = [], {}, 0
    for e in entries(arg):
        page = lp.load_rev(e.page_id) if not e.deferred else None
        if page is None:
            continue

        spans = counterexample_spans(page)
        for number, line in enumerate(page.text.split("\n"), 1):
            for owner, repo, sha, path in WORKFLOW_LINK.findall(line):
                if any(a <= number <= b for a, b in spans):
                    counter += 1
                    continue

                key = (owner, repo, sha, path)
                if key not in seen:
                    proc = subprocess.run(
                        [
                            "gh",
                            "api",
                            "-H",
                            "Accept: application/vnd.github.raw",
                            f"repos/{owner}/{repo}/contents/{path}?ref={sha}",
                        ],
                        capture_output=True,
                        text=True,
                    )
                    seen[key] = (
                        workflow_problems(proc.stdout)
                        if proc.returncode == 0
                        else ["cannot be read"]
                    )

                failures += [f"{e.path} line {number}: {repo}/{path}: {p}" for p in seen[key]]

    if not seen:
        failures.append(f"{arg}: no workflow link")

    return report(
        failures,
        f"links {arg}: {len(seen)} workflow files follow the rules, {counter} counterexample links",
    )


def follows(units: list[dict], later: int, position: int, followed_by: str, compose: bool) -> bool:
    """Whether the unit at `later` uses the file unit at `position`, as cmd_units_each_file wants."""
    if followed_by.startswith("hook:"):
        return hook_uses(units, later, followed_by[5:], position)

    lines = [c for c in succeeded(units[later]) if re.search(followed_by, c)]
    if not compose:
        return bool(lines)

    path = clean_path(file_of(units[position]))
    files = files_before(units, later)
    if files.get(path, (None,))[0] != position:
        return False  # a later version replaced this one

    texts = {k: v[1] for k, v in files.items()}

    return any(path in compose_loaded(c, texts) for c in lines)


def cmd_units_each_file(
    arg: str,
    glob: str | None,
    followed_by: str,
    compose: bool = False,
    check: str | None = None,
    each_check: str | None = None,
) -> int:
    """Each file unit that matches the glob, or that has the check `each_check`, is followed by
    a passing command that matches `followed_by`. With `compose`, that command line loads this
    version of the file as Compose does. With `check`, each selected unit has that check=."""
    failures = []
    count = 0
    for e in entries(arg):
        t = lp.latest_transcript(e.page_id)
        if not t:
            continue

        units = t["units"]
        for position, unit in enumerate(units):
            path = file_of(unit)
            if unit["kind"] != "file" or not path:
                continue

            directives = directives_of(unit)
            by_glob = glob is not None and fnmatch.fnmatch(PurePosixPath(path).name, glob)
            by_check = each_check is not None and directives.get("check") == each_check
            if not (by_glob or by_check):
                continue

            count += 1
            if check is not None and directives.get("check") != check:
                failures.append(f"{e.page_id} line {unit['line']}: {path} has no check={check}")

            if not any(
                follows(units, later, position, followed_by, compose)
                for later in range(position + 1, len(units))
            ):
                what = "that loads it" if compose else ""
                failures.append(
                    f"{e.page_id} line {unit['line']}: {path} has no later passing "
                    f"'{followed_by}' {what}".rstrip()
                )

    if count == 0:
        failures.append(
            f"no file unit matches {glob or ''}{' or check=' + each_check if each_check else ''}"
        )

    return report(failures, f"units: {count} files are followed by '{followed_by}'")


def hook_results(unit: dict) -> list[str]:
    """Each output line of a passing hook unit as `hook:<name> <line>`, such as
    `hook:pipeline success` for the pipeline and `hook:pipeline job build success` for a job."""
    if unit["kind"] != "hook" or unit["result"] != "PASS":
        return []

    name = directives_of(unit).get("hook", "")
    lines = (unit.get("output") or "").strip().split("\n")

    return [f"hook:{name} {line.removeprefix(name).strip()}" for line in lines]


def cmd_units_each_page(arg: str, followed_by: str, glob: str | None = None) -> int:
    """Each run page of the list, or each one whose id ends with a match of the glob, has a passing
    unit of its own: a command that exited 0 and matches the pattern, such as an SSH login into the
    guest, or a hook result that matches it."""
    pattern = re.compile(followed_by, re.M)
    failures = []
    pages = [
        e
        for e in entries(arg)
        if e.kind == "run" and (glob is None or fnmatch.fnmatch(e.page_id, f"*/{glob}"))
    ]
    for e in pages:
        t = lp.latest_transcript(e.page_id)
        if not t:
            failures.append(f"{e.page_id}: no transcript")
            continue

        own = [u for u in t["units"] if not u["prereq"]]
        if not any(pattern.search(c) for u in own for c in succeeded(u) + hook_results(u)):
            failures.append(f"{e.page_id}: no passing command of its own matches '{followed_by}'")

    if not pages:
        failures.append(f"{arg}: no run page")

    return report(failures, f"units: {len(pages)} run pages each have a passing '{followed_by}'")


def cmd_units_env_fact(arg: str, fact: str) -> int:
    """The latest transcript of each run page records the environment fact name=value."""
    name, _, value = fact.partition("=")
    failures = []
    pages = [e for e in entries(arg) if e.kind == "run"]
    for e in pages:
        t = lp.latest_transcript(e.page_id)
        if not t:
            failures.append(f"{e.page_id}: no transcript")
            continue

        actual = (t.get("facts") or {}).get(name)
        if actual != value:
            failures.append(f"{e.page_id}: {name} is {actual!r}, not {value!r} ({t['_file']})")

    if not pages:
        failures.append(f"{arg}: no run page")

    return report(failures, f"units: {len(pages)} run pages ran with {name}={value}")


# A number in a table cell or in output, alone or joined to a unit, such as 512M, 2.5x or 30ms.
# It is not part of a word such as qcow2 or x86_64, or of a name such as SHA-256. Only the digits
# are compared.
UNIT = r"(?:[KMGTPkmgt]i?(?:B|b|bit|Hz)?|B|Hz|[mnuµ]?s|min|[hdx])"
NUMBER = re.compile(rf"(?<![A-Za-z0-9_.])(?<![A-Za-z]-)(\d+(?:\.\d+)?){UNIT}?(?![A-Za-z0-9_]|\.\d)")


# A name that holds digits: a word from its first letter on, or an acronym with a hyphen. x4 can be
# a factor, so it is no name.
NAME = re.compile(
    r"(?<![A-Za-z0-9_.-])(?!x[\d.]+(?![\w]))"
    r"(?:[A-Z]{2,}-\d+(?:-[A-Z]+)*|[A-Za-z][A-Za-z_]*\d[A-Za-z0-9_.]*)(?![A-Za-z0-9_-])"
)


def unread_numbers(cell: str) -> list[str]:
    """The words of a cell with digits that are no name and that NUMBER does not read, such as
    4vCPU. Inline code is no measured value."""
    rest = NUMBER.sub(" ", NAME.sub(" ", re.sub(r"`[^`]*`", " ", cell)))

    return re.findall(r"[A-Za-z0-9_.-]*\d[A-Za-z0-9_.-]*", rest)


def numbered_tables(text: str) -> list[tuple[int, str, list[tuple[int, list[tuple[str, str]]]]]]:
    """Each `{/* lab: numbers=<id> */}` line and the rows of the Markdown table that follows it,
    after at most one blank line, as (directive line, unit id, [(line, [(header, cell)])]). The
    first row is the header itself."""
    lines = text.splitlines()
    tables = []
    for index, line in enumerate(lines):
        match = lp.DIRECTIVE.match(line)
        if not match:
            continue

        values = lp.parse_directive(match.group("body"), index + 1)
        if "numbers" not in values:
            continue

        at = index + 1
        if at < len(lines) and not lines[at].strip():
            at += 1

        rows, header = [], None
        while at < len(lines) and lines[at].lstrip().startswith("|"):
            cells = [c.strip() for c in lines[at].strip().strip("|").split("|")]
            if header is None:
                header = cells
                rows.append((at + 1, list(zip(header, header, strict=True))))
            elif not all(re.fullmatch(r":?-{3,}:?", c) for c in cells):
                rows.append((at + 1, list(zip(header, cells, strict=False))))

            at += 1

        tables.append((index + 1, str(values["numbers"]), rows))

    return tables


def unmarked_tables(text: str, directives: set[int]) -> list[int]:
    """The first line of each Markdown table outside code blocks whose body cells hold a number
    outside inline code, and which no `numbers=` directive names."""
    lines = text.splitlines()
    covered = set()
    for d in directives:
        at = d
        if at < len(lines) and not lines[at].strip():
            at += 1

        covered.add(at + 1)

    found, fence, index = [], False, 0
    while index < len(lines):
        line = lines[index]
        if line.lstrip().startswith("```"):
            fence = not fence

        if fence or not line.lstrip().startswith("|"):
            index += 1
            continue

        start = index + 1
        body = []
        while index < len(lines) and lines[index].lstrip().startswith("|"):
            body.append(lines[index])
            index += 1

        cells = [c for row in body[2:] for c in row.strip().strip("|").split("|")]
        if start not in covered and any(
            NUMBER.search(re.sub(r"`[^`]*`", "", c)) or unread_numbers(c) for c in cells
        ):
            found.append(start)

    return found


def cmd_units_numbers(path: str, at: str | None) -> int:
    """Each number in a table after a `numbers=<id>` directive appears, as the same digits, in the
    output of that unit. The numbers of a body row are on one line of it. With `at`, that unit ran
    there."""
    _, page_id = lp.page_path(path)
    page = lp.load_rev(page_id)
    t = lp.latest_transcript(page_id)
    if page is None or t is None:
        return report([f"{page_id}: no page at HEAD or no transcript"], "units")

    units = {u["id"]: u for u in t["units"] if u.get("id") and not u["prereq"]}
    failures, count, row_count = [], 0, 0
    tables = numbered_tables(page.text)
    if not tables:
        failures.append(f"{page_id}: no table after a numbers= directive")

    for directive, label, rows in tables:
        if len(rows) < 2:
            failures.append(
                f"{page_id} line {directive}: numbers={label} is not followed by a table"
            )
            continue

        unit = units.get(label)
        if unit is None:
            failures.append(f"{page_id} line {directive}: no unit {label!r}")
            continue

        if unit["result"] != "PASS":
            failures.append(f"{page_id} line {directive}: unit {label} is {unit['result']}")

        if at is not None and unit.get("vm") != at:
            failures.append(
                f"{page_id} line {directive}: unit {label} ran on {unit.get('vm')}, not {at}"
            )

        output_lines = [set(NUMBER.findall(o)) for o in (unit.get("output") or "").splitlines()]
        printed = set().union(*output_lines)
        for position, (line, row) in enumerate(rows):
            row_count += 1
            values = []
            for header, cell in row:
                for word in unread_numbers(cell):
                    failures.append(
                        f"{page_id} line {line}: cannot read the number in {word!r} ({header}); "
                        "put a space before its unit, or write a name as inline code"
                    )

                for value in NUMBER.findall(cell.replace("`", "")):
                    count += 1
                    values.append(value)
                    if value not in printed:
                        failures.append(
                            f"{page_id} line {line}: {value} ({header}) is not in the output of {label}"
                        )

            if (
                position > 0
                and values
                and set(values) <= printed
                and not any(set(values) <= o for o in output_lines)
            ):
                failures.append(
                    f"{page_id} line {line}: the numbers of this row are not on one output line of {label}"
                )

    for line in unmarked_tables(page.text, {d for d, _, _ in tables}):
        failures.append(f"{page_id} line {line}: a table with numbers has no numbers= directive")

    return report(failures, f"units: {count} numbers in {row_count} rows come from their units")


def cmd_units(
    arg: str, required: list[str], page: str | None = None, loads: str | None = None
) -> int:
    """Each label names a passing unit. With a page, only that page's own units count, not the
    units of its prerequisites. With a file, each labeled unit has a Compose `up` that loads it."""
    found: dict[str, dict] = {}
    loads_files: dict[str, dict[str, str]] = {}
    pages = [e.page_id for e in entries(arg)]
    if page is not None:
        if page not in pages:
            return report([f"{page} is not in the {arg} page list"], "units")

        pages = [page]

    for page_id in pages:
        t = lp.latest_transcript(page_id)
        if not t:
            continue

        for unit in t["units"]:
            if unit.get("id") and not (page is not None and unit.get("prereq")):
                found[unit["id"]] = unit
                position = t["units"].index(unit)
                loads_files[unit["id"]] = {
                    k: v[1] for k, v in files_before(t["units"], position).items()
                }

    failures = []
    for label in required:
        unit = found.get(label)
        if unit is None:
            failures.append(f"unit {label}: in no transcript" + (f" of {page}" if page else ""))
        elif unit["result"] != "PASS":
            failures.append(f"unit {label}: {unit['result']}")
        elif loads is not None and not any(
            COMPOSE_UP.search(c) and clean_path(loads) in compose_loaded(c, loads_files[label])
            for c in succeeded(unit)
        ):
            failures.append(f"unit {label}: no Compose up that loads {loads}")

    return report(failures, f"units: {len(required)} labels pass")


class SidebarGroups(HTMLParser):
    """Collects, for each sidebar group label, the links inside that group's <details>."""

    def __init__(self) -> None:
        super().__init__()
        self.in_nav = 0
        self.open: list[list] = []  # [label or None, links] for each open <details>
        self.label_next = False
        self.groups: dict[str, set[str]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if tag == "nav" and "sidebar" in (a.get("class") or "").split():
            self.in_nav = 1
        elif not self.in_nav:
            return
        elif tag == "nav":
            self.in_nav += 1
        elif tag == "details":
            self.open.append([None, set()])
        elif tag == "span" and "large" in (a.get("class") or "").split() and self.open:
            self.label_next = True
        elif tag == "a" and a.get("href"):
            for group in self.open:
                group[1].add(a["href"])

    def handle_data(self, data: str) -> None:
        if self.label_next and self.open and self.open[-1][0] is None:
            self.open[-1][0] = data.strip()

        self.label_next = False

    def handle_endtag(self, tag: str) -> None:
        if not self.in_nav:
            return

        if tag == "nav":
            self.in_nav -= 1
        elif tag == "details" and self.open:
            label, links = self.open.pop()
            if label:
                self.groups.setdefault(label, set()).update(links)


def page_url(path: str) -> str:
    stem = path[:-4] if path.endswith(".mdx") else path
    stem = stem[: -len("index")] if stem.endswith("index") else stem + "/"

    return f"/handbook/zh-tw/{stem}"


def cmd_sidebar(arg: str, label: str) -> int:
    """Reads the built site: each page of the list is built, sits in the sidebar group `label`,
    and the home page links each overview page."""
    dist = lp.ROOT / "dist" / "zh-tw"
    pages = entries(arg)
    failures = []
    home = (
        (dist / "index.html").read_text(encoding="utf-8") if (dist / "index.html").is_file() else ""
    )
    if not home:
        failures.append("dist/zh-tw/index.html is missing: build the site first")

    sidebar = SidebarGroups()
    first = dist / page_url(pages[0].path).removeprefix("/handbook/zh-tw/") / "index.html"
    if first.is_file():
        sidebar.feed(first.read_text(encoding="utf-8"))
    else:
        failures.append(f"{first} is missing")

    links = sidebar.groups.get(label)
    if links is None:
        failures.append(f"no sidebar group {label!r} in {first}")
        links = set()

    for e in pages:
        url = page_url(e.path)
        built = dist / url.removeprefix("/handbook/zh-tw/") / "index.html"
        if not built.is_file():
            failures.append(f"{e.path}: {built} is missing")

        if url not in links:
            failures.append(f"{e.path}: {url} is not in the sidebar group {label!r}")

        if e.type == "overview" and f'href="{url}"' not in home:
            failures.append(f"{e.path}: the home page does not link {url}")

    return report(failures, f"sidebar: {len(pages)} pages are built and in the group {label!r}")


def cmd_scans(targets: list[str]) -> int:
    """Every file holds no credential pattern and has a ledger row for its current content."""
    failures = []
    files = []
    for name in targets:
        path = Path(name)
        files += [path] if path.is_file() else sorted(p for p in path.rglob("*") if p.is_file())

    for path in files:
        if path.resolve() == lp.LEDGER:
            continue

        found = labscan.findings(path.read_text(encoding="utf-8", errors="replace"))
        if found:
            failures.append(f"{path}: {', '.join(found)}")

        entry = labscan.ledger_entry(lp.LEDGER, path, lp.STATE)
        if entry is None:
            failures.append(f"{path}: no scan record for its current content")
        elif entry[0] != "clean" or entry[1] not in ("clean", "n/a"):
            failures.append(f"{path}: scan record {entry}")

    return report(failures, f"scans: {len(files)} files clean and recorded")


# ------------------------------------------------------------------------- status


def stage(e: Entry, rows: dict[str, list[dict]]) -> tuple[str, int, int]:
    runs = len(lp.transcripts(e.page_id))
    rounds = len(rows.get(e.path, []))
    if e.deferred:
        return "延後", runs, rounds

    file = lp.CONTENT / e.path
    if not file.exists():
        return "未開始", runs, rounds

    page = lp.parse_text(file.read_text(encoding="utf-8"), e.page_id, file)
    reviewed = any(
        r["body_hash"] == page.body_hash and all(v == "pass" for v in r["rules"].values())
        for r in rows.get(e.path, [])
    )
    if e.kind == "run":
        t = lp.latest_transcript(e.page_id)
        tested = bool(t and t["result"] == "PASS" and t["exec_hash"] == page.exec_hash)
        if not tested:
            return "草稿", runs, rounds

        return ("已審查" if reviewed else "已實測"), runs, rounds

    return ("已審查" if reviewed else "草稿"), runs, rounds


def cmd_status(arg: str) -> int:
    for code in codes(arg):
        rows = review_rows(code)
        print(f"== {code}")
        for e in entries(code):
            name, runs, rounds = stage(e, rows)
            print(f"{name}\truns={runs}\treviews={rounds}\t{e.method}\t{e.path}")

    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "command",
        choices=["plan", "pages", "reviews", "links", "units", "scans", "status", "sidebar"],
    )
    parser.add_argument("targets", nargs="*")
    for name, holds in PLAN_CONTENT.items():
        parser.add_argument(f"--{name}-dir", type=Path, metavar="DIR", help=holds)

    parser.add_argument("--expect")
    parser.add_argument("--max-deferred", type=int)
    parser.add_argument("--group", help="sidebar: the label of the sidebar group")
    parser.add_argument("--orphans", action="store_true")
    parser.add_argument("--require", default="", help="comma-separated unit labels")
    parser.add_argument("--each-file", help="file name glob of file units")
    parser.add_argument("--followed-by", help="regex that a later passing command unit matches")
    parser.add_argument(
        "--compose",
        action="store_true",
        help="with --each-file: the matching line loads the file as Compose does",
    )
    parser.add_argument("--check", help="with --each-file: each file unit has this check=")
    parser.add_argument("--each-check", help="also select the file units that have this check=")
    parser.add_argument(
        "--each-page",
        action="store_true",
        help="with --followed-by: each run page has a passing command that matches",
    )
    parser.add_argument(
        "--numbers-from-transcript",
        action="store_true",
        help="target is a page: each number of a table row is in its unit's output",
    )
    parser.add_argument("--at", help="with --numbers-from-transcript: the unit ran there")
    parser.add_argument(
        "--env-fact", help="name=value: each run page's latest transcript records it"
    )
    parser.add_argument(
        "--page",
        help="with --require: only this page's own units count; with --each-page: a glob of pages",
    )
    parser.add_argument(
        "--compose-loads", help="with --require: each unit has a Compose up that loads this file"
    )
    parser.add_argument("--workflows-have-check", action="store_true")
    parser.add_argument("--workflow-rules", action="store_true")
    args = parser.parse_args()
    for name in PLAN_CONTENT:
        if path := getattr(args, f"{name}_dir"):
            PLAN_DIRS[name] = path

    if args.command == "scans":
        return cmd_scans(args.targets)

    if len(args.targets) != 1:
        parser.error("give one plan code or all")

    target = args.targets[0]
    if args.command == "plan":
        return cmd_plan(target, args.expect, args.max_deferred, args.orphans)

    if args.command == "pages":
        return cmd_pages(target)

    if args.command == "sidebar":
        if not args.group:
            parser.error("sidebar needs --group")

        return cmd_sidebar(target, args.group)

    if args.command == "reviews":
        return cmd_reviews(target)

    if args.command == "links":
        return cmd_links_workflows(target) if args.workflow_rules else cmd_links(target)

    if args.command == "units":
        if args.workflows_have_check:
            return cmd_units_workflows(target)

        if args.env_fact:
            if "=" not in args.env_fact:
                parser.error("--env-fact takes name=value")

            return cmd_units_env_fact(target, args.env_fact)

        if args.numbers_from_transcript:
            return cmd_units_numbers(target, args.at)

        if args.each_page:
            if not args.followed_by:
                parser.error("--each-page goes with --followed-by")

            return cmd_units_each_page(target, args.followed_by, args.page)

        if args.each_file or args.each_check or args.followed_by:
            if not ((args.each_file or args.each_check) and args.followed_by):
                parser.error("--each-file or --each-check goes with --followed-by")

            return cmd_units_each_file(
                target, args.each_file, args.followed_by, args.compose, args.check, args.each_check
            )

        return cmd_units(
            target,
            [label for label in args.require.split(",") if label],
            args.page,
            args.compose_loads,
        )

    return cmd_status(target)


if __name__ == "__main__":
    sys.exit(main())
