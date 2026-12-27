#!/usr/bin/env bash
# Containers VM base: Docker (rootful) and Podman (rootless for the lab account) side by side,
# with Docker Compose and podman-compose. Packages come from Debian 13 through the apt cache;
# images come through the registry caches that the Debian base configures.
# --- common.sh is inlined by lab.sh ---
"${APT[@]}" update
"${APT[@]}" install docker.io docker-compose docker-buildx podman crun podman-compose netavark \
  aardvark-dns uidmap dbus-user-session passt slirp4netns curl jq skopeo nftables iproute2 \
  libcap2-bin tcpdump
systemctl enable docker.service
dpkg-query -W -f='${Package} ${Version}\n' docker.io docker-compose docker-buildx podman \
  podman-compose netavark aardvark-dns passt containerd runc crun conmon 2>/dev/null || true
common_finish
