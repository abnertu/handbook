#!/usr/bin/env python3
"""Run a runnable handbook page in the lab, stamp its verification block, or list its units.

run-page.py --units <page>        print the execution units as JSON
run-page.py --hash <page>         print the execution hash and the body hash
run-page.py run <page> [--keep]   run the requires chain and the page, write a transcript
run-page.py run <page> --env P    run on lab profile P; the transcript env-P-<n>.json never stamps
run-page.py --stamp <page>        write the verification block from the newest transcript
run-page.py --check-only <page>   run only check= and parse= (no VM)
run-page.py --stale <tool>        list the pages whose last passing run used another version of
                                  the tool than the newest passing run
run-page.py guest-call <vm>       send one JSON request on stdin to the guest helper
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import fcntl
import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
import labpage as lp
import labscan

TOOL = lp.TOOL
LAB_SH = Path(os.environ.get("HANDBOOK_LAB_SH", TOOL / "lab.sh"))
BACKEND = os.environ.get("HANDBOOK_LAB_BACKEND", "vm")
# The tests of the memory limit read a fixture. A run with VMs always reads the real limit.
CGROUPS = Path(
    os.environ.get("HANDBOOK_LAB_CGROUPS", "/sys/fs/cgroup")
    if BACKEND == "local"
    else "/sys/fs/cgroup"
)
GUEST_DIR = "/var/tmp/lab-run"

# profile -> display name of the environment (the probe fills in the release)
PROFILE_ENV = {
    "plain": "debian",
    "gitlab": "debian",
    "gitlab-docker": "debian",
    "gitlab-tls": "debian",
    "parity-manual": "arch",
    "parity-runnerctl": "arch",
    "containers": "debian",
    "nix": "debian",
    "host": "arch",
}

# The host profile runs a page on the host, as the user, in a directory of its own.
VIRT = lp.STATE / "virt"
HOST_MEMORY_MAX = 8 * 1024**3
HOST_SSH_CONFIG = """Host *
  UserKnownHostsFile "{home}/.ssh/known_hosts"
  GlobalKnownHostsFile /dev/null
  IdentityAgent none
  IdentitiesOnly yes
  BatchMode yes
  ControlMaster no
  ControlPath none
  ForwardAgent no
  ConnectTimeout 10
"""

# profile -> facts about the environment that each transcript records: name -> (command, regex).
# A nix page must run with the build sandbox on, as on a reader's Linux machine.
PROFILE_FACTS = {"nix": {"sandbox": ("nix config show sandbox", r"^(true|false|relaxed)$")}}

# probe -> VM name prefix where it runs, when not the page's default VM
PROBE_VM = {"gitlab": "gitlab"}

# name -> (display name, command, regex for the version). A page names a tool of its work directory
# as ./<name>; its command then runs there with that path.
PROBES = {
    "actionlint": ("actionlint", "actionlint -version", r"^v?(\d+\.\d+\.\d+)"),
    "bash": ("Bash", "bash --version", r"version ([0-9.]+)"),
    "kernel": ("Linux", "uname -r", r"^(\d+\.\d+\.\d+)"),
    "util-linux": ("util-linux", "unshare --version", r"util-linux (\S+)"),
    "podman": ("Podman", "podman --version", r"version (\S+)"),
    "docker": ("Docker Engine", "sudo docker version --format '{{.Server.Version}}'", r"(\S+)"),
    "compose": ("Docker Compose", "docker compose version --short", r"v?(\S+)"),
    "podman-compose": (
        "podman-compose",
        "podman-compose --version",
        r"podman-compose version (\S+)",
    ),
    # hook=github stores the answer of the host's gh in the VM.
    "gh": ("GitHub CLI", "gh --version", r"gh version (\S+)"),
    "gitlab-runner": ("GitLab Runner", "gitlab-runner --version", r"Version:\s+(\S+)"),
    "nix": ("Nix", "nix --version", r"(\d+\.\d+\.\d+)"),
    "qemu": ("QEMU", "qemu-system-x86_64 --version", r"version (\S+)"),
    "libvirt": ("libvirt", "virsh --version", r"(\S+)"),
    "kind": ("kind", "kind version", r"kind v(\S+)"),
    "helm": ("Helm", "helm version --short", r"v(\d+\.\d+\.\d+)"),
    "kubernetes": (
        "Kubernetes",
        "kubectl get nodes --output 'jsonpath={.items[0].status.nodeInfo.kubeletVersion}'",
        r"v(\S+)",
    ),
    "gitlab": (
        "GitLab",
        "sudo podman exec gitlab cat /opt/gitlab/embedded/service/gitlab-rails/VERSION",
        r"(\d+\.\d+\.\d+)",
    ),
}


class RunError(Exception):
    pass


# --------------------------------------------------------------------- backends


class Backend:
    """Sends guest requests to a lab VM over SSH, or to a local guest for tool tests."""

    def __init__(self) -> None:
        self.local = BACKEND == "local"
        self.tmp: Path | None = None
        self.host: Path | None = None  # the page's directory in the host profile
        self.page = ""
        self.host_before: dict[str, str] = {}
        self.lab_used = False

    def up(self, profile: str) -> list[str]:
        if profile == "host":
            return self.host_up()

        if self.local:
            # /tmp can be a tmpfs, and atime tracking needs a disk.
            self.tmp = Path(tempfile.mkdtemp(prefix="lab-local-", dir="/var/tmp"))
            return ["local"]

        self.lab_up(profile)
        vms = lab(["vms", profile]).split()
        for vm in vms:
            for name in ("labscan.py", "guest.py"):
                run_lab(
                    [
                        "ssh",
                        vm,
                        f"sudo mkdir -p -m 711 {GUEST_DIR} && sudo tee {GUEST_DIR}/{name} >/dev/null",
                    ],
                    (TOOL / name).read_bytes(),
                )

        return vms

    def lab_up(self, profile: str) -> None:
        # From here on, down() also stops the VMs of an `up` that failed.
        self.lab_used = True
        lab(["down"])
        lab(["up", profile])

    def host_up(self) -> list[str]:
        """Prepares the page's directory: an empty home, ssh and scp that read only the
        directory's ssh_config, and the cache VM for the guests' downloads. The run must sit in
        a memory-limited scope, because QEMU runs on the host."""
        limit = scope_memory_max()
        if limit is None or limit > HOST_MEMORY_MAX:
            raise RunError(
                "the host profile runs only in a scope with MemoryMax of 8G or less: "
                "systemd-run --user --scope -p MemoryMax=8G ..."
            )

        if not self.local:
            self.lab_up("host")

        base = VIRT / self.page.replace("/", "__")
        if base.parent != VIRT:
            raise RunError(f"unexpected page directory {base}")

        shutil.rmtree(base, ignore_errors=True)
        home = base / "home"
        for sub in ("home/.ssh", "bin", "tmp", "secrets"):
            (base / sub).mkdir(parents=True, exist_ok=True)

        (home / ".ssh").chmod(0o700)
        (base / "ssh_config").write_text(HOST_SSH_CONFIG.format(home=home))
        for tool in ("ssh", "scp"):
            wrapper = base / "bin" / tool
            config = shlex.quote(str(base / "ssh_config"))
            wrapper.write_text(f'#!/bin/sh\nexec /usr/bin/{tool} -F {config} "$@"\n')
            wrapper.chmod(0o755)

        refuse = base / "bin" / "sudo"
        refuse.write_text(
            '#!/bin/sh\necho "sudo is not available in the host profile" >&2\nexit 126\n'
        )
        refuse.chmod(0o755)
        self.host = base
        self.host_before = host_footprint()

        return ["host"]

    def host_check(self) -> list[str]:
        """Failures for what a host page left behind: QEMU processes of its directory, which are
        stopped, and changes to the user's known_hosts or user units."""
        if not self.host:
            return []

        failures = []
        left = qemu_processes(self.host)
        if left:
            failures.append(f"the page left {len(left)} QEMU process(es) running: {sorted(left)}")
            stop_processes(left)

        after = host_footprint()
        for key, value in self.host_before.items():
            if after.get(key) != value:
                failures.append(f"the page changed {key}")

        return failures

    def down(self) -> None:
        if self.host:
            stop_processes(qemu_processes(self.host))
        elif self.tmp:
            shutil.rmtree(self.tmp, ignore_errors=True)

        if self.lab_used:
            lab(["down"])

    def env(self) -> dict:
        env = {**os.environ, "HANDBOOK_LAB_DIR": str(lp.STATE)}
        if self.host:
            env.update(
                LAB_GUEST_LOCAL="1",
                LAB_GUEST_HOST="1",
                LAB_GUEST_BASE=str(self.host),
                LAB_GUEST_SECRETS=str(self.host / "secrets"),
            )
            return env

        if self.local and self.tmp:
            env.update(
                LAB_GUEST_LOCAL="1",
                LAB_GUEST_BASE=str(self.tmp / "run"),
                LAB_GUEST_SECRETS=str(self.tmp / "secrets"),
            )

        return env

    def call(self, vm: str, request: dict, timeout: float = 7200) -> dict:
        data = json.dumps(request).encode()
        if self.local or self.host:
            argv = [sys.executable, str(TOOL / "guest.py")]
        else:
            argv = [str(LAB_SH), "ssh", vm, f"sudo python3 {GUEST_DIR}/guest.py"]

        proc = subprocess.run(
            argv, input=data, capture_output=True, timeout=timeout, env=self.env()
        )
        if proc.returncode != 0:
            raise RunError(
                f"guest call failed on {vm}: {labscan.mask(proc.stderr.decode(errors='replace'))[-400:]}"
            )

        reply = json.loads(proc.stdout)
        if "error" in reply:
            raise RunError(f"guest error on {vm}: {reply['error']}")

        return reply


def scope_memory_max() -> int | None:
    """MemoryMax of the cgroup that this process runs in, or None without a limit."""
    try:
        line = Path("/proc/self/cgroup").read_text().strip().splitlines()[0]
        value = (CGROUPS / line.split("::", 1)[1].lstrip("/") / "memory.max").read_text().strip()
    except (OSError, IndexError):
        return None

    return None if value == "max" else int(value)


def host_distribution() -> str:
    try:
        return platform.freedesktop_os_release()["NAME"]
    except OSError as error:
        raise RunError(
            "the verification line needs the name of the distribution, and this host has no "
            f"/etc/os-release or /usr/lib/os-release: {error}"
        ) from error


def qemu_processes(base: Path) -> dict[int, str]:
    """QEMU processes that a page started: the command line names the page's directory, or the
    process inherited the page's HOME. A page can start QEMU with relative paths, and
    -daemonize moves its working directory to /, so the command line alone can miss it."""
    found = {}
    home = f"HOME={base}/".encode()
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue

        try:
            argv = (proc / "cmdline").read_bytes().split(b"\0")
            environ = (proc / "environ").read_bytes().split(b"\0")
        except OSError:
            continue

        if not argv or not Path(argv[0].decode(errors="replace")).name.startswith("qemu-system"):
            continue

        if any(str(base).encode() in arg for arg in argv) or any(
            v.startswith(home) for v in environ
        ):
            found[int(proc.name)] = argv[0].decode(errors="replace")

    return found


def stop_processes(processes: dict[int, str]) -> None:
    for pid in processes:
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, 15)

    deadline = time.time() + 10
    while time.time() < deadline and any(Path(f"/proc/{pid}").exists() for pid in processes):
        time.sleep(0.2)

    for pid in processes:
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, 9)


def host_footprint() -> dict[str, str]:
    """Hashes of the user's files that a host page must not change. Only hashes are kept."""
    home = Path(os.path.expanduser("~"))
    out = {}
    for rel in (".ssh/known_hosts", ".ssh/config"):
        path = home / rel
        out[f"~/{rel}"] = (
            hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "absent"
        )

    units = home / ".config/systemd/user"
    names = sorted(str(p.relative_to(units)) for p in units.rglob("*")) if units.is_dir() else []
    out["~/.config/systemd/user"] = hashlib.sha256("\n".join(names).encode()).hexdigest()

    return out


def run_lab(args: list[str], data: bytes | None = None) -> str:
    env = {**os.environ, "HANDBOOK_LAB_DIR": str(lp.STATE)}
    proc = subprocess.run([str(LAB_SH), *args], input=data, capture_output=True, env=env)
    if proc.returncode != 0:
        raise RunError(
            f"lab.sh {' '.join(args[:2])} failed: {proc.stderr.decode(errors='replace')[-600:]}"
        )

    return proc.stdout.decode()


def lab(args: list[str]) -> str:
    return run_lab(args)


# ------------------------------------------------------------------- unit logic


def split_commands(text: str) -> list[str]:
    try:
        return lp.split_commands(text)
    except ValueError as error:
        raise RunError(str(error)) from error


ANSI_SGR = re.compile(r"\x1b\[[0-9;]*m")


def normalize(line: str) -> str:
    """A line as a terminal shows it: without color codes, with runs of blanks as one space."""
    return " ".join(ANSI_SGR.sub("", line).split())


def line_matches(want: str, line: str) -> bool:
    """An expected line matches a whole output line; `…` stands for omitted text."""
    target = normalize(want)
    if "…" not in target:
        return target == line

    pattern = ".*".join(re.escape(part) for part in target.split("…"))

    return re.fullmatch(pattern, line) is not None


def expect_ok(expect: list[str], output: str) -> tuple[bool, str]:
    lines = [normalize(line) for line in output.splitlines()]
    at = 0
    for want in expect:
        while at < len(lines) and not line_matches(want, lines[at]):
            at += 1

        if at >= len(lines):
            return False, f"expected line not found in order: {want!r}"

        at += 1

    return True, ""


def exit_ok(rcs: list[int], count: int, wanted) -> bool:
    if len(rcs) != count or count == 0:
        return False

    if any(rc != 0 for rc in rcs[:-1]):
        return False

    last = rcs[-1]
    if wanted is None:
        return last == 0

    if wanted == "nonzero":
        return last != 0

    return last == int(wanted)


def contiguous(fragment: str, content: str) -> bool:
    want = [line.rstrip() for line in fragment.strip("\n").split("\n")]
    have = [line.rstrip() for line in content.split("\n")]
    n = len(want)

    return any(have[i : i + n] == want for i in range(len(have) - n + 1))


def nix_parse(text: str, mode: str | None, free: str | None = None) -> tuple[bool, str]:
    """The same wrapper as the repository's scripts/nix.mjs: free= names become function arguments."""
    wrapped = {
        None: text,
        "expr": text,
        "attrs": "{\n" + text + "\n}",
        "let": "let\n" + text + "\nin null",
    }[mode]
    if free:
        wrapped = "{ " + ", ".join(free.split(",")) + " }:\n" + wrapped

    with tempfile.NamedTemporaryFile("w", suffix=".nix", delete=False) as handle:
        handle.write(wrapped)
        name = handle.name

    try:
        proc = subprocess.run(["nix-instantiate", "--parse", name], capture_output=True, text=True)
    finally:
        os.unlink(name)

    return proc.returncode == 0, proc.stderr.strip()[-400:]


def run_checker(
    checker: str, content: str, filename: str, siblings: dict[str, str] | None = None
) -> tuple[bool, str]:
    """Checks one file block. Relative file blocks written earlier on the page are laid out
    beside it, so a compose file can include another file of the same page."""
    if checker == "nix-parse":
        return nix_parse(content, None)

    with tempfile.TemporaryDirectory() as tmp:
        for rel, text in (siblings or {}).items():
            other = Path(tmp) / rel
            other.parent.mkdir(parents=True, exist_ok=True)
            other.write_text(text)

        rel_name = filename if is_relative(filename) else Path(filename).name
        path = Path(tmp) / rel_name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        if checker == "actionlint":
            argv = [
                "nix",
                "shell",
                "nixpkgs#actionlint",
                "-c",
                "actionlint",
                "-no-color",
                str(path),
            ]
        elif checker == "compose-config":
            argv = [
                "nix",
                "shell",
                "nixpkgs#docker-compose",
                "-c",
                "docker-compose",
                "-f",
                str(path),
                "config",
                "--quiet",
                "--no-interpolate",
                "--no-path-resolution",
            ]
        else:
            return False, f"checker {checker} is not available in this lab"

        proc = subprocess.run(argv, capture_output=True, text=True, cwd=tmp)

        return proc.returncode == 0, (proc.stdout + proc.stderr).strip()[-600:]


def is_relative(name: str) -> bool:
    return not name.startswith(("/", "~")) and ".." not in Path(name).parts


def check_only(page: lp.Page) -> tuple[list[str], int]:
    """Runs the check= and parse= of a page. Returns the failures and the count of nix blocks
    that parsed."""
    failures = []
    parsed = 0
    siblings: dict[str, str] = {}
    for unit in page.units:
        d = unit.directives
        if "check" in d:
            ok, message = run_checker(
                d["check"], unit.text, d.get("file", unit.title or "file"), dict(siblings)
            )
            if not ok:
                failures.append(f"line {unit.line}: {d['check']} failed: {message}")
            elif d["check"] == "nix-parse" and unit.lang == "nix":
                parsed += 1

        if "file" in d and is_relative(d["file"]):
            siblings[d["file"]] = unit.text

        if "parse" in d:
            ok, message = nix_parse(unit.text, d["parse"], d.get("free"))
            if not ok:
                failures.append(f"line {unit.line}: nix parse ({d['parse']}) failed: {message}")
            elif unit.lang == "nix":
                parsed += 1

    return failures, parsed


# ------------------------------------------------------------------------ runner


class Runner:
    def __init__(self, backend: Backend, vms: list[str], profile: str):
        self.backend = backend
        self.vms = vms
        self.default_vm = vms[0]
        self.profile = profile
        self.distro = PROFILE_ENV.get(profile, "debian")
        self.files: dict[str, dict] = {}
        # Text of each passing command, in run order. A file that a command replaced counts as
        # used only when a later passing command names it.
        self.passed: list[str] = []
        self.page_texts: dict[str, dict[str, str]] = {}
        self.hooks: list[str] = []
        self.web_ui = False
        self.failures: list[str] = []
        self.env = ""
        self.versions: list[list[str]] | None = None
        self.facts: dict[str, str] = {}

    def location(self, unit: lp.Unit) -> tuple[str, str | None]:
        at = str(unit.directives.get("at", ""))
        if at.startswith("guest:"):
            vm = at.split(":", 1)[1]
            if vm not in self.vms and not self.backend.local:
                raise RunError(f"line {unit.line}: VM {vm} is not in profile {self.profile}")

            return (vm if not self.backend.local else "local"), None

        if at.startswith("container:"):
            return self.default_vm, at.split(":", 1)[1]

        return self.default_vm, None

    def watch_files(self) -> None:
        pending = {k: v for k, v in self.files.items() if v["state"] == "unread"}
        by_vm: dict[str, dict] = {}
        for key, item in pending.items():
            by_vm.setdefault(item["vm"], {})[key] = item

        for vm, items in by_vm.items():
            reply = self.backend.call(vm, {"op": "stat", "files": items})
            for key, state in reply["files"].items():
                if state == "read":
                    self.files[key]["state"] = "read"
                elif state == "replaced":
                    # Only the commands after the one that replaced the file can name it.
                    self.files[key].update(state="replaced", after=len(self.passed))
                elif state == "gone":
                    self.files[key]["state"] = "deleted-unread"

    def run_unit(self, page: lp.Page, index: int, unit: lp.Unit, prereq: bool) -> dict:
        d = unit.directives
        rec = {
            "page": page.page_id,
            "index": index,
            "line": unit.line,
            "kind": unit.kind,
            "id": d.get("id", ""),
            "directives": d,
            "text": unit.text,
            "expect": unit.expect,
            "prereq": prereq,
        }
        if "skip" in d:
            rec.update(result="SKIP", reason=d["skip"])
            return rec

        if d.get("distro", self.distro) != self.distro:
            rec.update(result="SKIP", reason="other-distro")
            return rec

        started = time.time()
        if unit.kind == "hook":
            rec.update(self.run_hook(page, unit))
        elif unit.kind == "snippet":
            if "parse" in d:
                ok, message = nix_parse(unit.text, d["parse"], d.get("free"))
                rec.update(result="PASS" if ok else "FAIL", detail=message if not ok else "parsed")
            else:
                rec.update(result="NONE")
        else:
            vm, container = self.location(unit)
            user = d.get("as", "lab")
            rec.update(vm=vm, container=container, user=user)
            if unit.kind == "command":
                rec.update(self.run_command(vm, container, user, unit, page, index))
            elif unit.kind == "file":
                rec.update(self.write_file(vm, container, user, unit, page, index))
            elif unit.kind == "show":
                reply = self.backend.call(
                    vm, {"op": "read", "user": user, "container": container, "path": d["show"]}
                )
                if not reply.get("ok"):
                    rec.update(
                        result="FAIL", detail=f"cannot read {d['show']}: {reply.get('error', '')}"
                    )
                elif contiguous(unit.text, reply["content"]):
                    rec.update(result="PASS", detail=f"excerpt of {d['show']}")
                else:
                    rec.update(
                        result="FAIL", detail=f"block is not a contiguous part of {d['show']}"
                    )

        rec["seconds"] = round(time.time() - started, 1)
        if unit.kind == "command" and rec.get("result") == "PASS":
            self.passed.append(unit.text)

        if self.files:
            self.watch_files()

        return rec

    def run_command(self, vm, container, user, unit, page, index) -> dict:
        commands = split_commands(lp.replaced_text(unit))
        request = {
            "op": "command",
            "unit": f"{index:03d}",
            "user": user,
            "container": container,
            "commands": commands,
            "timeout": 2400,
        }
        if "stdin" in unit.directives:
            request["stdin"] = unit.directives["stdin"][1:]

        reply = self.backend.call(vm, request)
        rcs, output = reply["rcs"], reply["output"]
        result = {"rcs": rcs, "commands": len(commands), "output": output}
        if reply.get("timed_out"):
            return {**result, "result": "FAIL", "detail": "timed out"}

        if not exit_ok(rcs, len(commands), unit.directives.get("exit")):
            return {
                **result,
                "result": "FAIL",
                "detail": f"exit codes {rcs}, wanted exit={unit.directives.get('exit', 0)}",
            }

        if unit.expect:
            ok, message = expect_ok([lp.replaced(unit, line) for line in unit.expect], output)
            if not ok:
                return {**result, "result": "FAIL", "detail": message}

        return {**result, "result": "PASS"}

    def write_file(self, vm, container, user, unit, page, index) -> dict:
        d = unit.directives
        reply = self.backend.call(
            vm,
            {
                "op": "file",
                "user": user,
                "container": container,
                "path": d["file"],
                "mode": d.get("mode"),
                "content": lp.replaced_text(unit),
            },
        )
        if not reply.get("ok"):
            return {
                "result": "FAIL",
                "detail": f"cannot write {d['file']}: {reply.get('error', '')}",
            }

        siblings = self.page_texts.setdefault(page.page_id, {})
        if "check" in d:
            ok, message = run_checker(d["check"], lp.replaced_text(unit), d["file"], dict(siblings))
            if not ok:
                return {"result": "FAIL", "detail": f"{d['check']}: {message}"}

        if is_relative(d["file"]):
            siblings[d["file"]] = lp.replaced_text(unit)

        key = f"{vm}|{container or ''}|{reply['path']}"
        earlier = self.files.get(key)
        if earlier and not self.used(earlier):
            return {
                "result": "FAIL",
                "detail": f"the version of {reply['path']} written at line "
                f"{earlier['line']} was never read",
            }

        self.files[key] = {
            "vm": vm,
            "container": container,
            "user": user,
            "path": reply["path"],
            "ino": reply["ino"],
            "mtime": reply["mtime"],
            "page": page.page_id,
            "line": unit.line,
            "checked": "check" in d,
            "state": "unread",
            "after": len(self.passed),
        }

        return {"result": "PASS", "detail": f"wrote {reply['path']}"}

    def used(self, item: dict) -> bool:
        """Whether a written file was used: a check ran on it, a command read it, or a command
        replaced it and a later passing command names it."""
        if item["checked"] or item["state"] == "read":
            return True

        name = PurePosixPath(item["path"]).name

        return item["state"] == "replaced" and any(
            name in text for text in self.passed[item["after"] :]
        )

    def run_hook(self, page: lp.Page, unit: lp.Unit) -> dict:
        name = unit.directives["hook"]
        script = TOOL / "hooks" / name
        if not script.is_file():
            return {"result": "FAIL", "detail": f"hook {name} not found"}

        if "# web-ui" in script.read_text(errors="replace"):
            self.web_ui = True

        self.hooks.append(name)
        env = self.backend.env()
        env.update(
            LAB_SH=str(LAB_SH),
            LAB_VM=self.default_vm,
            LAB_PROFILE=self.profile,
            LAB_PAGE=page.page_id,
            LAB_RUN_PAGE=str(TOOL / "run-page.py"),
        )
        for key, value in unit.directives.items():
            if key != "hook":
                env[f"LAB_ARG_{key.upper().replace('-', '_')}"] = str(value)

        proc = subprocess.run([str(script)], capture_output=True, text=True, env=env, timeout=3600)
        output = labscan.mask(proc.stdout + proc.stderr)[-4000:]

        return {
            "result": "PASS" if proc.returncode == 0 else "FAIL",
            "rcs": [proc.returncode],
            "output": output,
            "detail": f"hook {name}",
        }

    def run_page(self, page: lp.Page, prereq: bool) -> list[dict]:
        records = []
        for index, unit in enumerate(page.units):
            if prereq and unit.cleanup:
                continue

            # The cleanup can remove the tools, so their versions are read before it.
            if unit.cleanup and self.versions is None:
                self.record_versions(page)

            rec = self.run_unit(page, index, unit, prereq)
            records.append(rec)
            mark = rec["result"]
            print(
                f"  {page.page_id}#{index:03d} line {unit.line} {unit.kind:7} {mark}"
                f"{' (' + rec.get('detail', '') + ')' if mark == 'FAIL' else ''}",
                file=sys.stderr,
            )
            if mark == "FAIL":
                self.failures.append(f"{page.page_id} line {unit.line}: {rec.get('detail', '')}")
                break

        if not prereq and self.versions is None and not self.failures:
            self.record_versions(page)

        return records

    def record_versions(self, page: lp.Page) -> None:
        self.versions = []
        try:
            self.env, self.versions = self.probe(list(page.lab.get("versions") or []))
            self.facts = self.probe_facts()
        except RunError as error:
            self.failures.append(str(error))

    def probe(self, names: list[str]) -> tuple[str, list[list[str]]]:
        env = "local"
        if self.backend.host:
            env = f"{host_distribution()} 主機"
        elif not self.backend.local:
            if self.distro == "debian":
                reply = self.backend.call(
                    self.default_vm, {"op": "probe", "command": "cat /etc/debian_version"}
                )
                env = f"Debian {reply['output'].strip()} VM"
            else:
                env = "Arch Linux VM"

        versions = []
        for name in names:
            in_work_dir = name.startswith("./")
            tool = name.removeprefix("./")
            if tool not in PROBES:
                raise RunError(f"unknown version probe {name}; known: {', '.join(sorted(PROBES))}")

            label, command, pattern = PROBES[tool]
            vm = self.default_vm
            if name in PROBE_VM and not self.backend.local:
                vm = next((v for v in self.vms if v.startswith(PROBE_VM[name])), "")
                if not vm:
                    raise RunError(
                        f"probe {name} needs a {PROBE_VM[name]} VM in profile {self.profile}"
                    )

            request: dict[str, object] = {"op": "probe", "command": command}
            if in_work_dir:
                request.update(command=f"./{command}", in_work_dir=True)

            reply = self.backend.call(vm, request)
            match = re.search(pattern, reply["output"], re.M)
            if reply["rc"] != 0 or not match:
                raise RunError(f"probe {name} failed: {reply['output'][-200:]}")

            versions.append([label, match.group(1)])

        return env, versions

    def probe_facts(self) -> dict[str, str]:
        facts = {}
        for name, (command, pattern) in PROFILE_FACTS.get(self.profile, {}).items():
            reply = self.backend.call(self.default_vm, {"op": "probe", "command": command})
            match = re.search(pattern, reply["output"].strip(), re.M)
            if reply["rc"] != 0 or not match:
                raise RunError(f"fact {name} failed: {reply['output'][-200:]}")

            facts[name] = match.group(1)

        return facts


def stamp_text(transcript: dict) -> str:
    parts = [transcript["env"]] + [
        f"{label} {version}" for label, version in transcript["versions"]
    ]
    parts.append(transcript["date"])
    text = "實機執行: " + "，".join(parts)
    if transcript["web_ui"]:
        text += "，網頁介面步驟以 API 執行"

    if "github" in transcript["hooks"]:
        text += "，gh 與推送到 GitHub 的步驟在 lab 主機執行"

    if transcript.get("replaced"):
        text += f"，取代 {transcript['replaced']} 個讀者自訂值"

    if transcript["skipped"]:
        text += f"，略過 {transcript['skipped']} 個區塊"

    return text


def cmd_run(arg: str, keep: bool, env_profile: str | None = None) -> int:
    page = lp.load(arg)
    if not page.lab:
        print(f"{page.page_id}: no lab frontmatter", file=sys.stderr)
        return 2

    chain = lp.requires_chain(page)
    for p in [*chain, page]:
        if p.problems:
            print(f"{p.page_id}: " + "\n  ".join(p.problems), file=sys.stderr)
            return 2

        if p.lab.get("env") != page.lab["env"]:
            print(
                f"{p.page_id}: env {p.lab.get('env')} differs from {page.lab['env']}",
                file=sys.stderr,
            )
            return 2

    # The pages with hook=github share one repository. The lock ends with this process.
    if any(unit.directives.get("hook") == "github" for p in [*chain, page] for unit in p.units):
        lp.STATE.mkdir(parents=True, exist_ok=True)
        lock = (lp.STATE / "github.lock").open("w")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("another run uses the scratch repository of hook=github", file=sys.stderr)

            return 2

    # --env runs the page on another profile. Its transcript is kept apart from the page's own
    # runs, so no verdict and no stamp ever uses it.
    profile = env_profile or page.lab["env"]
    backend = Backend()
    backend.page = page.page_id
    started = datetime.datetime.now().astimezone()
    print(
        f"run {page.page_id} on {profile} (requires: {[p.page_id for p in chain]})", file=sys.stderr
    )
    print("start the lab; the first run also downloads and builds its images", file=sys.stderr)
    try:
        vms = backend.up(profile)
        runner = Runner(backend, vms, profile)
        records: list[dict] = []
        for p in chain:
            records += runner.run_page(p, prereq=True)
            if runner.failures:
                runner.failures.insert(0, f"prerequisite {p.page_id} failed")
                break

        if not runner.failures:
            records += runner.run_page(page, prereq=False)

        if not runner.failures:
            for item in runner.files.values():
                if not runner.used(item):
                    runner.failures.append(
                        f"{item['page']} line {item['line']}: file {item['path']} "
                        f"was never read ({item['state']})"
                    )

        commands = [r for r in records if not r["prereq"] and r["kind"] == "command"]
        skipped = [r for r in commands if r["result"] == "SKIP"]
        if commands and len(skipped) / len(commands) > 0.3:
            runner.failures.append(
                f"{len(skipped)} of {len(commands)} command blocks skipped, over 30%"
            )

        runner.failures += backend.host_check()
        transcript = {
            "page": page.page_id,
            "exec_hash": page.exec_hash,
            "prereqs": [{"page": p.page_id, "exec_hash": p.exec_hash} for p in chain],
            "profile": profile,
            "env_override": bool(env_profile),
            "backend": "local" if backend.local else "vm",
            "env": runner.env,
            "versions": runner.versions or [],
            "facts": runner.facts,
            "date": started.date().isoformat(),
            "hooks": runner.hooks,
            "web_ui": runner.web_ui,
            "skipped": sum(1 for r in records if not r["prereq"] and r["result"] == "SKIP"),
            "replaced": sum(
                len(str(r["directives"]["replace"]).split()) // 2
                for r in records
                if not r["prereq"] and "replace" in r["directives"] and r["result"] != "SKIP"
            ),
            "units": records,
            "files": [
                {
                    k: v
                    for k, v in item.items()
                    if k in ("path", "page", "line", "state", "checked", "vm", "container")
                }
                | {"used": runner.used(item)}
                for item in runner.files.values()
            ],
            "failures": runner.failures,
            "result": "FAIL" if runner.failures else "PASS",
            "started": started.isoformat(timespec="seconds"),
            "finished": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        transcript["stamp"] = (
            stamp_text(transcript) if transcript["result"] == "PASS" and not env_profile else ""
        )
        text = json.dumps(transcript, ensure_ascii=False, indent=1)
        found = labscan.findings(text)
        values = sorted(
            {
                name
                for vm in runner.vms
                for name in backend.call(vm, {"op": "scan", "text": text})["found"]
            }
        )
        if found or values:
            print(
                f"credential scan failed ({found + values}); transcript not written",
                file=sys.stderr,
            )
            return 3

        out_dir = lp.transcript_dir(page.page_id)
        out_dir.mkdir(parents=True, exist_ok=True)
        if env_profile:
            number = lp.next_number(lp.env_transcripts(page.page_id, profile))
            path = out_dir / f"env-{profile}-{number}.json"
        else:
            number = lp.next_number(lp.transcripts(page.page_id))
            path = out_dir / f"{number}.json"

        path.write_text(text + "\n", encoding="utf-8")
        labscan.record(lp.LEDGER, path, lp.STATE, "clean")
    finally:
        if not keep:
            backend.down()

    print(
        f"{transcript['result']}: {page.page_id} run {number} -> {path}",
        file=sys.stderr,
    )
    for failure in runner.failures:
        print(f"  {failure}", file=sys.stderr)

    return 0 if transcript["result"] == "PASS" else 1


def cmd_stamp(arg: str) -> int:
    page = lp.load(arg)
    transcript = lp.latest_transcript(page.page_id)
    if not transcript or transcript["result"] != "PASS":
        print(f"{page.page_id}: no passing transcript", file=sys.stderr)
        return 1

    if transcript["exec_hash"] != page.exec_hash:
        print(
            f"{page.page_id}: the code blocks changed since the newest run; run it again",
            file=sys.stderr,
        )
        return 1

    page.path.write_text(lp.insert_verify(page.text, transcript["stamp"]), encoding="utf-8")
    print(transcript["stamp"])

    return 0


def last_pass(page_id: str) -> dict | None:
    for path in reversed(lp.transcripts(page_id)):
        transcript = json.loads(path.read_text(encoding="utf-8"))
        if transcript["result"] == "PASS":
            return transcript

    return None


def cmd_stale(tool: str) -> int:
    name = tool.removeprefix("./")
    if name not in PROBES:
        raise RunError(f"unknown tool {tool}; known: {', '.join(sorted(PROBES))}")

    label = PROBES[name][0]
    page_ids = sorted(p.name.replace("__", "/") for p in lp.TRANSCRIPTS.glob("*/"))
    if not page_ids:
        print(f"no transcripts in {lp.TRANSCRIPTS}: they are not published with the repository")
        return 0

    runs = []
    for page_id in page_ids:
        transcript = last_pass(page_id)
        version = dict(transcript["versions"]).get(label) if transcript else None
        # A page that left the repository needs no new run.
        if transcript and version and (lp.CONTENT / f"{page_id}.mdx").is_file():
            started = datetime.datetime.fromisoformat(transcript["started"])
            runs.append((started, page_id, version, transcript["env"]))

    if not runs:
        print(f"no passing transcript records the version of {label}")
        return 0

    _, newest_page, newest, newest_env = max(runs)
    stale = [run for run in runs if run[2] != newest]
    for started, page_id, version, env in stale:
        print(f"{page_id}\t{version}\t{env}\t{started.date()}")

    print(
        f"{len(stale)} of {len(runs)} pages ran with another version than {label} {newest} "
        f"({newest_env}, {newest_page})"
    )

    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--units", metavar="PAGE")
    parser.add_argument("--hash", metavar="PAGE")
    parser.add_argument("--stamp", metavar="PAGE")
    parser.add_argument("--check-only", metavar="PAGE", nargs="+")
    parser.add_argument("--stale", metavar="TOOL")
    parser.add_argument("--keep", action="store_true", help="leave the lab up after run")
    parser.add_argument(
        "--env", metavar="PROFILE", help="run on this lab profile instead of the page's lab.env"
    )
    parser.add_argument("rest", nargs="*")
    args = parser.parse_args()
    try:
        if args.units:
            page = lp.load(args.units)
            for problem in page.problems:
                print(f"warning: {problem}", file=sys.stderr)

            print(json.dumps([u.public() for u in page.units], ensure_ascii=False, indent=1))

            return 0

        if args.hash:
            page = lp.load(args.hash)
            print(f"exec {page.exec_hash}\nbody {page.body_hash}")

            return 0

        if args.stale:
            return cmd_stale(args.stale)

        if args.stamp:
            return cmd_stamp(args.stamp)

        if args.check_only:
            failed, total = False, 0
            for name in args.check_only:
                page = lp.load(name)
                found, parsed = check_only(page)
                failures = page.problems + found
                total += parsed
                for failure in failures:
                    print(f"FAIL  {page.page_id} {failure}")

                if not failures:
                    print(f"PASS  {page.page_id}")

                failed = failed or bool(failures)

            print(f"已解析的 nix 區塊數: {total}")

            return 1 if failed else 0

        if args.rest[:1] == ["run"] and len(args.rest) == 2:
            return cmd_run(args.rest[1], args.keep, args.env)

        if args.rest[:1] == ["guest-call"] and len(args.rest) == 2:
            backend = Backend()
            reply = backend.call(args.rest[1], json.loads(sys.stdin.read()))
            print(json.dumps(reply))

            return 0
    except (lp.PageError, RunError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    parser.print_help()

    return 2


if __name__ == "__main__":
    sys.exit(main())
