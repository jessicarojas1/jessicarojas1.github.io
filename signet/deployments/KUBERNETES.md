# Kubernetes

The manifests in [`deploy/kubernetes/signet.yaml`](../deploy/kubernetes/signet.yaml) have been parsed
but not applied to a cluster yet.

## 1. Architecture

Two web pods and two worker pods from one image, an external PostgreSQL 16 and object storage.
Pods hold no state, so they need no shared volume.

## 2. Topology

    ingress (TLS) ──> Service signet ──> web ×2 ──┬──> PostgreSQL (managed or operator)
                                      worker ×2 ──┼──> S3 / Azure Blob (ciphertext)
                                migrate (Job) ────┴──> SMTP, identity provider, TSA

## 3. Prerequisites

- Kubernetes with an ingress controller, TLS certificates and a network plugin that enforces
  NetworkPolicy.
- The image in your registry: `docker build -t registry.example.com/signet:1.0.0 signet`.
- PostgreSQL 16 with an account that is no superuser and has no `BYPASSRLS`, and owns the database.
- S3 or Azure Blob. Several pods cannot share the local storage type safely without a shared volume.

## 4. Identity and credentials

Give the service account a cloud identity: IRSA or EKS Pod Identity on AWS, workload identity on
Azure. The policies are in [AWS.md](AWS.md) and [AZURE.md](AZURE.md). On Azure, also label the pods
`azure.workload.identity/use: "true"`.

Other secrets are files in `/run/secrets`, named like the variable in lower case. Prefer the Secrets
Store CSI driver or External Secrets over a secret made by hand:

    kubectl -n signet create secret generic signet \
      --from-file=signet_master_key --from-file=signet_audit_key --from-file=signet_jwt_secret \
      --from-file=signet_database_url --from-file=signet_smtp_password

Make sure that the files have no line break at the end (`printf %s`). Turn on encryption of secrets
in etcd.

## 5. Environment variables

They are in the ConfigMap `signet`.

| Variable | AWS Commercial | AWS GovCloud | Azure Commercial | Azure Government |
|---|---|---|---|---|
| `SIGNET_STORAGE_BACKEND` | `s3` | `s3` | `azure` | `azure` |
| `SIGNET_S3_REGION` | `us-east-1` | `us-gov-west-1` | | |
| `SIGNET_S3_ENDPOINT` | empty | `https://s3-fips.us-gov-west-1.amazonaws.com` | | |
| `SIGNET_AZURE_ACCOUNT_URL` | | | `https://x.blob.core.windows.net` | `https://x.blob.core.usgovcloudapi.net` |
| `SIGNET_AZURE_AUTHORITY_HOST` | | | `login.microsoftonline.com` | `login.microsoftonline.us` |

| Variable | Example | Purpose |
|---|---|---|
| `SIGNET_BASE_URL` | `https://sign.example.com` | Address in links |
| `SIGNET_TRUSTED_PROXIES` | `1` | Proxies that add to `X-Forwarded-For`, usually the ingress |

## 6. Configuration references

| Variable | Example | Purpose |
|---|---|---|
| `SIGNET_SCRATCH_DIR` | `/tmp` | An `emptyDir`; files are decrypted there while a PDF is processed |
| `SIGNET_PDF_MEMORY_MB` | `1536` | Per PDF process. Times `SIGNET_PDF_PARALLEL` (2) times the processes: 6 GB for web, 3 GB for a worker |
| `WEB_WORKERS` | `2` | Processes per web pod |
| `SIGNET_DB_POOL_SIZE` | `10` | Connections per process |
| `SIGNET_WORKER_THREADS` | `4` | Jobs at a time per worker pod |
| `SIGNET_METRICS_TOKEN` | secret | Turns on `/metrics`, see [DEPLOYMENT](../docs/DEPLOYMENT.md#metrics). Let Prometheus through the NetworkPolicy and scrape each web pod |

## 7. Verification

    kubectl -n signet wait --for=condition=complete job/signet-migrate
    kubectl -n signet rollout status deploy/signet-web deploy/signet-worker
    kubectl -n signet exec deploy/signet-web -- python -m app.cli verify-audit

Then bootstrap the organization with `python -m app.cli bootstrap`, sign in, upload and complete a
document, and check that the bucket has new objects.

## 8. Day-2 operations

- Update: delete the finished Job, apply the manifest with the new tag, wait for the Job, then roll
  the Deployments.
- Workers lock jobs in the database, so their number can change at any time.
- Scale web pods on CPU. Watch the queue delay in Administration, Health and jobs, or `signet_job_delay_seconds`.
- The NetworkPolicy lets traffic in on port 8000, and out on 53, 80, 443, 465, 587, 3310 and 5432. **A database, mail server
  or storage on another port needs its own line.** Narrow it with the addresses of your network.
- `scripts/test_kubernetes.sh <image>` applies the manifest to a local cluster (kind) and signs a document there. CI runs it
  on every change, without an ingress controller, TLS or a cloud identity.

## 9. Troubleshooting

| Symptom | Check |
|---|---|
| Pods refuse to start | The log names the setting. Often a line break at the end of a secret file |
| `AccessDenied` | The service account annotation and the policy |
| 413 on upload | `proxy-body-size` of the ingress |
| PDF jobs end without a message | Pod memory limit is below what the sandbox may use |
