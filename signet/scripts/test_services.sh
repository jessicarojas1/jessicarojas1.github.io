#!/bin/bash
# Starts real programs for backend/tests/real_services.py: S3 and Azure storage, a mail server, a
# malware scanner and an identity provider. Needs Docker. For tests only: the passwords are public.
#   scripts/test_services.sh start <empty folder>      scripts/test_services.sh stop
set -euo pipefail
names=(signet-t-s3 signet-t-azure signet-t-mail signet-t-clamav signet-t-keycloak)
if [ "${1:-}" = stop ]; then docker rm -f "${names[@]}" >/dev/null; exit; fi
[ "${1:-}" = start ] && [ -n "${2:-}" ] || { sed -n 2,4p "$0"; exit 2; }
mkdir -p "$2"
d=$(cd "$2" && pwd)

openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj "/CN=Signet test authority" \
  -keyout "$d/ca.key" -out "$d/ca.pem" 2>/dev/null
openssl req -newkey rsa:2048 -nodes -subj /CN=localhost -keyout "$d/tls.key" -out "$d/tls.csr" 2>/dev/null
printf 'subjectAltName=DNS:localhost\nbasicConstraints=CA:FALSE\nauthorityKeyIdentifier=keyid\n' > "$d/ext"
openssl x509 -req -in "$d/tls.csr" -CA "$d/ca.pem" -CAkey "$d/ca.key" -CAcreateserial -days 2 \
  -extfile "$d/ext" -out "$d/tls.pem" 2>/dev/null
echo '{"identities":[{"name":"signet","credentials":[{"accessKey":"signet","secretKey":"only-for-tests"}],"actions":["Admin","Read","Write","List"]}]}' > "$d/s3.json"
echo 'signet:only-for-tests' > "$d/smtp"
cat > "$d/realm.json" <<'EOF'
{"realm": "signet", "enabled": true, "sslRequired": "all",
 "groups": [{"name": "legal"}],
 "users": [{"username": "uma", "enabled": true, "email": "uma@example.com", "emailVerified": true,
            "firstName": "Uma", "lastName": "User", "groups": ["/legal"],
            "credentials": [{"type": "password", "value": "only-for-tests"}]}],
 "clients": [{"clientId": "signet", "secret": "only-for-tests", "standardFlowEnabled": true,
              "redirectUris": ["http://localhost:8000/api/v1/auth/sso/callback"],
              "attributes": {"pkce.code.challenge.method": "S256"},
              "protocolMappers": [{"name": "groups", "protocol": "openid-connect",
                "protocolMapper": "oidc-group-membership-mapper",
                "config": {"claim.name": "groups", "full.path": "false", "id.token.claim": "true"}}]}]}
EOF
chmod 644 "$d"/*.key "$d"/*.pem "$d"/*.json "$d/smtp" # containers run as other users

docker run -d --name signet-t-s3 -p 127.0.0.1:8333:8333 -v "$d/s3.json:/s3.json:ro" \
  chrislusf/seaweedfs:latest server -s3 -s3.config=/s3.json >/dev/null
docker run -d --name signet-t-azure -p 127.0.0.1:10000:10000 mcr.microsoft.com/azure-storage/azurite:3.9.0 \
  azurite-blob --blobHost 0.0.0.0 --skipApiVersionCheck >/dev/null
docker run -d --name signet-t-mail -p 127.0.0.1:1025:1025 -p 127.0.0.1:8025:8025 -v "$d:/t:ro" \
  -e MP_SMTP_TLS_CERT=/t/tls.pem -e MP_SMTP_TLS_KEY=/t/tls.key -e MP_SMTP_REQUIRE_STARTTLS=true \
  -e MP_SMTP_AUTH_FILE=/t/smtp axllent/mailpit:v1.35.2 >/dev/null
docker run -d --name signet-t-clamav -p 127.0.0.1:3310:3310 clamav/clamav:stable-debian >/dev/null
docker run -d --name signet-t-keycloak -p 127.0.0.1:8443:8443 -v "$d:/t:ro" \
  -v "$d/realm.json:/opt/keycloak/data/import/realm.json:ro" quay.io/keycloak/keycloak:26.8.4 \
  start-dev --import-realm --https-certificate-file=/t/tls.pem --https-certificate-key-file=/t/tls.key >/dev/null

wait_for() { # name, command
  for _ in $(seq 90); do if bash -c "$2" >/dev/null 2>&1; then echo "$1 is ready"; return; fi; sleep 2; done
  echo "$1 did not start" >&2; docker logs --tail 40 "signet-t-$1" >&2; return 1
}
wait_for s3 'curl -s http://127.0.0.1:8333/'
wait_for azure 'curl -s http://127.0.0.1:10000/'
wait_for mail 'curl -fs http://127.0.0.1:8025/readyz'
wait_for keycloak "curl -fs --cacert '$d/ca.pem' https://localhost:8443/realms/signet/.well-known/openid-configuration"
wait_for clamav '[ "$(printf "zPING\0" | nc -w 3 127.0.0.1 3310 | tr -d "\0")" = PONG ]'
