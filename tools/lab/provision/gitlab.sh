#!/usr/bin/env bash
# GitLab VM base: GitLab CE in a rootful Podman container on the lab link (192.168.77.10),
# plain HTTP. dnsmasq on the link answers gitlab.example.com for the runner VM. The root
# password and the API token stay in /var/lib/lab/secrets inside this VM.
# --- common.sh is inlined by lab.sh ---
GITLAB_IMAGE=docker.io/gitlab/gitlab-ce:19.5.3-ce.0
HOST=gitlab.example.com
ADDR=192.168.77.10

"${APT[@]}" update
"${APT[@]}" install podman dnsmasq curl python3 openssl
link_network "$ADDR" 52:54:00:68:01:12

mkdir -p /etc/dnsmasq.d
cat >/etc/dnsmasq.d/lab.conf <<CFG
no-resolv
server=10.0.2.3
listen-address=$ADDR
bind-dynamic
host-record=$HOST,$ADDR
host-record=dns-check.example.com,$ADDR
CFG
systemctl enable dnsmasq
systemctl restart dnsmasq
grep -q " $HOST\$" /etc/hosts || printf '%s %s\n' "$ADDR" "$HOST" >>/etc/hosts

install -d -m 700 /var/lib/lab/gitlab /var/lib/lab/gitlab/runners
install -d -m 755 /srv/gitlab /srv/gitlab/config /srv/gitlab/logs /srv/gitlab/data
python3 - <<'PY'
import os, secrets
os.umask(0o077)
password = secrets.token_urlsafe(24).replace('-', 'x').replace('_', 'y') + 'aA1'
open('/var/lib/lab/secrets/gitlab-root-password', 'w').write(password + '\n')
PY

# Writes the container environment for one URL scheme (http or https).
cat >/usr/local/sbin/lab-gitlab-env <<'SH'
#!/bin/sh
set -eu
scheme=$1
password=$(cat /var/lib/lab/secrets/gitlab-root-password)
omnibus="external_url '$scheme://gitlab.example.com'; puma['worker_processes'] = 2; sidekiq['concurrency'] = 5; prometheus_monitoring['enable'] = false; gitlab_rails['registry_enabled'] = false; gitlab_rails['usage_ping_enabled'] = false"
if [ "$scheme" = https ]; then
  omnibus="$omnibus; letsencrypt['enable'] = false; nginx['redirect_http_to_https'] = true"
fi
umask 077
printf 'GITLAB_ROOT_PASSWORD=%s\nGITLAB_OMNIBUS_CONFIG=%s\n' "$password" "$omnibus" >/var/lib/lab/gitlab/gitlab.env
printf '%s\n' "$scheme" >/var/lib/lab/gitlab/scheme
SH
chmod 700 /usr/local/sbin/lab-gitlab-env
/usr/local/sbin/lab-gitlab-env http

# Called by lab.sh up: waits until GitLab is ready.
cat >/usr/local/sbin/lab-ready <<'SH'
#!/bin/sh
set -eu
scheme=$(cat /var/lib/lab/gitlab/scheme)
timeout 1500 sh -c "until podman exec gitlab curl --fail --silent --insecure --output /dev/null '$scheme://localhost/-/readiness?all=1' 2>/dev/null; do sleep 5; done"
SH
chmod 755 /usr/local/sbin/lab-ready

timeout 1800 podman pull "$GITLAB_IMAGE"

cat >/etc/systemd/system/lab-gitlab.service <<UNIT
[Unit]
Description=Lab GitLab
Wants=network-online.target
After=network-online.target dnsmasq.service

[Service]
ExecStartPre=/bin/sh -c 'for i in \$(seq 60); do ip -4 addr show | grep -q " $ADDR/" && exit 0; sleep 1; done; exit 1'
ExecStartPre=-/usr/bin/podman rm --force gitlab
ExecStart=/usr/bin/podman run --rm --name gitlab --hostname $HOST --env-file /var/lib/lab/gitlab/gitlab.env --shm-size 256m --publish $ADDR:80:80 --publish $ADDR:443:443 --volume /srv/gitlab/config:/etc/gitlab --volume /srv/gitlab/logs:/var/log/gitlab --volume /srv/gitlab/data:/var/opt/gitlab $GITLAB_IMAGE
ExecStop=/usr/bin/podman stop --time 120 gitlab
Restart=always
RestartSec=5
TimeoutStartSec=0
TimeoutStopSec=180

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now lab-gitlab.service
/usr/local/sbin/lab-ready

# API token for the lab helper. gitlab-rails runs as the git user, so the token goes through
# /tmp in the container and straight into the secrets directory.
cat >/srv/gitlab/config/lab-pat.rb <<'RUBY'
user = User.find_by_username!('root')
token = user.personal_access_tokens.build(name: 'lab', scopes: [:api, :admin_mode], expires_at: 60.days.from_now)
token.organization = user.organizations.first || Organizations::Organization.first if token.respond_to?(:organization=)
token.save!
File.open('/tmp/lab-pat.value', File::WRONLY | File::CREAT | File::TRUNC, 0o600) { |file| file.puts(token.token) }
RUBY
podman exec gitlab gitlab-rails runner /etc/gitlab/lab-pat.rb >/dev/null
rm -f /srv/gitlab/config/lab-pat.rb
(umask 077 && podman exec gitlab cat /tmp/lab-pat.value >/var/lib/lab/secrets/gitlab-pat)
podman exec gitlab rm -f /tmp/lab-pat.value

python3 - <<'PY'
import json, time, urllib.error, urllib.request
token = open('/var/lib/lab/secrets/gitlab-pat').read().strip()
def call(method, path, body=None):
    request = urllib.request.Request(f'http://gitlab.example.com/api/v4{path}', method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={'PRIVATE-TOKEN': token, 'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)
for _ in range(60):
    try:
        call('GET', '/version')
        break
    except (urllib.error.URLError, OSError):
        time.sleep(5)
project = call('POST', '/projects', {'name': 'lab', 'visibility': 'private', 'initialize_with_readme': True,
                                     'auto_devops_enabled': False})
open('/var/lib/lab/gitlab/project.id', 'w').write(f"{project['id']}\n")
PY

systemctl stop lab-gitlab.service
common_finish
