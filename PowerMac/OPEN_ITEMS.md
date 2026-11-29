# PowerMac — Open Items (production-readiness register)

Status as of 2026-11-29, version 1.0.1. "Verified" means actually executed; everything else is stated as such.

## Done and verified
| Item | Evidence |
|---|---|
| Full package builds (macOS, CLT + 26.5 SDK) | `swift build` — 0 errors |
| Core logic (colors, branding rules, zones incl. cross-display stepping, workspaces, calculator, fuzzy match, resize math, rename engine, lsof parser, hosts parser, text transforms, key-remap tables) | `PowerMacSelfTest`: 693 passed, 0 failed |
| Universal release bundle | `lipo`: x86_64 + arm64; `codesign --verify --strict` passes; ad-hoc + hardened runtime |
| App starts from the downloaded zip | 1.0.1 unpacked from its zip, signature re-verified, launched; all 14 default-on utilities logged “module started”; no errors, no crash report |
| Text Extractor image bounds | Headless test: 256×256 unchanged; 12000×9000 downscaled to 8192×6144; non-image rejected |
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
| 17 | Docker base images pinned by tag only | Pinned by multi-arch index digest |

## Follow-ups completed in 1.0.1
| Item | Change |
|---|---|
| hidutil ran on the main thread | Serial background queue, ordered, stale results dropped; synchronous only for the final clear at quit |
| hidutil remaps survived a crash | Marker in settings; on next launch, remaps PowerMac left behind are cleared if Keyboard Manager is off |
| Text Extractor had no image size limit | 200 MB file cap; images over 64 MP or 8192 px are decoded downscaled |
| FancyZones ⌃⌥⌘←/→ wrapped within one screen | Continues onto the next/previous display (left-to-right order); toggle in settings |
| Build broke in iCloud-synced folders | Assemble/sign/zip in `$TMPDIR`; unpacked zip re-verified |

## Outstanding
| Theme | Item | Impact | Suggested action |
|---|---|---|---|
| Distribution | Not Developer ID–signed or notarized (audit #4) | Users must click “Open Anyway”; hash is same-origin | Enroll in Apple Developer Program; `SIGN_IDENTITY=… scripts/build-app.sh` + `notarytool`; publish the hash in a GitHub Release too |
| Distribution | Zip committed to git | Repo grows ~4–5 MB per release | Move downloads to GitHub Releases and point the buttons there |
| QA | No interactive GUI test pass | Window snapping, zone editor, overlays, panels, Services menu, hosts password flow, hidutil/event tap, Ollama call are compiled but not exercised by a person | Run the smoke test in `deployments/LOCAL_DEVELOPMENT.md` §7 on a clean account, on one and two monitors, Apple Silicon and Intel |
| QA | Docker image not built locally | Linux compile of PowerMacCore unproven | `docker build` in CI (stage 1 runs the self-test) |
| Supply chain | Docker digests need periodic refresh | Pinned images stop receiving base-image security fixes | Re-resolve digests monthly (or via Renovate/Dependabot) |
| Supportability | Run → Lock Screen uses private `SACLockScreenImmediate` (audit #15) | Could break in a macOS update; blocks App Store | Keep fallback HUD; revisit if Apple adds an API |
| Keyboard | hidutil key remaps replace other tools' remaps; after a crash they persist until PowerMac is relaunched (or logout) | Typing can stay remapped briefly | Documented recovery command; auto-cleanup on next launch |
| FancyZones | No cell merge in grid editor; no temporary bypass in “always” mode; cross-display move untested on real multi-monitor hardware | Feature gaps vs PowerToys | Add in a later release |
| Screen Ruler | No pixel edge detection | Measures only what you drag | Needs ScreenCaptureKit + Screen Recording |
| Toolchain | CLT ships no SwiftUI macro plugins for the macOS 27 SDK | Builds depend on a 26.x SDK being installed | Accept the Xcode license (`sudo xcodebuild -license`) to build with Xcode instead |
| Not implemented | Always On Top (no public API), Crop And Lock, ZoomIt, New+, Quick Accent (native press-and-hold), Peek (Quick Look) | — | Documented on the download page |
| Database | No database → no `database/schema.sql` | N/A | — |
