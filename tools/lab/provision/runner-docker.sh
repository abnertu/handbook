#!/usr/bin/env bash
# Runner VM base with Docker, on top of the runner base. gitlab-runner is not here: the pages
# install it. Containers ask dnsmasq on the GitLab VM, which knows the lab names; a reader's
# containers find a public GitLab through any resolver. The lab registry is plain HTTP.
# --- common.sh is inlined by lab.sh ---
"${APT[@]}" update
"${APT[@]}" install docker.io docker-buildx curl jq git
printf '192.168.77.10 registry.example.com\n' >>/etc/hosts
cat >/etc/docker/daemon.json <<'CFG'
{
  "registry-mirrors": ["http://10.0.2.2:22810"],
  "insecure-registries": ["10.0.2.2:22810", "registry.example.com"],
  "dns": ["192.168.77.10"]
}
CFG
systemctl enable docker.service
systemctl restart docker.service
# The lab account is a reader who manages Docker without sudo, as the lab pages assume.
usermod -aG docker lab
dpkg-query -W -f='${Package} ${Version}\n' docker.io containerd runc
common_finish
