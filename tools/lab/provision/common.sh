# shellcheck shell=bash
# Sourced by the base provisioning scripts. Runs as root in the guest.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
APT=(apt-get -o DPkg::Lock::Timeout=300 -y)

common_prepare() {
  systemctl disable --now apt-daily.timer apt-daily-upgrade.timer
  "${APT[@]}" purge unattended-upgrades || true
}

# Any NIC name, DHCP. Overlays of one base run with different MACs.
common_network() {
  mkdir -p /etc/systemd/network
  cat >/etc/systemd/network/10-lab.network <<'NET'
[Match]
Name=en*

[Network]
DHCP=ipv4
NET
  rm -f /etc/netplan/*.yaml /etc/network/interfaces.d/50-cloud-init
  touch /etc/cloud/cloud-init.disabled
  systemctl enable systemd-networkd
}

# Static address on the lab link (the second NIC, matched by MAC). Applied now and at boot.
link_network() {
  local address=$1 mac=$2
  mkdir -p /etc/systemd/network
  cat >/etc/systemd/network/05-lab-link.network <<NET
[Match]
MACAddress=$mac

[Link]
RequiredForOnline=no

[Network]
Address=$address/24
LinkLocalAddressing=no
NET
  networkctl reload
  for _ in $(seq 30); do
    ip -4 addr show | grep " $address/" >/dev/null && return 0
    sleep 1
  done
  echo "lab link address $address did not come up" >&2
  return 1
}

common_finish() {
  "${APT[@]}" clean
  journalctl --rotate >/dev/null 2>&1 || true
  journalctl --vacuum-time=1s >/dev/null 2>&1 || true
  fstrim -av >/dev/null 2>&1 || true
}
