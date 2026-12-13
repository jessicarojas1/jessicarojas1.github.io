# PowerMac — Deployment Guide

## Contents
1. [Deployment models](#1-deployment-models)
2. [Prerequisites](#2-prerequisites)
3. [Build the app](#3-build-the-app)
4. [Configuration & secrets](#4-configuration--secrets)
5. [Database migrations](#5-database-migrations)
6. [Worker / background process](#6-worker--background-process)
7. [Ollama configuration](#7-ollama-configuration)
8. [GPU acceleration](#8-gpu-acceleration)
9. [Publish the download](#9-publish-the-download)
10. [Production checklist](#10-production-checklist)

## 1. Deployment models

| Model | What is deployed | Guide |
|---|---|---|
| Developer machine | Build + run from source | [LOCAL_DEVELOPMENT](../deployments/LOCAL_DEVELOPMENT.md) |
| Self-install | User downloads the zip from the portal | [README](../README.md#install) |
| Download portal on a Linux host | Docker image (nginx + zip) | [SINGLE_LINUX_SERVER](../deployments/SINGLE_LINUX_SERVER.md) |
| Portal on Kubernetes | Same image as a Deployment | [KUBERNETES](../deployments/KUBERNETES.md) |
| AWS / Azure (incl. GovCloud / Azure Government) | Zip in S3/Blob + CDN, MDM distribution | [AWS](../deployments/AWS.md), [AZURE](../deployments/AZURE.md) |
| Air-gapped | Offline build, offline install, local Ollama | [AIRGAPPED](../deployments/AIRGAPPED.md) |
| Render | Portal from `render.yaml` | [render.yaml](../render.yaml) |

## 2. Prerequisites

- macOS 14+ build machine with **Xcode** *or* **Command Line Tools** (`xcode-select --install`). With CLT only, the build script uses an installed macOS 26.x SDK (the 27 SDK's `@State` macro plugin is not in CLT).
- For distribution outside your own Macs: an Apple **Developer ID Application** certificate and notarization credentials (optional but recommended — see checklist).

## 3. Build the app

```bash
cd PowerMac
scripts/build-app.sh
```

Produces `dist/PowerMac.app`, `dist/PowerMac-macOS.zip`, `dist/PowerMac-macOS.zip.sha256`. The script runs `PowerMacSelfTest` first and aborts on failure, assembles and signs the bundle in a temporary folder outside the repo (iCloud-synced folders add xattrs that break signing), and re-verifies the signature of the unpacked zip before copying it into `dist/`. Variables:

| Variable | Example | Purpose |
|---|---|---|
| `VERSION` | `1.0.3` | `CFBundleShortVersionString`; defaults to the `PowerMac/VERSION` file (bump it per release) |
| `BUILD` | `412` | `CFBundleVersion` (default: git commit count) |
| `SIGN_IDENTITY` | `Developer ID Application: Acme (TEAMID)` | Code-signing identity; default `-` (ad-hoc) |
| `UNIVERSAL` | `1` | `1` = arm64+x86_64, `0` = host arch only |
| `SDKROOT` | `/Library/Developer/CommandLineTools/SDKs/MacOSX26.5.sdk` | Override SDK selection |

Notarize (only with a Developer ID identity):

```bash
xcrun notarytool submit dist/PowerMac-macOS.zip --keychain-profile powermac-notary --wait
xcrun stapler staple dist/PowerMac.app
ditto -c -k --sequesterRsrc --keepParent dist/PowerMac.app dist/PowerMac-macOS.zip
shasum -a 256 dist/PowerMac-macOS.zip | awk '{print $1}' > dist/PowerMac-macOS.zip.sha256
```

## 4. Configuration & secrets

PowerMac has **no secrets and no runtime environment variables**. User settings live in `UserDefaults` (`com.powermac.app`). Managed Macs can pre-seed settings with a configuration profile targeting that domain (keys are `powermac.*`, JSON data values — export one from a configured Mac with `defaults export com.powermac.app -`). Build-time secrets (notary credentials, signing keys) stay in the build machine's keychain — never in the repo.

## 5. Database migrations

Not applicable — PowerMac has no database. Settings are versionless `Codable` structs; new fields must have defaults so older stored values still decode (decode failures fall back to defaults). There is therefore no `database/schema.sql`.

## 6. Worker / background process

None separate. The menu-bar process hosts everything. Background work (OCR, image resizing, `lsof`, Ollama calls) runs on background queues/tasks inside it.

## 7. Ollama configuration

Only Advanced Paste's optional *AI* transform uses a model. It is **off by default**.

| Setting (Advanced Paste page) | Default | Purpose |
|---|---|---|
| Enable AI transforms | off | Turns the feature on |
| Endpoint | `http://localhost:11434` | Ollama server; a non-local host triggers a warning because clipboard text would leave the Mac |
| Model | `llama3.1` | Must be pulled: `ollama pull llama3.1` |
| Timeout | 30 s | Request timeout |

```bash
brew install ollama   # or the installer from ollama.com
ollama serve &
ollama pull llama3.1
curl -s localhost:11434/api/tags
```

## 8. GPU acceleration

PowerMac's own work (Vision OCR, ImageIO) uses Apple's frameworks, which pick the Neural Engine/GPU automatically. For Ollama, Apple Silicon uses Metal automatically; Intel Macs run on CPU. A shared Ollama server on a Linux GPU host is possible but sends clipboard text over the network — use TLS and restrict access.

## 9. Publish the download

1. Build (and ideally sign + notarize) as above.
2. Commit `dist/PowerMac-macOS.zip` and `.sha256`; push to `main`. GitHub Pages serves `https://jessicarojas1.github.io/PowerMac/` with the Download button; the Projects page links to it.
3. Optionally deploy the Docker portal ([SINGLE_LINUX_SERVER](../deployments/SINGLE_LINUX_SERVER.md)) or Render.

## 10. Production checklist

### Secrets & identity
- [ ] Sign with a Developer ID certificate (not ad-hoc) and notarize + staple.
- [ ] Notary credentials in a keychain profile or CI secret store; never in git.
- [ ] Publish SHA-256 next to the zip (done automatically).

### Transport & exposure
- [ ] Portal served over HTTPS only (GitHub Pages / CDN / ingress TLS).
- [ ] Ollama endpoint left on localhost unless a reviewed remote server is required.

### Hardening
- [ ] Hardened runtime enabled (automatic when `SIGN_IDENTITY` is a real identity).
- [ ] `PowerMacSelfTest` green; manual smoke test of each module on a clean user account.
- [ ] Review TCC grants on managed Macs (PPPC profile for Accessibility/Screen Recording only if the org approves).

### Resilience & operations
- [ ] Keep previous zip versions available for rollback.
- [ ] Document support log collection: `log show --predicate 'subsystem == "com.powermac.app"' --last 1h`.
- [ ] Settings backup: `defaults export com.powermac.app ~/powermac-settings.plist`.
