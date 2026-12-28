#!/usr/bin/env python3
"""The part of hook=github that runs on the host. The hook's header describes the arguments.

The page and everything that comes from the VM are hostile data. A page selects a command, an API
call and a ref from the fixed tables below, and the hook refuses each other form of them. Git reads
bytes of the VM only after their header proves that they are a bundle with the one expected ref.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import urllib.parse
from contextlib import suppress
from pathlib import Path
from typing import Any, NoReturn

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import labscan

# The private scratch repo. No argument and no environment variable changes it.
REPO = "abnertu/ci-scratch"
OWNER, REPO_NAME = REPO.split("/")
API = "repos/{owner}/{repo}/"

# One path segment: also the name of a branch or tag, so a name has no slash here.
NAME = r"(?!.*\.\.)[A-Za-z0-9][A-Za-z0-9._-]*"
ID = r"[0-9]+"
# Every API call of the hook, as the method and one pattern for each segment below the repo.
CALLS = [
    ("GET", "actions", "runs"),
    ("POST", "actions", "runs", ID, "cancel"),
    ("GET", "actions", "runs", ID, "jobs"),
    ("GET", "actions", "jobs", ID, "logs"),
    ("GET", "actions", "runners"),
    ("DELETE", "actions", "runners", ID),
    ("POST", "actions", "runners", "registration-token"),
    ("GET", "git", "matching-refs", "heads|tags"),
    ("GET", "git", "matching-refs", "heads|tags", NAME),
    ("DELETE", "git", "refs", "heads|tags", NAME),
    ("GET", "releases"),
    ("DELETE", "releases", ID),
]

FIELDS = r"[A-Za-z]+(,[A-Za-z]+)*"
# Only a path into the answer: a name in brackets is a function, which can print the environment.
JQ = r"length|(\.([A-Za-z_][A-Za-z0-9_]*)?(\[[0-9]*\])?)+"
WORKFLOW = r"[A-Za-z0-9][A-Za-z0-9_-]*\.ya?ml"
# Every other command of a page: the pattern of its argument, and its options. An option with a
# pattern takes a value of that form, one with None takes no value.
COMMANDS: dict[tuple[str, ...], tuple[str | None, dict[str, str | None]]] = {
    ("release", "view"): (NAME, {"--json": FIELDS, "--jq": JQ}),
    ("run", "list"): (
        None,
        {"--branch": NAME, "--json": FIELDS, "--jq": JQ, "--limit": ID, "--workflow": WORKFLOW},
    ),
    ("run", "view"): (r"\{run\}", {"--log": None, "--log-failed": None}),
    ("run", "watch"): (r"\{run\}", {"--exit-status": None}),
    ("workflow", "run"): (WORKFLOW, {}),
}
ACTIONS = {
    "gh": {"cmd"},
    "push": {"ref"},
    "reset": {"dir"},
    "runner-token": set[str](),
    "run": {"event", "jobs", "none", "ref", "runs", "status", "trace", "wait", "workflow"},
}

# The bare repository in the VM that stands in for the page's remote.
REMOTE = "/srv/lab-github.git"
# A page's repository is a few files. The header of its bundle names one ref and no prerequisite.
VM_OUTPUT_LIMIT = 5_000_000
BUNDLE = r"# v2 git bundle\n([0-9a-f]{40}) (refs/(?:heads|tags)/%s)\n\nPACK"
RUN_TIMEOUT = 900
# GitHub starts a run within seconds of a push. This long without one means that none comes.
NO_RUN_SECONDS = 45

# Escape sequences: a string such as a title or a link up to its end, a CSI sequence, any other.
# Then every control character that is left, except the tab and the end of a line.
CONTROL = re.compile(
    r"\x1b[\]PX^_][^\x07\x1b\n]*(?:\x07|\x1b\\)?"
    r"|\x1b\[[0-?]*[ -/]*[@-~]"
    r"|\x1b[ -/]*[0-~]"
    r"|[\x00-\x08\x0b-\x1f\x7f-\x9f]"
)
STAMP = re.compile(r"^\ufeff?\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d+Z ?")


def refuse(reason: str) -> NoReturn:
    raise SystemExit(f"refused: {reason}")


def mask(text: str) -> str:
    text = labscan.mask(text)
    for value, shown in ((OWNER, "OWNER"), (REPO_NAME, "REPO")):
        text = re.sub(re.escape(value), shown, text, flags=re.I)

    return re.sub(r"\b\d{10,}\b", "RUN_ID", text)


def say(text: str) -> None:
    print(mask(text), flush=True)


# ------------------------------------------------------------------------- the host's gh and git


def environment() -> dict[str, str]:
    """Only what gh needs. `gh --jq` can print its environment, so no secret of the host is in it."""
    keep = ("HOME", "PATH", "XDG_CONFIG_HOME", "GH_CONFIG_DIR")
    env = {key: os.environ[key] for key in keep if key in os.environ}

    return env | {
        "GH_HOST": "github.com",
        "GH_REPO": REPO,
        "GH_PROMPT_DISABLED": "1",
        "GH_NO_UPDATE_NOTIFIER": "1",
        "GIT_ALLOW_PROTOCOL": "https",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "LC_ALL": "C.UTF-8",
    }


def host(*command: str, refusal: str = "") -> str:
    """The output of the command. A failure ends the hook, as a refusal when the VM caused it."""
    proc = subprocess.run(command, capture_output=True, text=True, env=environment())
    if proc.returncode and refusal:
        refuse(refusal)

    if proc.returncode:
        raise SystemExit(mask(f"{shlex.join(command)}: exit {proc.returncode}\n{proc.stderr}"))

    return proc.stdout


def api_command(method: str, *segments: str, **query: str) -> list[str]:
    """The arguments of gh for one API call. No other function writes them."""
    call = (method, *segments)
    if not any(len(known) == len(call) and all(map(re.fullmatch, known, call)) for known in CALLS):
        refuse(f"API call {method} {'/'.join(segments)} is not in the list")

    path = f"repos/{REPO}/{'/'.join(segments)}"
    if query:
        path += f"?{urllib.parse.urlencode(query)}"

    # gh stops at an escape sequence, and job logs hold them. The hook removes them itself.
    return ["api", "--allow-escape-sequences", "--method", method, path]


def api(method: str, *segments: str, **query: str) -> Any:
    answer = host("gh", *api_command(method, *segments, **query))

    return json.loads(answer) if answer.strip() else None


def api_pages(*segments: str) -> list[Any]:
    """The answers of all pages of a list."""
    command = api_command("GET", *segments, per_page="100")

    return json.loads(host("gh", *command, "--paginate", "--slurp"))


# ------------------------------------------------------------------------- arguments of the page


def arguments() -> dict[str, str]:
    prefix = "LAB_ARG_"
    given = {
        key[len(prefix) :].lower(): value
        for key, value in os.environ.items()
        if key.startswith(prefix)
    }
    given.pop("id", None)
    action = given.get("do", "")
    if action not in ACTIONS:
        refuse(f"do={action} is not one of {', '.join(ACTIONS)}")

    unknown = sorted(set(given) - ACTIONS[action] - {"do"})
    if unknown:
        refuse(f"do={action} takes no {', '.join(unknown)}")

    return given


def items(args: dict[str, str], key: str) -> list[str]:
    return [item for item in args.get(key, "").split("|") if item]


def plain(args: dict[str, str], key: str, pattern: str, default: str = "") -> str:
    value = args.get(key, default)
    if not re.fullmatch(pattern, value):
        refuse(f"{key}={value} is not a plain name")

    return value


def page_words(text: str) -> list[str]:
    """Split cmd= one time. Its first two words stand there without quotes."""
    if not re.fullmatch(r"[ -~]+", text):
        refuse("cmd= is not one line of ASCII text")

    try:
        words = shlex.split(text)
    except ValueError as error:
        refuse(f"{text}: {error}")

    if words[:2] != text.split()[:2]:
        refuse(f"gh {text}: a quote in the subcommand")

    return words


def host_command(words: list[str]) -> list[str]:
    """The arguments for the host's gh, or the end of the hook when a word is not in the tables."""
    if words[:1] == ["api"]:
        return host_api_command(words[1:])

    name = tuple(words[:2])
    if name not in COMMANDS:
        refuse(f"gh {shlex.join(words)}: the subcommand is not in the list")

    argument, options = COMMANDS[name]
    rest = words[2:]
    if argument is not None and not (rest and re.fullmatch(argument, rest.pop(0))):
        refuse(f"gh {shlex.join(words)}: the first argument is not {argument}")

    while rest:
        option = rest.pop(0)
        if option not in options:
            refuse(f"gh {shlex.join(words)}: {option} is not in the list")

        pattern = options[option]
        if pattern is not None and not (rest and re.fullmatch(pattern, rest.pop(0))):
            refuse(f"gh {shlex.join(words)}: the value of {option} is not allowed")

    if "{run}" not in words:
        return words

    newest = str(api("GET", "actions", "runs", per_page="1")["workflow_runs"][0]["id"])

    return [newest if word == "{run}" else word for word in words]


def host_api_command(words: list[str]) -> list[str]:
    match words:
        case [path]:
            output = list[str]()
        case [path, "--jq", program] if re.fullmatch(JQ, program):
            output = ["--jq", program]
        case _:
            refuse(f"gh api {shlex.join(words)}: only a path and a plain --jq are allowed")

    if not path.startswith(API):
        refuse(f"gh api: {path} is not below {API}")

    return [*api_command("GET", *path.removeprefix(API).split("/")), *output]


# ------------------------------------------------------------------------- actions


def in_vm(command: str, data: str = "") -> bytes:
    with subprocess.Popen(
        [os.environ["LAB_SH"], "ssh", os.environ["LAB_VM"], command],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as proc:
        assert proc.stdin and proc.stdout
        with suppress(BrokenPipeError), proc.stdin:
            proc.stdin.write(data.encode())

        output = proc.stdout.read(VM_OUTPUT_LIMIT + 1)
        if len(output) > VM_OUTPUT_LIMIT:
            proc.kill()
            refuse(f"the VM sent more than {VM_OUTPUT_LIMIT} bytes")

    if proc.returncode:
        raise SystemExit(f"in the VM: exit {proc.returncode}")

    return output


def gh_command(args: dict[str, str]) -> int:
    """Run the command on the host and store its answer for the `gh` of the VM."""
    words = page_words(args.get("cmd", ""))
    known = [word.replace("{run}", "RUN_ID") for word in words]
    code, output = store_answer(host_command(words), known)
    print(f"exit {code}\n{output}", end="")

    return 0


def store_answer(command: list[str], words: list[str]) -> tuple[int, str]:
    """Run gh on the host. The VM's `gh` gives the same answer to words."""
    proc = subprocess.run(["gh", *command], capture_output=True, text=True, env=environment())
    answer = {
        "words": words,
        "out": mask(CONTROL.sub("", proc.stdout)),
        "err": mask(CONTROL.sub("", proc.stderr)),
        "code": proc.returncode,
    }
    script = Path(__file__).with_name("gh-answer.py").read_text(encoding="utf-8")
    in_vm(f"sudo python3 -c {shlex.quote(script)}", json.dumps(answer))

    return proc.returncode, answer["out"] + answer["err"]


def push(args: dict[str, str]) -> int:
    name = plain(args, "ref", NAME)
    data = in_vm(f"sudo -u lab git -C {REMOTE} bundle create -q --version=2 - {name}")
    header = re.match((BUNDLE % re.escape(name)).encode(), data)
    if not header:
        refuse(f"the VM did not send a bundle with only the branch or tag {name}")

    commit, ref = (group.decode() for group in header.groups())
    with tempfile.TemporaryDirectory() as tmp:
        bundle, repository = f"{tmp}/bundle", f"{tmp}/repository"
        Path(bundle).write_bytes(data)
        host("git", "init", "--quiet", "--bare", "--template=", repository)
        git_bundle = ("git", "-C", repository, "bundle")
        refusal = "git cannot read the bundle of the VM"
        if host(*git_bundle, "list-heads", bundle, refusal=refusal) != f"{commit} {ref}\n":
            refuse("git reads another ref in the bundle than its header names")

        # unbundle only unpacks objects. `git fetch` could open another repository through a path.
        host(*git_bundle, "unbundle", bundle, refusal=refusal)
        send(repository, commit, ref)

    print(f"pushed {ref}")

    return 0


def send(repository: str, commit: str, ref: str) -> None:
    credential = ("-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential")
    host(
        *("git", "-C", repository, "-c", "core.hooksPath=/dev/null", *credential),
        *("push", "--quiet", "--force", f"https://github.com/{REPO}.git", f"{commit}:{ref}"),
    )


def empty_main() -> None:
    """Replace main with a commit without files. A workflow on main would stay active."""
    identity = ("-c", "user.name=lab", "-c", "user.email=lab@example.invalid")
    with tempfile.TemporaryDirectory() as repository:
        git = ("git", "-C", repository, *identity)
        host(*git, "init", "--quiet", "--bare", "--template=")
        tree = host(*git, "hash-object", "-t", "tree", "-w", "/dev/null").strip()
        commit = host(*git, "commit-tree", tree, "-m", "Remove the files of the last page").strip()
        send(repository, commit, "refs/heads/main")


def reset(args: dict[str, str]) -> int:
    directory = plain(args, "dir", rf"(/{NAME})+") if "dir" in args else None
    refs = [
        ref["ref"]
        for kind in ("heads", "tags")
        for page in api_pages("git", "matching-refs", kind)
        for ref in page
    ]
    # Before the first change: a name that the hook did not push is a reason to look at the repo.
    for ref in refs:
        if not re.fullmatch(rf"refs/(heads|tags)/{NAME}", ref):
            refuse(f"the repo has the ref {ref}, which this hook did not make")

    for run in api("GET", "actions", "runs", per_page="30")["workflow_runs"]:
        if run["status"] != "completed":
            api("POST", "actions", "runs", str(run["id"]), "cancel")

    empty_main()
    for runner in [
        runner for page in api_pages("actions", "runners") for runner in page["runners"]
    ]:
        api("DELETE", "actions", "runners", str(runner["id"]))

    for release in [release for page in api_pages("releases") for release in page]:
        api("DELETE", "releases", str(release["id"]))

    for ref in refs:
        if ref != "refs/heads/main":
            api("DELETE", "git", *ref.split("/"))

    if directory is None:
        print("the repo holds only main, without files")

        return 0

    in_vm(
        f"sudo rm -rf {REMOTE} && sudo install -d -m 755 -o lab {REMOTE} &&"
        f" sudo -u lab git init --quiet --bare {REMOTE} &&"
        f" sudo -u lab git -C {directory} remote add origin {REMOTE}"
    )
    # The version of gh for the verification line of the page.
    store_answer(["--version"], ["--version"])
    print(f"the repo holds only main, without files, and {directory} has the remote origin")

    return 0


def runner_token() -> int:
    """Store a new registration token, the repo's address and its name as secrets of the VM."""
    token = api("POST", "actions", "runners", "registration-token")["token"]
    values = {
        "registration-token": token,
        "repo-url": f"https://github.com/{REPO}",
        "repo-name": REPO,
    }
    for name, value in values.items():
        path = f"/var/lib/lab/secrets/{name}"
        in_vm(f"sudo sh -c 'umask 077; mkdir -p /var/lib/lab/secrets; cat >{path}'", value)

    print("stored registration-token, repo-url and repo-name")

    return 0


def log_lines(job: dict[str, Any]) -> list[str]:
    text = host("gh", *api_command("GET", "actions", "jobs", str(job["id"]), "logs"))

    return [CONTROL.sub("", STAMP.sub("", line)).rstrip() for line in text.split("\n")]


def find_run(query: dict[str, str], workflow: str | None, count: int) -> dict[str, Any] | None:
    """The newest run of the query, once `count` runs exist."""
    runs = api("GET", "actions", "runs", **query)["workflow_runs"]
    runs = [run for run in runs if not workflow or run["path"].endswith(f"/{workflow}")]

    return runs[0] if len(runs) >= count else None


def check_run(args: dict[str, str]) -> int:
    ref = plain(args, "ref", NAME)
    event = plain(args, "event", r"[a-z_]+", "push")
    commit = in_vm(f"sudo -u lab git -C {REMOTE} rev-parse {ref}^{{commit}}").decode().strip()
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        refuse("the VM did not send a commit ID")

    query = {"head_sha": commit, "event": event}
    workflow = args.get("workflow")
    until = "in_progress" if args.get("wait") == "started" else "completed"
    start = time.monotonic()
    while True:
        run = find_run(query, workflow, int(args.get("runs", "1")))
        waited = time.monotonic() - start
        if run and args.get("none") == "yes":
            print(f"GitHub started a run for {ref}")

            return 1

        if run and run["status"] in (until, "completed"):
            break

        if not run and waited > NO_RUN_SECONDS:
            print(f"no run for {ref} after {NO_RUN_SECONDS} s")

            return int(args.get("none") != "yes")

        if run and waited > RUN_TIMEOUT:
            # A run that nobody waits for would use up Actions minutes.
            api("POST", "actions", "runs", str(run["id"]), "cancel")
            print(f"the run is {run['status']} after {RUN_TIMEOUT} s; cancelled")

            return 1

        time.sleep(3)

    if until != "completed":
        say(f"run: {run['status']}")

        return int(run["status"] == "completed")

    jobs = api("GET", "actions", "runs", str(run["id"]), "jobs", per_page="100")["jobs"]
    say(f"run: {run['conclusion']}")
    failed = run["conclusion"] != args.get("status", "success")
    for job in jobs:
        say(f"job {job['name']}: {job['conclusion']} ({job['runner_name']})")

    found = {(job["name"], job["conclusion"]) for job in jobs}
    for wanted in items(args, "jobs"):
        name, _, conclusion = wanted.rpartition(":")
        if (name, conclusion) not in found:
            print(f"job missing: {wanted}")
            failed = True

    lines = [line for job in jobs if job["conclusion"] != "skipped" for line in log_lines(job)]
    for wanted in items(args, "trace"):
        if wanted not in [mask(line) for line in lines]:
            print(f"trace missing: {wanted}")
            failed = True

    if failed:
        say("\n".join(lines[-60:]))

    return int(failed)


def main() -> int:
    args = arguments()
    match args["do"]:
        case "gh":
            return gh_command(args)
        case "runner-token":
            return runner_token()
        case "push":
            return push(args)
        case "run":
            return check_run(args)
        case _:
            return reset(args)


if __name__ == "__main__":
    sys.exit(main())
