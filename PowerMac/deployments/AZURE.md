# Azure (Commercial + Azure Government) — PowerMac

> **Applicability:** the app runs on users' Macs. Azure hosts the **release artifacts / download portal** (Blob Storage static website + Front Door, or the Docker portal on Container Apps/AKS) and **Microsoft Intune** distributes it to managed Macs.

Cross-links: [DEPLOYMENT](../docs/DEPLOYMENT.md) · [KUBERNETES](KUBERNETES.md) · [SECURITY](../docs/SECURITY.md)

## 1. Deployment architecture
- **Build:** a macOS runner (self-hosted or GitHub-hosted macOS) builds, signs and notarizes.
- **Publish:** upload zip + `.sha256` to a Storage account (`$web` container or a private container behind Front Door).
- **Install:** browser download, or Intune → macOS apps → *macOS app (PKG/DMG)* / shell-script deployment of the zip.

## 2. Topology
```
 macOS runner ──(workload identity)──► Storage account (versioned, private)
                                              ▲ private link / SAS-less origin
 users ──HTTPS──► Front Door (WAF) ───────────┘
 Intune ──► managed Macs (/Applications/PowerMac.app + PPPC profile)
```

## 3. Prerequisites
Azure subscription (Commercial or Government), Storage account, Front Door (Commercial) or Application Gateway (Government), Intune tenant for fleet installs, Apple Developer ID.

## 4. Identity & credentials
- CI uses **workload identity federation** (OIDC from GitHub Actions) — no client secrets. Role: `Storage Blob Data Contributor` scoped to the release container only.
- Notary credentials in **Key Vault**; CI identity gets `Key Vault Secrets User` on that vault.
- Portal containers (Container Apps/AKS) pull from ACR with a managed identity holding `AcrPull`.

## 5. Environment variables
| Variable | Example | Purpose |
|---|---|---|
| `AZURE_CLOUD` (Commercial) | `AzureCloud` | `az cloud set` |
| `AZURE_CLOUD` (Government) | `AzureUSGovernment` | Endpoints `*.usgovcloudapi.net` |
| `STORAGE_ACCOUNT` | `powermacreleases` | Release storage |
| Blob endpoint (Commercial) | `https://powermacreleases.blob.core.windows.net` | Upload target |
| Blob endpoint (Government) | `https://powermacreleases.blob.core.usgovcloudapi.net` | Upload target |
| `KEYVAULT_NAME` | `kv-powermac` | Notary secret (`vault.azure.net` / `vault.usgovcloudapi.net`) |
| `ACR` (Commercial / Government) | `acme.azurecr.io` / `acme.azurecr.us` | Portal image registry |

## 6. Configuration references
| Item | Example | Purpose |
|---|---|---|
| Blob versioning + soft delete | Enabled, 30 days | Rollback |
| Content-Disposition | set on upload `attachment; filename=PowerMac-macOS.zip` | Force download |
| Intune PPPC profile | Accessibility for `com.powermac.app` (code requirement from `codesign -dr -`) | Pre-approve permissions (Screen Recording cannot be pre-granted by MDM, only allowed for standard users to approve) |

## 7. Verification
```bash
az login --identity   # or OIDC in CI
az storage blob upload --account-name $STORAGE_ACCOUNT -c releases -f dist/PowerMac-macOS.zip \
  -n 1.0.0/PowerMac-macOS.zip --auth-mode login --content-disposition 'attachment; filename=PowerMac-macOS.zip'
curl -fsSL https://<frontdoor-host>/releases/1.0.0/PowerMac-macOS.zip -o /tmp/pm.zip && shasum -a 256 /tmp/pm.zip
```
On a managed Mac: Intune install status “Installed”; `codesign -dv /Applications/PowerMac.app`.

## 8. Day-2 operations
Immutable version folders; Intune app updated per release; keep previous versions for rollback.

## 9. Troubleshooting
| Symptom | Fix |
|---|---|
| `AuthorizationPermissionMismatch` | Role assignment missing or still propagating; ensure `--auth-mode login`. |
| Government endpoints fail | `az cloud set --name AzureUSGovernment` before login. |
| PPPC not applied | Code requirement in the profile must match the signed build (ad-hoc builds change every build). |
