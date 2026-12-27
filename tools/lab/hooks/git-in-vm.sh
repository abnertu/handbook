# shellcheck shell=bash
# The part of hook=git that runs as root in the page's VM. It runs Git as the user lab.
# Args: clone <dir> | push <dir> <ref>
# It pushes only to the lab project, and the token answers only the prompt of the lab GitLab.
set -euo pipefail
LAB_PROJECT=http://oauth2@gitlab.example.com/root/lab.git
action=$1
dir=$2
command -v git >/dev/null || apt-get install --quiet=2 --yes git >/dev/null 2>&1

askpass=$(mktemp /tmp/lab-askpass.XXXXXX)
trap 'rm -f "$askpass"' EXIT
cat >"$askpass" <<'SH'
#!/bin/sh
case $1 in
  "Password for 'http://oauth2@gitlab.example.com': ") printf '%s\n' "$LAB_GIT_TOKEN" ;;
  *)
    echo "lab-askpass: no answer for: $1" >&2
    exit 1
    ;;
esac
SH
chmod 755 "$askpass"

as_lab=(sudo "--preserve-env=LAB_GIT_TOKEN,GIT_ASKPASS" --set-home --user lab)
"${as_lab[@]}" git config --global user.name "Lab User"
"${as_lab[@]}" git config --global user.email lab@example.com

if [[ $action == push ]]; then
  origin=$("${as_lab[@]}" git -C "$dir" remote get-url --push --all origin)
  [[ $origin == "$LAB_PROJECT" ]] || {
    echo "origin of $dir is not the lab project" >&2
    exit 2
  }
fi

LAB_GIT_TOKEN=$(cat "${LAB_SECRETS:-/var/lib/lab/secrets}/git-token")
export LAB_GIT_TOKEN GIT_ASKPASS=$askpass
if [[ $action == push ]]; then
  "${as_lab[@]}" git -C "$dir" push --quiet origin "$3"
else
  "${as_lab[@]}" git clone --quiet "$LAB_PROJECT" "$dir"
fi

echo "git command finished"
