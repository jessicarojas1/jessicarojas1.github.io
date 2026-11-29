# Single Linux Server — PowerMac download portal

> **Applicability:** PowerMac is a macOS app and does not run on Linux. A Linux server hosts the **download portal** (install page + signed zip + SHA-256) from the project's Docker image, whose first stage also runs the PowerMacCore self-test.

Cross-links: [Dockerfile](../Dockerfile) · [nginx.conf](../deploy/nginx.conf) · [DEPLOYMENT](../docs/DEPLOYMENT.md)

## 1. Deployment architecture
One VM running Docker; container `powermac-portal` (nginx-unprivileged, UID 101, port 8080) behind a TLS reverse proxy (Caddy/nginx/Traefik) on 443.

## 2. Topology
```
 user browser ──HTTPS 443──► reverse proxy (TLS) ──HTTP 8080──► powermac-portal container
                                                               ├─ /index.html, /site/*
                                                               ├─ /dist/PowerMac-macOS.zip(.sha256)
                                                               └─ /healthz
```

## 3. Prerequisites
| Item | Version |
|---|---|
| Linux x86_64/arm64 | Any with Docker 24+ |
| Built artifacts | `dist/PowerMac-macOS.zip` + `.sha256` built on macOS and committed |
| DNS + TLS | A hostname and certificate (e.g. Caddy automatic HTTPS) |

## 4. Identity & credentials
No app credentials. Use a deploy user in the `docker` group (or rootless Docker); pull from a registry with a read-only token. The container runs as non-root UID 101 with a read-only root filesystem.

## 5. Environment variables
The image needs **none**. Optional, if you push to a cloud registry:

| Variable | Example | Purpose |
|---|---|---|
| `REGISTRY` | `ghcr.io/acme` | Where the image is pushed/pulled |
| `AWS_REGION` (Commercial) | `us-east-1` | ECR region, partition `aws` |
| `AWS_REGION` (GovCloud) | `us-gov-west-1` | ECR region, partition `aws-us-gov`, FIPS endpoint `ecr-fips.us-gov-west-1.amazonaws.com` |
| `AZURE_REGISTRY` (Commercial / Government) | `acme.azurecr.io` / `acme.azurecr.us` | ACR login server |

## 6. Configuration references
| Item | Example | Purpose |
|---|---|---|
| `deploy/nginx.conf` | `listen 8080` | Server, security headers, zip `Content-Disposition` |
| Published port | `127.0.0.1:8080:8080` | Bind only to localhost behind the proxy |

## 7. Verification
```bash
cd PowerMac
docker build -t powermac-portal .          # stage 1 must print "0 failed"
docker run -d --name powermac-portal --read-only --tmpfs /tmp --tmpfs /var/cache/nginx \
  -p 127.0.0.1:8080:8080 --restart unless-stopped powermac-portal
curl -fsS http://127.0.0.1:8080/healthz                 # ok
curl -fsSI http://127.0.0.1:8080/dist/PowerMac-macOS.zip | grep -i content-disposition
curl -fsS http://127.0.0.1:8080/dist/PowerMac-macOS.zip -o /tmp/pm.zip
[ "$(sha256sum /tmp/pm.zip | cut -d' ' -f1)" = "$(curl -fsS http://127.0.0.1:8080/dist/PowerMac-macOS.zip.sha256)" ] && echo hash-ok
```
Secrets resolved / upload scanning / object storage: not applicable (static portal, no uploads).

## 8. Day-2 operations
- New release: rebuild the zip on macOS, commit, `docker build` + `docker rm -f` + `docker run` again.
- Logs: `docker logs powermac-portal`. Rollback: run the previous image tag.

## 9. Troubleshooting
| Symptom | Fix |
|---|---|
| Build fails in stage `test` | A PowerMacCore check failed or Core imported a macOS-only framework; run `swift run PowerMacSelfTest` locally. |
| `COPY dist/PowerMac-macOS.zip` not found | Build the app on macOS first and commit `dist/`. |
| Read-only FS errors | Add the `--tmpfs` mounts shown above. |
