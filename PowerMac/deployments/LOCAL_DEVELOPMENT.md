# Local Development — PowerMac

Cross-links: [DEPLOYMENT](../docs/DEPLOYMENT.md) · [ARCHITECTURE](../docs/ARCHITECTURE.md) · [SECURITY](../docs/SECURITY.md)

## 1. Deployment architecture
Build and run the native app on your own Mac from source. No services, containers or databases are involved.

## 2. Topology
```
 source (git) ──► swift build ──► .build/debug/PowerMac  (quick run, no bundle)
             └──► scripts/build-app.sh ──► dist/PowerMac.app ──► /Applications (real TCC/Services/login item)
```

## 3. Prerequisites
| Item | Version |
|---|---|
| macOS | 14 Sonoma or later |
| Xcode **or** Command Line Tools | Swift 6 toolchain (`swift --version`) |
| SDK | With CLT only: a macOS 26.x SDK must be installed (the build script picks it automatically) |

## 4. Identity & credentials
None for development. Ad-hoc signing (`codesign -s -`) is automatic. macOS ties TCC grants to the code signature, so **each ad-hoc rebuild requires re-granting Accessibility and Screen Recording** (verified: TCC logs “Failed to match existing code requirement”) (remove the old entry with “–”, add again). A stable personal “Apple Development” certificate avoids this: `SIGN_IDENTITY="Apple Development: you@… (TEAMID)" scripts/build-app.sh`. That also writes `dist/PowerMac-macOS.zip`: **do not commit a zip signed this way** — the certificate name contains your email address. Rebuild ad-hoc before releasing, or re-sign only the copy you install.

## 5. Environment variables
| Variable | Example | Purpose |
|---|---|---|
| `SDKROOT` | `/Library/Developer/CommandLineTools/SDKs/MacOSX26.5.sdk` | Force an SDK (needed for manual `swift build` with CLT only) |
| `VERSION` / `BUILD` | `1.0.6` / `1` | Bundle version strings (`VERSION` defaults to the `VERSION` file) |
| `UNIVERSAL` | `0` | Faster host-arch-only builds |
| `SIGN_IDENTITY` | `-` | Signing identity |

AWS/Azure partitions are not applicable to local development.

## 6. Configuration references
| Setting | Location | Purpose |
|---|---|---|
| All user settings | `defaults read com.powermac.app` | Inspect stored JSON settings |
| Reset | `defaults delete com.powermac.app` | Start fresh (first-launch flow) |
| Logs | `log stream --predicate 'subsystem == "com.powermac.app"'` | Runtime diagnostics |

## 7. Verification
```bash
cd PowerMac
export SDKROOT=/Library/Developer/CommandLineTools/SDKs/MacOSX26.5.sdk   # CLT-only machines
swift run PowerMacSelfTest          # must print "0 failed"
swift build                         # debug build
scripts/build-app.sh && open dist/PowerMac.app
```
Smoke test: menu-bar ⚡ appears; Settings opens on first launch; ⌃⌥C picks a color and copies HEX; Awake → `pmset -g assertions | grep PowerMac`; FancyZones (after granting Accessibility) Shift-drag a Finder window onto a zone; ⌃⌥/ shows the Shortcut Guide; Settings → Branding → upload a PNG — sidebar logo changes and clicking it returns to the Dashboard.

## 8. Day-2 operations
- New module: add `Sources/PowerMac/Modules/<Name>/`, register it in `App/ModuleCatalog.swift`, put pure logic in `PowerMacCore` with checks in `PowerMacSelfTest`.
- Keep docs in this set current with every feature change (see `../CLAUDE.md`).

## 9. Troubleshooting
| Symptom | Fix |
|---|---|
| `external macro implementation type 'SwiftUIMacros.StateMacro' could not be found` | CLT-only + macOS 27 SDK. Set `SDKROOT` to a 26.x SDK, or install Xcode and accept its license. |
| `resource fork, Finder information, or similar detritus not allowed` | The repo is in an iCloud-synced folder (e.g. Desktop) that re-adds FinderInfo. `scripts/build-app.sh` already assembles and signs in `$TMPDIR`; for manual signing do the same. |
| `SDK "macosx" cannot be located` | `sudo xcode-select -s /Library/Developer/CommandLineTools` (or Xcode's path) |
| Hotkey does nothing | Another app owns it — choose another in the module settings; check logs for “rejected”. |
| Window snapping does nothing | Accessibility not granted or stale grant after rebuild — remove and re-add PowerMac. |
| Dragging a window doesn't snap (hotkeys do) | Drag a window, then see which stage stopped: `/usr/bin/log show --last 2m --info --predicate 'subsystem == "com.powermac.app" AND eventMessage CONTAINS "fancyZones"'` |
| Services menu items missing | Run the bundled app from `/Applications`, then `/System/Library/CoreServices/pbs -update`. |
