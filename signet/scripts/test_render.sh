#!/bin/bash
# Start the image the way Render does, with the settings of render.yaml: a disk and secret files that
# belong to root, a generated address, and the first administrator from the environment.
#
#   ADMIN_URL=postgresql://postgres@127.0.0.1:5432/postgres   (may create databases)
# Needs Docker, psql, curl and Python with PyYAML. Creates and removes the database signet_render.
set -euo pipefail
cd "$(dirname "$0")/.."
work=$(mktemp -d)
name=signet-render-test
site=http://127.0.0.1:10000
fail() { echo "FAILED: $1" >&2; docker logs "$name" 2>&1 | tail -40 >&2; exit 1; }
ready() { for _ in $(seq 60); do curl -fs "$site/health/ready" >/dev/null && return; sleep 1; done; fail "$1"; }
cleanup() {
  docker rm -f "$name" >/dev/null 2>&1 || true
  docker volume rm "$name" >/dev/null 2>&1 || true
  psql "$ADMIN_URL" -qc 'DROP DATABASE IF EXISTS signet_render WITH (FORCE)' || true
  docker run --rm --user 0 --entrypoint rm -v "$work:/w" signet:render -rf /w/secrets >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT

password=$(openssl rand -hex 12)
PASSWORD=$password python3 - > "$work/env" <<'PY'
import base64, os, yaml
given = {"SIGNET_BOOTSTRAP_ORGANIZATION": "Example", "SIGNET_BOOTSTRAP_NAME": "Alex Admin",
         "SIGNET_BOOTSTRAP_EMAIL": "admin@example.com", "SIGNET_BOOTSTRAP_PASSWORD": os.environ["PASSWORD"]}
(service,) = yaml.safe_load(open("render.yaml"))["services"]
assert service["dockerCommand"] == "/entrypoint.sh all" and service["disk"]["mountPath"] == "/data"
for v in service["envVars"]:
    if "value" in v: value = v["value"]
    elif v.get("generateValue"): value = base64.b64encode(os.urandom(32)).decode()
    elif "fromDatabase" in v: value = "postgresql://signet_app@127.0.0.1:5432/signet_render"
    else: value = given.get(v["key"], "")  # fields left empty arrive as empty values
    print(f"{v['key']}={value}")
print("PORT=10000\nRENDER=true\nRENDER_EXTERNAL_URL=https://signet-test.onrender.com")
PY
user=$(sed -n 's/^SIGNET_IMAGE_USER=//p' "$work/env")
docker build -q -t signet:render --build-arg "SIGNET_IMAGE_USER=$user" . >/dev/null
psql "$ADMIN_URL" -qv ON_ERROR_STOP=1 -c 'CREATE DATABASE signet_render OWNER signet_app'
docker volume create "$name" >/dev/null
docker run --rm --user 0 --entrypoint sh -v "$name:/data" signet:render -c 'chown 0:0 /data && chmod 755 /data'
mkdir "$work/secrets" && echo test > "$work/secrets/seal.p12" && chmod 600 "$work/secrets/seal.p12"
docker run --rm --user 0 --entrypoint chown -v "$work/secrets:/s" signet:render -R 0:0 /s

docker run -d --name "$name" --network host --env-file "$work/env" -v "$name:/data" \
  -v "$work/secrets:/etc/secrets:ro" signet:render /entrypoint.sh all >/dev/null
ready "the service did not become ready"

# Nothing of the application may run as root or be able to become root again.
docker exec "$name" python -c '
import os, pathlib, re
seen = 0
for p in pathlib.Path("/proc").glob("[0-9]*"):
    if p.name == str(os.getpid()): continue
    try: cmd, status = (p / "cmdline").read_bytes(), (p / "status").read_text()
    except OSError: continue
    if b"app.worker" in cmd or b"uvicorn" in cmd or b"entrypoint" in cmd:
        seen += 1
        uid = re.search(r"Uid:\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)", status).groups()
        assert set(uid) == {"10001"}, (cmd, uid)
        assert re.search(r"CapEff:\s+0+\n", status) and re.search(r"NoNewPrivs:\s+1", status), cmd
assert seen >= 3, seen' || fail "a process has too many rights"
docker exec --user 10001 "$name" sh -c 'test -r /run/signet/seal.p12 && test -w /data' || fail "files are not prepared"

login() {
  curl -fs "$site/api/v1/auth/login" -H 'Content-Type: application/json' -H "CF-Connecting-IP: $2" \
    -d "{\"email\":\"admin@example.com\",\"password\":\"$1\"}"
}
login "$password" 203.0.113.9 | grep -q '"must_change_password":true' || fail "the first administrator cannot sign in"
seen=$(psql "${ADMIN_URL%/*}/signet_render" -Atc "SELECT ip FROM auth_sessions")
[ "$seen" = 203.0.113.9 ] || fail "the visitor's address was recorded as $seen"

docker restart -t 30 "$name" >/dev/null
ready "the service did not come back after a restart"
docker logs "$name" 2>&1 | grep -q 'An organization exists already' || fail "the second start is not recognized"
docker logs "$name" 2>&1 | grep -q 'worker stopped' || fail "the worker was cut off instead of stopped"
docker stop -t 30 "$name" >/dev/null
[ "$(docker inspect -f '{{.State.ExitCode}}' "$name")" = 0 ] || fail "stopping was not orderly"

# When one half dies, the container has to end, or the host would never restart it.
docker start "$name" >/dev/null
ready "the service did not start again"
docker exec "$name" python -c '
import os, pathlib, signal
for p in pathlib.Path("/proc").glob("[0-9]*/cmdline"):
    pid = int(p.parent.name)
    if pid != os.getpid() and b"app.worker" in p.read_bytes(): os.kill(pid, signal.SIGKILL)'
code=$(timeout 40 docker wait "$name") || fail "the container goes on without its worker"
[ "$code" = 1 ] || fail "a dead worker was reported as $code"
echo "Render start: passed"
