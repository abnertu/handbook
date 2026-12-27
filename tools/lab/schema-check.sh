#!/usr/bin/env bash
# A page whose lab frontmatter has the wrong shape fails the build; without it, the build passes.
set -uo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# On the disk, because the hard links below cannot leave the file system.
TMP=$(mktemp -d /var/tmp/handbook-schema-check.XXXXXX) && [[ -d $TMP ]] || exit 1
WT=$TMP/worktree
cleanup() {
  git -C "$ROOT" worktree remove --force "$WT" >/dev/null 2>&1
  rm -rf "$TMP"
}
trap cleanup EXIT
fail() {
  echo "FAIL  $*"; exit 1
}
git -C "$ROOT" worktree add --detach "$WT" HEAD >/dev/null 2>&1 || fail "cannot add worktree"
# A symlinked node_modules breaks Vite's module resolution; hard links work.
cp -al "$ROOT/node_modules" "$WT/node_modules" || fail "cannot link node_modules"
page=$WT/src/content/docs/zh-tw/schema-check.mdx
printf -- '---\ntitle: 形狀錯誤\ndescription: schema check\nlab:\n  env: 3\n---\n\n內容。\n' >"$page"
(cd "$WT" && npx astro build) >"$WT/bad.log" 2>&1
rc=$?
((rc != 0)) || fail "build passed with lab: { env: 3 }"
grep -q 'lab\.env' "$WT/bad.log" || fail "the build error does not name lab"
echo "PASS  wrong lab shape fails the build: $(grep -m1 -o 'lab\.env[^"]*' "$WT/bad.log" | head -1)"
rm -f "$page"
(cd "$WT" && npx astro build) >"$WT/good.log" 2>&1 || fail "build fails without the bad page"
echo "PASS  the build passes without the bad page"
