#!/usr/bin/env bash
# Deploys the Kustomize base and the Helm chart to a throwaway kind cluster and
# checks that both serve traffic with Pod Security "restricted" and the
# NetworkPolicies enforced. Needs docker, kind, kubectl and helm, plus local images
# tagged sentinel-qms/backend:ci and sentinel-qms/frontend:ci.
set -euo pipefail

cd "$(dirname "$0")/../kubernetes"
cluster=sentinel-smoke
work=$(mktemp -d)
export KUBECONFIG="$work/kubeconfig"
trap 'kind delete cluster --name "$cluster"; rm -rf "$work"' EXIT

kind create cluster --name "$cluster" --wait 90s
kind load docker-image --name "$cluster" sentinel-qms/backend:ci sentinel-qms/frontend:ci

kubectl create namespace ingress-nginx
kubectl create namespace db
kubectl -n db run postgres --image=postgres:16-alpine --port=5432 --expose \
  --env=POSTGRES_USER=sentinel --env=POSTGRES_PASSWORD=ci-only
kubectl -n db wait --for=condition=Ready pod/postgres --timeout=120s
for db in kustomize helm; do
  for _ in $(seq 30); do
    kubectl -n db exec postgres -- createdb -h 127.0.0.1 -U sentinel "$db" && break
    sleep 1
  done
done
# Stands in for the ingress controller, the only outside caller the policies allow.
kubectl -n ingress-nginx run caller --image=curlimages/curl --command -- sleep 3600
kubectl -n default run stranger --image=curlimages/curl --command -- sleep 3600
kubectl -n ingress-nginx wait --for=condition=Ready pod/caller --timeout=90s
kubectl -n default wait --for=condition=Ready pod/stranger --timeout=90s

# A Service can refuse connections for a moment after its pods turn ready, until
# kube-proxy has picked up the new endpoints.
retry=(--retry 15 --retry-delay 2 --retry-all-errors)

check() { # namespace, resource name prefix
  local ns=$1 name=$2 body
  for part in backend frontend; do
    if ! kubectl -n "$ns" rollout status "deploy/$name-$part" --timeout=180s; then
      kubectl -n "$ns" get pods
      kubectl -n "$ns" logs "deploy/$name-$part" --tail=60 || true
      return 1
    fi
  done
  body=$(kubectl -n ingress-nginx exec caller -- curl -fsS -m 10 "${retry[@]}" "http://$name-backend.$ns:8000/health")
  echo "$body"
  grep -q '"connected":true' <<<"$body"
  grep -q '"environment":"production"' <<<"$body"
  kubectl -n ingress-nginx exec caller -- curl -fsS -m 10 "${retry[@]}" "http://$name-frontend.$ns:8080/" | grep -qi '<!doctype html>'
  if kubectl -n default exec stranger -- curl -fsS -m 5 "http://$name-backend.$ns:8000/health"; then
    echo "NetworkPolicy did not block a caller from another namespace" >&2
    return 1
  fi
  kubectl -n "$ns" get pods # shows restarts, which a retry could otherwise hide
  echo "$ns: OK"
}

url=postgresql+psycopg://sentinel:ci-only@postgres.db:5432
jwt=ci-secret-not-a-real-secret-min-32chars

kubectl kustomize base \
  | sed -e 's#\(image: sentinel-qms/[a-z]*\):latest#\1:ci#' \
        -e "s#DATABASE_URL: .*#DATABASE_URL: $url/kustomize#" \
        -e "s#JWT_SECRET: .*#JWT_SECRET: $jwt#" \
  | kubectl apply -f -
check sentinel-qms sentinel
kubectl delete namespace sentinel-qms --wait --timeout=120s

kubectl create namespace sentinel-helm
kubectl label namespace sentinel-helm pod-security.kubernetes.io/enforce=restricted
helm install sentinel-qms helm/sentinel-qms --namespace sentinel-helm \
  --set image.backend.tag=ci --set image.frontend.tag=ci \
  --set secrets.values.DATABASE_URL="$url/helm" --set secrets.values.JWT_SECRET="$jwt"
check sentinel-helm sentinel-qms
