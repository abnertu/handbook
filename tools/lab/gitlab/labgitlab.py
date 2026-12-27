#!/usr/bin/env python3
"""GitLab API helper for the lab. Runs as root in the GitLab VM; tokens stay in that VM.

labgitlab.py create-runner NAME [--tags a,b] [--untagged] [--instance]
    create a runner and print only its authentication token
labgitlab.py runner NAME pause|unpause|delete|show
labgitlab.py pipeline [--status S] [--job NAME] [--trace LINE]... [--error TEXT]
                      [--timeout SECONDS] [--project NAME]
    commit the files (a JSON object, path -> text, on stdin) to a branch of the lab project,
    optionally tag the commit or open a merge request, wait for the pipeline, and check its
    jobs, its trace lines and the error of a pipeline without jobs. --project names a second
    project next to the lab project, which the first use creates with the lab's runners.
    --role commits as a member with that role, and --retry runs one job of the finished
    pipeline again
labgitlab.py api-token [--role ROLE]
    create a project access token with the api scope and print only the token
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

STATE = Path("/var/lib/lab/gitlab")
SECRETS = Path("/var/lib/lab/secrets")
HOST = "gitlab.example.com"
FINISHED = {"success", "failed", "canceled", "skipped"}
ROLES = {"reporter": 20, "developer": 30, "maintainer": 40}

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
SECTION = re.compile(r"section_(?:start|end):\d+:[A-Za-z0-9_.\-]+(?:\[[^\]]*\])?\r?")
# GitLab 17+ job logs prefix each line with an RFC 3339 time and a stream marker.
STAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z [0-9a-f]{2}[OE]\+?\s?")


def normalize_trace(text: str) -> list[str]:
    """Job log lines as a reader sees them: no time stamps, colors or section markers."""
    lines = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        line = STAMP.sub("", raw)
        line = SECTION.sub("", line)
        line = ANSI.sub("", line)
        if "\r" in line:
            line = line.rstrip("\r").split("\r")[-1]

        lines.append(line.rstrip())

    while lines and not lines[-1]:
        lines.pop()

    return lines


class Api:
    def __init__(self) -> None:
        scheme = (STATE / "scheme").read_text().strip()
        self.base = f"{scheme}://{HOST}/api"
        self.token = (SECRETS / "gitlab-pat").read_text().strip()
        self.context = ssl.create_default_context() if scheme == "https" else None
        self.project = (STATE / "project.id").read_text().strip()

    def call(self, method: str, path: str, body: dict | None = None, raw: bool = False) -> Any:
        return self.send(method, "/v4" + path, body, raw)

    def graphql(self, query: str) -> dict:
        answer = self.send("POST", "/graphql", {"query": query})
        if answer.get("errors"):
            raise SystemExit(f"GraphQL: {answer['errors']}")

        return answer["data"]

    def send(self, method: str, path: str, body: dict | None = None, raw: bool = False) -> Any:
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(
            self.base + path,
            data=data,
            method=method,
            headers={"PRIVATE-TOKEN": self.token, "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=60, context=self.context) as response:
                payload = response.read()
        except urllib.error.HTTPError as error:
            detail = error.read().decode(errors="replace")[:300]
            raise SystemExit(f"{method} {path}: HTTP {error.code} {detail}") from None

        if raw:
            return payload.decode(errors="replace")

        return json.loads(payload) if payload else None


def runner_id(name: str) -> str:
    path = STATE / "runners" / f"{name}.id"
    if not path.is_file():
        raise SystemExit(f"no runner named {name} was created in this lab")

    return path.read_text().strip()


def create_runner(api: Api, args: argparse.Namespace) -> int:
    body = {"description": args.name, "run_untagged": args.untagged}
    if args.protected:
        body["access_level"] = "ref_protected"

    if args.tags:
        body["tag_list"] = args.tags

    if args.instance:
        body["runner_type"] = "instance_type"
    else:
        body.update(runner_type="project_type", project_id=int(api.project))

    runner = api.call("POST", "/user/runners", body)
    (STATE / "runners").mkdir(mode=0o700, exist_ok=True)
    (STATE / "runners" / f"{args.name}.id").write_text(f"{runner['id']}\n")
    print(runner["token"])

    return 0


def runner_action(api: Api, args: argparse.Namespace) -> int:
    rid = runner_id(args.name)
    if args.action in ("pause", "unpause"):
        api.call("PUT", f"/runners/{rid}", {"paused": args.action == "pause"})
    elif args.action == "delete":
        api.call("DELETE", f"/runners/{rid}")
        (STATE / "runners" / f"{args.name}.id").unlink()
        print(f"runner {args.name} deleted")

        return 0

    runner = api.call("GET", f"/runners/{rid}")
    managers = api.call("GET", f"/runners/{rid}/managers") or []
    print(
        f"runner {args.name}: paused={str(runner['paused']).lower()} status={runner['status']} "
        f"managers={len(managers)}"
    )
    for manager in managers:
        print(f"  manager system_id={manager.get('system_id')} status={manager.get('status')}")

    return 0


def project_token(api: Api, role: str) -> str:
    """A new project access token. GitLab gives it a bot user that has the role."""
    expires = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 7 * 86400))
    body = {"name": "page", "scopes": ["api"], "access_level": ROLES[role], "expires_at": expires}

    return api.call("POST", f"/projects/{api.project}/access_tokens", body)["token"]


def api_token(api: Api, args: argparse.Namespace) -> int:
    print(project_token(api, args.role))

    return 0


def project_action(api: Api, args: argparse.Namespace) -> int:
    project = f"/projects/{api.project}"
    if args.action == "cancel-pipelines":
        for found in api.call("GET", f"{project}/pipelines?per_page=100"):
            if found["status"] in FINISHED:
                continue

            api.call("POST", f"{project}/pipelines/{found['id']}/cancel")
            print(f"pipeline on {found['ref']} canceled")

        return 0

    if args.action == "delete-branch":
        api.call(
            "DELETE", f"{project}/repository/branches/{urllib.parse.quote(args.branch, safe='')}"
        )
        print(f"branch {args.branch} deleted")

        return 0

    if args.action == "set-catalog":
        path = api.call("PUT", project, {"description": args.description})["path_with_namespace"]
        answer = api.graphql(
            f"mutation {{ catalogResourcesCreate(input: {{ projectPath: {json.dumps(path)} }})"
            " { errors } }"
        )
        errors = answer["catalogResourcesCreate"]["errors"]
        print(f"errors: {errors}" if errors else "the project is a CI/CD Catalog project")

        return 1 if errors else 0

    if args.action == "protect-package":
        rule = {
            "package_name_pattern": args.package,
            "package_type": "generic",
            "minimum_access_level_for_push": "maintainer",
        }
        made = api.call("POST", f"{project}/packages/protection/rules", rule)
        print(
            f"package {made['package_name_pattern']} ({made['package_type']}): "
            f"push needs {made['minimum_access_level_for_push']}"
        )

        return 0

    if args.action == "refuse-duplicates":
        path = api.call("GET", project)["namespace"]["full_path"]
        answer = api.graphql(
            "mutation { updateNamespacePackageSettings(input: {"
            f" namespacePath: {json.dumps(path)}, genericDuplicatesAllowed: false }})"
            " { packageSettings { genericDuplicatesAllowed } errors } }"
        )["updateNamespacePackageSettings"]
        if answer["errors"] or answer["packageSettings"]["genericDuplicatesAllowed"]:
            print(f"errors: {answer['errors']}")
            return 1

        print("duplicates of generic packages are not allowed")

        return 0

    for repository in api.call("GET", f"{project}/registry/repositories?tags=true"):
        if args.action == "delete-registry":
            api.call("DELETE", f"{project}/registry/repositories/{repository['id']}")
            print("registry repository deleted")
        else:
            for tag in repository["tags"]:
                print(f"tag {tag['location']}")

    return 0


def second_project(api: Api, name: str) -> str:
    """The ID of another private project of the lab user. The first use creates it."""
    path = urllib.parse.quote(f"root/{name}", safe="")
    if exists(api, f"/projects/{path}"):
        return str(api.call("GET", f"/projects/{path}")["id"])

    body = {"name": name, "visibility": "private", "initialize_with_readme": True}
    project = str(api.call("POST", "/projects", body | {"auto_devops_enabled": False})["id"])
    for runner in sorted((STATE / "runners").glob("*.id")):
        rid = runner.read_text().strip()
        api.call("PUT", f"/runners/{rid}", {"locked": False})
        api.call("POST", f"/projects/{project}/runners", {"runner_id": int(rid)})

    return project


def settled(jobs: list[dict]) -> bool:
    """Every job is finished or waits, so only a runner that does not exist could go on."""
    return bool(jobs) and all(
        job["status"] in FINISHED or job["status"] == "pending" for job in jobs
    )


def exists(api: Api, path: str) -> bool:
    try:
        api.call("GET", path)
    except SystemExit as error:
        if "HTTP 404" in str(error):
            return False

        raise

    return True


def push(api: Api, project: str, branch: str, files: dict[str, str]) -> str:
    """Commits the files to the branch, which starts from main, and returns the commit ID."""
    ref = urllib.parse.quote(branch, safe="")
    present = exists(api, f"{project}/repository/branches/{ref}")
    source = ref if present else "main"
    actions = []
    for path, content in files.items():
        quoted = urllib.parse.quote(path, safe="")
        known = exists(api, f"{project}/repository/files/{quoted}?ref={source}")
        actions.append(
            {"action": "update" if known else "create", "file_path": path, "content": content}
        )

    body = {"branch": branch, "commit_message": "lab pipeline", "actions": actions}
    if not present:
        body["start_branch"] = "main"

    return api.call("POST", f"{project}/repository/commits", body)["id"]


def merge_request(api: Api, project: str, branch: str) -> None:
    """Opens a merge request from the branch to main, unless one is open."""
    opened = api.call(
        "GET",
        f"{project}/merge_requests?state=opened&source_branch="
        + urllib.parse.quote(branch, safe=""),
    )
    if not opened:
        api.call(
            "POST",
            f"{project}/merge_requests",
            {"source_branch": branch, "target_branch": "main", "title": "lab merge request"},
        )


def check_jobs(args: argparse.Namespace, jobs: list[dict]) -> bool:
    """Compares the pipeline's jobs with --jobs name:status and --absent name."""
    ok = True
    for wanted in args.jobs:
        name, _, status = wanted.rpartition(":")
        found = [job["status"] for job in jobs if job["name"] == name]
        if status not in found:
            print(f"job {name}: {found or 'not in the pipeline'}, wanted {status}")
            ok = False

    for name in args.absent:
        # A matrix or parallel job is named "<name>: [...]" or "<name> 1/2".
        hit = [
            job["name"]
            for job in jobs
            if job["name"] == name or job["name"].startswith((f"{name}: [", f"{name} "))
        ]
        print(f"job {name} {'is in the pipeline' if hit else 'absent'}")
        ok = ok and not hit

    return ok


def config_error(api: Api, pipeline_id: int) -> str:
    """The error messages of a pipeline. The REST field yaml_errors omits those on needs."""
    data = api.graphql(
        f'{{ projects(ids: ["gid://gitlab/Project/{api.project}"]) {{ nodes {{'
        f' pipeline(id: "gid://gitlab/Ci::Pipeline/{pipeline_id}") {{'
        " errorMessages { nodes { content } } } } } }"
    )
    messages = data["projects"]["nodes"][0]["pipeline"]["errorMessages"]["nodes"]

    return "\n".join(message["content"] for message in messages)


def check_config_error(api: Api, pipeline_id: int, jobs: list[dict], wanted: str | None) -> bool:
    """Prints why GitLab made a pipeline without jobs, and compares the text with --error."""
    errors = "" if jobs else config_error(api, pipeline_id)
    if errors:
        print(f"pipeline error: {errors}")

    if wanted is None or wanted in errors:
        return True

    print(f"no pipeline error with: {wanted}")

    return False


def retry_job(api: Api, project: str, pipeline_id: int, name: str, deadline: float) -> dict:
    """Runs a job of a finished pipeline again and returns the pipeline once it has finished."""
    jobs = api.call("GET", f"{project}/pipelines/{pipeline_id}/jobs?per_page=100")
    old = next((job["id"] for job in jobs if job["name"] == name), None)
    if old is None:
        raise SystemExit(f"no job named {name} to retry")

    new = api.call("POST", f"{project}/jobs/{old}/retry")["id"]
    while time.time() < deadline:
        if api.call("GET", f"{project}/jobs/{new}")["status"] in FINISHED:
            found = api.call("GET", f"{project}/pipelines/{pipeline_id}")
            if found["status"] in FINISHED:
                return found

        time.sleep(5)

    raise SystemExit(f"the retried job {name} or its pipeline did not finish")


def pipeline(api: Api, args: argparse.Namespace) -> int:
    if args.project:
        api.project = second_project(api, args.project)

    project = f"/projects/{api.project}"
    if args.last:
        # Check another job of the pipeline that an earlier unit started.
        ref = urllib.parse.quote(args.branch, safe="")
        commit = {"id": api.call("GET", f"{project}/repository/commits/{ref}")["id"]}
    else:
        author = copy.copy(api)
        if args.role:
            author.token = project_token(api, args.role)

        commit = {"id": push(author, project, args.branch, json.load(sys.stdin))}

    # The pipelines that this event creates: by ref for a branch or a tag, by source for a
    # merge request. A pipeline that existed before the event does not count.
    query = (
        "&source=merge_request_event"
        if args.mr
        else "&ref=" + urllib.parse.quote(args.tag or args.branch, safe="")
    )

    def created() -> list:
        """The pipelines of the event. The ref filter also returns merge request pipelines."""
        found = api.call("GET", f"{project}/pipelines?sha={commit['id']}{query}")

        return found if args.mr else [p for p in found if p["source"] != "merge_request_event"]

    before = {p["id"] for p in created()} if args.again else set()
    if args.mr:
        merge_request(api, project, args.branch)

    if args.tag and not exists(
        api, f"{project}/repository/tags/{urllib.parse.quote(args.tag, safe='')}"
    ):
        api.call("POST", f"{project}/repository/tags", {"tag_name": args.tag, "ref": commit["id"]})

    if args.again:
        api.call("POST", f"{project}/pipeline", {"ref": args.tag or args.branch})

    if args.none:
        # GitLab creates the pipeline of a push within seconds. Absence needs a fixed wait.
        time.sleep(30)
        left = created()
        for found in api.call("GET", f"{project}/pipelines?sha={commit['id']}"):
            print(f"pipeline source={found['source']} ref={found['ref']}")

        print("no pipeline" if not left else f"{len(left)} pipeline(s), wanted none")

        return 0 if not left else 1

    deadline = time.time() + args.timeout
    found = None
    settled_since = 0.0
    waiting = False
    while time.time() < deadline:
        pipelines = [p for p in created() if p["id"] not in before]
        if pipelines:
            found = pipelines[0]
            if found["status"] in FINISHED:
                break

            if args.until == "settled":
                jobs = api.call("GET", f"{project}/pipelines/{found['id']}/jobs?per_page=100")
                settled_since = (settled_since or time.time()) if settled(jobs) else 0.0
                waiting = bool(settled_since) and time.time() - settled_since >= 40
                if waiting:
                    break

            if args.until == "running":
                jobs = api.call("GET", f"{project}/pipelines/{found['id']}/jobs?per_page=100")
                running = [
                    job
                    for job in jobs
                    if job["status"] == "running" and (not args.job or job["name"] == args.job)
                ]
                if running:
                    print(f"job {running[0]['name']} running")
                    return 0

        time.sleep(5)

    if not found:
        print(f"no pipeline for commit {commit['id'][:8]}")
        return 1

    if found["status"] not in FINISHED and not waiting:
        print(f"pipeline {found['id']} still {found['status']} after {args.timeout}s")
        return 1

    if args.retry:
        found = retry_job(api, project, found["id"], args.retry, deadline)

    jobs = api.call("GET", f"{project}/pipelines/{found['id']}/jobs?per_page=100")
    print(f"pipeline {found['status']}")
    for job in jobs:
        print(f"job {job['name']} {job['status']}")

    targets = [job for job in jobs if job["name"] == args.job] if args.job else jobs
    if args.job and not targets:
        print(f"no job named {args.job}")
        return 1

    status = targets[0]["status"] if args.job else found["status"]
    # A settled pipeline that waits has no final status, so --jobs states what is wanted.
    ok = status == args.status or (waiting and not args.job)
    ok = check_jobs(args, jobs) and ok
    ok = check_config_error(api, found["id"], jobs, args.error) and ok
    if status != args.status and not (waiting and not args.job):
        print(f"status {status}, wanted {args.status}")

    if args.concurrent:
        # Every job started before any job finished, so all of them ran at the same time.
        started = max(job["started_at"] or "" for job in jobs)
        finished = min(job["finished_at"] or "" for job in jobs)
        overlap = len(jobs) > 1 and "" not in (started, finished) and started < finished
        print(f"jobs ran concurrently: {'yes' if overlap else 'no'}")
        ok = ok and overlap

    traces = {
        job["name"]: normalize_trace(api.call("GET", f"{project}/jobs/{job['id']}/trace", raw=True))
        for job in targets
    }
    for line in args.trace:
        hit = any(line in lines for lines in traces.values())
        print(f"trace {'found' if hit else 'missing'}: {line}")
        ok = ok and hit

    # A page that expects a failure quotes the error from the log, so print it then too.
    if not ok or args.status == "failed":
        for name, lines in traces.items():
            print(f"--- last lines of {name}")
            print("\n".join(lines[-40:]))

    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create-runner")
    create.add_argument("name")
    create.add_argument("--tags", default="")
    create.add_argument("--untagged", action="store_true")
    create.add_argument("--instance", action="store_true")
    create.add_argument("--protected", action="store_true")
    action = sub.add_parser("runner")
    action.add_argument("name")
    action.add_argument("action", choices=["pause", "unpause", "delete", "show"])
    pipe = sub.add_parser("pipeline")
    pipe.add_argument("--status", default="success")
    pipe.add_argument("--job")
    pipe.add_argument("--trace", action="append", default=[])
    pipe.add_argument("--error")
    pipe.add_argument("--timeout", type=int, default=1500)
    pipe.add_argument("--until", choices=["finished", "running", "settled"], default="finished")
    pipe.add_argument("--concurrent", action="store_true")
    pipe.add_argument("--last", action="store_true")
    pipe.add_argument("--project")
    pipe.add_argument("--role", choices=ROLES)
    pipe.add_argument("--retry")
    pipe.add_argument("--branch", default="main")
    pipe.add_argument("--tag")
    pipe.add_argument("--mr", action="store_true")
    pipe.add_argument("--again", action="store_true")
    pipe.add_argument("--none", action="store_true")
    pipe.add_argument("--jobs", action="append", default=[])
    pipe.add_argument("--absent", action="append", default=[])
    token = sub.add_parser("api-token")
    token.add_argument("--role", choices=ROLES, default="maintainer")
    act = sub.add_parser("project")
    act.add_argument(
        "action",
        choices=[
            "cancel-pipelines",
            "delete-branch",
            "registry-tags",
            "delete-registry",
            "set-catalog",
            "protect-package",
            "refuse-duplicates",
        ],
    )
    act.add_argument("--package")
    act.add_argument("--branch")
    act.add_argument("--description")
    args = parser.parse_args()
    api = Api()
    if args.command == "create-runner":
        return create_runner(api, args)

    if args.command == "runner":
        return runner_action(api, args)

    if args.command == "project":
        return project_action(api, args)

    if args.command == "api-token":
        return api_token(api, args)

    return pipeline(api, args)


if __name__ == "__main__":
    sys.exit(main())
