#!/usr/bin/env bash
# Disposable QEMU lab for handbook pages. Host side: user-mode QEMU + KVM only, no sudo.
set -euo pipefail
umask 077

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# Images, VMs and transcripts. The hooks and run-page.py read the same variable.
DEFAULT_LAB=/var/tmp/handbook-lab
LAB=$(realpath -m -- "${HANDBOOK_LAB_DIR:-$DEFAULT_LAB}")
# The file that marks a directory as the lab's own. Without it, no command removes anything there.
MARKER=$LAB/.handbook-lab
IMAGE=debian-13-genericcloud-amd64.qcow2
IMAGE_URL=https://cloud.debian.org/images/cloud/trixie/latest
# Arch Linux cloud image, pinned. Its signing key is the one in the arch-boxes README
# (https://gitlab.archlinux.org/archlinux/arch-boxes), kept in keys/arch-boxes.asc.
ARCH_VERSION=20261201.633489
ARCH_IMAGE=Arch-Linux-x86_64-cloudimg-$ARCH_VERSION.qcow2
ARCH_URL=https://geo.mirror.pkgbuild.com/images/v$ARCH_VERSION
ARCH_KEY_FPR=1B9A16984A4E8CB448712D2AE0B78BF4326C6F8F
# Every lab listener binds 127.0.0.1 inside this range.
PORT_FIRST=22800
PORT_LAST=22899
MEMORY_LIMIT_GB=20

log() { printf '[%(%H:%M:%S)T] %s\n' -1 "$*" >&2; }
die() {
  log "ERROR: $*"; exit 1
}

# name -> memory (GB), SSH port, MAC, base, extra hostfwd rules, lab link.
# The lab link is a UDP point-to-point cable between a GitLab VM (192.168.77.10)
# and a runner VM (192.168.77.20); LINK is "<local port> <remote port>".
vm_params() {
  FWD="" LINK="" MAC2=""
  case $1 in
    cache)
      MEM=2 SSH_PORT=22800 MAC=52:54:00:68:00:10 BASE=cache
      # docker.io, quay.io, ghcr.io, registry.gitlab.com, apt, cache.nixos.org
      FWD=",hostfwd=tcp:127.0.0.1:22810-:5000,hostfwd=tcp:127.0.0.1:22811-:5001,hostfwd=tcp:127.0.0.1:22812-:5002,hostfwd=tcp:127.0.0.1:22813-:5003,hostfwd=tcp:127.0.0.1:22814-:3142,hostfwd=tcp:127.0.0.1:22815-:8080"
      ;;
    plain) MEM=4 SSH_PORT=22801 MAC=52:54:00:68:00:11 BASE=debian ;;
    # gitlab and gitlabtls never run together, so they share the link and its MAC.
    gitlab) MEM=8 SSH_PORT=22802 MAC=52:54:00:68:00:12 BASE=gitlab LINK="22820 22821" MAC2=52:54:00:68:01:12 ;;
    gitlabtls) MEM=8 SSH_PORT=22804 MAC=52:54:00:68:00:12 BASE=gitlab-tls LINK="22820 22821" MAC2=52:54:00:68:01:12 ;;
    runner) MEM=4 SSH_PORT=22803 MAC=52:54:00:68:00:13 BASE=runner LINK="22821 22820" MAC2=52:54:00:68:01:13 ;;
    # rundocker replaces runner in the gitlab-docker profile, so they share the link and its MAC.
    rundocker) MEM=6 SSH_PORT=22808 MAC=52:54:00:68:00:17 BASE=runner-docker LINK="22821 22820" MAC2=52:54:00:68:01:13 ;;
    # arch and runner never run together, so they share the link.
    arch) MEM=6 SSH_PORT=22805 MAC=52:54:00:68:00:14 BASE=arch LINK="22821 22820" MAC2=52:54:00:68:01:14 ;;
    containers) MEM=6 SSH_PORT=22806 MAC=52:54:00:68:00:15 BASE=containers ;;
    nix) MEM=6 SSH_PORT=22807 MAC=52:54:00:68:00:16 BASE=nix ;;
    *) die "unknown VM: $1" ;;
  esac
}

# profile -> VMs; the first VM is the default target of a page
profile_vms() {
  case $1 in
    plain) echo plain ;;
    gitlab) echo runner gitlab ;;
    gitlab-docker) echo rundocker gitlab ;;
    gitlab-tls) echo runner gitlabtls ;;
    # The two parity profiles start the same VMs; each run starts from fresh overlays.
    parity-manual | parity-runnerctl) echo arch gitlabtls ;;
    containers) echo containers ;;
    nix) echo nix ;;
    # Pages run on the host; only the cache VM starts, for the guests' downloads.
    host) echo "" ;;
    *) die "unknown profile: $1" ;;
  esac
}

# base -> parent base, VM that builds it, provisioning script
derived_base() {
  case $1 in
    runner) echo "debian runner $HERE/provision/runner.sh" ;;
    runner-docker) echo "runner rundocker $HERE/provision/runner-docker.sh" ;;
    gitlab) echo "debian gitlab $HERE/provision/gitlab.sh" ;;
    gitlab-tls) echo "gitlab gitlabtls $HERE/provision/gitlab-tls.sh" ;;
    containers) echo "debian containers $HERE/provision/containers.sh" ;;
    nix) echo "debian nix $HERE/provision/nix.sh" ;;
    *) return 1 ;;
  esac
}

vm_ssh() {
  local name=$1; shift
  vm_params "$name"
  ssh -F /dev/null -i "$LAB/ssh/id" -p "$SSH_PORT" -o IdentitiesOnly=yes \
    -o UserKnownHostsFile=/dev/null -o GlobalKnownHostsFile=/dev/null \
    -o StrictHostKeyChecking=no -o LogLevel=ERROR -o ConnectTimeout=5 \
    -o ServerAliveInterval=15 -o ServerAliveCountMax=4 -o BatchMode=yes \
    lab@127.0.0.1 "$@"
}

vm_pid() {
  local file=$LAB/run/$1.pid pid
  [[ -s $file ]] || return 1
  pid=$(<"$file")
  [[ -r /proc/$pid/cmdline ]] || return 1
  tr '\0' ' ' <"/proc/$pid/cmdline" | grep -F "$LAB/" >/dev/null || return 1
  printf '%s\n' "$pid"
}

running_vms() {
  local file
  for file in "$LAB"/run/*.pid; do
    [[ -e $file ]] || continue
    file=${file##*/}
    vm_pid "${file%.pid}" >/dev/null 2>&1 && printf '%s\n' "${file%.pid}"
  done
  return 0
}

start_vm() {
  local name=$1 disk=$2 seed=${3:-}
  vm_params "$name"
  vm_pid "$name" >/dev/null 2>&1 && die "$name is already running"
  local args=(
    -name "lab-$name" -enable-kvm -machine q35 -cpu host -smp 4 -m "${MEM}G"
    -display none -monitor none -daemonize
    -pidfile "$LAB/run/$name.pid" -serial "file:$LAB/logs/$name-serial.log"
    -drive "file=$disk,if=none,id=root,format=qcow2,cache=writeback,discard=unmap"
    -device "virtio-blk-pci,drive=root,bootindex=0"
    -netdev "user,id=n1,hostfwd=tcp:127.0.0.1:$SSH_PORT-:22$FWD"
    -device "virtio-net-pci,netdev=n1,mac=$MAC"
  )
  if [[ -n $LINK ]]; then
    local ports
    read -ra ports <<<"$LINK"
    args+=(-netdev "dgram,id=n2,local.type=inet,local.host=127.0.0.1,local.port=${ports[0]},remote.type=inet,remote.host=127.0.0.1,remote.port=${ports[1]}"
      -device "virtio-net-pci,netdev=n2,mac=$MAC2")
  fi
  [[ $name == cache ]] && args+=(-drive "file=$LAB/cache/data.qcow2,if=none,id=cachedata,format=qcow2,cache=writeback,discard=unmap"
    -device "virtio-blk-pci,drive=cachedata,serial=labcache")
  [[ -n $seed ]] && args+=(-drive "file=$seed,if=virtio,format=raw,readonly=on")
  systemd-run --user --scope --collect --quiet --unit="handbook-lab-$name-$$" \
    -p MemoryMax="$((MEM + 1))G" qemu-system-x86_64 "${args[@]}"
}

wait_ssh() {
  local name=$1 deadline=$((SECONDS + 600))
  until vm_ssh "$name" true 2>/dev/null </dev/null; do
    ((SECONDS < deadline)) || die "$name: SSH did not come up"
    vm_pid "$name" >/dev/null 2>&1 || die "$name: QEMU exited"
    sleep 2
  done
}

# Waits for a clean poweroff; kills QEMU after the limit. Returns 1 when it had to kill.
stop_vm() {
  local name=$1 limit=${2:-180} deadline pid
  pid=$(vm_pid "$name" 2>/dev/null) || {
    rm -f "$LAB/run/$name.pid"; return 0
  }
  vm_ssh "$name" 'sudo systemctl poweroff' </dev/null >/dev/null 2>&1 || true
  deadline=$((SECONDS + limit))
  while vm_pid "$name" >/dev/null 2>&1; do
    if ((SECONDS >= deadline)); then
      log "$name: no clean poweroff after ${limit}s, killing QEMU"
      kill -KILL "$pid" 2>/dev/null || true
      sleep 1
      rm -f "$LAB/run/$name.pid"
      return 1
    fi
    sleep 1
  done
  rm -f "$LAB/run/$name.pid"
}

make_seed() {
  local name=$1 dir=$LAB/seed/$1
  mkdir -p "$dir"
  printf 'instance-id: lab-%s\nlocal-hostname: %s\n' "$name" "$name" >"$dir/meta-data"
  cat >"$dir/user-data" <<EOF
#cloud-config
manage_etc_hosts: true
ssh_pwauth: false
users:
  - name: lab
    uid: 1000
    shell: /bin/bash
    lock_passwd: true
    sudo: ALL=(ALL) NOPASSWD:ALL
    ssh_authorized_keys:
      - $(<"$LAB/ssh/id.pub")
EOF
  xorriso -as mkisofs -quiet -output "$LAB/seed/$name.iso" -volid cidata -joliet -rock \
    "$dir/user-data" "$dir/meta-data" 2>/dev/null
}

image_matches() {
  [[ -f $LAB/images/$IMAGE && -f $LAB/images/SHA512SUMS ]] || return 1
  (cd "$LAB/images" && grep " $IMAGE\$" SHA512SUMS | sha512sum --check --strict --status)
}

fetch_image() {
  [[ -f $LAB/images/$IMAGE && -f $LAB/images/$IMAGE.ok ]] && return 0
  # A ready base proves that the image under it passed the check once.
  if [[ -f $LAB/images/$IMAGE && ! -f $LAB/images/SHA512SUMS ]] && { base_ready cache || base_ready debian; }; then
    log "the checksum file of the Debian image is gone; its bases vouch for it"
  elif ! image_matches; then
    # The new image can differ, and an overlay on another image than its own is corrupt.
    drop_children image
    log "downloading Debian 13 cloud image"
    rm -f "$LAB/images/$IMAGE"
    curl --fail --location --silent --show-error --retry 3 -o "$LAB/images/SHA512SUMS" "$IMAGE_URL/SHA512SUMS"
    curl --fail --location --silent --show-error --retry 3 -o "$LAB/images/$IMAGE" "$IMAGE_URL/$IMAGE"
    image_matches || die "Debian image checksum failed"
  fi
  touch "$LAB/images/$IMAGE.ok"
}

fetch_arch_image() {
  [[ -f $LAB/images/$ARCH_IMAGE && -f $LAB/images/$ARCH_IMAGE.ok ]] && return 0
  mkdir -p "$LAB/images" "$LAB/run"
  log "downloading Arch Linux cloud image $ARCH_VERSION"
  curl --fail --location --silent --show-error --retry 3 -o "$LAB/images/$ARCH_IMAGE.sig" "$ARCH_URL/$ARCH_IMAGE.sig"
  curl --fail --location --silent --show-error --retry 3 -o "$LAB/images/$ARCH_IMAGE" "$ARCH_URL/$ARCH_IMAGE"
  local gnupg rc=0
  gnupg=$(mktemp -d "$LAB/run/gnupg.XXXXXX")
  gpg --homedir "$gnupg" --quiet --import "$HERE/keys/arch-boxes.asc" 2>/dev/null
  gpg --homedir "$gnupg" --with-colons --fingerprint | grep -x "fpr:::::::::$ARCH_KEY_FPR:" >/dev/null || rc=1
  # VALIDSIG ends with the primary key's fingerprint, also when a subkey signed.
  gpg --homedir "$gnupg" --status-fd 1 --verify "$LAB/images/$ARCH_IMAGE.sig" "$LAB/images/$ARCH_IMAGE" 2>/dev/null |
    grep "^\[GNUPG:\] VALIDSIG .* $ARCH_KEY_FPR\$" >/dev/null || rc=1
  rm -rf "$gnupg"
  ((rc == 0)) || die "Arch image signature check failed"
  touch "$LAB/images/$ARCH_IMAGE.ok"
}

# Marks the state directory as the lab's own. A directory with other content is not taken over.
# The default path is the lab's by its name, so one from before the marker is adopted.
claim_dir() {
  if [[ ! -f $MARKER && -e $LAB ]]; then
    [[ -d $LAB && -O $LAB ]] || die "$LAB is not a directory of this user"
    [[ $LAB == "$DEFAULT_LAB" || -z $(ls -A -- "$LAB") ]] ||
      die "$LAB is not empty and has no ${MARKER##*/} file: set HANDBOOK_LAB_DIR to a new directory"
  fi
  mkdir -p "$LAB"
  touch "$MARKER"
}

prepare_dirs() {
  claim_dir
  mkdir -p "$LAB"/{images,base,cache,logs,run,seed,ssh,overlays}
  if [[ ! -f $LAB/ssh/id ]]; then
    # The present bases trust only the old key.
    rm -f "$LAB"/base/*.qcow2 "$LAB"/base/*.ready "$LAB/ssh/id.pub"
    ssh-keygen -q -t ed25519 -N '' -C lab -f "$LAB/ssh/id"
  fi
  [[ -f $LAB/ssh/id.pub ]] || ssh-keygen -y -f "$LAB/ssh/id" >"$LAB/ssh/id.pub"
  # Nothing reads these, so systemd would remove them under /var/tmp after 30 days of daily use.
  touch -c "$LAB/images/SHA512SUMS" "$LAB"/images/*.ok "$LAB"/base/*.ready "$LAB/ssh/id.pub"
}

# Builds base <name> from the Debian image: boot with a seed, provision, power off.
build_base() {
  local base=$1 vm=$2 script=$3 image=${4:-$IMAGE} rc=0
  log "$base: building"
  rm -f "$LAB/base/$base.qcow2" "$LAB/base/$base.ready"
  qemu-img create -q -f qcow2 -F qcow2 -b "$LAB/images/$image" "$LAB/base/$base.qcow2" 60G
  make_seed "$vm"
  start_vm "$vm" "$LAB/base/$base.qcow2" "$LAB/seed/$vm.iso"
  wait_ssh "$vm"
  vm_ssh "$vm" cloud-init status --wait </dev/null >/dev/null || rc=$?
  ((rc == 0 || rc == 2)) || die "$base: cloud-init failed with status $rc"
  log "$base: provisioning"
  cat "$HERE/provision/common.sh" "$script" | vm_ssh "$vm" 'cat > /tmp/provision.sh'
  vm_ssh "$vm" sudo bash /tmp/provision.sh </dev/null >"$LAB/logs/build-$base.log" 2>&1 ||
    die "$base: provisioning failed, see $LAB/logs/build-$base.log"
  vm_ssh "$vm" 'sudo rm -f /tmp/provision.sh' </dev/null
  stop_vm "$vm" 300 || die "$base: no clean poweroff"
  qemu-img info --output=json "$LAB/base/$base.qcow2" >/dev/null
  sha256sum "$LAB/base/$base.qcow2" | cut -d' ' -f1 >"$LAB/base/$base.ready"
  log "$base: ready"
}

# Builds base <base> on top of its parent base: boot an overlay, provision, power off.
build_derived() {
  local base=$1 parent vm script
  read -r parent vm script <<<"$(derived_base "$base")"
  base_ready "$parent" || die "build $parent first"
  ensure_cache
  drop_children "$base"
  log "$base: building on $parent"
  rm -f "$LAB/base/$base.qcow2" "$LAB/base/$base.ready"
  qemu-img create -q -f qcow2 -F qcow2 -b "$LAB/base/$parent.qcow2" "$LAB/base/$base.qcow2"
  start_vm "$vm" "$LAB/base/$base.qcow2"
  wait_ssh "$vm"
  log "$base: provisioning"
  cat "$HERE/provision/common.sh" "$script" | vm_ssh "$vm" 'cat > /tmp/provision.sh'
  vm_ssh "$vm" sudo bash /tmp/provision.sh </dev/null >"$LAB/logs/build-$base.log" 2>&1 ||
    die "$base: provisioning failed, see $LAB/logs/build-$base.log"
  vm_ssh "$vm" 'sudo rm -f /tmp/provision.sh' </dev/null
  stop_vm "$vm" 300 || die "$base: no clean poweroff"
  sha256sum "$LAB/base/$base.qcow2" | cut -d' ' -f1 >"$LAB/base/$base.ready"
  log "$base: ready"
}

# base -> what it is built on: another base, or the Debian or Arch image
parent_of() {
  case $1 in
    cache | debian) echo image ;;
    arch) echo arch-image ;;
    *) derived_base "$1" | cut -d' ' -f1 ;;
  esac
}

# A build changes the disk under every VM on its base, directly or through another base.
refuse_running() {
  local name base
  for name in $(running_vms); do
    vm_params "$name"
    base=$BASE
    while [[ $base != *image ]]; do
      [[ $base != "$1" ]] || die "$name is running on $1; run down first"
      base=$(parent_of "$base")
    done
  done
}

# A rebuilt base invalidates every base built on top of it.
drop_children() {
  local child parent
  for child in cache debian runner runner-docker gitlab gitlab-tls containers nix; do
    parent=$(parent_of "$child")
    if [[ $parent == "$1" && -e $LAB/base/$child.qcow2 ]]; then
      drop_children "$child"
      rm -f "$LAB/base/$child.qcow2" "$LAB/base/$child.ready"
      log "$child: removed, its parent $1 is rebuilt"
    fi
  done
}

cmd_build() {
  local base=${1:-}
  case $base in
    cache | debian | runner | runner-docker | gitlab | gitlab-tls | containers | nix | arch) ;;
    *) die "usage: lab.sh build cache|debian|runner|runner-docker|gitlab|gitlab-tls|containers|nix|arch" ;;
  esac
  prepare_dirs
  refuse_running "$base"
  fetch_image
  if derived_base "$base" >/dev/null; then
    build_derived "$base"
    return
  fi
  case $base in
    cache)
      [[ -f $LAB/cache/data.qcow2 ]] || qemu-img create -q -f qcow2 "$LAB/cache/data.qcow2" 200G
      build_base cache cache "$HERE/provision/cache.sh"
      ;;
    debian)
      ensure_cache
      drop_children debian
      build_base debian plain "$HERE/provision/debian.sh"
      ;;
    arch)
      fetch_arch_image
      build_base arch arch "$HERE/provision/arch.sh" "$ARCH_IMAGE"
      ;;
  esac
}

# A base is usable with its marker and all images under it. systemd removes files under /var/tmp
# that nothing used for 30 days, one by one.
base_ready() {
  [[ -f $LAB/base/$1.ready && ($1 != cache || -f $LAB/cache/data.qcow2) ]] &&
    qemu-img info --force-share --backing-chain "$LAB/base/$1.qcow2" >/dev/null 2>&1
}

# Builds a base that the state directory does not have, after its parents.
ensure_base() {
  local base=$1 parent
  base_ready "$base" && return 0
  parent=$(parent_of "$base")
  [[ $parent == *image ]] || ensure_base "$parent"
  cmd_build "$base"
}

ensure_cache() {
  vm_pid cache >/dev/null 2>&1 && return 0
  ensure_base cache
  rm -f "$LAB/overlays/cache.qcow2"
  qemu-img create -q -f qcow2 -F qcow2 -b "$LAB/base/cache.qcow2" "$LAB/overlays/cache.qcow2"
  start_vm cache "$LAB/overlays/cache.qcow2"
  wait_ssh cache
  vm_ssh cache 'sudo /usr/local/sbin/lab-cache-ready' </dev/null >/dev/null || die "cache services did not start"
}

cmd_up() {
  local profile=${1:-} vms total name
  [[ -n $profile ]] || die "usage: lab.sh up <profile>"
  read -ra vms <<<"$(profile_vms "$profile")"
  vm_params cache
  total=$MEM
  for name in "${vms[@]}"; do
    vm_params "$name"
    total=$((total + MEM))
  done
  ((total <= MEMORY_LIMIT_GB)) || die "profile $profile needs ${total}G with the cache, over ${MEMORY_LIMIT_GB}G"
  log "ports $PORT_FIRST-$PORT_LAST on 127.0.0.1; memory ${total}G"
  prepare_dirs
  ensure_cache
  for name in "${vms[@]}"; do
    vm_params "$name"
    ensure_base "$BASE"
  done
  for name in "${vms[@]}"; do
    vm_params "$name"
    vm_pid "$name" >/dev/null 2>&1 && die "$name is already running; run down first"
    rm -f "$LAB/overlays/$name.qcow2"
    qemu-img create -q -f qcow2 -F qcow2 -b "$LAB/base/$BASE.qcow2" "$LAB/overlays/$name.qcow2"
    start_vm "$name" "$LAB/overlays/$name.qcow2"
  done
  for name in "${vms[@]}"; do
    wait_ssh "$name"
    vm_ssh "$name" "sudo hostnamectl set-hostname $name && sudo sed -i 's/^127\.0\.1\.1 .*/127.0.1.1 $name/' /etc/hosts" </dev/null
  done
  # A base can ship /usr/local/sbin/lab-ready, for example to wait for GitLab.
  for name in "${vms[@]}"; do
    vm_ssh "$name" 'if [ -x /usr/local/sbin/lab-ready ]; then sudo /usr/local/sbin/lab-ready; fi' </dev/null ||
      die "$name: lab-ready failed"
  done
  # GitLab's readiness check passes while Workhorse still answers 502, and the first 200 can be
  # followed by another 502. Wait until the sign-in page, which pages probe, answers 200 through
  # the lab name six times in a row, 5 seconds apart.
  for name in "${vms[@]}"; do
    # shellcheck disable=SC2016 # the guest expands it
    vm_ssh "$name" 'f=/var/lib/lab/gitlab/scheme; sudo test -f "$f" || exit 0; scheme=$(sudo cat "$f")
      ok=0
      for i in $(seq 150); do
        code=$(curl --silent --insecure --output /dev/null --write-out "%{http_code}" "$scheme://gitlab.example.com/users/sign_in")
        if [ "$code" = 200 ]; then ok=$((ok + 1)); else ok=0; fi
        [ "$ok" -ge 6 ] && exit 0
        sleep 5
      done
      echo "sign-in page still answers $code" >&2; exit 1' </dev/null || die "$name: GitLab is not serving"
  done
  log "profile $profile is up"
}

cmd_down() {
  local name
  [[ -f $MARKER || $LAB == "$DEFAULT_LAB" ]] || {
    log "no lab in $LAB"; return 0
  }
  for name in $(running_vms); do
    [[ $name == cache ]] && continue
    stop_vm "$name" 120 || true
  done
  if vm_pid cache >/dev/null 2>&1; then stop_vm cache 120 || true; fi
  rm -f "$LAB"/overlays/*.qcow2 "$LAB"/run/*.pid
  log "lab is down"
}

cmd_reboot() {
  local name=$1 deadline
  vm_pid "$name" >/dev/null 2>&1 || die "$name is not running"
  vm_ssh "$name" 'sudo systemctl reboot' </dev/null >/dev/null 2>&1 || true
  # Wait until SSH goes away, then until it is back.
  deadline=$((SECONDS + 120))
  while vm_ssh "$name" true </dev/null 2>/dev/null; do
    ((SECONDS < deadline)) || die "$name: did not go down"
    sleep 1
  done
  wait_ssh "$name"
}

pass() { printf 'PASS  %s\n' "$*"; }
fail() {
  printf 'FAIL  %s\n' "$*"
  FAILED=1
}

cmd_check_host() {
  local home=${HANDBOOK_LAB_HOME:-$HOME} passwd=${HANDBOOK_LAB_PASSWD:-/etc/passwd} hits
  FAILED=0
  printf 'lab ports: 127.0.0.1:%s-%s\n' "$PORT_FIRST" "$PORT_LAST"
  # A VM of the host profile can have only relative paths on its command line, so its HOME,
  # which lies under the lab directory, also marks it.
  hits=$(pgrep -a qemu-system-x86 2>/dev/null | grep -F "$LAB" || true)
  local pid
  for pid in $(pgrep qemu-system 2>/dev/null); do
    tr '\0' '\n' 2>/dev/null <"/proc/$pid/environ" | grep -F "HOME=$LAB/" >/dev/null && hits+=" $pid"
  done
  if [[ -z $hits ]]; then pass "no lab QEMU process"; else fail "lab QEMU process: $hits"; fi
  # 22800-22899 are the lab ports. The host pages forward guest SSH to 2222-2224.
  hits=$(grep -E "^\[127\.0\.0\.1\]:(228[0-9][0-9]|222[2-4])[ ,]|^[^ ]*\.test[ ,]|,[^ ]*\.test[ ,]" "$home/.ssh/known_hosts" 2>/dev/null || true)
  if [[ -z $hits ]]; then pass "no lab entry in known_hosts"; else fail "lab entry in known_hosts"; fi
  hits=$(cut -d: -f1 "$passwd" | grep -E '^(lab|verify|gitlab-runner-.*)$' || true)
  if [[ -z $hits ]]; then pass "no lab account in passwd"; else fail "lab account in passwd: $hits"; fi
  hits=$(grep -rlF handbook-lab "$home/.config/systemd/user" 2>/dev/null || true)
  if [[ -z $hits ]]; then pass "no lab user unit"; else fail "lab user unit: $hits"; fi
  hits=$(ss -Htuln 2>/dev/null | awk '{print $5}' | grep -E ":(22[89][0-9][0-9])$" |
    awk -F: -v a="$PORT_FIRST" -v b="$PORT_LAST" '{p=$NF+0; if (p>=a && p<=b) print}' || true)
  if [[ -z $hits ]]; then pass "no listener in the lab port range"; else fail "listener in the lab port range: $hits"; fi
  return "$FAILED"
}

cmd_destroy() {
  local name pid
  [[ -f $MARKER ]] || die "$LAB has no ${MARKER##*/} file, so the lab did not make it; nothing removed"
  for name in $(running_vms); do
    pid=$(vm_pid "$name") && kill -KILL "$pid" 2>/dev/null || true
  done
  sleep 1
  # Only what the lab builds again. Transcripts and unknown files stay.
  for name in images base cache logs run seed ssh overlays virt; do
    rm -rf -- "${LAB:?}/$name"
  done
  log "lab destroyed; transcripts stay in $LAB"
}

case ${1:-} in
  build)
    shift
    cmd_build "$@"
    ;;
  up)
    shift
    cmd_up "$@"
    ;;
  down) cmd_down ;;
  ssh)
    shift
    (($# >= 1)) || die "usage: lab.sh ssh <vm> [command]"
    vm_ssh "$@"
    ;;
  reboot)
    (($# == 2)) || die "usage: lab.sh reboot <vm>"
    cmd_reboot "$2"
    ;;
  running) running_vms ;;
  vms) profile_vms "${2:?profile}" ;;
  check-host) cmd_check_host ;;
  destroy) cmd_destroy ;;
  *) die "usage: lab.sh build <base>|up <profile>|down|ssh <vm> [cmd]|reboot <vm>|running|vms <profile>|check-host|destroy" ;;
esac
