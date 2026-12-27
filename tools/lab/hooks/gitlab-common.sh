# shellcheck shell=bash
# Sourced by the GitLab hooks. Runs labgitlab.py as root in the profile's GitLab VM.
GITLAB_HELPER=$(cd "$(dirname "${BASH_SOURCE[0]}")/../gitlab" && pwd)/labgitlab.py

gitlab_vm() {
  local vm
  for vm in $("$LAB_SH" vms "$LAB_PROFILE"); do
    [[ $vm == gitlab* ]] && {
      echo "$vm"; return 0
    }
  done
  echo "profile $LAB_PROFILE has no GitLab VM" >&2
  return 1
}

# gitlab_call <args...>: stdin goes to the helper.
gitlab_call() {
  local vm
  vm=$(gitlab_vm)
  "$LAB_SH" ssh "$vm" 'sudo mkdir -p -m 711 /var/tmp/lab-run && sudo tee /var/tmp/lab-run/labgitlab.py >/dev/null' <"$GITLAB_HELPER"
  "$LAB_SH" ssh "$vm" "sudo python3 /var/tmp/lab-run/labgitlab.py $(printf '%q ' "$@")"
}
