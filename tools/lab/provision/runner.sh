#!/usr/bin/env bash
# Runner VM base: the Debian base on the lab link (192.168.77.20). The host resolves
# gitlab.example.com through /etc/hosts and other names through QEMU's DNS (10.0.2.3), as a
# host whose own resolver does not know internal names. Only dnsmasq on the GitLab VM knows
# dns-check.example.com, so a job resolves that name only when the runner's `dns` points there.
# The packages are the prerequisites that runner guides list rather than install.
# --- common.sh is inlined by lab.sh ---
"${APT[@]}" update
"${APT[@]}" install podman netavark aardvark-dns uidmap dbus-user-session passt slirp4netns curl
link_network 192.168.77.20 52:54:00:68:01:13
systemctl disable --now systemd-resolved 2>/dev/null || true
rm -f /etc/resolv.conf
printf 'nameserver 10.0.2.3\n' >/etc/resolv.conf
printf '192.168.77.10 gitlab.example.com\n' >>/etc/hosts
common_finish
