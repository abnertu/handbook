#!/usr/bin/env bash
# Debian 13 guest base. apt, registries and Nix go through the cache VM at 10.0.2.2.
# --- common.sh is inlined by lab.sh ---
common_prepare
# The cache handles plain HTTP. HTTPS repositories go direct, uncached.
sed -i -E 's#https://(deb|security)\.debian\.org#http://\1.debian.org#g' /etc/apt/mirrors/*.list /etc/apt/sources.list.d/*.sources 2>/dev/null || true
cat >/etc/apt/apt.conf.d/01lab-cache <<'CFG'
Acquire::http::Proxy "http://10.0.2.2:22814";
Acquire::https::Proxy "DIRECT";
CFG
"${APT[@]}" update

mkdir -p /etc/containers/registries.conf.d
{
  for pair in docker.io:22810 quay.io:22811 ghcr.io:22812 registry.gitlab.com:22813; do
    printf '[[registry]]\nprefix = "%s"\nlocation = "%s"\n\n[[registry.mirror]]\nlocation = "10.0.2.2:%s"\ninsecure = true\n\n' \
      "${pair%%:*}" "${pair%%:*}" "${pair##*:}"
  done
} >/etc/containers/registries.conf.d/50-lab-cache.conf
mkdir -p /etc/docker
cat >/etc/docker/daemon.json <<'CFG'
{
  "registry-mirrors": ["http://10.0.2.2:22810"],
  "insecure-registries": ["10.0.2.2:22810"]
}
CFG

# A reader keeps a login session open; linger keeps /run/user/1000 between lab units.
loginctl enable-linger lab
install -d -m 700 /var/lib/lab /var/lib/lab/secrets
common_network
common_finish
