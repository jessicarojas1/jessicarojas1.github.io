# CLAUDE.md — PowerMac Project Guidance

PowerMac is a **native macOS menu-bar app** (PowerToys-style utilities) inside the
`jessicarojas1.github.io` repo. Read this before changing it. The repo-root
`CLAUDE.md` rules also apply where relevant (no inline handlers in web pages,
Settings + Branding, header logo links home, standard doc set, Docker/Render).

## Stack
| Area | Choice |
|---|---|
| Build | SwiftPM, `swift-tools-version: 5.9`, Swift 5 language mode, macOS 14+ |
| UI | SwiftUI inside AppKit windows/panels; menu-bar accessory app (`LSUIElement`) |
| Deps | **None** — Apple frameworks only. Keep it that way. |
| Tests | `PowerMacSelfTest` executable (no XCTest/swift-testing: unavailable with CLT) |

## Conventions (follow these)
- **Entry point** is `Sources/PowerMac/App/main.swift`. No `@main`.
- **No Swift macros** (`#Preview`, `@Observable`, `#expect`, `@Model`): the local CLT toolchain has no macro plugins. Use `ObservableObject` / `@Published`.
- **Build with a macOS 26.x SDK when only CLT is installed** — `scripts/build-app.sh` does this automatically; for manual builds `export SDKROOT=/Library/Developer/CommandLineTools/SDKs/MacOSX26.5.sdk`.
- **Modules** implement `PowerModule` (`App/PowerModule.swift`) and are listed in `App/ModuleCatalog.swift`. `start()`/`stop()` idempotent; `stop()` releases every hotkey, monitor, tap, timer, process and window.
- **Settings UI** uses `SettingsSection` / `SettingRow` (not `Form`). Persist with `SettingsStore` keys `<id>.config`.
- **Pure logic goes in `PowerMacCore`** (Foundation only — it must compile on Linux for the Docker stage) with checks in `PowerMacSelfTest/<Area>Checks.swift`, wired in `PowerMacSelfTest/main.swift`.
- **Subprocesses**: `Process` + absolute `executableURL` + argument array. Never a shell string.
- **Never log** clipboard, OCR text, file contents or prompts. `Log.info`/`Log.error` are private by default; use `Log.infoPublic`/`errorPublic` only for fixed text.
- **HTTP** only via `Shell/SafeHTTP.swift` (no redirects, size cap).
- **Portal styling**: `site/theme.css` is a copy of the repo-root `theme.css` (the Docker build context is `PowerMac/`); refresh it when the site theme changes.
- **Accent color** comes from `BrandingStore.shared` — don't hardcode brand colors. The sidebar brand mark must keep linking to the Dashboard.

## Build / test
```bash
cd PowerMac
swift run PowerMacSelfTest        # core checks, must report 0 failed
scripts/build-app.sh              # dist/PowerMac.app + PowerMac-macOS.zip + .sha256
```

## Releasing (download button)
The Projects page card and `PowerMac/index.html` link to `PowerMac/dist/PowerMac-macOS.zip`.
After any app change: run `scripts/build-app.sh`, commit `dist/PowerMac-macOS.zip` + `.sha256`
(the `.app` folder is git-ignored), bump the `VERSION` file (the build script reads it) and the version on `index.html`.

## Standing rule: keep the doc set current
Every feature, permission, hotkey or packaging change updates, in the same change:
`README.md`, `OPEN_ITEMS.md`, `docs/` (ARCHITECTURE, DEPLOYMENT, DISASTER_RECOVERY, SECURITY),
the six `deployments/` guides where affected, `Dockerfile`/`render.yaml` if packaging changes,
and the feature list on `index.html` + the Projects card.
There is no database, so no `database/schema.sql` (documented in DEPLOYMENT §5).
