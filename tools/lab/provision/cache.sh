#!/usr/bin/env bash
# Cache VM: registry pull-through caches, apt-cacher-ng and a cache.nixos.org proxy.
# Data lives on the persistent disk with serial "labcache".
# --- common.sh is inlined by lab.sh ---
common_prepare
"${APT[@]}" update
"${APT[@]}" install docker-registry apt-cacher-ng nginx-light

disk=/dev/disk/by-id/virtio-labcache
for _ in $(seq 30); do
  [[ -e $disk ]] && break
  sleep 1
done
[[ -e $disk ]] || {
  echo "cache disk missing" >&2; exit 1
}
blkid "$disk" >/dev/null || mkfs.ext4 -q -L labcache "$disk"
mkdir -p /srv/cache
grep -q labcache /etc/fstab || echo 'LABEL=labcache /srv/cache ext4 defaults,nofail,x-systemd.device-timeout=60 0 2' >>/etc/fstab
systemctl daemon-reload
mount /srv/cache
mkdir -p /srv/cache/registry /srv/cache/apt /srv/cache/nix

systemctl disable --now docker-registry.service
mkdir -p /etc/lab
declare -A remotes=([docker]=https://registry-1.docker.io [quay]=https://quay.io [ghcr]=https://ghcr.io [gitlab]=https://registry.gitlab.com)
declare -A ports=([docker]=5000 [quay]=5001 [ghcr]=5002 [gitlab]=5003)
for name in "${!remotes[@]}"; do
  mkdir -p "/srv/cache/registry/$name"
  cat >"/etc/lab/registry-$name.yml" <<CFG
version: 0.1
log:
  level: warn
storage:
  filesystem:
    rootdirectory: /srv/cache/registry/$name
  delete:
    enabled: true
http:
  addr: :${ports[$name]}
proxy:
  remoteurl: ${remotes[$name]}
CFG
done
chown -R docker-registry: /srv/cache/registry
cat >/etc/systemd/system/lab-registry@.service <<'UNIT'
[Unit]
Description=Pull-through registry cache %i
RequiresMountsFor=/srv/cache
After=network-online.target
Wants=network-online.target

[Service]
User=docker-registry
ExecStart=/usr/bin/docker-registry serve /etc/lab/registry-%i.yml
Restart=on-failure

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now lab-registry@docker lab-registry@quay lab-registry@ghcr lab-registry@gitlab

cat >/etc/apt-cacher-ng/zz-lab.conf <<'CFG'
CacheDir: /srv/cache/apt
PassThroughPattern: .*
CFG
chown -R apt-cacher-ng: /srv/cache/apt
mkdir -p /etc/systemd/system/apt-cacher-ng.service.d
printf '[Unit]\nRequiresMountsFor=/srv/cache\n' >/etc/systemd/system/apt-cacher-ng.service.d/lab.conf
systemctl daemon-reload
systemctl restart apt-cacher-ng

chown -R www-data: /srv/cache/nix
rm -f /etc/nginx/sites-enabled/default
cat >/etc/nginx/conf.d/lab-nix.conf <<'CFG'
proxy_cache_path /srv/cache/nix levels=1:2 keys_zone=nix:50m max_size=150g inactive=365d use_temp_path=off;
server {
  listen 8080;
  location / {
    proxy_pass https://cache.nixos.org;
    proxy_set_header Host cache.nixos.org;
    proxy_ssl_server_name on;
    proxy_cache nix;
    proxy_cache_valid 200 365d;
    proxy_cache_valid 404 1m;
    proxy_cache_use_stale error timeout updating http_500 http_502 http_503 http_504;
  }
}
CFG
mkdir -p /etc/systemd/system/nginx.service.d
printf '[Unit]\nRequiresMountsFor=/srv/cache\n' >/etc/systemd/system/nginx.service.d/lab.conf
systemctl daemon-reload
nginx -t
systemctl restart nginx

cat >/usr/local/sbin/lab-cache-ready <<'SH'
#!/bin/bash
# Waits until every cache service answers.
deadline=$((SECONDS + 120))
for url in http://127.0.0.1:5000/v2/ http://127.0.0.1:5001/v2/ http://127.0.0.1:5002/v2/ http://127.0.0.1:5003/v2/ http://127.0.0.1:3142/acng-report.html http://127.0.0.1:8080/nix-cache-info; do
  until curl --silent --output /dev/null --max-time 5 "$url"; do
    ((SECONDS < deadline)) || { echo "not ready: $url" >&2; exit 1; }
    sleep 1
  done
done
SH
chmod 755 /usr/local/sbin/lab-cache-ready
/usr/local/sbin/lab-cache-ready
common_network
common_finish
