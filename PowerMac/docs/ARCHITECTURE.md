# PowerMac — Architecture

## 1. Platform

| Layer | Technology |
|---|---|
| Language / build | Swift 6 toolchain in Swift 5 language mode, Swift Package Manager (`swift-tools-version: 5.9`) |
| UI | SwiftUI views hosted in AppKit windows/panels (`NSHostingView`) |
| App model | Menu-bar *accessory* app (`LSUIElement`), explicit `main.swift` entry point |
| OS services | Carbon `RegisterEventHotKey` (global hotkeys), Accessibility `AXUIElement` (window move/resize), `NSEvent` global monitors, `CGEventTap` (shortcut remaps), `hidutil` (key remaps), IOKit power assertions (Awake), `NSColorSampler` (Color Picker), Vision (OCR), ImageIO (resize), `SMAppService` (login item), NSServices (Finder integration) |
| External dependencies | **None.** Apple frameworks only. |
| Minimum OS | macOS 14 Sonoma; universal binary (arm64 + x86_64) |

## 2. Design principles

1. **Local only.** No backend, accounts or telemetry. The only network calls are a user-set logo URL and, if enabled, a user-configured Ollama endpoint (Advanced Paste).
2. **Least privilege, per utility.** Each module declares the permissions it needs; nothing is requested until a module that needs it is used.
3. **Portable core, thin platform shell.** Parsing, math and validation live in `PowerMacCore` (Foundation only) so they are testable on any machine, including Linux CI.
4. **Every module is removable.** Modules only talk to the shell through the `PowerModule` protocol; disabling one releases all of its OS resources.
5. **Fail visibly.** Errors are shown in the UI (inline or HUD) and written to unified logging.

## 3. Components

```
┌────────────────────────── PowerMac.app (menu-bar process) ──────────────────────────┐
│ App/      main.swift · AppDelegate (status item, settings window, main menu)        │
│           ModuleRegistry (enable/disable + start/stop) · ModuleCatalog (module list)│
│ Shell/    SettingsStore (JSON→UserDefaults) · Log (os.Logger)                       │
│           HotkeyManager (Carbon) · HotkeyRecorder · Permissions + PermissionBanner  │
│           OverlayPanel · HUD · Clipboard · BrandingStore + BrandMark                │
│ UI/       SettingsRootView (sidebar, dashboard, module pages) · General/Branding/About│
│ Modules/  ColorPicker · FancyZones · Workspaces · Awake · Run · TextExtractor ·     │
│           ScreenRuler · MouseUtilities · ImageResizer · PowerRename · FileLocksmith │
│           HostsEditor · AdvancedPaste · KeyboardManager · ShortcutGuide ·           │
│           ZoomDraw (ScreenCaptureKit) · FileServices (NSServices provider)          │
└───────────────────────────────┬─────────────────────────────────────────────────────┘
                                │ depends on
                 ┌──────────────▼──────────────┐      ┌──────────────────────────┐
                 │ PowerMacCore (Foundation)   │◄─────│ PowerMacSelfTest (exe)   │
                 │ colors, branding rules,     │      │ check runner, exit≠0 on  │
                 │ zones, workspaces, calc,    │      │ failure; runs on macOS + │
                 │ fuzzy match, rename, resize │      │ Linux (Docker stage 1)   │
                 │ math, lsof parser, hosts,   │      └──────────────────────────┘
                 │ text transforms, key remap, │
                 │ zoom + drawing geometry     │
                 └─────────────────────────────┘
```

### Module contract

`PowerModule` (in `App/PowerModule.swift`): `id`, `name`, `symbol`, `summary`, `category`, `permissions`, `defaultEnabled`, `start()`, `stop()`, `makeSettingsView()`, `quickActions`, `shortcuts`. `start`/`stop` are idempotent; `stop` must release every hotkey, monitor, event tap, timer, assertion, process and window. The registry calls `stop` on disable and at quit.

## 4. Repository layout

```
PowerMac/
  Package.swift                  app target declared only under #if os(macOS)
  Sources/PowerMacCore/          portable logic (public API)
  Sources/PowerMacSelfTest/      Checker + <Area>Checks.swift + main.swift
  Sources/PowerMac/App|Shell|UI|Modules/<Module>/
  Resources/Info.plist           bundle metadata, LSUIElement, NSServices
  scripts/build-app.sh           build → .app → sign → zip → sha256
  scripts/make-icon.swift        renders AppIcon.iconset
  dist/                          PowerMac-macOS.zip + .sha256 (committed; .app ignored)
  index.html, site/              download/install portal (GitHub Pages + Docker)
  Dockerfile, deploy/nginx.conf, render.yaml
  docs/ (4)  deployments/ (6)  README.md  OPEN_ITEMS.md  CLAUDE.md
```

## 5. Configuration model

All settings are per macOS user in `UserDefaults` domain `com.powermac.app`, keys prefixed `powermac.`, values JSON-encoded `Codable` structs (e.g. `powermac.colorPicker.config`, `powermac.module.<id>.enabled`, `powermac.branding`). Decode failures fall back to defaults and are logged — a bad value never crashes the app. Settings → General → *Reset all settings* removes every `powermac.` key. There are no environment variables at runtime.

## 6. Request & error contract

There is no network API. Internal contracts:
- **Hotkeys:** `HotkeyManager.register(id:hotkey:handler:) -> Bool` — `false` when macOS refuses (combination owned by another app); the caller surfaces it.
- **Subprocesses** (`screencapture`, `lsof`, `hidutil`, `pmset`): launched with `Process` + explicit `executableURL` + argument arrays. Never a shell string.
- **Privileged write** (hosts file): `NSAppleScript … with administrator privileges`; the user authenticates in the macOS prompt; cancel (`-128`) is a no-op.
- **Errors** are shown inline/HUD and logged with `Log.error`.

## 7. Security model

See [SECURITY.md](SECURITY.md). Summary: unsandboxed (Accessibility-based window management cannot work in the App Sandbox); TCC permissions granted by the user per capability; input validation in `PowerMacCore`; no secrets stored; branding URLs restricted to `http(s)` and `data:image/*` (no SVG).

## 8. Observability

`os.Logger` subsystem `com.powermac.app`:

```bash
log stream --predicate 'subsystem == "com.powermac.app"' --level info
```

Module start/stop, hotkey registration failures, AX failures, subprocess failures and settings decode errors are logged. Clipboard contents, OCR text, file contents and prompts are never logged; any message that may contain file/app names is logged with `privacy: .private` (`Log.info`/`Log.error`), and only fixed operational text uses `Log.infoPublic`/`Log.errorPublic`. Add `--info` to `log stream` to see info-level events.

## 9. Deployment topology

The `.app` is built and signed on macOS (`scripts/build-app.sh`), zipped and published to the download portal (GitHub Pages, or the Docker image on any container host). End users or MDM (Jamf/Intune/Kandji) install it into `/Applications`. See [DEPLOYMENT.md](DEPLOYMENT.md) and `../deployments/`.
