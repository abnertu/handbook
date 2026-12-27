#!/usr/bin/env bash
# Arch base: the Arch Linux cloud image on the lab link (192.168.77.20), as the runner VM is
# for Debian. Packages come from the Arch Linux Archive at the image's date, so a rebuild
# installs the same versions. The packages are the prerequisites that the runner guides list,
# plus git and python for installing gitlab-runnerctl in a venv.
# --- common.sh is inlined by lab.sh; only common_network and link_network apply to Arch ---
ARCHIVE_DATE=2026/12/01
# shellcheck disable=SC2016 # pacman expands $repo and $arch
printf 'Server = https://archive.archlinux.org/repos/%s/$repo/os/$arch\n' "$ARCHIVE_DATE" >/etc/pacman.d/mirrorlist
systemctl is-active --quiet pacman-init.service || systemctl start pacman-init.service || true
pacman-key --populate archlinux >/dev/null
pacman -Syu --noconfirm --needed podman netavark aardvark-dns passt slirp4netns curl git python sudo
common_network
link_network 192.168.77.20 52:54:00:68:01:14
systemctl disable --now systemd-resolved 2>/dev/null || true
rm -f /etc/resolv.conf
printf 'nameserver 10.0.2.3\n' >/etc/resolv.conf
printf '192.168.77.10 gitlab.example.com\n' >>/etc/hosts
rm -rf /var/cache/pacman/pkg/*
journalctl --rotate >/dev/null 2>&1 || true
journalctl --vacuum-time=1s >/dev/null 2>&1 || true
fstrim -av >/dev/null 2>&1 || true
