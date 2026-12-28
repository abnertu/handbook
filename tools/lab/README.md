# Lab tool

This tool runs the code blocks of a handbook page in disposable VMs. It compares the output with the page and writes a transcript. The verification line of the page comes from that transcript.

The [writing guide](https://abnertu.github.io/handbook/zh-tw/contributing/writing-guide/#可執行頁面) defines the page format.

## Host needs

- Linux on x86_64, with write access to `/dev/kvm`.
- QEMU (`qemu-system-x86_64` and `qemu-img`) and `xorriso`.
- OpenSSH, curl, GnuPG and Git. Pages with `env: host` need `ssh` and `scp` in `/usr/bin`.
- `ss` from iproute2 and `pgrep` from procps, for `lab.sh check-host`.
- Bash, Python 3.12 or later, and PyYAML.
- Nix with the `nix-command` and `flakes` features, for the `check=` and `parse=` directives.
- A systemd user session. `systemd-run --user` starts each VM under a memory limit.
- `/etc/os-release`, for the verification line of pages with `env: host`.
- 20 GB of memory for the largest profile. `lab.sh` starts no VMs over that limit.
- For pages with `hook=github`, a `gh` login with access to the repository that `github/labgithub.py` names. The hook replaces the content of that repository, and one page at a time uses it.
- Free ports from 22800 to 22899 on 127.0.0.1.

The tool uses no `sudo` on the host.

## Run a page

Name a page by its path under `src/content/docs/zh-tw/`, without the extension:

```sh
tools/lab/run-page.py run containers/compose/labs/01-web-and-database
```

The last line of a passing run starts with `PASS:`. The first run downloads the base images and builds the VMs of the page.

A page with `env: host` runs on the host, so it needs a memory limit:

```sh
systemd-run --user --scope -p MemoryMax=8G tools/lab/run-page.py run virtualization/qemu-kvm/labs/01-first-vm
```

Write the verification line after a passing run:

```sh
tools/lab/run-page.py --stamp containers/compose/labs/01-web-and-database
```

After an upgrade of a tool, list the pages that ran with another version of it:

```sh
tools/lab/run-page.py --stale podman
```

`run-page.py --help` lists the other commands.

## Review a page with `hook=github`

- Each `do=gh cmd="api …"` has a `--jq` path to the needed value. The mask hides account IDs, workflow IDs and repository IDs only from 10 digits on.
- Each job in a workflow of the page has `timeout-minutes`, because its time counts against the account.

## State directory

`HANDBOOK_LAB_DIR` names the directory of the images, VMs, SSH keys and transcripts. Its default is `/var/tmp/handbook-lab`. Keep it on a disk, outside a checkout.

The first run writes the file `.handbook-lab` there. The tool refuses another directory that has content but not that file. If a directory of the lab lost the file, create it again with `touch "$HANDBOOK_LAB_DIR/.handbook-lab"`.

On many systems, systemd removes files in `/var/tmp` that nothing used for 30 days. The next run then downloads and builds the missing images again. Without the SSH key it builds all images again. Removed transcripts do not come back, so set `HANDBOOK_LAB_DIR` to another directory to keep them.

`tools/lab/lab.sh destroy` stops the VMs and removes the images and keys. It keeps the transcripts.

## Not published

- Transcripts and images stay in the state directory. A transcript can hold details of the host.
- `verdict.py` compares the pages with the page lists, reviews and claims of the maintainer. Its options name their directories.
- `parity-check.py` compares two lab runs of one handbook page. `RUNNERCTL_REPO` names its checkout of gitlab-runnerctl.

## Tests

The suite without VMs needs a memory limit too:

```sh
systemd-run --user --scope -p MemoryMax=8G tools/lab/test-lab.sh
```

`test-lab.sh --vm` also runs a page in a VM. `test-lab.sh --cache` tests the download cache without a network.
