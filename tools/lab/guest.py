#!/usr/bin/env python3
"""Guest side of run-page.py. Reads one JSON request on stdin, prints one JSON reply.

Runs as root in a lab VM. With LAB_GUEST_LOCAL=1 it runs as the calling user on the
host, for the tool tests that need no VM; account switching is then unavailable.
"""

import json
import os
import pwd
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

LOCAL = os.environ.get("LAB_GUEST_LOCAL") == "1"
# The host profile: a page runs on the host with a minimal environment, an empty home,
# and ssh and scp wrappers in BASE/bin that read only BASE/ssh_config.
HOST = os.environ.get("LAB_GUEST_HOST") == "1"
BASE = Path(os.environ.get("LAB_GUEST_BASE", "/var/tmp/lab-run"))
SECRETS = Path(os.environ.get("LAB_GUEST_SECRETS", "/var/lib/lab/secrets"))
OUTPUT_LIMIT = 200_000
# Resolved with root's PATH: the login environment of an account may not include sbin.
RUNUSER = shutil.which("runuser") or "/usr/sbin/runuser"

WRAPPER = r"""
# Emulates one interactive shell across units: restores cwd and variables, runs each
# command of the block in this shell, records each exit code, saves the state again.
__lab_state=$1 __lab_unit=$2
exec >"$__lab_unit/out" 2>&1 <"$__lab_unit/stdin"
if [[ -s $__lab_state/cwd ]]; then cd "$(<"$__lab_state/cwd")" 2>/dev/null || cd; else cd; fi
[[ -f $__lab_state/env.sh ]] && source "$__lab_state/env.sh" >/dev/null 2>&1
__lab_expect_last=$(<"$__lab_unit/expect_last")
__lab_cmds=("$__lab_unit"/cmd.*)
__lab_i=0
: >"$__lab_unit/rc"
for __lab_c in "${__lab_cmds[@]}"; do
  __lab_i=$((__lab_i + 1))
  source "$__lab_c"
  __lab_rc=$?
  echo "$__lab_rc" >>"$__lab_unit/rc"
  if ((__lab_i < ${#__lab_cmds[@]})) && ((__lab_rc != 0)); then break; fi
done
pwd >"$__lab_state/cwd"
{
  for __lab_v in $(compgen -v); do
    case $__lab_v in
      __lab_*|BASH*|PWD|OLDPWD|SHLVL|_|FUNCNAME|PIPESTATUS|RANDOM|SRANDOM|SECONDS|LINENO|HISTCMD|EPOCH*|GROUPS|UID|EUID|PPID|SHELLOPTS|COLUMNS|LINES|HOSTNAME|HOSTTYPE|MACHTYPE|OSTYPE|OPTIND|OPTERR|DIRSTACK|COMP_*|READLINE_*|HISTFILE*|PS1|PS2|PS4|IFS) continue ;;
    esac
    __lab_d=$(declare -p "$__lab_v" 2>/dev/null) || continue
    __lab_f=${__lab_d#declare -}
    [[ ${__lab_f%% *} == *r* ]] && continue
    printf '%s\n' "$__lab_d"
  done
  declare -f
} >"$__lab_state/env.sh.new" 2>/dev/null
mv -f "$__lab_state/env.sh.new" "$__lab_state/env.sh"
"""

PREFIXES = [
    (re.compile(r"\b(glrt-|glrtr-|glpat-|glcbt-|gldt-)[A-Za-z0-9_.\-]{8,}"), r"\1[masked]"),
    (
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
        "[masked key]",
    ),
    (re.compile(r"(_gitlab_session=)[^;\s]+"), r"\1[masked]"),
    (re.compile(r"(PRIVATE-TOKEN:\s*)(?!\$)[^\s\"']+"), r"\1[masked]"),
    (re.compile(r"(Authorization:\s*)(?!\$)(?:\w+\s+)?[^\s\"']+"), r"\1[masked]"),
]


def secret_values() -> list[tuple[str, str]]:
    values = []
    if SECRETS.is_dir():
        for item in sorted(SECRETS.iterdir()):
            try:
                value = item.read_text(errors="replace").strip()
            except OSError:
                continue

            if len(value) >= 8:
                values.append((item.name, value))

    return values


def mask(text: str) -> str:
    for name, value in secret_values():
        text = text.replace(value, f"[secret:{name}]")

    for pattern, replacement in PREFIXES:
        text = pattern.sub(replacement, text)

    return text


def account(user: str) -> dict:
    if LOCAL:
        entry = pwd.getpwuid(os.getuid())
        if user not in ("lab", entry.pw_name):
            raise RuntimeError(f"local mode cannot run as {user}")
    else:
        entry = pwd.getpwnam(user)

    return {"name": entry.pw_name, "uid": entry.pw_uid, "gid": entry.pw_gid, "home": entry.pw_dir}


def login_env(acct: dict) -> dict:
    if HOST:
        home = BASE / "home"
        home.mkdir(parents=True, exist_ok=True)

        return {
            "HOME": str(home),
            "USER": acct["name"],
            "LOGNAME": acct["name"],
            "SHELL": "/bin/bash",
            "PATH": f"{BASE / 'bin'}:/usr/local/bin:/usr/bin:/bin",
            "TERM": "dumb",
            "LANG": "C.UTF-8",
            "TMPDIR": str(BASE / "tmp"),
        }

    if LOCAL:
        env = {k: v for k, v in os.environ.items() if not k.startswith("LAB_GUEST")}
        env["HOME"] = str(BASE / "home")
        Path(env["HOME"]).mkdir(parents=True, exist_ok=True)

        return env

    path = "/usr/local/bin:/usr/bin:/bin:/usr/local/games:/usr/games"
    if acct["uid"] == 0:
        path = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

    env = {
        "HOME": acct["home"],
        "USER": acct["name"],
        "LOGNAME": acct["name"],
        "SHELL": "/bin/bash",
        "PATH": path,
        "TERM": "dumb",
        "LANG": "C.UTF-8",
    }
    runtime = Path(f"/run/user/{acct['uid']}")
    if acct["uid"] != 0 and runtime.is_dir():
        env["XDG_RUNTIME_DIR"] = str(runtime)
        env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={runtime}/bus"

    return env


def as_user(acct: dict, argv: list[str]) -> list[str]:
    if LOCAL:
        return argv

    return [RUNUSER, "-u", acct["name"], "--", *argv]


def chown(path: Path, acct: dict) -> None:
    if not LOCAL:
        os.chown(path, acct["uid"], acct["gid"])


def state_dir(acct: dict) -> Path:
    d = BASE / "state" / acct["name"]
    d.mkdir(parents=True, exist_ok=True)
    d.chmod(0o700)
    chown(d, acct)

    return d


def unit_dir(name: str, acct: dict) -> Path:
    d = BASE / "units" / name
    if d.exists():
        shutil.rmtree(d)

    d.mkdir(parents=True)
    d.chmod(0o700)
    chown(d, acct)

    return d


def write_owned(path: Path, data: bytes, acct: dict, mode: int = 0o600) -> None:
    path.write_bytes(data)
    path.chmod(mode)
    chown(path, acct)


def stdin_file(request: dict, udir: Path, acct: dict) -> None:
    source = request.get("stdin")
    target = udir / "stdin"
    if source:
        name = source.split(":", 1)[1]
        data = (SECRETS / name).read_bytes()
        # A reader ends the typed value with Enter; `read` fails at EOF without it.
        write_owned(target, data if data.endswith(b"\n") else data + b"\n", acct)
    else:
        write_owned(target, b"", acct)


def engine_for(container: str, acct: dict, env: dict) -> list[str]:
    podman = subprocess.run(
        as_user(acct, ["podman", "container", "exists", container]), env=env, capture_output=True
    )
    if podman.returncode == 0:
        return as_user(acct, ["podman"])

    if shutil.which("docker"):
        return ["docker"]

    raise RuntimeError(f"container {container} not found")


def run_command(request: dict) -> dict:
    acct = account(request.get("user", "lab"))
    env = login_env(acct)
    udir = unit_dir(request["unit"], acct)
    stdin_file(request, udir, acct)
    limit = float(request.get("timeout", 1800))
    commands = request["commands"]
    started = time.time()
    container = request.get("container")
    if container:
        engine = engine_for(container, acct, env)
        rcs, chunks = [], []
        for command in commands:
            with open(udir / "stdin", "rb") as feed:
                proc = subprocess.run(
                    [*engine, "exec", "-i", container, "sh", "-c", command],
                    env=env,
                    stdin=feed,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    timeout=limit,
                )

            chunks.append(proc.stdout)
            rcs.append(proc.returncode)
            if proc.returncode != 0 and len(rcs) < len(commands):
                break

        output = b"".join(chunks)
        timed_out = False
    else:
        for number, command in enumerate(commands):
            write_owned(udir / f"cmd.{number:03d}", command.encode() + b"\n", acct)

        write_owned(udir / "expect_last", b"0", acct)
        write_owned(udir / "wrapper.sh", WRAPPER.encode(), acct)
        sdir = state_dir(acct)
        argv = as_user(
            acct,
            [
                "timeout",
                "--kill-after=10",
                str(int(limit)),
                "bash",
                "--login",
                str(udir / "wrapper.sh"),
                str(sdir),
                str(udir),
            ],
        )
        cwd = acct["home"] if not LOCAL else env["HOME"]
        proc = subprocess.run(
            argv,
            env=env,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        timed_out = proc.returncode in (124, 137)
        output = (udir / "out").read_bytes() if (udir / "out").exists() else b""
        if proc.stderr:
            output += proc.stderr

        rc_text = (udir / "rc").read_text() if (udir / "rc").exists() else ""
        rcs = [int(x) for x in rc_text.split()]

    text = output.decode("utf-8", errors="replace")
    if len(text) > OUTPUT_LIMIT:
        half = OUTPUT_LIMIT // 2
        text = text[:half] + "\n[... output truncated ...]\n" + text[-half:]

    shutil.rmtree(udir, ignore_errors=True)

    return {
        "rcs": rcs,
        "output": mask(text),
        "timed_out": timed_out,
        "seconds": round(time.time() - started, 1),
    }


def resolve_path(path: str, acct: dict) -> str:
    if path.startswith("~/"):
        home = acct["home"] if not LOCAL else str(BASE / "home")
        return os.path.join(home, path[2:])

    if path.startswith("/"):
        return path

    sdir = BASE / "state" / acct["name"]
    cwd_file = sdir / "cwd"
    cwd = (
        cwd_file.read_text().strip()
        if cwd_file.exists()
        else (acct["home"] if not LOCAL else str(BASE / "home"))
    )

    return os.path.join(cwd, path)


def stat_in_container(engine: list[str], container: str, env: dict, path: str) -> dict:
    proc = subprocess.run(
        [*engine, "exec", container, "stat", "-c", "%X %Y %i", path],
        env=env,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return {"exists": False}

    atime, mtime, ino = proc.stdout.split()

    return {"exists": True, "atime": int(atime), "mtime": int(mtime), "ino": int(ino)}


def write_file(request: dict) -> dict:
    acct = account(request.get("user", "lab"))
    env = login_env(acct)
    content = request["content"].encode()
    container = request.get("container")
    if container:
        engine = engine_for(container, acct, env)
        path = request["path"]
        proc = subprocess.run(
            [*engine, "exec", "-i", container, "sh", "-c", 'cat > "$1"', "_", path],
            env=env,
            input=content,
            capture_output=True,
        )
        if proc.returncode != 0:
            return {"ok": False, "error": mask(proc.stderr.decode(errors="replace"))}

        if request.get("mode"):
            subprocess.run(
                [*engine, "exec", container, "chmod", request["mode"], path], env=env, check=True
            )

        st = stat_in_container(engine, container, env, path)
        # Mark the write as older than any later read.
        subprocess.run(
            [*engine, "exec", container, "touch", "-a", "-d", f"@{st['mtime'] - 2}", path], env=env
        )
        st = stat_in_container(engine, container, env, path)

        return {"ok": True, "path": path, "ino": st["ino"], "mtime": st["mtime"]}

    path = resolve_path(request["path"], acct)
    # On btrfs, a later `cat > dst < file` clones the extents through copy_file_range and leaves
    # atime alone, so the read is missed. An empty file marked NOCOW cannot be cloned into a
    # normal file, which forces a real read. Other file systems refuse the flag; ignore that.
    script = ': > "$1" && { chattr +C "$1" 2>/dev/null || true; } && cat > "$1"'
    proc = subprocess.run(
        as_user(acct, ["bash", "-c", script, "_", path]),
        env=env,
        input=content,
        capture_output=True,
    )
    if proc.returncode != 0:
        return {"ok": False, "error": mask(proc.stderr.decode(errors="replace"))}

    if request.get("mode"):
        os.chmod(path, int(request["mode"], 8))

    st = os.stat(path)
    os.utime(path, ns=(st.st_mtime_ns - 2_000_000_000, st.st_mtime_ns))

    return {"ok": True, "path": path, "ino": st.st_ino, "mtime": st.st_mtime_ns}


def read_file(request: dict) -> dict:
    acct = account(request.get("user", "lab"))
    env = login_env(acct)
    container = request.get("container")
    if container:
        engine = engine_for(container, acct, env)
        proc = subprocess.run(
            [*engine, "exec", container, "cat", request["path"]], env=env, capture_output=True
        )
    else:
        path = resolve_path(request["path"], acct)
        proc = subprocess.run(as_user(acct, ["cat", path]), env=env, capture_output=True)

    if proc.returncode != 0:
        return {"ok": False, "error": mask(proc.stderr.decode(errors="replace"))}

    return {"ok": True, "content": mask(proc.stdout.decode(errors="replace"))}


def stat_files(request: dict) -> dict:
    """Report, for each watched file, whether it was read or replaced since it was written."""
    result = {}
    for key, item in request["files"].items():
        container = item.get("container")
        if container:
            acct = account(item.get("user", "lab"))
            env = login_env(acct)
            try:
                st = stat_in_container(
                    engine_for(container, acct, env), container, env, item["path"]
                )
            except RuntimeError:
                st = {"exists": False}
        else:
            try:
                s = os.stat(item["path"])
                st = {
                    "exists": True,
                    "atime": s.st_atime_ns,
                    "mtime": s.st_mtime_ns,
                    "ino": s.st_ino,
                }
            except OSError:
                st = {"exists": False}

        if not st["exists"]:
            result[key] = "gone"
        elif st["ino"] != item["ino"] or st["mtime"] != item["mtime"]:
            result[key] = "replaced"
        # The write set atime two seconds before mtime; any read moves it to now.
        elif st["atime"] >= st["mtime"]:
            result[key] = "read"
        else:
            result[key] = "unread"

    return {"files": result}


def scan_values(request: dict) -> dict:
    text = request["text"]
    return {"found": [name for name, value in secret_values() if value in text]}


def put_secret(request: dict) -> dict:
    SECRETS.mkdir(parents=True, exist_ok=True)
    target = SECRETS / request["name"]
    target.write_text(request["value"])
    target.chmod(0o600)

    return {"ok": True}


def run_probe(request: dict) -> dict:
    """Runs one command outside the shell state of the page, in the home or in its work directory."""
    acct = account(request.get("user", "lab"))
    env = login_env(acct)
    cwd = resolve_path(".", acct) if request.get("in_work_dir") else env["HOME"]
    proc = subprocess.run(
        as_user(acct, ["bash", "--login", "-c", request["command"]]),
        env=env,
        capture_output=True,
        text=True,
        cwd=cwd,
    )

    return {"rc": proc.returncode, "output": mask(proc.stdout + proc.stderr)}


def reset(_: dict) -> dict:
    shutil.rmtree(BASE / "state", ignore_errors=True)
    shutil.rmtree(BASE / "units", ignore_errors=True)

    return {"ok": True}


OPS = {
    "command": run_command,
    "file": write_file,
    "read": read_file,
    "stat": stat_files,
    "scan": scan_values,
    "secret": put_secret,
    "probe": run_probe,
    "reset": reset,
}


def main() -> int:
    request = json.loads(sys.stdin.read())
    BASE.mkdir(parents=True, exist_ok=True)
    if not LOCAL:
        BASE.chmod(0o711)

    try:
        reply = OPS[request["op"]](request)
    except Exception as error:  # reported to the host, which fails the unit
        reply = {"error": f"{type(error).__name__}: {mask(str(error))}"}

    sys.stdout.write(json.dumps(reply))

    return 0


if __name__ == "__main__":
    sys.exit(main())
