# PowerMac — Open Items (production-readiness register)

Status as of 2026-12-27, version 1.1.0. "Verified" means actually executed; everything else is stated as such.

## Done and verified
| Item | Evidence |
|---|---|
| Full package builds (macOS, CLT + 26.5 SDK) | `swift build` — 0 errors |
| Core logic (colors, branding rules, zones incl. cross-display stepping, workspaces, calculator, fuzzy match, resize math, rename engine, lsof parser, hosts parser, text transforms, key-remap tables, zoom + drawing geometry) | `PowerMacSelfTest`: 737 passed, 0 failed |
| Universal release bundle | `lipo`: x86_64 + arm64; `codesign --verify --strict` passes; ad-hoc + hardened runtime |
| App starts from the downloaded zip | Unpacked from its zip, signature re-verified, installed to /Applications, launched; all 14 default-on utilities logged “module started”; no errors, no crash report |
| Website download is intact | Zip downloaded through the Projects page Download button: binary byte-identical to the installed build, signature verifies |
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

## Hands-on GUI test pass (2026-12-13, macOS 27.2, one built-in display, Apple Silicon)
Driven with desktop automation on the real app. Accessibility and Screen Recording were **not** granted to PowerMac during this pass.

| Area | Result | Evidence |
|---|---|---|
| Settings window, Dashboard, all 15 utility pages, Branding, About | Pass | Every page rendered; Dashboard “14 of 15 utilities enabled” matches defaults; reopening the app shows Settings |
| Branding | Pass | Display name applied live to sidebar, window title and preview; `javascript:` logo URL rejected with an error; Restore defaults reverts |
| Awake | Pass | “Keep Awake for 1 Hour” created `PreventUserIdleDisplaySleep "PowerMac Awake"` (`pmset -g assertions`) with the right end time; Turn off released it |
| Color Picker | Pass | ⌃⌥C opened the system sampler; picked color stored in history as #1D1E1E; editor HEX/RGB/HSL/HSV/CMYK/SwiftUI values consistent |
| Run | Pass | ⌥Space opens it; `=2+3*4` → 14; `txtedt` fuzzy-matches TextEdit; Return launched TextEdit; usage remembered |
| Shortcut Guide | Pass (after fix) | Hotkey opens it; Esc closes; click between cards now closes |
| FancyZones zone editor | Pass | Rows/columns, splitter drag, Canvas mode, add/move zone with snap, Save & Apply; 7-zone layout persisted to preferences |
| FancyZones snapping without permission | Pass | Clear “needs Accessibility permission” HUD, no crash |
| Screen Ruler | Pass | 400×200 drag measured 504 × 252 pt = 1008 × 504 px on a 2× display; units toggle; Close |
| Mouse Utilities | Pass | Find My Mouse spotlight auto-dismissed after 5 s; crosshairs on/off |
| PowerRename | Pass | Live preview; renamed 3 files on disk; Undo restored the names |
| Image Resizer | Pass | 2000×1500 PNG → `landscape (Small).png` 640×480 (Fit within 854×480); original untouched |
| File Locksmith | Pass | Found both processes holding a test file (PIDs matched `lsof`); Quit asked for confirmation (Cancel default) and ended the process; list refreshed |
| Hosts File Editor | Pass (read) | Listed /etc/hosts (3 entries, system entries locked); install/password flow not exercised |
| Finder Services | Pass (2026-12-27, 1.0.4) | All three (Resize, Rename, What’s Using This?) invoked through `NSPerformService` with scratch files; each opened its PowerMac window. Not clicked from Finder's own menu; window contents not inspected |
| Keyboard Manager | Pass (2026-12-27, 1.0.6) | Through the app's UI: Caps Lock → Escape reached `hidutil` with the right usage codes (Caps Lock itself not pressed); recorded ⌃B → ⌘A, which selected all text in TextEdit; the Pause button and ⌃⌥⌘K each cleared the key mapping, and ⌃B did nothing while paused. App-specific remaps not tested |

## Permission-gated test pass (1.0.3, 2026-12-13, Accessibility + Screen Recording granted)
| Area | Result | Evidence |
|---|---|---|
| Permissions | Pass | TCC log shows no code-requirement mismatch after re-adding PowerMac; FancyZones/Text Extractor banners gone |
| FancyZones ⌃⌥⌘1 / ⌃⌥⌘2 / ⌃⌥⌘→ | Pass | TextEdit window snapped to the left zone, then the right zone (x 868, w 852 on a 1728-pt display) |
| FancyZones drag-to-snap | Pass in 1.0.4 (failed in 1.0.3) | Manual drag in “Always while dragging” mode showed the zones and snapped. In 1.0.5, drags of other apps' windows snapped again. In “Hold Shift” mode, dragging without Shift correctly showed no zones; dragging PowerMac's window with Shift held showed zones and snapped (user drag, logged 18:20:04). Shift with another app's window not separately logged |
| FancyZones on PowerMac's own windows | Pass (1.0.5) | Settings window dragged with the real mouse button: zones shown, zone 5 highlighted, frame set to 568×324 at (580, 368). Dragged out without a zone, it returned to 821×994 |
| Permissions across an update | Pass (1.0.4 → 1.0.5, Apple Development-signed local copy) | No TCC mismatch after the swap, and Accessibility-based snapping worked without re-adding PowerMac. Does not apply to the ad-hoc public zip |
| Workspaces capture / launch | Pass (bug fixed) | Captured 6 apps / 8 windows; Launch returned a moved window to its captured frame. Warning "1 window not open" traced to a captured 53×48 untitled helper window — fixed below |
| Advanced Paste | Pass | ⌃⌥V panel previewed the clipboard; UPPERCASE → `HELLO POWERMAC TEST` and JSON pretty-print produced correct output; ⌘V pasted it |
| Text Extractor (OCR) | Failed → fixed → Pass | 1.0.3-rc stalled ~3 min (process sample: Vision blocked on a semaphore inside `Task.detached`). Fixed build: ⌃⌥T region capture recognised and copied text within 3 s |
| Zoom & Draw | Pass (1.1.0) | On screen: ⌃⌥Z opened at 2× on the display under the pointer; panning reached the screen edges; wheel and arrow-key zoom from 1× to the 8× limit; a box stayed in place while zooming; right-click resumed panning; ⌃⌥Z, Esc and the X closed it and typing went back to the previous app. ⌃⌥D: pen, highlighter, arrow, box, ellipse, line, both boards, undo, erase, toolbar toggle. In a test harness: copied picture (full resolution, upright, strokes included, zoomed crop) and Shift + pen. Not tested: writing the picture to the real clipboard, trackpad pinch, second display |

## Added in 1.1.0
| Item | Change |
|---|---|
| Zoom & Draw (ZoomIt-style) | Still-image zoom via ScreenCaptureKit, held in memory only; drawing over the live screen without a permission; closes if the display arrangement changes or another app becomes active. Not included: break timer, typed text, live zoom, recording |

## Changed in 1.0.6
| Item | Change |
|---|---|
| PowerMac's settings window was crushed when snapped into a small zone | `NSHostingView` overwrote the window's minimum size. The 820×520 minimum is now on the SwiftUI view (zone editor too) and snapping respects it. Verified: a 3×3 zone gives 820×572, on screen, with a notice |

## Changed in 1.0.5
| Item | Change |
|---|---|
| Dragging PowerMac's own windows showed no zones | Global event monitors never report events sent to the app that installed them, and the engine skipped its own process. Own-window drags are now followed from `NSWindow.willMove` until the button is released. No permission needed |
| Drag log entries were gone when needed | Fixed-text log lines now use the `notice` level, which macOS keeps on disk (`info` is held in memory only) |
| Portal Docker image could not build: 2 self-test checks failed on Linux | Hosts parser merged CRLF lines on Linux (`components(separatedBy:)` does not split inside `\r\n` there). Now splits on Unicode scalars, plus 2 CRLF checks. macOS behaviour was already correct |

## Changed in 1.0.4
| Item | Change |
|---|---|
| FancyZones drag-to-snap reported not working (hotkey snapping worked) | Suspected cause: the drag was only recognised once the app's AX position changed, which can lag until release, and was abandoned after 48 pt of cursor travel. Movement is now read from the window server (`CGWindowListCopyWindowInfo` bounds, no permission needed), with AX as fallback. **Verified 2026-12-27 with a real drag** (log: “window drag detected” → “released over a zone; snapping”). The cause is inferred, not proven |
| Drag-to-snap failed silently | Each stage logs fixed text (permission missing, no window, resize, window did not follow, detected, released) |

## Fixed in 1.0.3
| Item | Change |
|---|---|
| Text Extractor stalled for minutes (spinner, nothing copied) | Vision's synchronous `perform()` deadlocks/starves when called from a Swift-concurrency task on macOS 26+ (reproduced standalone: `Task.detached` timed out at 40 s, GCD finished in ~1 s). OCR now runs on a GCD queue, with a 45 s watchdog so the extractor can never stay busy |
| Workspaces captured transient helper windows | Untitled windows under 100 pt on either side are skipped (`WindowSnapshot.isTransientHelper`, 3 self-test checks) |
| Run → Empty Trash / Hosts admin prompt blocked by hardened runtime | Signed with `com.apple.security.automation.apple-events` (`Resources/PowerMac.entitlements`); the build fails if the entitlement is missing |

## Fixed in 1.0.2 (found by the GUI pass)
| Item | Change |
|---|---|
| Shortcut Guide “click to close” only worked on the thin dim border | Whole overlay is now a tap target |
| Text Extractor showed the Screen Recording banner twice | Page-level duplicate removed |
| Advanced Paste / Keyboard Manager declared Accessibility module-wide (banner shown when not needed, twice when needed) | Banner only when auto-paste / shortcut remaps are on |
| Run once left a stale row after the result list changed (seen once, not reproducible) | Rows keep their own identity (index-based `.id()` removed); scroll by result id |
| Hotkey recorder showed keypad keys as “Key75” | Keypad keys and F13–F20 have names |
| Branding URL error stayed visible after Restore defaults | Cleared on restore |
| Build script defaulted to version 1.0.0 | Version read from `PowerMac/VERSION` (validated `MAJOR.MINOR.PATCH`) |
| iCloud conflict copies in `dist/` (“PowerMac 2.app”) were not git-ignored | `.gitignore` ignores every bundle and numbered copy in `dist/` |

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
| Distribution | Not Developer ID–signed or notarized (audit #4). **Deferred by the owner 2026-12-27: personal use only** | Users must click “Open Anyway”; every update invalidates Accessibility/Screen Recording grants (remove + re-add PowerMac); hash is same-origin | Enroll in Apple Developer Program; `SIGN_IDENTITY=… scripts/build-app.sh` + `notarytool`; publish the hash in a GitHub Release too |
| Distribution | Zip committed to git | Repo grows ~4–5 MB per release | Move downloads to GitHub Releases and point the buttons there |
| QA | Remaining paths not exercised hands-on | App-specific shortcut remaps, hosts install/password flow, multi-monitor, Intel | Grant Accessibility + Screen Recording, then run `deployments/LOCAL_DEVELOPMENT.md` §7 for those items; a second display and an Intel Mac for the rest |
| Supply chain | Docker digests need periodic refresh | Pinned images stop receiving base-image security fixes | Re-resolve digests monthly (or via Renovate/Dependabot) |
| Supportability | Run → Lock Screen uses private `SACLockScreenImmediate` (audit #15) | Could break in a macOS update; blocks App Store | Keep fallback HUD; revisit if Apple adds an API |
| Keyboard | hidutil key remaps replace other tools' remaps; after a crash they persist until PowerMac is relaunched (or logout) | Typing can stay remapped briefly | Documented recovery command; auto-cleanup on next launch |
| FancyZones | No cell merge in grid editor; no temporary bypass in “always” mode; cross-display move untested on real multi-monitor hardware | Feature gaps vs PowerToys | Add in a later release |
| Screen Ruler | No pixel edge detection | Measures only what you drag | Needs ScreenCaptureKit + Screen Recording |
| Toolchain | CLT ships no SwiftUI macro plugins for the macOS 27 SDK | Builds depend on a 26.x SDK being installed | Accept the Xcode license (`sudo xcodebuild -license`) to build with Xcode instead |
| Not implemented | Always On Top (no public API), Crop And Lock, New+, ZoomIt's break timer / typed text / live zoom / recording, Quick Accent (native press-and-hold), Peek (Quick Look) | — | Documented on the download page |
| Database | No database → no `database/schema.sql` | N/A | — |
