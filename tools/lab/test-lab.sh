#!/usr/bin/env bash
# Tests of the lab tools. Fixture pages live in a temporary Git repo, so hashes and
# `git show HEAD:` behave as in the handbook.
#   test-lab.sh          cases that need no VM (local backend)
#   test-lab.sh --vm     also an end-to-end run in the plain VM
#   test-lab.sh --cache  the cache serves a pull and an apt install while it is offline
# shellcheck disable=SC2016 # the fixture pages hold shell code that only the tool runs
# shellcheck disable=SC2329 # outcome calls functions by name
set -uo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
MODE=${1:-}
RUN=(python3 "$HERE/run-page.py")
FAILED=0
RESULTS=()

result() { # name expected actual
  local mark=ok
  [[ $2 == "$3" ]] || {
    mark=MISMATCH
    FAILED=1
  }
  RESULTS+=("$(printf '%-9s %-58s expected=%-5s actual=%s' "$mark" "$1" "$2" "$3")")
}

outcome() { "$@" >"$TMP/last.log" 2>&1 && echo pass || echo fail; }

cleanup() {
  [[ -n ${KEEP:-} ]] && echo "kept $TMP" && return
  rm -rf "$TMP"
}

# Without a directory, the git commands below would change the repository of the caller.
TMP=$(mktemp -d /var/tmp/handbook-lab-test.XXXXXX) && [[ -d $TMP ]] || exit 1
trap cleanup EXIT
LAB_DIR=$(realpath -m -- "${HANDBOOK_LAB_DIR:-/var/tmp/handbook-lab}")
# The space proves that each path is quoted.
STATE="$TMP/lab state"
export HANDBOOK_ROOT=$TMP HANDBOOK_LAB_DIR=$STATE HANDBOOK_LAB_ALLOW_LOCAL=1
VERDICT=(python3 "$HERE/verdict.py" --pages-dir "$TMP/plan/pages" --reviews-dir "$TMP/plan/reviews")
C=$TMP/src/content/docs/zh-tw
# The host profile runs only under a memory limit, so without one its cases would fail.
if [[ $(cat "/sys/fs/cgroup$(cut -d: -f3 /proc/self/cgroup)/memory.max" 2>/dev/null || echo max) == max ]]; then
  echo "run the suite with a memory limit: systemd-run --user --scope -p MemoryMax=8G $0 $*" >&2
  exit 2
fi
mkdir -p "$C/fx/guides" "$TMP/plan/pages" "$TMP/plan/reviews"
fixture_git() { git -C "${TMP:?}" "$@"; }
fixture_git init -q
fixture_git config user.email lab@example.test
fixture_git config user.name lab

commit() { fixture_git add -A src && fixture_git commit -q -m "$1"; }
undo() { fixture_git reset -q --hard HEAD~1; }
list() { # code rows...
  local code=$1; shift
  printf 'path\ttype\tbatch\tmethod\tstatus\n' >"$TMP/plan/pages/$code.tsv"
  printf '%s\n' "$@" >>"$TMP/plan/pages/$code.tsv"
}
review() { # code page
  local hash
  hash=$("${RUN[@]}" --hash "$C/$2.mdx" | awk '/^body/{print $2}')
  printf '%s.mdx\t%s\t1\tpass\tpass\tpass\tpass\tpass\tpass\tpass\tpass\tpass\ttest\t2026-01-01\n' "$2" "$hash" \
    >>"$TMP/plan/reviews/$1.tsv"
}

# ---------------------------------------------------------------- local fixtures
cat >"$C/fx/guides/base.mdx" <<'EOF'
---
title: 前置頁
description: fixture
lab:
  env: plain
---

建立前置檔案:

```sh
mkdir -p ~/fx
echo base-ready > ~/fx/base.txt
```

## 清理

```sh
rm -rf ~/fx
```
EOF

cat >"$C/fx/guides/good.mdx" <<'EOF'
---
title: 好頁面
description: fixture
lab:
  env: plain
  versions: [bash]
  requires:
    - fx/guides/base
---

import { Steps, Tabs, TabItem } from '@astrojs/starlight/components';

前置頁的檔案還在:

```sh
cat ~/fx/base.txt
```

```text
base-ready
```

<Steps>

1. 進入目錄並設定變數:

   ```sh
   cd ~/fx
   NAME=fixture
   ```

2. 寫入設定檔:

   {/* lab: file=app.conf */}
   ```ini title="app.conf"
   name = fixture
   ```

3. 讀取它:

   ```sh
   cat app.conf
   echo "name=$NAME"
   ```

   ```text
   name = fixture
   name=fixture
   ```

</Steps>

<Tabs>
<TabItem label="Debian">

```sh
echo debian
```

</TabItem>
<TabItem label="Fedora">

{/* lab: skip=other-distro */}
```sh
echo fedora
```

</TabItem>
</Tabs>

讀者自訂的網址:

{/* lab: replace="https://gitlab.example.com http://gitlab.lab.test 192.0.2.53 10.0.2.3" */}
```sh
echo "url=https://gitlab.example.com dns=192.0.2.53"
```

```text
url=https://gitlab.example.com dns=192.0.2.53
```

錯誤訊息:

{/* lab: exit=nonzero */}
```sh
ls /nonexistent-fixture
```

```text
ls: cannot access '/nonexistent-fixture': No such file or directory
```

{/* lab: hook=reboot-guest */}

## 清理

```sh
rm -rf ~/fx
```
EOF

variant() { # name sed-expression
  sed "$2" "$C/fx/guides/good.mdx" >"$C/fx/guides/$1.mdx"
}
variant bad-expect 's/^   name=fixture$/   name=wrong/'
variant partial-expect 's/^   name=fixture$/   name=fix/'
variant elided-expect 's/^   name=fixture$/   name=…ture/'
python3 - "$C/fx/guides/ansi-expect.mdx" "$C/fx/guides/good.mdx" <<'EOF'
import sys
text = open(sys.argv[2]).read()
text = text.replace('   echo "name=$NAME"\n', "   printf 'name=%s\\033[0m\\n' \"$NAME\"\n")
open(sys.argv[1], "w").write(text)
EOF
variant unread 's/^   cat app.conf$/   true/; /^   name = fixture$/d'
variant no-file 's|^   {/\* lab: file=app.conf \*/}$||'
variant blank-after-directive 's|^   {/\* lab: file=app.conf \*/}$|&\n|'
variant two-blanks-after-directive 's|^   {/\* lab: file=app.conf \*/}$|&\n\n|'
variant bad-replace 's|^echo "url=https://gitlab.example.com dns=192.0.2.53"$|echo "url=https://other.example.com dns=192.0.2.53"|'
python3 - "$C/fx/guides/skips.mdx" "$C/fx/guides/good.mdx" <<'EOF'
import sys
text = open(sys.argv[2]).read()
text = text.replace("```sh\necho debian\n```", "{/* lab: skip=alternative */}\n```sh\necho debian\n```")
text = text.replace("{/* lab: exit=nonzero */}\n```sh", "{/* lab: exit=nonzero skip=destructive */}\n```sh")
open(sys.argv[1], "w").write(text)
EOF
python3 - "$C/fx/guides/distro.mdx" "$C/fx/guides/good.mdx" <<'EOF'
import sys
text = open(sys.argv[2]).read()
text = text.replace("```sh\necho debian\n```", "{/* lab: distro=debian */}\n```sh\necho debian\n```\n\n{/* lab: distro=arch */}\n```sh\necho arch\n```")
open(sys.argv[1], "w").write(text)
EOF
variant bad-distro 's|^{/\* lab: skip=other-distro \*/}$|{/* lab: distro=fedora */}|'
python3 - "$C/fx/guides/rewrite.mdx" "$C/fx/guides/good.mdx" <<'EOF'
import sys
text = open(sys.argv[2]).read()
block = '   {/* lab: file=app.conf */}\n   ```ini title="app.conf"\n   name = fixture\n   ```\n'
assert block in text
text = text.replace(block, block.replace("name = fixture", "name = draft") + "\n" + block)
open(sys.argv[1], "w").write(text)
EOF
python3 - "$C/fx/guides/replaced.mdx" "$C/fx/guides/good.mdx" "$C/fx/guides/replaced-read.mdx" <<'EOF'
import sys
text = open(sys.argv[2]).read()
old = '   ```sh\n   cat app.conf\n   echo "name=$NAME"\n   ```\n'
assert old in text
new = '   ```sh\n   printf \'name = fixture\\n\' >app.conf\n   echo "name=$NAME"\n   ```\n'
text = text.replace(old, new).replace("   name = fixture\n   name=fixture\n", "   name=fixture\n")
open(sys.argv[1], "w").write(text)
if len(sys.argv) > 3:
    # A later block reads the replaced file.
    assert "```sh\necho debian\n```" in text
    text = text.replace("```sh\necho debian\n```", "```sh\necho debian\ncat app.conf\n```")
    open(sys.argv[3], "w").write(text)
EOF
cat >"$C/fx/guides/compose-files.mdx" <<'EOF'
---
title: Compose 檔案
description: fixture
lab:
  env: plain
---

{/* lab: file=compose.yaml */}

```yaml title="compose.yaml"
services: {}
```

{/* lab: file=compose.override.yaml */}

```yaml title="compose.override.yaml"
services: {}
```

{/* lab: id=up-a */}

```sh
cat compose.yaml compose.override.yaml >/dev/null
compose() { :; }
compose -f compose.yaml up
```
EOF
cat >"$C/fx/guides/compose-more.mdx" <<'EOF'
---
title: 更多 Compose 檔案
description: fixture
lab:
  env: plain
---

```sh
mkdir -p sub other
```

{/* lab: file=sub/compose.yaml check=compose-config */}

```yaml title="sub/compose.yaml"
services:
  b:
    image: docker.io/library/alpine:3.25
```

{/* lab: file=compose.yaml check=compose-config */}

```yaml title="compose.yaml"
include:
  - sub/compose.yaml
services:
  a:
    image: docker.io/library/alpine:3.25
```

{/* lab: file=prod.yml check=compose-config */}

```yaml title="prod.yml"
services:
  a:
    image: docker.io/library/alpine:3.25
```

{/* lab: file=other/compose.yaml */}

```yaml title="other/compose.yaml"
services: {}
```

{/* lab: exit=nonzero */}

```sh
cat other/compose.yaml >/dev/null
compose() { [ "$2" = compose.yaml ]; }
compose -f compose.yaml up
compose -f other/compose.yaml up
```
EOF
sed 's/^include:$/x-include:/' "$C/fx/guides/compose-more.mdx" >"$C/fx/guides/compose-noinclude.mdx"
cat >"$C/fx/guides/host.mdx" <<'EOF'
---
title: 主機
description: fixture
lab:
  env: host
---

```sh
test "$HOME" != "$(getent passwd "$(id -un)" | cut -d: -f6)" && echo own-home
env | grep -c SSH_AUTH_SOCK || true
ssh -G 192.0.2.1 | grep '^userknownhostsfile'
s=su
command -v "${s}do"
"${s}do" true; echo "rc=$?"
```

```text
own-home
0
userknownhostsfile …/home/.ssh/known_hosts
…/bin/sudo
sudo is not available in the host profile
rc=126
```
EOF
sed 's/^"${s}do" true; echo "rc=$?"$/sudo true/' "$C/fx/guides/host.mdx" >"$C/fx/guides/host-sudo.mdx"
cat >"$C/fx/guides/host-leftover.mdx" <<'EOF'
---
title: 留下 QEMU
description: fixture
lab:
  env: host
---

```sh
cp /usr/bin/bash ./qemu-system-x86_64
"$PWD/qemu-system-x86_64" -c 'read -rt 300 _ <> <(:)' >/dev/null 2>&1 &
```
EOF
cat >"$C/fx/guides/host-leftover-relative.mdx" <<'EOF'
---
title: 留下 QEMU，相對路徑
description: fixture
lab:
  env: host
---

```sh
cp /usr/bin/bash ./qemu-system-x86_64
./qemu-system-x86_64 -c 'read -rt 300 _ <> <(:)' >/dev/null 2>&1 &
```
EOF
cat >"$C/fx/guides/numbers.mdx" <<'EOF'
---
title: 數字
description: fixture
lab:
  env: host
---

{/* lab: id=m1 */}

```sh
printf 'kvm: boot 6 s, run 12.5 s\ntcg: boot 16 s, run 250.0 s\n'
```

{/* lab: id=m2 */}

```sh
echo "ratio 20.0"
```

{/* lab: numbers=m1 */}

| 模式 | 開機 | 執行 |
| --- | --- | --- |
| KVM，qcow2 | 6 | 12.5 |
| TCG | 16 | 250.0 |

{/* lab: numbers=m2 */}

| 比較 | 比例 |
| --- | --- |
| TCG 與 KVM | 20.0 |
EOF
sed 's/^{\/\* lab: numbers=m2 \*\/}$/{\/* lab: numbers=m1 *\/}/' "$C/fx/guides/numbers.mdx" >"$C/fx/guides/numbers-other.mdx"
sed '0,/^{\/\* lab: numbers=m1 \*\/}$/s//{\/* lab: numbers=m9 *\/}/' "$C/fx/guides/numbers.mdx" >"$C/fx/guides/numbers-noid.mdx"
sed 's/^| TCG 與 KVM | 20.0 |$/| TCG 與 KVM | 20.0 |\n| 差距 | 237.5 |/' "$C/fx/guides/numbers.mdx" >"$C/fx/guides/numbers-derived.mdx"
sed 's/^{\/\* lab: numbers=m2 \*\/}$/{\/* lab: numbers=m2 *\/}\n\nThe table is missing./' "$C/fx/guides/numbers.mdx" | sed '/^| 比較 | 比例 |$/,$d' >"$C/fx/guides/numbers-notable.mdx"
sed -e 's/^| KVM，qcow2 | 6 | 12.5 |$/| KVM，qcow2 | 6 | 250.0 |/' -e 's/^| TCG | 16 | 250.0 |$/| TCG | 16 | 12.5 |/' "$C/fx/guides/numbers.mdx" >"$C/fx/guides/numbers-swapped.mdx"
sed '/^{\/\* lab: numbers=m2 \*\/}$/d' "$C/fx/guides/numbers.mdx" >"$C/fx/guides/numbers-unmarked.mdx"
cat >"$C/fx/guides/numbers-units.mdx" <<'EOF'
---
title: 帶單位的數字
description: fixture
lab:
  env: host
---

{/* lab: id=m1 */}

```sh
echo '3 runs: mem 512M, ratio 2.5x'
```

{/* lab: numbers=m1 */}

| SHA-256，3 次 | 記憶體 | 比例 |
| --- | --- | --- |
| KVM，qcow2 | 512M | 2.5x |
EOF
sed 's/^| SHA-256，3 次 /| SHA-256，4 次 /' "$C/fx/guides/numbers-units.mdx" >"$C/fx/guides/numbers-header.mdx"
sed 's/| 512M |/| 256M |/' "$C/fx/guides/numbers-units.mdx" >"$C/fx/guides/numbers-size.mdx"
sed 's/| 2.5x |$/| 2.6x |/' "$C/fx/guides/numbers-units.mdx" >"$C/fx/guides/numbers-factor.mdx"
sed 's/| 512M |/| 4vCPU |/' "$C/fx/guides/numbers-units.mdx" >"$C/fx/guides/numbers-suffix.mdx"
sed 's/| 512M |/| mem-512 |/' "$C/fx/guides/numbers-units.mdx" >"$C/fx/guides/numbers-hyphen.mdx"
for lang in bash shell; do
  sed "s/^\`\`\`sh$/\`\`\`$lang/" "$C/fx/guides/base.mdx" >"$C/fx/guides/lang-$lang.mdx"
done
sed '0,/^```sh$/s//{\/* lab: at=host *\/}\n```sh/' "$C/fx/guides/base.mdx" >"$C/fx/guides/at-host.mdx"
cat >"$C/fx/guides/work-tool.mdx" <<'EOF'
---
title: 工作目錄中的工具
description: fixture
lab:
  env: plain
  versions: [./actionlint]
---

```sh
mkdir -p ~/work && cd ~/work
printf '#!/bin/sh\necho 9.8.7\n' >actionlint
chmod +x actionlint
./actionlint -version
```

## 清理

```sh
cd && rm -r ~/work
```
EOF
sed 's/^echo 9.8.7/&/; s/^chmod +x actionlint$/rm actionlint/; s/^\.\/actionlint -version$/true/' "$C/fx/guides/work-tool.mdx" >"$C/fx/guides/work-tool-missing.mdx"
page() { # name block [directive]
  printf -- '---\ntitle: %s\ndescription: fixture\nlab:\n  env: plain\n---\n\n%s```sh\n%s\n```\n' \
    "$1" "${3:+{/* lab: $3 */\}$'\n'}" "$2" >"$C/fx/guides/$1.mdx"
}
page exit-one false
page exit-first $'false\ntrue'
page exit-unmet true exit=nonzero
page exit-met $'true\nfalse' exit=nonzero
# The token is made at run time, so no file holds one.
page leak "echo glrt-$(tr -dc A-Za-z0-9 </dev/urandom | head -c 24)"
cat >"$C/fx/guides/compose-user.mdx" <<'EOF'
---
title: 使用 Compose 檔案的頁面
description: fixture
lab:
  env: plain
  requires:
    - fx/guides/compose-files
---

```sh
true
```
EOF
commit fixtures
list fx $'fx/guides/base.mdx\tguide\t1\trun' $'fx/guides/good.mdx\tguide\t1\trun'

export HANDBOOK_LAB_BACKEND=local
result "local: base page runs" pass "$(outcome "${RUN[@]}" run fx/guides/base)"
result "local: good page with requires runs" pass "$(outcome "${RUN[@]}" run fx/guides/good)"
"${RUN[@]}" --stamp fx/guides/base >/dev/null && "${RUN[@]}" --stamp fx/guides/good >/dev/null
commit stamps
result "stamp names the skipped block" pass "$(outcome grep -q '略過 1 個區塊' "$C/fx/guides/good.mdx")"
result "stamp counts the replaced value" pass "$(outcome grep -q '，取代 2 個讀者自訂值，略過' "$C/fx/guides/good.mdx")"
for n in exit-one exit-first exit-unmet; do
  result "$n: a wrong exit code fails the run" fail "$(outcome "${RUN[@]}" run "fx/guides/$n")"
  grep -q '  fx/guides/.*exit codes \[' "$TMP/last.log" || result "  reason names the exit codes" yes no
done
result "exit-met: the last command fails as the page says: run passes" pass "$(outcome "${RUN[@]}" run fx/guides/exit-met)"
"${RUN[@]}" run fx/guides/leak >"$TMP/last.log" 2>&1
result "a token on the page: run exits 3" 3 "$?"
result "  no transcript is written" no "$([[ -e $STATE/transcripts/fx__guides__leak ]] && echo yes || echo no)"
"${RUN[@]}" run fx/guides/exit-met >/dev/null 2>&1 && rm "$STATE/transcripts/fx__guides__exit-met/1.json"
"${RUN[@]}" run fx/guides/exit-met >/dev/null 2>&1
result "a new transcript does not overwrite one after a gap" "2.json 3.json" "$(find "$STATE/transcripts/fx__guides__exit-met" -name "*.json" -printf "%f\n" | sort | xargs)"
result "pages verdict on the stamped pages" pass "$(outcome "${VERDICT[@]}" pages fx)"
mkdir -p "$C/fx/concepts"
cat >"$C/fx/concepts/idea.mdx" <<'EOF'
---
title: 不執行的概念頁
description: fixture
---

{/* lab: parse=expr */}

```nix
{ a = 1; }
```
EOF
commit concept
list fx $'fx/guides/base.mdx\tguide\t1\trun' $'fx/guides/good.mdx\tguide\t1\trun' $'fx/concepts/idea.mdx\tconcept\t1\tnone'
result "page without a run and a parsed nix block: pages verdict passes" pass "$(outcome "${VERDICT[@]}" pages fx)"
undo
list fx $'fx/guides/base.mdx\tguide\t1\trun' $'fx/guides/good.mdx\tguide\t1\trun'
review fx fx/guides/base
review fx fx/guides/good
result "reviews verdict on the reviewed pages" pass "$(outcome "${VERDICT[@]}" reviews fx)"

sed -i 's/^錯誤訊息:$/指令失敗時的錯誤訊息:/' "$C/fx/guides/good.mdx"
commit prose
result "prose change: pages verdict still passes" pass "$(outcome "${VERDICT[@]}" pages fx)"
result "prose change: reviews verdict fails" fail "$(outcome "${VERDICT[@]}" reviews fx)"
undo

sed -i 's/^echo debian$/echo debian-changed/' "$C/fx/guides/good.mdx"
commit code
result "code block changed after the run" fail "$(outcome "${VERDICT[@]}" pages fx)"
grep -q 'code blocks changed' "$TMP/last.log" || result "  reason names the code change" yes no
undo

sed -i 's/^echo base-ready > ~\/fx\/base.txt$/echo base-ready >> ~\/fx\/base.txt/' "$C/fx/guides/base.mdx"
commit prereq
result "prerequisite code block changed" fail "$(outcome "${VERDICT[@]}" pages fx)"
grep -q 'prerequisites changed' "$TMP/last.log" || result "  reason names the prerequisite" yes no
undo

sed -i 's/，20[0-9][0-9]-[0-9][0-9]-[0-9][0-9]\(，\|$\)/，1999-01-01\1/' "$C/fx/guides/good.mdx"
commit stamp
result "verification block differs from the transcript" fail "$(outcome "${VERDICT[@]}" pages fx)"
undo

mv "$STATE/transcripts/scans.tsv" "$TMP/scans.tsv"
result "transcript without a scan record" fail "$(outcome "${VERDICT[@]}" pages fx)"
mv "$TMP/scans.tsv" "$STATE/transcripts/scans.tsv"

result "expected output differs: run fails" fail "$(outcome "${RUN[@]}" run fx/guides/bad-expect)"
result "expected line is only part of an output line: run fails" fail "$(outcome "${RUN[@]}" run fx/guides/partial-expect)"
result "expected line with … for omitted text: run passes" pass "$(outcome "${RUN[@]}" run fx/guides/elided-expect)"
result "output line with a color reset code matches its expected line" pass "$(outcome "${RUN[@]}" run fx/guides/ansi-expect)"
list fx-expect $'fx/guides/base.mdx\tguide\t1\trun' $'fx/guides/bad-expect.mdx\tguide\t1\trun'
result "expected output differs: pages verdict fails" fail "$(outcome "${VERDICT[@]}" pages fx-expect)"
result "written file never read: run fails" fail "$(outcome "${RUN[@]}" run fx/guides/unread)"
grep -q 'never read' "$TMP/last.log" || result "  reason names the unread file" yes no
result "titled block without file=: run refuses" fail "$(outcome "${RUN[@]}" run fx/guides/no-file)"
result "one blank line after a directive: run passes" pass "$(outcome "${RUN[@]}" run fx/guides/blank-after-directive)"
result "two blank lines after a directive: run refuses" fail "$(outcome "${RUN[@]}" run fx/guides/two-blanks-after-directive)"
list fx-nofile $'fx/guides/no-file.mdx\tguide\t1\trun'
result "titled block without file=: pages verdict fails" fail "$(outcome "${VERDICT[@]}" pages fx-nofile)"
result "each file: written file read by a later command passes" pass \
  "$(outcome "${VERDICT[@]}" units fx --each-file 'app.*' --followed-by 'cat app\.conf')"
result "each file: no later matching command fails" fail \
  "$(outcome "${VERDICT[@]}" units fx --each-file 'app.*' --followed-by 'compose up')"
grep -q 'line [0-9]*: app.conf has no later passing' "$TMP/last.log" || result "  reason names the file" yes no
result "each file: no file matches the glob fails" fail \
  "$(outcome "${VERDICT[@]}" units fx --each-file 'compose*.yaml' --followed-by 'compose up')"
result "rewritten file whose earlier version was never read: run fails" fail "$(outcome "${RUN[@]}" run fx/guides/rewrite)"
grep -q 'written at line [0-9]* was never read' "$TMP/last.log" || result "  reason names the unread version" yes no
result "file replaced by a command that names it, never read: run fails" fail "$(outcome "${RUN[@]}" run fx/guides/replaced)"
grep -q 'file .*app.conf was never read (replaced)' "$TMP/last.log" || result "  reason names the replaced file" yes no
list fx-compose $'fx/guides/compose-files.mdx\tguide\t1\trun' $'fx/guides/compose-user.mdx\tguide\t1\trun'
result "compose fixture runs" pass "$(outcome "${RUN[@]}" run fx/guides/compose-files)"
result "compose user fixture runs" pass "$(outcome "${RUN[@]}" run fx/guides/compose-user)"
result "each file --compose: a file that no matching line loads fails" fail \
  "$(outcome "${VERDICT[@]}" units fx-compose --each-file 'compose*.yaml' --followed-by 'compose( -f \S+)* up' --compose)"
grep -q 'compose.override.yaml has no later passing .* that loads it' "$TMP/last.log" || result "  reason names the override file" yes no
result "each file --compose: the file that -f names passes" pass \
  "$(outcome "${VERDICT[@]}" units fx-compose --each-file 'compose.yaml' --followed-by 'compose( -f \S+)* up' --compose)"
result "each file --check: a file without that check fails" fail \
  "$(outcome "${VERDICT[@]}" units fx-compose --each-file 'compose.yaml' --followed-by 'compose( -f \S+)* up' --check compose-config)"
grep -q 'has no check=compose-config' "$TMP/last.log" || result "  reason names the check" yes no
result "require --page --compose-loads: the page's unit loads the file" pass \
  "$(outcome "${VERDICT[@]}" units fx-compose --require up-a --page fx/guides/compose-files --compose-loads compose.yaml)"
result "require --compose-loads: a file that the unit does not load fails" fail \
  "$(outcome "${VERDICT[@]}" units fx-compose --require up-a --page fx/guides/compose-files --compose-loads other.yaml)"
result "require --page: a unit of a prerequisite page does not count" fail \
  "$(outcome "${VERDICT[@]}" units fx-compose --require up-a --page fx/guides/compose-user)"
result "plan codes separated by commas" pass "$(outcome "${VERDICT[@]}" units fx,fx-compose --require up-a)"
result "each page: a page without a matching command fails" fail "$(outcome "${VERDICT[@]}" units fx --each-page --followed-by '^cat ')"
grep -q 'fx/guides/base: no passing command' "$TMP/last.log" || result "  reason names the page" yes no
result "each page: every page has a matching command" pass "$(outcome "${VERDICT[@]}" units fx --each-page --followed-by '^(cat|mkdir) ')"
result "each page: --page selects the pages" fail "$(outcome "${VERDICT[@]}" units fx --each-page --page guides/base --followed-by '^cat ')"
grep -q '1 run pages\|guides/base' "$TMP/last.log" || result "  reason names the selected page" yes no
result "each page: a glob without a page fails" fail "$(outcome "${VERDICT[@]}" units fx --each-page --page 'none/*' --followed-by '.')"
result "host: own home, no agent, ssh reads its own config, sudo refused" pass "$(outcome "${RUN[@]}" run fx/guides/host)"
mkdir -p "$TMP/cgroup$(cut -d: -f3 /proc/self/cgroup)"
for limit in max $((9 * 1024 ** 3)); do
  echo "$limit" >"$TMP/cgroup$(cut -d: -f3 /proc/self/cgroup)/memory.max"
  result "host: MemoryMax $limit is refused" fail "$(HANDBOOK_LAB_CGROUPS=$TMP/cgroup outcome "${RUN[@]}" run fx/guides/host)"
  grep -q 'only in a scope with MemoryMax of 8G or less' "$TMP/last.log" || result "  reason names the limit" yes no
done
result "host: a block with sudo is refused" fail "$(outcome "${RUN[@]}" run fx/guides/host-sudo)"
grep -q 'must not use sudo' "$TMP/last.log" || result "  reason names sudo" yes no
result "host: a QEMU process left running fails the run" fail "$(outcome "${RUN[@]}" run fx/guides/host-leftover)"
result "host: a QEMU process with only relative paths left running fails the run" fail "$(outcome "${RUN[@]}" run fx/guides/host-leftover-relative)"
grep -q 'left 1 QEMU process' "$TMP/last.log" || result "  reason names the process" yes no
result "host: the left process was stopped" no "$(pgrep -f "$STATE/virt/.*qemu-system-x86_64" >/dev/null && echo yes || echo no)"
mkdir -p "$TMP/realhome/.ssh" && printf 'old\n' >"$TMP/realhome/.ssh/known_hosts"
printf -- '---\ntitle: 改 known_hosts\ndescription: fixture\nlab:\n  env: host\n---\n\n```sh\necho new >>%s\n```\n' \
  "$TMP/realhome/.ssh/known_hosts" >"$C/fx/guides/host-known.mdx"
commit host-known
result "host: a change to the user's known_hosts fails the run" fail "$(HOME="$TMP/realhome" outcome "${RUN[@]}" run fx/guides/host-known)"
grep -q 'changed ~/.ssh/known_hosts' "$TMP/last.log" || result "  reason names known_hosts" yes no
for n in numbers numbers-other numbers-noid numbers-derived numbers-notable numbers-swapped numbers-unmarked numbers-units numbers-header numbers-size numbers-factor numbers-suffix numbers-hyphen; do "${RUN[@]}" run "fx/guides/$n" >/dev/null 2>&1; done
NUM=(units --numbers-from-transcript --at host)
result "numbers: each number is in its unit's output" pass "$(outcome "${VERDICT[@]}" "${NUM[@]}" "$C/fx/guides/numbers.mdx")"
result "numbers: a number only in another unit's output fails" fail "$(outcome "${VERDICT[@]}" "${NUM[@]}" "$C/fx/guides/numbers-other.mdx")"
grep -q '20.0 (比例) is not in the output of m1' "$TMP/last.log" || result "  reason names the number" yes no
result "numbers: a directive that names no unit fails" fail "$(outcome "${VERDICT[@]}" "${NUM[@]}" "$C/fx/guides/numbers-noid.mdx")"
grep -q "no unit 'm9'" "$TMP/last.log" || result "  reason names the unit" yes no
result "numbers: a derived number that no unit prints fails" fail "$(outcome "${VERDICT[@]}" "${NUM[@]}" "$C/fx/guides/numbers-derived.mdx")"
grep -q '237.5 (比例) is not in the output of m2' "$TMP/last.log" || result "  reason names the derived number" yes no
result "numbers: a directive without a table fails" fail "$(outcome "${VERDICT[@]}" "${NUM[@]}" "$C/fx/guides/numbers-notable.mdx")"
grep -q 'numbers=m2 is not followed by a table' "$TMP/last.log" || result "  reason names the directive" yes no
result "numbers: values swapped between rows fail" fail "$(outcome "${VERDICT[@]}" "${NUM[@]}" "$C/fx/guides/numbers-swapped.mdx")"
grep -q 'the numbers of this row are not on one output line of m1' "$TMP/last.log" || result "  reason names the row" yes no
result "numbers: a table with numbers and no directive fails" fail "$(outcome "${VERDICT[@]}" "${NUM[@]}" "$C/fx/guides/numbers-unmarked.mdx")"
grep -q 'a table with numbers has no numbers= directive' "$TMP/last.log" || result "  reason names the table" yes no
result "numbers: --at names another place fails" fail "$(outcome "${VERDICT[@]}" units --numbers-from-transcript --at local "$C/fx/guides/numbers.mdx")"
result "numbers: header numbers and numbers with a unit are in the output" pass "$(outcome "${VERDICT[@]}" "${NUM[@]}" "$C/fx/guides/numbers-units.mdx")"
result "numbers: a header number that no unit prints fails" fail "$(outcome "${VERDICT[@]}" "${NUM[@]}" "$C/fx/guides/numbers-header.mdx")"
grep -q ' 4 (SHA-256，4 次) is not in the output of m1' "$TMP/last.log" || result "  reason names the header number" yes no
result "numbers: a size such as 256M that no unit prints fails" fail "$(outcome "${VERDICT[@]}" "${NUM[@]}" "$C/fx/guides/numbers-size.mdx")"
grep -q ' 256 (記憶體) is not in the output of m1' "$TMP/last.log" || result "  reason names the size" yes no
result "numbers: a factor such as 2.6x that no unit prints fails" fail "$(outcome "${VERDICT[@]}" "${NUM[@]}" "$C/fx/guides/numbers-factor.mdx")"
grep -q ' 2.6 (比例) is not in the output of m1' "$TMP/last.log" || result "  reason names the factor" yes no
for n in "suffix 4vCPU" "hyphen mem-512"; do
  read -r page_name cell <<<"$n"
  result "numbers: $cell, which cannot be read, fails" fail "$(outcome "${VERDICT[@]}" "${NUM[@]}" "$C/fx/guides/numbers-$page_name.mdx")"
  grep -q "cannot read the number in '$cell'" "$TMP/last.log" || result "  reason names the cell" yes no
done
# A nix page records whether the build sandbox was on. A fake nix stands for the VM's.
mkdir -p "$TMP/fakebin-on" "$TMP/fakebin-off"
printf '#!/bin/sh\necho true\n' >"$TMP/fakebin-on/nix"
printf '#!/bin/sh\necho false\n' >"$TMP/fakebin-off/nix"
chmod +x "$TMP/fakebin-on/nix" "$TMP/fakebin-off/nix"
for state in on off; do
  printf -- '---\ntitle: nix %s\ndescription: fixture\nlab:\n  env: nix\n---\n\n```sh\necho %s\n```\n' "$state" "$state" >"$C/fx/guides/nix-$state.mdx"
done
commit nix-facts
PATH="$TMP/fakebin-on:$PATH" "${RUN[@]}" run fx/guides/nix-on >/dev/null 2>&1
PATH="$TMP/fakebin-off:$PATH" "${RUN[@]}" run fx/guides/nix-off >/dev/null 2>&1
list fx-nix-on $'fx/guides/nix-on.mdx\tguide\t1\trun'
list fx-nix-off $'fx/guides/nix-on.mdx\tguide\t1\trun' $'fx/guides/nix-off.mdx\tguide\t1\trun'
result "env fact: a page that ran with the sandbox on passes" pass "$(outcome "${VERDICT[@]}" units --env-fact sandbox=true fx-nix-on)"
result "env fact: a page that ran with the sandbox off fails" fail "$(outcome "${VERDICT[@]}" units --env-fact sandbox=true fx-nix-off)"
grep -q "fx/guides/nix-off: sandbox is 'false', not 'true'" "$TMP/last.log" || result "  reason names the page and the value" yes no
result "env fact: a page of another profile records no fact and fails" fail "$(outcome "${VERDICT[@]}" units --env-fact sandbox=true fx)"
result "replaced file named by a later command: run passes" pass "$(outcome "${RUN[@]}" run fx/guides/replaced-read)"
"${RUN[@]}" --stamp fx/guides/replaced-read >/dev/null && commit replaced-read
list fx-replaced $'fx/guides/base.mdx\tguide\t1\trun' $'fx/guides/replaced-read.mdx\tguide\t1\trun'
result "replaced file named by a later command: pages verdict passes" pass "$(outcome "${VERDICT[@]}" pages fx-replaced)"
list fx-more $'fx/guides/compose-more.mdx\tguide\t1\trun' $'fx/guides/compose-noinclude.mdx\tguide\t1\trun'
result "compose-more fixture runs" pass "$(outcome "${RUN[@]}" run fx/guides/compose-more)"
result "compose-noinclude fixture runs" pass "$(outcome "${RUN[@]}" run fx/guides/compose-noinclude)"
list fx-more $'fx/guides/compose-more.mdx\tguide\t1\trun'
"${VERDICT[@]}" units fx-more --each-file 'compose.yaml' --followed-by 'compose( -f \S+)* up' --compose >"$TMP/last.log" 2>&1
result "each file --compose: an included file passes" no "$(grep -q 'sub/compose.yaml' "$TMP/last.log" && echo yes || echo no)"
result "each file --compose: a load by a command that failed as expected does not count" yes \
  "$(grep -q 'other/compose.yaml has no later passing' "$TMP/last.log" && echo yes || echo no)"
result "each check: a checked file that no command loads fails" fail \
  "$(outcome "${VERDICT[@]}" units fx-more --each-check compose-config --followed-by 'compose( -f \S+)* (up|config)' --compose)"
grep -q 'prod.yml has no later passing' "$TMP/last.log" || result "  reason names the checked file" yes no
list fx-noinclude $'fx/guides/compose-noinclude.mdx\tguide\t1\trun'
"${VERDICT[@]}" units fx-noinclude --each-file 'compose.yaml' --followed-by 'compose( -f \S+)* up' --compose >"$TMP/last.log" 2>&1
result "each file --compose: a file that is not included fails" yes \
  "$(grep -q 'sub/compose.yaml has no later passing' "$TMP/last.log" && echo yes || echo no)"
result "replace value missing from its block: run refuses" fail "$(outcome "${RUN[@]}" run fx/guides/bad-replace)"
grep -q 'is not in the block' "$TMP/last.log" || result "  reason names the replace value" yes no
for lang in bash shell; do
  result "a $lang block: run refuses" fail "$(outcome "${RUN[@]}" run "fx/guides/lang-$lang")"
  grep -q "line 10: a $lang block does not run; mark a command block sh" "$TMP/last.log" || result "  reason names the block" yes no
done
result "at=host: run refuses" fail "$(outcome "${RUN[@]}" run fx/guides/at-host)"
grep -q "line 11: at=host is not a location" "$TMP/last.log" || result "  reason names the block" yes no
result "version of a tool in the work directory, which the cleanup removes: run passes" pass "$(outcome "${RUN[@]}" run fx/guides/work-tool)"
result "  the verification line names its version" pass "$(outcome grep -q '"stamp": "實機執行: local，actionlint 9.8.7，' "$STATE/transcripts/fx__guides__work-tool/1.json")"
result "version of a tool that is not in the work directory: run fails" fail "$(outcome "${RUN[@]}" run fx/guides/work-tool-missing)"
grep -q 'probe ./actionlint failed' "$TMP/last.log" || result "  reason names the tool" yes no
result "over 30% skipped: run fails" fail "$(outcome "${RUN[@]}" run fx/guides/skips)"
grep -q 'over 30%' "$TMP/last.log" || result "  reason names the skip limit" yes no

# --stale compares the version of a tool in the last PASS of each page with the newest PASS.
OLD=$TMP/stale-state
transcript() { # page number result version time
  mkdir -p "$OLD/transcripts/fx__guides__$1"
  printf '{"page": "fx/guides/%s", "result": "%s", "env": "Debian 13.2 VM", "versions": [["Podman", "%s"]], "started": "%s"}\n' \
    "$1" "$3" "$4" "$5" >"$OLD/transcripts/fx__guides__$1/$2.json"
}
stale() { HANDBOOK_LAB_DIR=$OLD "${RUN[@]}" --stale "$@" >"$TMP/last.log" 2>&1; }
stale podman
result "stale: no transcripts exits 0" 0 "$?"
grep -q '^no transcripts in ' "$TMP/last.log" || result "  reason names the missing transcripts" yes no
transcript base 1 PASS 5.4.2 2026-01-01T10:00:00+08:00
transcript good 1 PASS 5.4.2 2026-01-02T10:00:00+08:00
transcript good 2 PASS 5.8.0 2026-01-03T10:00:00+08:00
stale podman
result "stale: a page with an older version is listed" "fx/guides/base 5.4.2" "$(awk '/^fx/{print $1, $2}' "$TMP/last.log" | xargs)"
transcript base 2 FAIL 5.8.0 2026-01-04T10:00:00+08:00
stale podman
result "stale: a failed run does not renew a page" "fx/guides/base 5.4.2" "$(awk '/^fx/{print $1, $2}' "$TMP/last.log" | xargs)"
transcript base 3 PASS 5.8.0 2026-01-05T10:00:00+08:00
stale podman
result "stale: a passing run renews it" "" "$(awk '/^fx/{print $1, $2}' "$TMP/last.log" | xargs)"
result "stale: an unknown tool fails" fail "$(HANDBOOK_LAB_DIR=$OLD outcome "${RUN[@]}" --stale no-such-tool)"

# distro= runs a block only on its distribution; run --env picks the profile and keeps its
# transcript apart from the page's own runs.
units_of() { # transcript -> "text:result:reason" for the echo debian/arch blocks
  python3 -c 'import json,sys
for u in json.load(open(sys.argv[1]))["units"]:
    if u["text"].strip() in ("echo debian", "echo arch"):
        print(u["text"].strip().split()[1], u["result"], u.get("reason", ""), sep=":")' "$1"
}
D=$STATE/transcripts/fx__guides__distro
result "distro: page profile runs the debian block" pass "$(outcome "${RUN[@]}" run fx/guides/distro)"
result "  debian runs, arch is other-distro" "debian:PASS: arch:SKIP:other-distro" "$(units_of "$D/1.json" | xargs)"
result "distro: run --env parity-manual" pass "$(outcome "${RUN[@]}" run fx/guides/distro --env parity-manual)"
result "  arch runs, debian is other-distro" "debian:SKIP:other-distro arch:PASS:" "$(units_of "$D/env-parity-manual-1.json" | xargs)"
result "  env run writes no stamp" "" "$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["stamp"])' "$D/env-parity-manual-1.json")"
"${RUN[@]}" --stamp fx/guides/distro >"$TMP/last.log" 2>&1
result "  stamp still comes from the page's own run" pass "$(outcome grep -q '^實機執行: local，' "$C/fx/guides/distro.mdx")"
fixture_git checkout -q -- "$C/fx/guides/distro.mdx"
"${RUN[@]}" --stamp fx/guides/distro >/dev/null 2>&1 && commit distro-stamp
list fx-env $'fx/guides/distro.mdx\tguide\t1\trun\t\tparity-manual'
result "listed env run is current: pages verdict passes" pass "$(outcome "${VERDICT[@]}" pages fx-env)"
mv "$D/env-parity-manual-1.json" "$TMP/env.json"
result "listed env run missing: pages verdict fails" fail "$(outcome "${VERDICT[@]}" pages fx-env)"
mv "$TMP/env.json" "$D/env-parity-manual-1.json"
sed -i 's/^echo arch$/echo arch linux/' "$C/fx/guides/distro.mdx"
"${RUN[@]}" run fx/guides/distro >/dev/null 2>&1 && "${RUN[@]}" --stamp fx/guides/distro >/dev/null 2>&1 && commit distro-change
result "code changed after the env run: pages verdict fails" fail "$(outcome "${VERDICT[@]}" pages fx-env)"
grep -q '(env parity-manual)' "$TMP/last.log" || result "  reason names the env run" yes no
undo && undo && rm -f "$D/2.json"
result "unknown distro: run refuses" fail "$(outcome "${RUN[@]}" run fx/guides/bad-distro)"
grep -q "distro 'fedora'" "$TMP/last.log" || result "  reason names the distro" yes no

# Scans: every file needs a clean ledger row for its current content.
O=$STATE/observations
mkdir -p "$O" && echo "plain observation" >"$O/a.txt"
result "scans: transcripts are recorded" pass "$(outcome "${VERDICT[@]}" scans "$STATE/transcripts")"
result "scans: unrecorded file fails" fail "$(outcome "${VERDICT[@]}" scans "$O")"
python3 "$HERE/labscan.py" record "$STATE/transcripts/scans.tsv" n/a "$O/a.txt" >/dev/null
result "scans: recorded file passes" pass "$(outcome "${VERDICT[@]}" scans "$O")"
echo "changed" >>"$O/a.txt"
result "scans: file changed after its record fails" fail "$(outcome "${VERDICT[@]}" scans "$O")"
# The guest and labscan.py mask the same forms. A mask that ends early leaves the signature of a JWT.
# The parts are joined at run time, so no file holds a token.
word=abcdefghijklmnopqrst
jwt=eyJ$word.eyJ$word.${word}-_x
for token in "glrt-$word" gh{p,o,u,s,r}_"$word" "github_pat_$word" "ghs_123_$word.bbbbbbbb-cccc.dddd" \
  "ghs_123_$jwt" "$jwt" "X_ghs_$word" "Xglrt-$word"; do
  printf 'token %s end\n' "$token" >"$O/a.txt"
  python3 "$HERE/labscan.py" record "$STATE/transcripts/scans.tsv" n/a "$O/a.txt" >/dev/null
  result "scans: recorded file with a token fails: ${token:0:16}" fail "$(outcome "${VERDICT[@]}" scans "$O")"
  prefix=$(grep -oE '^X?_?(glrt-|gh[pousr]_|github_pat_)' <<<"$token")
  result "  labscan.py masks it to its end" "token ${prefix}[masked] end" "$(python3 "$HERE/labscan.py" mask <"$O/a.txt")"
  result "  the guest masks it to its end" "token ${prefix}[masked] end" "$(
    jq -n --arg command "cat '$O/a.txt'" '{op: "probe", command: $command}' |
      LAB_GUEST_LOCAL=1 LAB_GUEST_BASE=$TMP/guest python3 "$HERE/guest.py" | jq -r .output
  )"
done
rm -rf "$O"

# Job logs: time stamps, stream markers, colors and section markers are removed.
trace_case() {
  python3 - "$HERE/gitlab" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
from labgitlab import normalize_trace
raw = ("2026-12-14T10:00:00.123456Z 00O Running with gitlab-runner 19.5.3\n"
       "2026-12-14T10:00:01.000001Z 00O section_start:1765706401:step_script\r\x1b[0K\x1b[0K\x1b[36;1mExecuting \"step_script\" stage of the job script\x1b[0;m\n"
       "2026-12-14T10:00:01.200000Z 00O \x1b[32;1m$ cat /sys/fs/cgroup/cpu.max\x1b[0;m\n"
       "2026-12-14T10:00:01.300000Z 01E+100000 100000\n"
       "2026-12-14T10:00:02.000000Z 00O section_end:1765706402:step_script\r\x1b[0K\x1b[32;1mJob succeeded\x1b[0;m\n")
want = ["Running with gitlab-runner 19.5.3", 'Executing "step_script" stage of the job script',
        "$ cat /sys/fs/cgroup/cpu.max", "100000 100000", "Job succeeded"]
got = normalize_trace(raw)
print(got)
sys.exit(0 if got == want else 1)
PY
}
result "job log lines lose time stamps and markers" pass "$(outcome trace_case)"

# GitHub workflows: rules for linked files, and the check that each workflow block needs.
workflow_case() { # timeout-line uses-ref
  python3 - "$HERE" "$1" "$2" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
from verdict import workflow_problems
text = f"on: push\njobs:\n  a:\n    runs-on: x\n{sys.argv[2]}\n    steps:\n      - uses: {sys.argv[3]}\n  b:\n    uses: ./.github/workflows/c.yml\n"
found = workflow_problems(text)
print(found)
sys.exit(1 if found else 0)
PY
}
PIN=actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
result "workflow rules: time limit and pinned action pass" pass "$(outcome workflow_case '    timeout-minutes: 5' $PIN)"
result "workflow rules: an expression as time limit passes" pass "$(outcome workflow_case '    timeout-minutes: ${{ matrix.limit }}' $PIN)"
result "workflow rules: missing time limit fails" fail "$(outcome workflow_case '' $PIN)"
result "workflow rules: action by tag fails" fail "$(outcome workflow_case '    timeout-minutes: 5' actions/checkout@v6)"

workflow_page() { # directive
  cat >"$C/fx/guides/wf.mdx" <<EOF2
---
title: wf
description: fixture
---

$1

\`\`\`yaml
on: push
jobs:
  a:
    runs-on: ubuntu-latest
    steps:
      - run: echo a
\`\`\`
EOF2
  commit wf
}
list fx-wf $'fx/guides/wf.mdx\tguide\t1\tnone'
workflow_page '{/* lab: check=actionlint */}'
result "workflow block with a check passes" pass "$(outcome "${VERDICT[@]}" units fx-wf --workflows-have-check)"
undo
workflow_page '文字'
result "workflow block without a check fails" fail "$(outcome "${VERDICT[@]}" units fx-wf --workflows-have-check)"
undo

# Pipeline jobs: a wanted status, and a job that must not be there.
jobs_case() { # jobs absent
  python3 - "$HERE/gitlab" "$1" "$2" <<'PY'
import argparse, sys
sys.path.insert(0, sys.argv[1])
from labgitlab import check_jobs
args = argparse.Namespace(jobs=[sys.argv[2]], absent=[sys.argv[3]])
jobs = [{"name": "test", "status": "success"}, {"name": "build: [x]", "status": "failed"}]
sys.exit(0 if check_jobs(args, jobs) else 1)
PY
}
result "pipeline jobs: status and absence hold" pass "$(outcome jobs_case test:success publish)"
result "pipeline jobs: wrong status fails" fail "$(outcome jobs_case test:failed publish)"
result "pipeline jobs: present job fails absence" fail "$(outcome jobs_case test:success test)"
result "pipeline jobs: matrix job fails absence" fail "$(outcome jobs_case test:success build)"

# A pipeline that GitLab makes without jobs: its error is in the output, and error= checks it.
error_case() { # wanted jobs
  python3 - "$HERE/gitlab" "$1" "$2" <<'PY'
import json, sys
sys.path.insert(0, sys.argv[1])
import labgitlab

message = "'unit' job needs 'build' job, but 'build' does not exist in the pipeline."
wanted, jobs = sys.argv[2], json.loads(sys.argv[3])

class Api:
    project = 1

    def call(self, method, path, body=None, raw=False):
        if "/repository/commits/" in path:
            return {"id": "c" * 40}

        if path.endswith("/trace"):
            return ""

        if "/jobs?" in path:
            return jobs

        if "/pipelines?" in path:
            return [{"id": 7, "status": "failed", "source": "push"}]

        return {"id": 7, "yaml_errors": None}

    def graphql(self, query):
        nodes = [{"content": message}] if "Ci::Pipeline/7" in query else []

        return {"projects": {"nodes": [{"pipeline": {"errorMessages": {"nodes": nodes}}}]}}

labgitlab.Api = Api
sys.argv = ["labgitlab.py", "pipeline", "--last", "--status", "failed", "--error", wanted]
sys.exit(labgitlab.main())
PY
}
result "pipeline error: the wanted text passes" pass "$(outcome error_case "but 'build' does not exist" '[]')"
result "pipeline error: the output has the whole message" 1 "$(error_case x '[]' | grep -cF "pipeline error: 'unit' job needs 'build' job, but 'build' does not exist in the pipeline.")"
result "pipeline error: another text fails" fail "$(outcome error_case "jobs config should contain" '[]')"
result "pipeline error: a pipeline with a job fails" fail "$(outcome error_case "but 'build' does not exist" '[{"id": 1, "name": "build", "status": "failed"}]')"

# The second project and the Catalog project, against a GitLab that records the calls.
catalog_case() { # known: true if the second project exists; errors of the Catalog mutation
  python3 - "$HERE/gitlab" "$TMP/gitlab-state" "$1" "$2" <<'PY'
import argparse, json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import labgitlab

known, errors = json.loads(sys.argv[3]), json.loads(sys.argv[4])
labgitlab.STATE = Path(sys.argv[2])
(labgitlab.STATE / "runners").mkdir(parents=True, exist_ok=True)
(labgitlab.STATE / "runners" / "one.id").write_text("5\n")

class Api:
    project = 1

    def call(self, method, path, body=None, raw=False):
        print(method, path)
        if method == "GET" and not known:
            raise SystemExit(f"{method} {path}: HTTP 404")

        return {"id": 9, "path_with_namespace": "root/lab"}

    def graphql(self, query):
        return {"catalogResourcesCreate": {"errors": errors if '"root/lab"' in query else ["path"]}}

print("project", labgitlab.second_project(Api(), "other"))
args = argparse.Namespace(action="set-catalog", description="text")
sys.exit(labgitlab.project_action(Api(), args))
PY
}
result "second project: the first use creates it" pass "$(outcome catalog_case false '[]')"
result "  with the runners of the lab" 1 "$(grep -c '^POST /projects/9/runners$' "$TMP/last.log")"
result "second project: a later use finds it" pass "$(outcome catalog_case true '[]')"
result "  it is not created again" 0 "$(grep -c '^POST' "$TMP/last.log")"
result "set-catalog: an error of GitLab fails" fail "$(outcome catalog_case true '["no description"]')"

# parity-check: a fake runnerctl repo, a comparison table and two snapshots.
FAKE=$TMP/runnerctl
mkdir -p "$FAKE/src/runnerctl"
printf '"""model"""\n\ndef validate_instances(instances):\n    return instances\n' >"$FAKE/src/runnerctl/model.py"
git -C "${FAKE:?}" init -q && git -C "${FAKE:?}" add -A && git -C "${FAKE:?}" -c user.email=f@example.test -c user.name=f commit -q -m init && git -C "${FAKE:?}" tag v0.4.6
SHA=$(git -C "$FAKE" rev-parse HEAD)
printf 'id\tpath\tsymbol\tproof\tpage\nP01\tsrc/runnerctl/model.py\tdef validate_instances(\tread\tx\n' >"$TMP/matrix.tsv"
parity_page() { # verdict sha line [proof]
  cat <<EOF2
| 編號 | 能力 | 判定 | 依據 | 手動指南 | runnerctl |
| --- | --- | --- | --- | --- | --- |
| P01 | 宣告驗證 | $1 | ${4-只以閱讀為據} | [檢查清單](/handbook/zh-tw/ci/gitlab-runner/guides/x/#y) | [\`model.py\`](https://github.com/example/gitlab-runnerctl/blob/$2/src/runnerctl/model.py#L$3) |

## 差異

| 項目 | 手動 | runnerctl |
| --- | --- | --- |
| \`unit.restart\` | always | on-failure |
EOF2
}
PARITY=(env RUNNERCTL_REPO="$FAKE" python3 "$HERE/parity-check.py")
parity_page 不涵蓋 "$SHA" 3 >"$TMP/parity.mdx"
result "parity table: complete row passes" pass "$(outcome "${PARITY[@]}" table "$TMP/parity.mdx" "$TMP/matrix.tsv" v0.4.6)"
parity_page "" "$SHA" 3 >"$TMP/parity.mdx"
result "parity table: blank verdict fails" fail "$(outcome "${PARITY[@]}" table "$TMP/parity.mdx" "$TMP/matrix.tsv" v0.4.6)"
parity_page 不涵蓋 "$(printf '%040d' 0)" 3 >"$TMP/parity.mdx"
result "parity table: wrong commit fails" fail "$(outcome "${PARITY[@]}" table "$TMP/parity.mdx" "$TMP/matrix.tsv" v0.4.6)"
parity_page 不涵蓋 "$SHA" 1 >"$TMP/parity.mdx"
result "parity table: line without the symbol fails" fail "$(outcome "${PARITY[@]}" table "$TMP/parity.mdx" "$TMP/matrix.tsv" v0.4.6)"
parity_page 不涵蓋 "$SHA" 3 "lab 實測" >"$TMP/parity.mdx"
result "parity table: lab proof on a read row fails" fail "$(outcome "${PARITY[@]}" table "$TMP/parity.mdx" "$TMP/matrix.tsv" v0.4.6)"
parity_page 不涵蓋 "$SHA" 3 "" >"$TMP/parity.mdx"
result "parity table: missing proof fails" fail "$(outcome "${PARITY[@]}" table "$TMP/parity.mdx" "$TMP/matrix.tsv" v0.4.6)"
parity_page 不涵蓋 "$SHA" 3 >"$TMP/parity.mdx"
BASE_HASH=$("${RUN[@]}" --hash fx/guides/base | awk '/^exec/{print $2}')
snapshot() { # dir restart hash
  mkdir -p "$TMP/$1"
  printf '{"page": "fx/guides/base", "exec_hash": "%s", "items": {"unit.restart": "%s", "account.locked": "L"}}\n' "$3" "$2" >"$TMP/$1/state.json"
}
snapshot sa always "$BASE_HASH"
snapshot sb on-failure "$BASE_HASH"
result "parity diff: listed difference passes" pass "$(outcome "${PARITY[@]}" diff "$TMP/sa" "$TMP/sb" "$TMP/parity.mdx")"
snapshot sb always "$BASE_HASH"
result "parity diff: listed but equal fails" fail "$(outcome "${PARITY[@]}" diff "$TMP/sa" "$TMP/sb" "$TMP/parity.mdx")"
snapshot sb on-failure "$BASE_HASH"
sed -i 's/"L"/"P"/' "$TMP/sb/state.json"
result "parity diff: unlisted difference fails" fail "$(outcome "${PARITY[@]}" diff "$TMP/sa" "$TMP/sb" "$TMP/parity.mdx")"
snapshot sb on-failure "$(printf '%064d' 0)"
result "parity diff: stale page hash fails" fail "$(outcome "${PARITY[@]}" diff "$TMP/sa" "$TMP/sb" "$TMP/parity.mdx")"

# Checkers run on the host; the page needs no lab.
cat >"$C/fx/guides/checks.mdx" <<'EOF2'
---
title: 檢查器
description: fixture
---

{/* lab: parse=attrs */}
```nix
services.nginx.enable = true;
```

{/* lab: file=flake.nix check=nix-parse */}
```nix title="flake.nix"
{ outputs = { self }: { }; }
```

{/* lab: file=.github/workflows/validate.yml check=actionlint */}
```yaml title=".github/workflows/validate.yml"
name: Validate
on: push
jobs:
  test:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - run: echo ok
```

{/* lab: file=compose.yaml check=compose-config */}
```yaml title="compose.yaml"
services:
  web:
    image: docker.io/library/nginx:1.29
    ports:
      - "8080:80"
```
EOF2
result "checkers accept valid blocks" pass "$(outcome "${RUN[@]}" --check-only fx/guides/checks)"
sed 's/services.nginx.enable = true;/services.nginx.enable = ;/' "$C/fx/guides/checks.mdx" >"$C/fx/guides/checks-nix.mdx"
result "nix parse rejects a broken snippet" fail "$(outcome "${RUN[@]}" --check-only fx/guides/checks-nix)"
result "check-only counts the parsed nix blocks of all its pages" yes "$(
  "${RUN[@]}" --check-only fx/guides/checks fx/guides/checks >"$TMP/last.log" 2>&1
  grep -q '^已解析的 nix 區塊數: 4$' "$TMP/last.log" && echo yes || echo no
)"
sed 's/^services.nginx.enable = true;$/services.nginx.package = pkgs.nginx;/' "$C/fx/guides/checks.mdx" >"$C/fx/guides/checks-nofree.mdx"
result "nix parse rejects a variable that free= does not declare" fail "$(outcome "${RUN[@]}" --check-only fx/guides/checks-nofree)"
sed -e 's/^services.nginx.enable = true;$/services.nginx.package = pkgs.nginx;/' -e 's/^{\/\* lab: parse=attrs \*\/}$/{\/* lab: parse=attrs free=pkgs *\/}/' "$C/fx/guides/checks.mdx" >"$C/fx/guides/checks-free.mdx"
result "nix parse accepts a variable that free= declares" pass "$(outcome "${RUN[@]}" --check-only fx/guides/checks-free)"
printf -- '---\ntitle: show\ndescription: fixture\n---\n\n{/* lab: show=flake.nix */}\n```nix title="flake.nix"\n{ }\n```\n' >"$C/fx/guides/checks-show.mdx"
result "a nix excerpt without parse= is a page problem" fail "$(outcome "${RUN[@]}" --check-only fx/guides/checks-show)"
grep -q 'a nix excerpt needs parse=' "$TMP/last.log" || result "  reason names parse=" yes no
sed 's/    runs-on: ubuntu-latest/    runs-on: [ubuntu-latest/' "$C/fx/guides/checks.mdx" >"$C/fx/guides/checks-gha.mdx"
result "actionlint rejects a broken workflow" fail "$(outcome "${RUN[@]}" --check-only fx/guides/checks-gha)"
sed 's/    image: docker.io/    imagee: docker.io/' "$C/fx/guides/checks.mdx" >"$C/fx/guides/checks-compose.mdx"
result "compose config rejects a broken file" fail "$(outcome "${RUN[@]}" --check-only fx/guides/checks-compose)"

python3 -S "$HERE/format-check.py" verify >"$TMP/last.log" 2>&1
result "without PyYAML a tool names it in one line" "1 1" "$? $(grep -c 'needs PyYAML' "$TMP/last.log")$(sed 1d "$TMP/last.log")"

# check-host sees lab footprints in a temporary HOME.
mkdir -p "$TMP/home/.ssh" "$TMP/home/.config/systemd/user"
echo '[127.0.0.1]:22801 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFixtureKeyFixtureKeyFixtureKeyFixtureKe' >"$TMP/home/.ssh/known_hosts"
printf '[Service]\nExecStart=/var/tmp/handbook-lab/x\n' >"$TMP/home/.config/systemd/user/fixture.service"
# A copy of bash stands in for QEMU. `sleep` is a link to a multi-call binary on some systems, which
# does not run under another name.
mkdir -p "$TMP/no-lab/virt/fx/home" && cp /usr/bin/bash "$TMP/no-lab/qemu-system-x86_64"
(cd "$TMP/no-lab/virt/fx/home" && HOME=$PWD exec ../../../qemu-system-x86_64 -c 'read -rt 60 _ <> <(:)' >/dev/null 2>&1) &
fake_qemu=$!
HANDBOOK_LAB_HOME=$TMP/home HANDBOOK_LAB_DIR=$TMP/no-lab bash "$HERE/lab.sh" check-host >"$TMP/check-host.log" 2>&1
kill "$fake_qemu" 2>/dev/null
wait "$fake_qemu" 2>/dev/null
result "check-host reports the planted known_hosts entry" 1 "$(grep -c '^FAIL  lab entry in known_hosts' "$TMP/check-host.log")"
result "check-host reports the planted user unit" 1 "$(grep -c '^FAIL  lab user unit' "$TMP/check-host.log")"
result "check-host reports a QEMU process with a HOME in the lab, named by relative paths" 1 "$(grep -c '^FAIL  lab QEMU process' "$TMP/check-host.log")"
mkdir -p "$TMP/home2/.ssh"
echo '[127.0.0.1]:2223 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFixtureKeyFixtureKeyFixtureKeyFixtureKe' >"$TMP/home2/.ssh/known_hosts"
HANDBOOK_LAB_HOME=$TMP/home2 HANDBOOK_LAB_DIR=$TMP/no-lab bash "$HERE/lab.sh" check-host >"$TMP/check-host2.log" 2>&1
result "check-host reports a known_hosts entry of a host page port" 1 "$(grep -c '^FAIL  lab entry in known_hosts' "$TMP/check-host2.log")"

# A failed `up` must not leave the VMs that did start.
unset HANDBOOK_LAB_BACKEND
printf '#!/bin/sh\necho "$1" >>"%s"\n[ "$1" != up ]\n' "$TMP/lab-calls" >"$TMP/fake-lab.sh" && chmod +x "$TMP/fake-lab.sh"
result "up fails: run fails" fail "$(HANDBOOK_LAB_SH=$TMP/fake-lab.sh outcome "${RUN[@]}" run fx/guides/exit-one)"
result "  the lab is taken down" "down up down" "$(xargs <"$TMP/lab-calls")"

# The git hook hands the token over on stdin only. A fake lab.sh records each argument list.
cat >"$TMP/git-lab.sh" <<'SH'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$GIT_HOOK_LOG"
[[ $1 == vms ]] && echo gitlab
[[ $* == *"labgitlab.py api-token"* ]] && echo synthetic-token-value
[[ $1 == vms || $* == *"labgitlab.py api-token"* ]] || cat >>"$GIT_HOOK_LOG.stdin"
exit 0
SH
chmod +x "$TMP/git-lab.sh"
export GIT_HOOK_LOG=$TMP/git-hook.log
result "git hook: clone passes" pass "$(LAB_SH=$TMP/git-lab.sh LAB_VM=x LAB_PROFILE=p LAB_ARG_DO=clone LAB_ARG_DIR=/x outcome "$HERE/hooks/git")"
result "git hook: the token goes to the VM on stdin" 1 "$(grep -c synthetic-token-value "$GIT_HOOK_LOG.stdin")"
result "git hook: the token is in no argument" 0 "$(grep -c synthetic-token-value "$GIT_HOOK_LOG")"
result "git hook: a ref that is an option fails" fail "$(LAB_SH=$TMP/git-lab.sh LAB_VM=x LAB_PROFILE=p LAB_ARG_DO=push LAB_ARG_DIR=/x LAB_ARG_REF=--repo=http://other.example/x.git outcome "$HERE/hooks/git")"

# Its part in the VM, with a stand-in for `git push` that asks for a password as Git does.
V=$TMP/git-vm
mkdir -p "$V/bin" "$V/home"
echo synthetic-token-value >"$V/git-token"
cat >"$V/bin/sudo" <<'SH'
#!/usr/bin/env bash
while [[ $1 == -* ]]; do
  [[ $1 == --user ]] && shift
  shift
done
exec env --unset=XDG_CONFIG_HOME HOME="$GIT_VM/home" "$@"
SH
cat >"$V/bin/git" <<'SH'
#!/usr/bin/env bash
[[ " $* " == *" push "* ]] || exec "$REAL_GIT" "$@"
echo pushed >>"$GIT_VM/pushes"
"$GIT_ASKPASS" "Password for 'http://oauth2@$PROMPT_HOST': " >"$GIT_VM/answer"
SH
chmod +x "$V/bin/sudo" "$V/bin/git"
git_push_case() { # origin host, host of the password prompt
  rm -rf "${V:?}/work" "${V:?}/pushes" "${V:?}/answer"
  git init --quiet "$V/work"
  git -C "$V/work" remote add origin "http://oauth2@$1/root/lab.git"
  REAL_GIT=$(command -v git) GIT_VM=$V PROMPT_HOST=$2 LAB_SECRETS=$V PATH=$V/bin:$PATH \
    bash -s -- push "$V/work" main <"$HERE/hooks/git-in-vm.sh"
}
result "git hook: a push to the lab project gets the token" pass "$(outcome git_push_case gitlab.example.com gitlab.example.com)"
result "  the answer is the token" synthetic-token-value "$(cat "$V/answer")"
result "git hook: an origin on another host fails" fail "$(outcome git_push_case other.example gitlab.example.com)"
result "  nothing was pushed" no "$([[ -e $V/pushes ]] && echo yes || echo no)"
result "git hook: a prompt of another host fails" fail "$(outcome git_push_case gitlab.example.com other.example)"
result "  it gets no token" "" "$(cat "$V/answer")"

result "ready-runner refuses a name with shell syntax" fail "$(LAB_SH=/bin/true LAB_VM=x LAB_ARG_NAME="a';b" outcome bash "$HERE/hooks/ready-runner")"
grep -q "bad runner name: a';b" "$TMP/last.log" || result "  reason names the runner" yes no

mkdir -p "$TMP/tools/images" && echo changed >"$TMP/tools/images/kind-0.33.0"
printf '#!/bin/sh\necho "$@" >>"%s"\n' "$TMP/tools/calls" >"$TMP/tools/lab.sh" && chmod +x "$TMP/tools/lab.sh"
result "kubernetes-tools refuses a file with another checksum" fail "$(HANDBOOK_LAB_DIR=$TMP/tools LAB_SH=$TMP/tools/lab.sh LAB_VM=x outcome bash "$HERE/hooks/kubernetes-tools")"
grep -q "wrong checksum: $TMP/tools/images/kind-0.33.0;" "$TMP/last.log" || result "  reason names the file" yes no
result "  nothing reaches the VM" no "$([[ -e $TMP/tools/calls ]] && echo yes || echo no)"

# The guest of this case has Bash as sh, as Arch has. The stand-in runs only the line that starts the canary.
W=$TMP/watch
mkdir -p "$W/bin" && ln -s "$(command -v bash)" "$W/bin/sh"
printf '#!/bin/bash\nexec "$@"\n' >"$W/bin/sudo"
printf '#!/bin/bash\necho fixture-%s\n' "$$" >"$W/bin/cat"
printf '#!/bin/bash\n[[ $3 != *lab-canary* ]] || PATH=%q:$PATH bash -c "$3"\n' "$W/bin" >"$W/lab.sh"
chmod +x "$W/bin/sudo" "$W/bin/cat" "$W/lab.sh"
LAB_SH=$W/lab.sh LAB_VM=x LAB_ARG_ACTION=start bash "$HERE/hooks/watch-cmdline" >"$TMP/last.log" 2>&1
sleep 0.5
result "watch-cmdline: the canary keeps its value when sh is Bash" pass "$(outcome pgrep -f "lab-canary-fixture-$$")"

# The github hook runs the host's gh on the scratch repo only. A fake gh, git and lab.sh record
# their calls, so a refused request must leave no record.
G=$TMP/github
mkdir -p "$G/bin"
cat >"$G/bin/gh" <<'SH'
#!/usr/bin/env bash
pages() { # the items of two pages, and what stands around the list of a page
  local first="$3[$1]$4"
  [[ $command != *--paginate* ]] && echo "$first" || echo "[$first, $3[$2]$4]"
}
command=$*
printf '%s\n' "$*" >>"$GH_LOG"
printf 'GH_REPO=%s GH_TOKEN=%s\n' "$GH_REPO" "${GH_TOKEN:-none}" >>"$GH_LOG.env"
case $* in
*registration-token*) echo '{"token": "synthetic-registration"}'; exit ;;
*'--method POST'* | *'--method DELETE'*) exit ;;
*git/matching-refs/heads*) pages "{\"ref\": \"refs/heads/main\"}, {\"ref\": \"$(<"$GH_REF")\"}" '{"ref": "refs/heads/build-2"}'; exit ;;
*git/matching-refs/tags*) pages '' ''; exit ;;
*' --method GET '*/releases*) pages '{"id": 9}' '{"id": 19}'; exit ;;
*' --method GET '*/actions/runners*) pages '{"id": 8}' '{"id": 18}' '{"runners": ' '}'; exit ;;
*per_page=30*) echo '{"workflow_runs": [{"id": 7, "status": "queued"}]}'; exit ;;
*per_page=1) echo '{"workflow_runs": [{"id": 12345678901}]}'; exit ;;
esac
echo "completed https://github.com/$GH_REPO/actions/runs/12345678901 by ${GH_REPO%/*}"
echo "token ghs_$(printf 'x%.0s' {1..36})"
printf '\033]0;title\a\033[1;31mred\033[0m\033(B \033]8;;https://a.example\033\\link\033]8;;\033\\\b end\033\n'
SH
cat >"$G/bin/git" <<'SH'
#!/usr/bin/env bash
[[ $* != *push* ]] || {
  commit=${*: -1}
  printf '%s\n' "$*" >>"$GH_LOG.push"
  /usr/bin/git -C "$2" ls-tree -r --name-only "${commit%%:*}" >"$GH_LOG.files"
  exit 0
}
exec /usr/bin/git "$@"
SH
printf '#!/usr/bin/env bash\necho "$*" >>"$GH_LOG.vm"\ncat >>"$GH_LOG.vm"\ncat "$GH_BUNDLE"\n' >"$G/lab.sh"
chmod +x "$G/bin/gh" "$G/bin/git" "$G/lab.sh"
fixture_git update-ref refs/heads/main HEAD
fixture_git bundle create -q "$G/bundle" main
github_hook() { # KEY=value... : the page's arguments
  # The log is a path that the hook does not know, so the fakes hold it.
  rm -f "$G"/log*
  env PATH="$G/bin:$PATH" GH_TOKEN=synthetic-host-token LAB_SH="$G/lab.sh" LAB_VM=x "$@" \
    "$HERE/hooks/github"
}
sed -i "2i export GH_LOG=$(printf '%q' "$G/log") GH_BUNDLE=$(printf '%q' "$G/bundle") GH_REF=$(printf '%q' "$G/ref")" "$G/bin/gh" "$G/bin/git" "$G/lab.sh"

result "github hook: an allowed subcommand runs" pass "$(outcome github_hook LAB_ARG_DO=gh LAB_ARG_CMD="run list --limit 1 --json databaseId --jq '.[0].databaseId'")"
result "  gh gets the page's arguments" "run list --limit 1 --json databaseId --jq .[0].databaseId" "$(cat "$G/log")"
result "  the hook sets the repo and passes no token of its environment" yes "$(grep -qxE 'GH_REPO=[^/ ]+/[^/ ]+ GH_TOKEN=none' "$G/log.env" && echo yes || echo no)"
scratch=$(sed -nE 's/^GH_REPO=([^ ]+) .*/\1/p' "$G/log.env")
result "  the output names no account, repo or run" 0 "$(grep -cE "${scratch%/*}|${scratch#*/}|12345678901" "$TMP/last.log")"
result "  the VM gets the answer without names, ID and token" 1 "$(grep -cF '"out": "completed https://github.com/OWNER/REPO/actions/runs/RUN_ID by OWNER\ntoken ghs_[masked]\nred link end\n"' "$G/log.vm")"
result "github hook: an API path of the scratch repo runs" "pass api --allow-escape-sequences --method GET repos/$scratch/actions/runs --jq .total_count" \
  "$(outcome github_hook LAB_ARG_DO=gh LAB_ARG_CMD="api repos/{owner}/{repo}/actions/runs --jq .total_count") $(cat "$G/log")"
result "github hook: push sends the branch to the scratch repo" pass "$(outcome github_hook LAB_ARG_DO=push LAB_ARG_REF=main)"
result "  git pushes one commit to one ref of one URL" 1 \
  "$(grep -cE -- " --force https://github.com/$scratch.git $(fixture_git rev-parse HEAD):refs/heads/main\$" "$G/log.push")"

# What the VM sends instead of a bundle of main. A gitfile leads Git to a repository of the host.
fixture_git update-ref refs/heads/other HEAD
fixture_git init -q --bare "$G/host-repository"
fixture_git push -q "$G/host-repository" HEAD:refs/heads/private
printf 'gitdir: %s\n' "$G/host-repository" >"$G/gitfile"
fixture_git bundle create -q "$G/other-ref" other
fixture_git bundle create -q "$G/two-refs" main other
{ cat "$G/bundle" && head -c 6000000 /dev/zero; } >"$G/too-long"
{ head -2 "$G/bundle" && printf '\nPACK but no pack'; } >"$G/broken-pack"
cp "$G/bundle" "$G/good"
for sent in gitfile other-ref two-refs too-long broken-pack; do
  cp "$G/$sent" "$G/bundle"
  outcome github_hook LAB_ARG_DO=push LAB_ARG_REF=main >"$TMP/outcome"
  result "github hook: push refuses a VM that sends $sent" "fail 1 no" \
    "$(<"$TMP/outcome") $(grep -c '^refused: ' "$TMP/last.log") $([[ -e $G/log.push ]] && echo yes || echo no)"
done
printf '%s' "$(fixture_git rev-parse HEAD)&event=y" >"$G/bundle"
outcome github_hook LAB_ARG_DO=run LAB_ARG_REF=main >"$TMP/outcome"
result "github hook: run refuses a VM that sends no commit ID" "fail 1 no" \
  "$(<"$TMP/outcome") $(grep -c '^refused: ' "$TMP/last.log") $([[ -e $G/log ]] && echo yes || echo no)"
mv "$G/good" "$G/bundle"

echo refs/heads/build-1 >"$G/ref"
result "github hook: reset runs" pass "$(outcome github_hook LAB_ARG_DO=reset)"
result "  it cancels the run and deletes the runners, releases and branches of all pages, not main" \
  "POST actions/runs/7/cancel DELETE actions/runners/8 DELETE actions/runners/18 DELETE releases/9 DELETE releases/19 DELETE git/refs/heads/build-1 DELETE git/refs/heads/build-2" \
  "$(grep -oE '(POST|DELETE) .*' "$G/log" | sed "s|repos/$scratch/||" | xargs)"
result "  it leaves main without a file, so no workflow stays active" "1 0" \
  "$(grep -cE ' [0-9a-f]{40}:refs/heads/main$' "$G/log.push") $(wc -l <"$G/log.files")"
for ref in refs/heads/%2e%2e/%2e%2e/%2e%2e/other refs/heads/../../../../other refs/heads/a/b 'refs/heads/a?b' refs/pull/1/head; do
  echo "$ref" >"$G/ref"
  outcome github_hook LAB_ARG_DO=reset >"$TMP/outcome"
  result "github hook: reset stops at the ref $ref and changes nothing" "fail 1 0 no" \
    "$(<"$TMP/outcome") $(grep -c '^refused: ' "$TMP/last.log") $(grep -cE 'POST|DELETE' "$G/log") $([[ -e $G/log.push ]] && echo yes || echo no)"
done

# The verification line says that these steps did not run in the VM.
printf -- '---\ntitle: gh\ndescription: fixture\nlab:\n  env: plain\n---\n\n{/* lab: hook=github do=push ref=main */}\n\n```sh\ntrue\n```\n' >"$C/fx/guides/use-github.mdx"
result "a page with hook=github runs" pass "$(
  PATH=$G/bin:$PATH HANDBOOK_LAB_BACKEND=local HANDBOOK_LAB_SH=$G/lab.sh outcome "${RUN[@]}" run fx/guides/use-github
)"
result "  the verification line names the host" 1 "$(grep -c '"stamp": ".*，gh 與推送到 GitHub 的步驟在 lab 主機執行"' "$STATE/transcripts/fx__guides__use-github/1.json")"

result "a second page with hook=github does not start while one runs" fail "$(
  PATH=$G/bin:$PATH HANDBOOK_LAB_BACKEND=local HANDBOOK_LAB_SH=$G/lab.sh outcome flock "$STATE/github.lock" "${RUN[@]}" run fx/guides/use-github
)"
grep -q 'another run uses the scratch repository' "$TMP/last.log" || result "  reason names the scratch repository" yes no
result "  a page without the hook starts" pass "$(
  HANDBOOK_LAB_BACKEND=local outcome flock "$STATE/github.lock" "${RUN[@]}" run fx/guides/exit-met
)"

result "github hook: runner-token stores a token" pass "$(outcome github_hook LAB_ARG_DO=runner-token)"
result "  the token goes to the VM once, on stdin, and is not printed" "1 0" \
  "$(grep -cx 'synthetic-registrationssh x .*' "$G/log.vm") $(grep -c synthetic-registration "$TMP/last.log")"

while IFS='|' read -r label arguments; do
  mapfile -t arguments < <(tr '~' '\n' <<<"$arguments")
  arguments=("${arguments[@]//\\n/$'\n'}")
  refused=no
  github_hook "${arguments[@]}" >"$TMP/last.log" 2>&1 || refused=$(grep -q '^refused: ' "$TMP/last.log" && echo yes || echo no)
  result "github hook refuses $label" "yes 0" "$refused $(find "$G" -maxdepth 1 -name 'log*' | wc -l)"
done <<'CASES'
another subcommand|LAB_ARG_DO=gh~LAB_ARG_CMD=repo delete
another command of an allowed group|LAB_ARG_DO=gh~LAB_ARG_CMD=run delete 1
a login command|LAB_ARG_DO=gh~LAB_ARG_CMD=auth token
an empty command|LAB_ARG_DO=gh~LAB_ARG_CMD=
--repo|LAB_ARG_DO=gh~LAB_ARG_CMD=run list --repo a/b
--repo=|LAB_ARG_DO=gh~LAB_ARG_CMD=run list --repo=a/b
-R|LAB_ARG_DO=gh~LAB_ARG_CMD=run list -R a/b
-Ra/b|LAB_ARG_DO=gh~LAB_ARG_CMD=run list -Ra/b
--repo before the subcommand|LAB_ARG_DO=gh~LAB_ARG_CMD=--repo a/b run list
--repo as the value of an option|LAB_ARG_DO=gh~LAB_ARG_CMD=run list --branch --repo=a/b
--hostname|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/{owner}/{repo}/actions/runs --hostname example.com
GH_REPO in the command|LAB_ARG_DO=gh~LAB_ARG_CMD=GH_REPO=a/b run list
GH_REPO as an argument|LAB_ARG_DO=gh~LAB_ARG_CMD=run list~LAB_ARG_GH_REPO=a/b
an unknown argument|LAB_ARG_DO=gh~LAB_ARG_CMD=run list~LAB_ARG_REPO=a/b
a URL in place of an ID|LAB_ARG_DO=gh~LAB_ARG_CMD=run view https://github.com/a/b/actions/runs/1
an API path of another repo|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/a/b/actions/runs
an API path of the account|LAB_ARG_DO=gh~LAB_ARG_CMD=api user/keys
an API URL|LAB_ARG_DO=gh~LAB_ARG_CMD=api https://api.github.com/repos/{owner}/{repo}/actions
GraphQL|LAB_ARG_DO=gh~LAB_ARG_CMD=api graphql
an API path that leaves the repo|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/{owner}/{repo}/../../../user
an API path that leaves the repo, encoded|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/{owner}/{repo}/%2e%2e/%2e%2e/user
an API call that writes|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/{owner}/{repo}/actions/runners/registration-token --method POST
an API call with a field|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/{owner}/{repo}/git/refs --raw-field ref=x
a second API path|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/{owner}/{repo}/actions/runs user
a field that reads a host file|LAB_ARG_DO=gh~LAB_ARG_CMD=workflow run a.yml --field x=@/etc/hostname
a quoted subcommand with a space|LAB_ARG_DO=gh~LAB_ARG_CMD='run list' --repo=a/b
a quoted subcommand of one word|LAB_ARG_DO=gh~LAB_ARG_CMD='run' list
an escaped subcommand|LAB_ARG_DO=gh~LAB_ARG_CMD=r\un list
a quoted api|LAB_ARG_DO=gh~LAB_ARG_CMD='api' repos/{owner}/{repo}/actions/runs
-R without a space after the subcommand|LAB_ARG_DO=gh~LAB_ARG_CMD=run view {run} -Ra/b
an abbreviated option|LAB_ARG_DO=gh~LAB_ARG_CMD=run list --rep a/b
--|LAB_ARG_DO=gh~LAB_ARG_CMD=run list -- --repo a/b
-- in an API call|LAB_ARG_DO=gh~LAB_ARG_CMD=api -- user
--hostname=|LAB_ARG_DO=gh~LAB_ARG_CMD=api --hostname=example.com repos/{owner}/{repo}/actions/runs
-X|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/{owner}/{repo}/actions/runs -X DELETE
-XDELETE|LAB_ARG_DO=gh~LAB_ARG_CMD=api -XDELETE repos/{owner}/{repo}/actions/runs
--method=|LAB_ARG_DO=gh~LAB_ARG_CMD=api --method=DELETE repos/{owner}/{repo}/actions/runs
-f|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/{owner}/{repo}/actions/runs -f a=b
-F|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/{owner}/{repo}/actions/runs -F a=@/etc/hostname
--field|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/{owner}/{repo}/actions/runs --field a=b
--input|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/{owner}/{repo}/actions/runs --input /etc/hostname
-H|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/{owner}/{repo}/actions/runs -H a:b
--template|LAB_ARG_DO=gh~LAB_ARG_CMD=run list --template x
--template in an API call|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/{owner}/{repo}/actions/runs --template x
--cache|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/{owner}/{repo}/actions/runs --cache 1h
a jq program that prints the environment|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/{owner}/{repo}/actions/runs --jq env
a jq path with a name in brackets|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/{owner}/{repo}/actions/runs --jq .[env]
a jq path into the environment|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/{owner}/{repo}/actions/runs --jq .workflow_runs[env.PATH]
a jq path with a jq function|LAB_ARG_DO=gh~LAB_ARG_CMD=run list --json databaseId --jq .[input]
a jq program with a pipe|LAB_ARG_DO=gh~LAB_ARG_CMD=run list --json databaseId --jq '.[]|$ENV'
a leading slash|LAB_ARG_DO=gh~LAB_ARG_CMD=api /repos/{owner}/{repo}/actions/runs
an empty segment|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/{owner}/{repo}//actions/runs
a slash at the end|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/{owner}/{repo}/actions/runs/
the repo itself|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/{owner}/{repo}
another path of the repo|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/{owner}/{repo}/actions/secrets
an API path with ..|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/{owner}/{repo}/git/matching-refs/tags/..
an API path with %2e|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/{owner}/{repo}/git/matching-refs/tags/%2e%2e
an API path with #|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/{owner}/{repo}/actions/runs#a
an API path with a query|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/{owner}/{repo}/actions/runs?per_page=1
an API path with @|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/{owner}/{repo}/git/matching-refs/tags/@a
an API path with a space|LAB_ARG_DO=gh~LAB_ARG_CMD=api 'repos/{owner}/{repo}/actions/runs user'
an API path with a newline|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/{owner}/{repo}/actions/runs\nuser
a newline between two commands|LAB_ARG_DO=gh~LAB_ARG_CMD=run list\nauth token
{branch}|LAB_ARG_DO=gh~LAB_ARG_CMD=api repos/{owner}/{repo}/git/matching-refs/heads/{branch}
run download|LAB_ARG_DO=gh~LAB_ARG_CMD=run download 1
release download|LAB_ARG_DO=gh~LAB_ARG_CMD=release download v1
release upload|LAB_ARG_DO=gh~LAB_ARG_CMD=release upload v1 /etc/hostname
release create|LAB_ARG_DO=gh~LAB_ARG_CMD=release create v1
release delete|LAB_ARG_DO=gh~LAB_ARG_CMD=release delete v1
a release of a URL|LAB_ARG_DO=gh~LAB_ARG_CMD=release view https://github.com/a/b/releases/tag/v1
alias|LAB_ARG_DO=gh~LAB_ARG_CMD=alias set x y
extension|LAB_ARG_DO=gh~LAB_ARG_CMD=extension install a/b
secret|LAB_ARG_DO=gh~LAB_ARG_CMD=secret list
config|LAB_ARG_DO=gh~LAB_ARG_CMD=config list
--web|LAB_ARG_DO=gh~LAB_ARG_CMD=run view {run} --web
a run ID of the page|LAB_ARG_DO=gh~LAB_ARG_CMD=run view 1
a second run|LAB_ARG_DO=gh~LAB_ARG_CMD=run view {run} {run}
a workflow path|LAB_ARG_DO=gh~LAB_ARG_CMD=workflow run ../a.yml
an option as a workflow|LAB_ARG_DO=gh~LAB_ARG_CMD=workflow run --json
an option without its value|LAB_ARG_DO=gh~LAB_ARG_CMD=run list --branch
a refspec|LAB_ARG_DO=push~LAB_ARG_REF=main:other
an option as the ref|LAB_ARG_DO=push~LAB_ARG_REF=--mirror
a full ref|LAB_ARG_DO=push~LAB_ARG_REF=refs/heads/main
a ref with shell syntax|LAB_ARG_DO=push~LAB_ARG_REF=main;id
a ref with ..|LAB_ARG_DO=run~LAB_ARG_REF=a..b
an event with a query|LAB_ARG_DO=run~LAB_ARG_REF=main~LAB_ARG_EVENT=push&a=b
a directory with shell syntax|LAB_ARG_DO=reset~LAB_ARG_DIR=/home/lab;id
an unknown action|LAB_ARG_DO=clone
CASES

# ------------------------------------------------------ lab.sh with stand-ins for QEMU and SSH
F=$TMP/fake-vm
mkdir -p "$F/bin"
cat >"$F/bin/qemu-img" <<'EOF'
#!/usr/bin/env bash
# An image is a file whose first line names its backing file.
command=$1; shift
if [[ $command == info ]]; then
  file=${*: -1}
  while [[ -n $file ]]; do
    [[ -f $file ]] || exit 1
    read -r file <"$file"
  done
  exit 0
fi
back="" file=""
while (($#)); do
  case $1 in
  -b) back=$2; shift ;;
  -f | -F) shift ;;
  -q) ;;
  *) file=${file:-$1} ;;
  esac
  shift
done
printf '%s\n' "$back" >"$file"
[[ $file != */base/* ]] || basename "$file" .qcow2 >>"$FAKE_VM/built"
EOF
cat >"$F/bin/curl" <<'EOF'
#!/usr/bin/env bash
while (($#)); do
  [[ $1 == -o ]] && file=$2
  shift
done
image=$(printf '\nversion %s' "$(cat "$FAKE_VM/version")"; echo x)
if [[ $file == */SHA512SUMS* ]]; then
  printf '%s' "${image%x}" | sha512sum | sed 's/-$/debian-13-genericcloud-amd64.qcow2/' >"$file"
else
  printf '%s' "${image%x}" >"$file"
  echo download >>"$FAKE_VM/built"
fi
EOF
cat >"$F/bin/systemd-run" <<'EOF'
#!/usr/bin/env bash
port=$(grep -oE '127\.0\.0\.1:[0-9]+-:22' <<<"$*" | head -1 | cut -d: -f2 | cut -d- -f1)
while (($#)); do
  [[ $1 == -pidfile ]] && file=$2
  shift
done
bash -c 'read -rt 300 _ <> <(:)' "$file" >/dev/null 2>&1 &
echo "$!" | tee "$file" >"$FAKE_VM/port.$port"
EOF
cat >"$F/bin/ssh" <<'EOF'
#!/usr/bin/env bash
port=$(grep -oE -- '-p [0-9]+' <<<"$*" | head -1 | cut -c4-)
case $* in
*poweroff*) kill "$(<"$FAKE_VM/port.$port")" ;;
*'cat > '*) cat >/dev/null ;;
esac
EOF
printf '#!/bin/sh\n' >"$F/bin/xorriso"
chmod +x "$F"/bin/*
echo 1 >"$F/version"
S=$F/state
fake_lab() { FAKE_VM=$F HANDBOOK_LAB_DIR=$S PATH=$F/bin:$PATH bash "$HERE/lab.sh" "$@" >"$TMP/last.log" 2>&1; }
built() {
  [[ ! -f $F/built ]] || xargs <"$F/built"
  rm -f "$F/built"
}
bases() { (cd "$S/base" && printf '%s\n' *.ready | sed 's/\.ready$//' | xargs); }

fake_lab up containers
result "lab up: an empty state directory gets its images, parents first" "0 download cache debian containers" "$? $(built)"
fake_lab build debian
result "lab build: a VM on top of the base refuses the build" 1 "$?"
grep -q 'containers is running on debian' "$TMP/last.log" || result "  reason names the VM" yes no
fake_lab down
fake_lab up containers
result "lab up: present images are not built again" "0 " "$? $(built)"
fake_lab down
fake_lab build runner-docker
result "lab build: a missing parent stops the build" 1 "$?"
fake_lab build runner && fake_lab build runner-docker && fake_lab build debian
result "lab build: a rebuilt base removes all images on top of it" "0 cache debian" "$? $(bases)"
fake_lab down
built >/dev/null

# systemd removes old files under /var/tmp one by one.
rm "$S/images/debian-13-genericcloud-amd64.qcow2.ok"
fake_lab up containers
result "lab up: an image that still matches its checksum stays" "0 containers" "$? $(built)"
fake_lab down
rm "$S/images/debian-13-genericcloud-amd64.qcow2.ok" "$S/images/SHA512SUMS" "$S/base/containers.ready"
fake_lab up containers
result "lab up: an image without its checksum files stays under its bases" "0 containers" "$? $(built)"
fake_lab down
find "$S" -type f -exec touch -d '40 days ago' {} +
fake_lab up containers
result "lab up: the files that only mark a state do not grow old" "" \
  "$(find "$S" \( -name .handbook-lab -o -name SHA512SUMS -o -name '*.ok' -o -name '*.ready' -o -name id.pub \) -mtime +30 -printf '%f ')"
fake_lab down
echo 2 >"$F/version"
rm "$S/images/debian-13-genericcloud-amd64.qcow2"
fake_lab up containers
result "lab up: a removed cloud image rebuilds the images on top of it" "0 download cache debian containers" "$? $(built)"
fake_lab down
rm "$S/base/debian.qcow2"
fake_lab up containers
result "lab up: a removed parent rebuilds it and its children" "0 debian containers" "$? $(built)"
fake_lab down
rm "$S/ssh/id"
fake_lab up containers
result "lab up: a removed SSH key rebuilds the images that trust it" "0 cache debian containers" "$? $(built)"

mkdir -p "$S/transcripts" && : >"$S/transcripts/keep"
pid=$(<"$S/run/containers.pid")
fake_lab destroy
result "lab destroy: only the transcripts stay" "0 transcripts" "$? $(find "$S" -mindepth 1 -maxdepth 1 -name "[!.]*" -printf "%f\n" | xargs)"
result "  the VMs are stopped" no "$(grep -q . "/proc/$pid/cmdline" 2>/dev/null && echo yes || echo no)"
S=$TMP/foreign
mkdir -p "$S/images" "$S/run" "$S/overlays" && : | tee "$S/images/keep" "$S/run/keep.pid" >"$S/overlays/keep.qcow2"
for command in destroy down "up plain" "build cache"; do
  # shellcheck disable=SC2086 # a command and its argument
  fake_lab $command
  rc=$?
  # `down` runs before each page, so it only finds nothing to stop.
  [[ $command == down ]] && expected=0 || expected=1
  result "lab $command: leaves a directory that the lab did not make" "$expected" "$rc"
done
result "  nothing in it changes" "images images/keep overlays overlays/keep.qcow2 run run/keep.pid" "$(cd "$S" && find . -mindepth 1 -printf '%P\n' | sort | xargs)"

# -------------------------------------------------------------------- VM fixtures
if [[ $MODE == --vm ]]; then
  # The VMs use the real images and bases. Their transcripts stay in the temporary directory.
  mkdir -p "$STATE"/{logs,run,seed,overlays}
  : >"$STATE/.handbook-lab"
  for dir in images base cache ssh; do ln -s "$LAB_DIR/$dir" "$STATE/$dir"; done
  cat >"$C/fx/guides/vm-base.mdx" <<'EOF'
---
title: VM 前置頁
description: fixture
lab:
  env: plain
---

```sh
echo base-ready > ~/base.txt
sudo apt-get install -y -q podman >/dev/null
```

## 清理

```sh
rm -f ~/base.txt
```
EOF
  cat >"$C/fx/guides/vm-good.mdx" <<'EOF'
---
title: VM 頁面
description: fixture
lab:
  env: plain
  versions: [bash, podman]
  requires:
    - fx/guides/vm-base
---

import { Steps, Tabs, TabItem } from '@astrojs/starlight/components';

```sh
cat ~/base.txt
```

```text
base-ready
```

<Steps>

1. 建立目錄:

   ```sh
   mkdir -p ~/fx && cd ~/fx
   NAME=vm-fixture
   ```

2. 寫入設定檔:

   {/* lab: file=app.conf mode=600 */}
   ```ini title="app.conf"
   name = vm-fixture
   ```

3. 讀取:

   ```sh
   cat app.conf
   echo "name=$NAME"
   stat -c %a app.conf
   ```

   ```text
   name = vm-fixture
   name=vm-fixture
   600
   ```

</Steps>

以 root 執行:

{/* lab: as=root */}
```sh
id -u
```

```text
0
```

<Tabs>
<TabItem label="Debian">

```sh
podman run -d --name fx docker.io/library/alpine:3.22 sleep 600
```

</TabItem>
<TabItem label="Fedora">

{/* lab: skip=other-distro */}
```sh
sudo dnf install -y podman
```

</TabItem>
</Tabs>

{/* lab: at=container:fx */}
```sh
cat /etc/alpine-release
```

```text
3.22.…
```

{/* lab: at=container:fx file=/tmp/c.txt */}
```text title="/tmp/c.txt"
inside
```

{/* lab: at=container:fx */}
```sh
cat /tmp/c.txt
```

```text
inside
```

{/* lab: hook=test-secret */}

{/* lab: stdin=@secret:test-token */}
```sh
read -rs TOKEN
echo "token=$TOKEN"
unset TOKEN
```

```text
token=[secret:test-token]
```

{/* lab: exit=nonzero */}
```sh
ls /nonexistent-fixture
```

```text
ls: cannot access '/nonexistent-fixture': No such file or directory
```

{/* lab: hook=reboot-guest */}

```sh
cat ~/fx/app.conf
```

```text
name = vm-fixture
```

## 清理

```sh
podman rm -f fx
rm -rf ~/fx
```
EOF
  commit vm-fixtures
  list fx-vm $'fx/guides/vm-base.mdx\tguide\t1\trun' $'fx/guides/vm-good.mdx\tguide\t1\trun'
  result "vm: base page runs" pass "$(outcome "${RUN[@]}" run fx/guides/vm-base)"
  cp "$TMP/last.log" "$TMP/vm-base.log"
  result "vm: page with root, container, hook, stdin, reboot runs" pass "$(outcome "${RUN[@]}" run fx/guides/vm-good)"
  cp "$TMP/last.log" "$TMP/vm-good.log"
  "${RUN[@]}" --stamp fx/guides/vm-base >/dev/null && "${RUN[@]}" --stamp fx/guides/vm-good >"$TMP/vm-stamp.txt"
  commit vm-stamps
  result "vm: stamp names Debian, Bash, Podman and the skip" pass \
    "$(outcome grep -qE '^實機執行: Debian 13\.[0-9]+ VM，Bash [0-9.]+，Podman [0-9.]+，[0-9-]+，略過 1 個區塊$' "$TMP/vm-stamp.txt")"
  result "vm: pages verdict" pass "$(outcome "${VERDICT[@]}" pages fx-vm)"
  t=$STATE/transcripts/fx__guides__vm-good/1.json
  result "vm: the secret value is masked in the transcript" pass "$(outcome grep -qF 'token=[secret:test-token]' "$t")"
  if [[ $FAILED != 0 ]]; then tail -30 "$TMP/vm-good.log"; fi
fi

# ------------------------------------------------------------------------- cache
if [[ $MODE == --cache ]]; then
  LAB=(env HANDBOOK_LAB_DIR="$LAB_DIR" bash "$HERE/lab.sh")
  ENV='export XDG_RUNTIME_DIR=/run/user/1000 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus;'
  # Prime the cache while it is online.
  "${LAB[@]}" down >/dev/null 2>&1
  "${LAB[@]}" up plain >/dev/null 2>&1
  "${LAB[@]}" ssh plain "$ENV sudo apt-get install -y -q tree podman >/dev/null && podman pull -q docker.io/library/busybox:1.37 >/dev/null" </dev/null
  result "cache: online prime" 0 "$?"
  "${LAB[@]}" down >/dev/null 2>&1
  "${LAB[@]}" up plain >/dev/null 2>&1
  # systemd-networkd re-adds default routes from DHCP and RA, so lower-metric unreachable
  # routes cut egress for good. The registry reuses keep-alive connections to the upstream,
  # which hang once the route is gone, so the cut also destroys the established sockets.
  "${LAB[@]}" ssh cache 'sudo ip route add unreachable default metric 1 && sudo ip -6 route add unreachable default metric 1 && sudo ss -K state established "( dport = :443 )" >/dev/null && ! curl -s --max-time 5 -o /dev/null https://deb.debian.org/ && ! curl -s -6 --max-time 5 -o /dev/null https://registry-1.docker.io/v2/' </dev/null
  result "cache: offline (unreachable default routes, no HTTPS)" 0 "$?"
  since=$("${LAB[@]}" ssh cache 'date +%s' </dev/null)
  "${LAB[@]}" ssh plain 'sudo apt-get install -y -q tree podman >/dev/null && tree --version && podman --version' </dev/null >"$TMP/apt.log" 2>&1
  result "cache: fresh VM installs a cached apt package offline" 0 "$?"
  "${LAB[@]}" ssh plain "$ENV timeout 300 podman pull -q docker.io/library/busybox:1.37" </dev/null >"$TMP/pull.log" 2>&1
  result "cache: fresh VM pulls a cached image offline" 0 "$?"
  "${LAB[@]}" ssh cache "sudo journalctl -u lab-registry@docker --since @$since --no-pager | grep -q '10.0.2.2 .*GET /v2/library/busybox/manifests/1.37 HTTP/1.1\" 200'" </dev/null
  result "cache: the registry cache answered the pull" 0 "$?"
  "${LAB[@]}" ssh cache "sudo grep -q '|O|.*tree_' /var/log/apt-cacher-ng/apt-cacher.log" </dev/null
  result "cache: apt-cacher-ng answered the install" 0 "$?"
  "${LAB[@]}" down >/dev/null 2>&1
fi

printf '%s\n' "${RESULTS[@]}"
if [[ $FAILED == 0 ]]; then echo "ALL OK (${#RESULTS[@]} checks)"; else echo "FAILURES"; fi
exit "$FAILED"
