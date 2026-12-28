# PowerMac

**PowerToys-style power-user utilities for macOS** — FancyZones window layouts, a system-wide Color Picker, Awake, a launcher, on-device OCR, a screen ruler, mouse utilities, batch image resize and rename, File Locksmith, a hosts-file editor, Advanced Paste, Keyboard Manager, Workspaces and a Shortcut Guide, in one menu-bar app.

**Download:** https://jessicarojas1.github.io/PowerMac/ (also linked from the site's Projects page).

## Why it exists
Microsoft PowerToys only runs on Windows. Mac users who move between platforms (or who just want zone-based window snapping and a fast color picker) have to assemble several separate apps. PowerMac puts the most useful PowerToys ideas into one native, dependency-free, telemetry-free app.

## Utilities

| Utility | Default shortcut | Needs |
|---|---|---|
| **FancyZones** — built-in layouts (columns, rows, grids, priority grid, focus) or your own via the grid / canvas editor; Shift-drag to snap; per-monitor layouts | Shift while dragging · ⌃⌥⌘1–9 · ⌃⌥⌘←/→ (continues onto the next display) | Accessibility |
| **Color Picker** — magnifier, 10 formats, history, shades | ⌃⌥C | — |
| **Awake** — indefinite / timed / until a time; display on or off | menu bar | — |
| **PowerMac Run** — apps, files, safe calculator, web search, URLs | ⌥Space | — |
| **Text Extractor** — select a region, get its text (Vision OCR, on device) | ⌃⌥T | Screen Recording |
| **Screen Ruler** — bounds and spacing in px/pt | ⌃⌥M | — |
| **Zoom & Draw** (like ZoomIt) — zoom into a still image of the screen, draw on it or on the live screen, whiteboard/blackboard, copy the picture | ⌃⌥Z · ⌃⌥D | Screen Recording (zoom only) |
| **Mouse Utilities** — Find My Mouse, click highlighter, crosshairs | ⌃⌥F · ⌃⌥H · ⌃⌥X | — |
| **Image Resizer** — presets, fit/fill/stretch, format conversion; Finder Services | Services menu | — |
| **PowerRename** — search/replace, regex, casing, numbering, preview, undo; Finder Services | Services menu | — |
| **File Locksmith** — which processes hold a file/folder open; quit them | Services menu | — |
| **Hosts File Editor** — table editing, validation, backups, DNS flush | — | Admin prompt on save |
| **Advanced Paste** — plain text, Markdown, JSON, CSV→JSON, case, encode/decode, optional local Ollama AI | ⌃⌥V | Accessibility (auto-paste only) |
| **Keyboard Manager** — key remaps (hidutil) and shortcut remaps (per app) | ⌃⌥⌘K pauses | Accessibility (shortcuts) |
| **Workspaces** — save and restore apps + window positions | menu bar | Accessibility |
| **Shortcut Guide** — every PowerMac hotkey + macOS essentials | ⌃⌥/ | — |

All shortcuts are configurable. **Settings → Branding** sets a custom logo (URL or upload), display name and accent color; the sidebar logo always returns to the Dashboard.

Not included (with reasons) — Always On Top (no public macOS API), Peek (= Quick Look), Quick Accent (= press-and-hold), Registry Preview / Environment Variables / Command Not Found (Windows-only), Mouse Without Borders (= Universal Control), Crop And Lock / New+ (not yet). See [OPEN_ITEMS.md](OPEN_ITEMS.md).

## Install
1. Download `PowerMac-macOS.zip` from the [download page](https://jessicarojas1.github.io/PowerMac/) and unzip.
2. Move **PowerMac.app** to **Applications** and open it.
3. The build is ad-hoc signed, not notarized: approve it in **System Settings → Privacy & Security → Open Anyway** (or `xattr -dr com.apple.quarantine /Applications/PowerMac.app`).
4. Grant Accessibility / Screen Recording when a utility asks.

Verify: `shasum -a 256 PowerMac-macOS.zip` must equal the SHA-256 on the download page.

## Supported deployment models
Local build · self-install from the portal · download portal on a Linux server / Kubernetes / Render (Docker) · AWS (S3+CloudFront, EC2 Mac build host, GovCloud) · Azure (Blob+Front Door, Intune, Azure Government) · air-gapped. See [`deployments/`](deployments/) and [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).

## Repository layout
```
Package.swift            app target only on macOS; core + self-test everywhere
Sources/PowerMacCore     portable logic (colors, zones, calculator, rename, hosts, …)
Sources/PowerMacSelfTest check runner (exit ≠ 0 on failure)
Sources/PowerMac         App/ Shell/ UI/ Modules/<Utility>/
Resources/Info.plist     bundle metadata, Finder Services
scripts/                 build-app.sh, make-icon.swift
dist/                    PowerMac-macOS.zip + .sha256 (download artifacts)
index.html, site/        download portal
Dockerfile, deploy/, render.yaml
docs/ deployments/ OPEN_ITEMS.md CLAUDE.md
```

## Technology
Swift / SwiftUI / AppKit; Carbon hotkeys; Accessibility (AXUIElement); CGEventTap; hidutil; IOKit power assertions; NSColorSampler; Vision; ImageIO; ServiceManagement; NSServices. **No third-party packages.**

## Prerequisites (to build)
- macOS 14+ and Xcode **or** Command Line Tools (`xcode-select --install`). With CLT only, a macOS 26.x SDK must be present (the build script selects it).
- Optional: Developer ID certificate for notarized distribution; Docker for the portal image; Ollama for AI paste.

## Quick start (local development)
```bash
cd PowerMac
swift run PowerMacSelfTest
scripts/build-app.sh
open dist/PowerMac.app
```

## Common commands
| Task | Command |
|---|---|
| Core self-test | `swift run PowerMacSelfTest` |
| Debug build | `SDKROOT=/Library/Developer/CommandLineTools/SDKs/MacOSX26.5.sdk swift build` (CLT only) |
| Release app + zip | `scripts/build-app.sh` |
| Signed release | `SIGN_IDENTITY="Developer ID Application: …" VERSION=1.1.0 scripts/build-app.sh` |
| Portal image | `docker build -t powermac-portal . && docker run -p 8080:8080 powermac-portal` |
| Logs | `log stream --predicate 'subsystem == "com.powermac.app"'` |
| Reset settings | `defaults delete com.powermac.app` |

## Build status
- `swift build` (macOS, CLT + 26.5 SDK): **passes**, 0 errors.
- `PowerMacSelfTest`: **698 passed, 0 failed**.
- `scripts/build-app.sh`: universal (arm64 + x86_64) app, ad-hoc signed with hardened runtime, `codesign --verify --strict` passes; the zip itself is unpacked and re-verified during the build, and the app launched from it starts all 14 default-on utilities with no errors or crash reports.
- Hands-on GUI passes (1.0.2 without permissions, 1.0.3 with Accessibility + Screen Recording): all utilities tested passed; hotkey snapping, Workspaces and Advanced Paste verified; Text Extractor stall found, fixed and re-verified; drag-to-snap fixed and verified in 1.0.4 (“Always” mode); snapping PowerMac's own windows added and verified in 1.0.5; “Hold Shift” mode verified in 1.0.5; Keyboard Manager remaps and pause verified in 1.0.6; Zoom & Draw verified in 1.1.0; hosts install untested by hand — details in [OPEN_ITEMS.md](OPEN_ITEMS.md).
- Docker image: built, self-tested on Linux and smoke-tested by `.github/workflows/powermac-ci.yml` on every push touching `PowerMac/`.

## Package dependencies & extensions
None. Swift toolchain + macOS SDK only. The Docker image uses `swift:6.1-jammy` (test stage) and `nginxinc/nginx-unprivileged:1.27-alpine` (portal).

## Documentation
[Architecture](docs/ARCHITECTURE.md) · [Deployment](docs/DEPLOYMENT.md) · [Disaster recovery](docs/DISASTER_RECOVERY.md) · [Security](docs/SECURITY.md) · [Local dev](deployments/LOCAL_DEVELOPMENT.md) · [Linux server](deployments/SINGLE_LINUX_SERVER.md) · [Kubernetes](deployments/KUBERNETES.md) · [AWS](deployments/AWS.md) · [Azure](deployments/AZURE.md) · [Air-gapped](deployments/AIRGAPPED.md)

PowerMac is independent and not affiliated with Microsoft or Apple.
