#!/usr/bin/env bash
# GitLab TLS base: the GitLab base served over HTTPS with a certificate from a lab CA.
# The CA key stays in /var/lib/lab/secrets inside this VM. The CA certificate is public.
# --- common.sh is inlined by lab.sh ---
HOST=gitlab.example.com
umask 077
openssl req -x509 -new -nodes -newkey ec -pkeyopt ec_paramgen_curve:P-256 \
  -keyout /var/lib/lab/secrets/lab-ca-key -out /var/lib/lab/gitlab/ca.crt -days 120 \
  -subj "/CN=Handbook Lab CA" -addext "basicConstraints=critical,CA:TRUE" \
  -addext "keyUsage=critical,keyCertSign,cRLSign" 2>/dev/null
chmod 644 /var/lib/lab/gitlab/ca.crt
install -d -m 755 /srv/gitlab/config/ssl
openssl req -new -nodes -newkey ec -pkeyopt ec_paramgen_curve:P-256 \
  -keyout /srv/gitlab/config/ssl/$HOST.key -out /var/lib/lab/gitlab/server.csr -subj "/CN=$HOST" 2>/dev/null
# Python 3.13 verifies strictly: the CA needs keyUsage, the server certificate needs the key IDs.
printf 'subjectAltName=DNS:%s\nbasicConstraints=CA:FALSE\nkeyUsage=digitalSignature\nextendedKeyUsage=serverAuth\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\n' "$HOST" \
  >/var/lib/lab/gitlab/server.ext
openssl x509 -req -in /var/lib/lab/gitlab/server.csr -CA /var/lib/lab/gitlab/ca.crt \
  -CAkey /var/lib/lab/secrets/lab-ca-key -CAcreateserial -CAserial /var/lib/lab/gitlab/ca.srl \
  -out /srv/gitlab/config/ssl/$HOST.crt -days 120 -extfile /var/lib/lab/gitlab/server.ext 2>/dev/null
chmod 644 /srv/gitlab/config/ssl/$HOST.crt
rm -f /var/lib/lab/gitlab/server.csr /var/lib/lab/gitlab/server.ext
# This VM trusts the lab CA, so the API helper verifies the certificate.
install -m 644 /var/lib/lab/gitlab/ca.crt /usr/local/share/ca-certificates/handbook-lab-ca.crt
update-ca-certificates >/dev/null
/usr/local/sbin/lab-gitlab-env https
# The parent base enables GitLab at boot with the HTTP settings, so restart it to load HTTPS.
systemctl restart lab-gitlab.service
/usr/local/sbin/lab-ready
# /-/health answers only the monitoring allowlist, so check the sign-in page. curl verifies the
# certificate against the system store, which now holds the lab CA. Workhorse can answer 502 first.
for _ in $(seq 120); do
  code=$(curl --silent --output /dev/null --write-out '%{http_code}' "https://$HOST/users/sign_in" || true)
  [ "$code" = 200 ] && break
  sleep 5
done
[ "$code" = 200 ] || {
  echo "HTTPS sign-in page answers $code" >&2; exit 1
}
systemctl stop lab-gitlab.service
common_finish
