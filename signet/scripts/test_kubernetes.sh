#!/bin/bash
# Applies deploy/kubernetes/signet.yaml to a fresh local cluster and uses Signet in it: migration,
# two web pods, two workers, PostgreSQL and S3 storage in other pods. Needs Docker, kind and kubectl.
#   scripts/test_kubernetes.sh <image>      (the image has to exist locally)
set -euo pipefail
image=${1:?image}
cd "$(dirname "$0")/.."
kind create cluster --name signet-test --wait 120s
trap 'kind delete cluster --name signet-test' EXIT
kind load docker-image "$image" --name signet-test
k() { kubectl --context kind-signet-test "$@"; }

k apply -f - <<'EOF'
apiVersion: v1
kind: Namespace
metadata: { name: deps }
---
apiVersion: v1
kind: ConfigMap
metadata: { name: files, namespace: deps }
data:
  init.sql: |
    CREATE ROLE signet_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'only-for-tests';
    CREATE DATABASE signet OWNER signet_app;
  s3.json: |
    {"identities": [{"name": "signet", "credentials": [{"accessKey": "signet", "secretKey": "only-for-tests"}], "actions": ["Admin", "Read", "Write", "List"]}]}
---
apiVersion: v1
kind: Pod
metadata: { name: db, namespace: deps, labels: { app: db } }
spec:
  containers:
    - name: db
      image: postgres:16-alpine
      env: [{ name: POSTGRES_PASSWORD, value: only-for-tests }]
      volumeMounts: [{ name: files, mountPath: /docker-entrypoint-initdb.d/init.sql, subPath: init.sql }]
      readinessProbe: { exec: { command: [pg_isready, -h, 127.0.0.1, -U, signet_app, -d, signet] } }
  volumes: [{ name: files, configMap: { name: files } }]
---
apiVersion: v1
kind: Pod
metadata: { name: s3, namespace: deps, labels: { app: s3 } }
spec:
  containers:
    - name: s3
      image: chrislusf/seaweedfs:latest
      args: [server, -s3, -s3.port=80, -s3.config=/s3.json, -ip.bind=0.0.0.0]
      volumeMounts: [{ name: files, mountPath: /s3.json, subPath: s3.json }]
      readinessProbe: { tcpSocket: { port: 80 } }
  volumes: [{ name: files, configMap: { name: files } }]
---
apiVersion: v1
kind: Service
metadata: { name: db, namespace: deps }
spec: { selector: { app: db }, ports: [{ port: 5432 }] }
---
apiVersion: v1
kind: Service
metadata: { name: s3, namespace: deps }
spec: { selector: { app: s3 }, ports: [{ name: s3, port: 80 }, { name: master, port: 9333 }] }
EOF
k -n deps wait --for=condition=Ready pod --all --timeout=180s

k create namespace signet
key() { openssl rand -base64 32 | tr -d '\n'; }
k -n signet create secret generic signet \
  --from-literal=signet_master_key="$(key)" --from-literal=signet_audit_key="$(key)" \
  --from-literal=signet_jwt_secret="$(key)" --from-literal=signet_smtp_password=unused \
  --from-literal=signet_database_url='postgresql://signet_app:only-for-tests@db.deps/signet'
# The manifest as it is shipped, with the values that its first lines say to replace.
sed -e "s|registry.example.com/signet:1.0.0|$image|" -e 's|example-signet|signet|' \
  -e 's|^  SIGNET_S3_REGION:.*|&\n  SIGNET_S3_ENDPOINT: http://s3.deps\n  AWS_ACCESS_KEY_ID: signet\n  AWS_SECRET_ACCESS_KEY: only-for-tests|' \
  deploy/kubernetes/signet.yaml | k apply -f -
show() { k -n signet get pods,jobs,events; k -n signet logs -l app=signet --tail 40 --prefix; }
k -n signet wait --for=condition=complete job/signet-migrate --timeout=180s || { show; exit 1; }
k -n signet rollout restart deploy/signet-web deploy/signet-worker # as the guide says after a migration
k -n signet rollout status deploy/signet-web --timeout=180s || { show; exit 1; }
k -n signet rollout status deploy/signet-worker --timeout=180s || { show; exit 1; }

inside() { k -n signet exec deploy/signet-web -- "$@"; }
inside python -c "
import boto3
boto3.client('s3', region_name='us-east-1', endpoint_url='http://s3.deps').create_bucket(Bucket='signet')"
password=$(openssl rand -hex 12)
inside env SIGNET_BOOTSTRAP_PASSWORD="$password" python -m app.cli bootstrap --organization Test --email smoke@example.com --name Smoke
k -n signet port-forward svc/signet 8899:80 >/dev/null &
forward=$!
trap 'kill $forward; kind delete cluster --name signet-test' EXIT
for _ in $(seq 30); do curl -fs http://127.0.0.1:8899/health/ready >/dev/null && break; sleep 1; done
docker run --rm --network host -e SIGNET_BOOTSTRAP_PASSWORD="$password" -v "$PWD/backend/tests/smoke.py:/smoke.py:ro" \
  "$image" python /smoke.py http://127.0.0.1:8899 smoke@example.com || { show; exit 1; }
inside python -m app.cli verify-audit
# The network policy lets storage through and nothing that is not listed.
inside python -c "
import socket
socket.create_connection(('s3.deps', 80), 5).close()
try: socket.create_connection(('s3.deps', 9333), 5)
except OSError: print('Unlisted port is blocked')
else: raise SystemExit('An unlisted port can be reached')"
