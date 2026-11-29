# Air-gapped — PowerMac

Cross-links: [DEPLOYMENT](../docs/DEPLOYMENT.md) · [SECURITY](../docs/SECURITY.md)

## 1. Deployment architecture
PowerMac needs **no network** to run. In an air-gapped enclave: transfer the signed zip (or the source tree) through the approved media process, install from local media or an internal portal, and — if Advanced Paste AI is wanted — run **Ollama** locally on each Mac or on an internal inference host. No hosted AI API is used anywhere.

## 2. Topology
```
 connected side: build-app.sh → zip + sha256 (+ ollama installer + model blobs + portal image tar)
        │  approved transfer (scan, hash verify)
 enclave: internal portal (docker load) or file share ──► Macs: /Applications/PowerMac.app
                                                       └─► Ollama (localhost:11434) on each Mac / internal host
```

## 3. Prerequisites
| Item | Notes |
|---|---|
| Signed zip + `.sha256` | Built on the connected side |
| Optional: portal image | `docker save powermac-portal > powermac-portal.tar` |
| Optional: Ollama | macOS installer + `~/.ollama/models` blobs exported on the connected side |
| Optional: offline build | Xcode or CLT installer + this repo (no SwiftPM dependencies to fetch) |

## 4. Identity & credentials
None at runtime. Code-signing keys stay on the connected build host. Internal portal hosts use local accounts or the enclave IdP; no cloud identities.

## 5. Environment variables
| Variable | Example | Purpose |
|---|---|---|
| (none required) | — | PowerMac has no runtime env vars |
| `OLLAMA_HOST` (Ollama server) | `127.0.0.1:11434` | Keep inference bound to localhost |
| `OLLAMA_MODELS` | `/opt/ollama/models` | Offline model store |

Cloud partition differences (AWS GovCloud / Azure Government) do not apply inside the enclave.

## 6. Configuration references
| Setting | Value | Purpose |
|---|---|---|
| Branding logo | Upload a file (stored as data: URL) | Logo URLs cannot be fetched offline |
| Advanced Paste → Endpoint | `http://localhost:11434` | Local model only |
| Advanced Paste → Model | name of an imported model | e.g. `llama3.1` |

## 7. Verification
```bash
shasum -a 256 PowerMac-macOS.zip      # matches transferred .sha256
ditto -x -k PowerMac-macOS.zip /Applications
codesign --verify --strict /Applications/PowerMac.app && spctl -a -vv /Applications/PowerMac.app
open -a PowerMac
curl -s localhost:11434/api/tags      # model listed (if AI enabled)
```
Offline build check: `swift run PowerMacSelfTest` works with no network (zero dependencies).

## 8. Day-2 operations
Updates follow the same transfer path. No CVE feeds apply to the app beyond macOS itself (no third-party dependencies); track macOS security updates and the portal base image (`nginx-unprivileged`) via your offline mirror.

## 9. Troubleshooting
| Symptom | Fix |
|---|---|
| Gatekeeper blocks launch | Without notarization online checks can't complete; use a Developer ID–signed, **stapled** build, or approve via Privacy & Security. |
| Logo shows default mark | URL unreachable offline — upload the image instead. |
| AI transform times out | Ollama not running or model not imported. |
