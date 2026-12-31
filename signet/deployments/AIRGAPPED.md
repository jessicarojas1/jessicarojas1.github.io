# Air-gapped installation

## 1. Architecture

The same containers as on a [single server](SINGLE_LINUX_SERVER.md) or in [Kubernetes](KUBERNETES.md).
Signet needs no internet service to work: fonts, the PDF viewer and all scripts are part of the image.

## 2. Topology

    connected side:  build ──> scan ──> docker save + SHA256SUMS ──> approved media
    isolated side:   registry ──> web, worker ──> PostgreSQL, storage
                                     └──> internal SMTP, identity provider, TSA, OCSP/CRL

## 3. Prerequisites

An internal registry or `docker load`, internal DNS, an internal certificate authority for TLS, an
SMTP relay, and optionally an identity provider, a time-stamp authority and S3-compatible storage.

## 4. Identity and credentials

No cloud identity exists here. Take the secrets from your secret store and mount them as files in
`/run/secrets` (`signet_master_key` and so on). Where the internal storage supports roles or
short-lived credentials for S3, use those. Limit the account to `GetObject`, `PutObject`,
`DeleteObject` and `ListBucket` on one bucket. Generate all keys on the isolated side.

## 5. Environment variables

AWS and Azure endpoints do not apply; there is no Commercial or Government variant to choose.

| Variable | Example | Purpose |
|---|---|---|
| `SIGNET_OUTBOUND_ALLOWLIST` | `idp.internal,tsa.internal,pki.internal` | Refuses every other HTTP connection |
| `SIGNET_ALLOW_PRIVATE_WEBHOOKS` | `true` | Webhooks and SIEM collectors have private addresses here |
| `SIGNET_REVOCATION_MODE` | `hard` | With an internal OCSP or CRL. `soft` accepts an unknown status |
| `SIGNET_TSA_URL` | `http://tsa.internal/tsr` | Internal time-stamp authority |
| `SIGNET_S3_ENDPOINT` | `https://s3.internal` | S3-compatible storage |

## 6. Configuration references

| Variable | Example | Purpose |
|---|---|---|
| `SIGNET_OIDC_ISSUER` | `https://idp.internal/realms/main` | Internal identity provider |
| `SIGNET_CA_FILE` | `/run/pki/ca.pem` | Trust your internal authority in outbound TLS |
| `SIGNET_CLAMAV_HOST` | `clamav` | Malware scanner with imported signatures |

Bundle, on the connected side:

    docker build -t signet:1.0.0 . && docker build -t signet-backup:1.0.0 -f deploy/backup.Dockerfile .
    docker pull postgres:16-alpine && docker pull caddy:2-alpine && docker pull clamav/clamav:stable
    docker save signet:1.0.0 signet-backup:1.0.0 postgres:16-alpine caddy:2-alpine clamav/clamav:stable | gzip > signet-1.0.0.tar.gz
    sha256sum signet-1.0.0.tar.gz > SHA256SUMS

On the isolated side: `sha256sum -c SHA256SUMS`, `docker load -i signet-1.0.0.tar.gz`. In the
Caddyfile add `tls /run/pki/site.crt /run/pki/site.key`, because public certificates are not available.

**AI models, Ollama and GPUs:** not applicable. Signet contains no AI function and calls no AI service.

## 7. Verification

- `/health/ready` answers 200, and sign-in, upload and a complete signing round work.
- A firewall log on the segment shows no connection attempts to the outside.
- `python -m app.cli verify-audit` succeeds.

## 8. Day-2 operations

- Vulnerability data: scan the image and `sbom/*.cdx.json` on the connected side with current data
  before each transfer. Import ClamAV signature files (`main.cvd`, `daily.cvd`) into the volume.
- Keep the last two bundles for a rollback.
- Synchronise clocks. Signing times come from the server.

## 9. Troubleshooting

| Symptom | Check |
|---|---|
| `outbound_blocked` | Add the host to the allowlist |
| `url_private` for a webhook | `SIGNET_ALLOW_PRIVATE_WEBHOOKS` |
| Certificate errors to internal services | `SIGNET_CA_FILE` |
| All signatures "not trusted here" | Add your root under Administration, Certificates |
