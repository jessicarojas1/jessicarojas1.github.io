# PowerMac — Open Items (production-readiness register)

Status as of 2026-11-29, version 1.0.0. "Verified" means actually executed; everything else is stated as such.

## Done and verified
| Item | Evidence |
|---|---|
| Full package builds (macOS, CLT + 26.5 SDK) | `swift build` — 0 errors |
| Core logic (colors, branding rules, zones, workspaces, calculator, fuzzy match, resize math, rename engine, lsof parser, hosts parser, text transforms, key-remap tables) | `PowerMacSelfTest`: 680 passed, 0 failed |
| Universal release bundle | `lipo`: x86_64 + arm64; `codesign --verify --strict` passes; ad-hoc + hardened runtime |
| App starts from the downloaded zip | Launched; all 14 default-on utilities logged “module started”; no errors, no crash report |
| Hardened hosts install | Staging + SHA-256 check + atomic move simulated unprivileged: good hash installs, tampered file rejected and staging removed |
| Security audit (static) | 17 findings; fixes listed below |
| Download page + Projects card + sitemap | Links point to `PowerMac/dist/PowerMac-macOS.zip` (committed) |

## Security audit — fixed
| # | Finding | Fix |
|---|---|---|
| 1 | Download link 404 (no zip) | Zip + `.sha256` built and committed with the card |
| 2 | Hosts temp file could be swapped during the admin prompt | Root-only staging copy, SHA-256 verified, atomic `mv` |
| 3 | Ad-hoc build without hardened runtime | `--options runtime` for all builds |
| 5 | Keyboard Manager pause could silently fail | Warns on refused / cleared shortcut and on remaps blocking it; recovery command shown |
| 6 | Logo fetch unbounded; decoded PDF/EPS | `SafeHTTP` streaming cap + resource timeout; raster-only decode |
| 7 | Ollama request followed redirects; no response cap | No redirects; 1 MB cap |
| 8 | File Locksmith could signal a reused PID | Start-time re-check before signalling |
| 9 | Hosts admin prompt blocked the main thread | Runs via `osascript` in a background task |
| 10 | Key recording could leave remaps/hotkeys suspended | 15 s watchdog + ends when PowerMac loses focus |
| 11 | nginx dropped security headers on download paths | Shared `security-headers.conf` included in every location; HSTS |
| 12 | CSP broader than needed | `script-src 'self'`, no `unsafe-inline` |
| 13 | All logs public | Private by default; only fixed operational text public |
| 14 | Workspaces stores window titles | Disclosed in UI + SECURITY.md |
| 16 | Portal broke when served from Docker | `site/theme.css` copy; absolute link to Projects |

## Outstanding
| Theme | Item | Impact | Suggested action |
|---|---|---|---|
| Distribution | Not Developer ID–signed or notarized (audit #4) | Users must click “Open Anyway”; hash is same-origin | Enroll in Apple Developer Program; `SIGN_IDENTITY=… scripts/build-app.sh` + `notarytool`; publish the hash in a GitHub Release too |
| Distribution | Zip committed to git | Repo grows ~4–5 MB per release | Move downloads to GitHub Releases and point the buttons there |
| QA | No interactive GUI test pass | Window snapping, zone editor, overlays, panels, Services menu, hosts password flow, hidutil/event tap, Ollama call are compiled but not exercised by a person | Run the smoke test in `deployments/LOCAL_DEVELOPMENT.md` §7 on a clean account, on one and two monitors, Apple Silicon and Intel |
| QA | Docker image not built locally | Linux compile of PowerMacCore unproven | `docker build` in CI (stage 1 runs the self-test) |
| Supportability | Run → Lock Screen uses private `SACLockScreenImmediate` (audit #15) | Could break in a macOS update; blocks App Store | Keep fallback HUD; revisit if Apple adds an API |
| Supply chain | Docker base images pinned by tag, not digest (audit #17) | Tag could be repointed | Pin `@sha256:` digests in CI |
| Keyboard | hidutil key remaps persist after a crash; replace other tools' remaps | Typing can stay remapped until logout | Documented recovery command; consider a launch-time “clean up after crash” check |
| Keyboard | hidutil call (≤3 s) runs on main thread | Brief UI stall if hidutil hangs | Move to background like the hosts flow |
| FancyZones | No cell merge in grid editor; ⌃⌥⌘→ wraps within a screen (no cross-monitor move); no temporary bypass in “always” mode | Feature gaps vs PowerToys | Add in a later release |
| Screen Ruler | No pixel edge detection | Measures only what you drag | Needs ScreenCaptureKit + Screen Recording |
| Text Extractor | No size limit on images opened from file | Very large images use memory | Cap by pixel count |
| Toolchain | CLT ships no SwiftUI macro plugins for the macOS 27 SDK | Builds depend on a 26.x SDK being installed | Accept the Xcode license (`sudo xcodebuild -license`) to build with Xcode instead |
| Not implemented | Always On Top (no public API), Crop And Lock, ZoomIt, New+, Quick Accent (native press-and-hold), Peek (Quick Look) | — | Documented on the download page |
| Database | No database → no `database/schema.sql` | N/A | — |
