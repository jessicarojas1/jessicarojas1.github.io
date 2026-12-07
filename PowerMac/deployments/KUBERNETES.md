# Kubernetes — PowerMac download portal

> **Applicability:** the macOS app does not run in Kubernetes (no macOS nodes). The cluster can host the **download portal** image and run the **PowerMacCore self-test** as part of the image build. Signing/notarization happens on a macOS runner outside the cluster.

Cross-links: [SINGLE_LINUX_SERVER](SINGLE_LINUX_SERVER.md) · [Dockerfile](../Dockerfile) · [DEPLOYMENT](../docs/DEPLOYMENT.md)

## 1. Deployment architecture
`Deployment` (2 replicas, non-root, read-only rootfs) + `Service` + `Ingress` with TLS. Image built in CI (stage 1 = Linux self-test) and pushed to a registry.

## 2. Topology
```
 macOS runner: build-app.sh → sign → notarize → commit dist/
        │
 CI (Linux): docker build (self-test) → push image
        │
 Ingress (TLS) ──► Service :80 ──► Deployment powermac-portal ×2 (:8080)
```

## 3. Prerequisites
| Item | Version |
|---|---|
| Kubernetes | 1.27+ |
| Ingress controller + cert-manager | any current |
| Registry | GHCR / ECR / ACR |

## 4. Identity & credentials
Pull with workload identity where available: **IRSA** on EKS (role with `ecr:GetAuthorizationToken`, `ecr:BatchGetImage`, `ecr:GetDownloadUrlForLayer` scoped to the repo ARN), **AKS workload identity / kubelet managed identity** with `AcrPull` on the registry. No static keys in manifests. The pod needs no Kubernetes API access: `automountServiceAccountToken: false`.

## 5. Environment variables
The container needs none.

| Variable | Example | Purpose |
|---|---|---|
| Image (AWS Commercial) | `123456789012.dkr.ecr.us-east-1.amazonaws.com/powermac-portal:1.0.0` | Partition `aws` |
| Image (AWS GovCloud) | `123456789012.dkr.ecr.us-gov-west-1.amazonaws.com/powermac-portal:1.0.0` | Partition `aws-us-gov` (FIPS endpoints available) |
| Image (Azure Commercial) | `acme.azurecr.io/powermac-portal:1.0.0` | ACR |
| Image (Azure Government) | `acme.azurecr.us/powermac-portal:1.0.0` | ACR in Azure Government |

## 6. Configuration references
```yaml
apiVersion: apps/v1
kind: Deployment
metadata: { name: powermac-portal }
spec:
  replicas: 2
  selector: { matchLabels: { app: powermac-portal } }
  template:
    metadata: { labels: { app: powermac-portal } }
    spec:
      automountServiceAccountToken: false
      securityContext: { runAsNonRoot: true, runAsUser: 101, seccompProfile: { type: RuntimeDefault } }
      containers:
        - name: portal
          image: ghcr.io/acme/powermac-portal:1.0.0
          ports: [{ containerPort: 8080 }]
          securityContext: { readOnlyRootFilesystem: true, allowPrivilegeEscalation: false, capabilities: { drop: [ALL] } }
          resources: { requests: { cpu: 10m, memory: 32Mi }, limits: { cpu: 200m, memory: 128Mi } }
          readinessProbe: { httpGet: { path: /healthz, port: 8080 } }
          livenessProbe:  { httpGet: { path: /healthz, port: 8080 } }
          volumeMounts: [{ name: tmp, mountPath: /tmp }, { name: cache, mountPath: /var/cache/nginx }]
      volumes: [{ name: tmp, emptyDir: {} }, { name: cache, emptyDir: {} }]
---
apiVersion: v1
kind: Service
metadata: { name: powermac-portal }
spec: { selector: { app: powermac-portal }, ports: [{ port: 80, targetPort: 8080 }] }
```
Add an `Ingress` with your TLS issuer and a `PodDisruptionBudget` (`minAvailable: 1`).

## 7. Verification
```bash
kubectl rollout status deploy/powermac-portal
kubectl port-forward svc/powermac-portal 8080:80 &
curl -fsS localhost:8080/healthz
curl -fsSI localhost:8080/dist/PowerMac-macOS.zip | grep -i attachment
```

## 8. Day-2 operations
New release → new image tag → `kubectl set image deploy/powermac-portal portal=<new>`; rollback with `kubectl rollout undo`.

## 9. Troubleshooting
| Symptom | Fix |
|---|---|
| `ImagePullBackOff` | Check IRSA/workload-identity role and registry region/partition. |
| CrashLoop with permission errors | Ensure the `emptyDir` mounts for `/tmp` and `/var/cache/nginx`. |
