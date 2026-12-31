# Azure (Commercial and Government)

Not deployed to Azure yet. Blob Storage and Key Vault code exists but has not run against Azure.

## 1. Architecture

Container Apps or AKS runs the image as separate web and worker apps. Azure Database for PostgreSQL
16 holds the data, Blob Storage the encrypted documents, Key Vault the secrets and, if you want, the
organization seal's key.

## 2. Topology

    Front Door or App Gateway (TLS, WAF) ──> web ──┬──> PostgreSQL Flexible Server (private access)
                                          worker ──┼──> Blob Storage (private endpoint, ciphertext)
                                                   ├──> Key Vault (secrets, seal key)
                                                   └──> Entra ID, Microsoft Graph, SMTP

## 3. Prerequisites

A virtual network, PostgreSQL Flexible Server 16 with an application account that is not the server
administrator, a storage account with a container used by **one** deployment only, a Key Vault with
RBAC, a container registry, and a user-assigned managed identity.

Storage account: no public access, no shared key access, soft delete and versioning.

## 4. Identity and credentials

Signet uses `DefaultAzureCredential`, so it picks up the managed identity. Set `AZURE_CLIENT_ID` when
the identity is user-assigned. No account keys and no connection strings.

| Role | Scope | Purpose |
|---|---|---|
| Storage Blob Data Contributor | The one container | Read, write, list and delete objects |
| Key Vault Crypto User | The one seal key | Sign with it. It cannot be exported |
| Key Vault Secrets User | The Signet secrets | Only for the platform that injects secrets |
| AcrPull | The registry | Pull the image |

## 5. Environment variables

| Variable | Commercial | Government | Purpose |
|---|---|---|---|
| `SIGNET_STORAGE_BACKEND` | `azure` | `azure` | Object storage |
| `SIGNET_AZURE_ACCOUNT_URL` | `https://x.blob.core.windows.net` | `https://x.blob.core.usgovcloudapi.net` | Account |
| `SIGNET_AZURE_CONTAINER` | `signet` | `signet` | Container |
| `SIGNET_AZURE_AUTHORITY_HOST` | `login.microsoftonline.com` | `login.microsoftonline.us` | Sign-in host of the identity |
| `SIGNET_SEAL_KEYVAULT_URL` | `https://x.vault.azure.net` | `https://x.vault.usgovcloudapi.net` | Vault of the seal key |
| `SIGNET_OIDC_ISSUER` | `https://login.microsoftonline.com/<tenant>/v2.0` | `https://login.microsoftonline.us/<tenant>/v2.0` | Single sign-on |

Inject `SIGNET_MASTER_KEY`, `SIGNET_AUDIT_KEY`, `SIGNET_JWT_SECRET`, `SIGNET_DATABASE_URL` (with
`?sslmode=require` or stricter), `SIGNET_OIDC_CLIENT_SECRET` and `SIGNET_SMTP_PASSWORD` from Key Vault.

## 6. Configuration references

| Variable | Example | Purpose |
|---|---|---|
| `SIGNET_SEAL_KEYVAULT_KEY` | `signet-seal` | RSA key name |
| `SIGNET_SEAL_CERT_PATH` | `/run/seal/chain.pem` | Certificate chain of that key, leaf first |
| `SIGNET_OIDC_CLIENT_ID` | GUID | App registration. Redirect URI: `<base URL>/api/v1/auth/sso/callback` |
| `SIGNET_TRUSTED_PROXIES` | `1` | Proxies that add to `X-Forwarded-For` |

GCC High, SharePoint, Outlook and Sentinel: [docs/GCC_HIGH.md](../docs/GCC_HIGH.md).

## 7. Verification

- `/health/ready` answers 200 and single sign-on works.
- Upload a PDF and open it again. The container has a new blob without readable content.
- Complete a document. The seal appears under Integrity, if one is set up.
- Run `python -m app.cli verify-audit` in the container console.

## 8. Day-2 operations

- PostgreSQL point-in-time restore, geo-redundant if you need it. Blob versioning and soft delete.
- Run `migrate` as a job before each update.
- Logs are JSON lines on standard output, for Log Analytics.
- Renew the seal certificate before it expires, replace the PEM file and restart web and worker.

## 9. Troubleshooting

| Symptom | Check |
|---|---|
| `AuthorizationPermissionMismatch` | The *data* role is missing. Owner or Contributor is not enough |
| Token errors in Azure Government | `SIGNET_AZURE_AUTHORITY_HOST` |
| Managed identity not found | `AZURE_CLIENT_ID` of the user-assigned identity |
| Seal fails | Crypto User on the key; the PEM leaf must belong to that key; RSA keys only |
