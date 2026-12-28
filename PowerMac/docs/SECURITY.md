# PowerMac — Security Guide

## 1. Threat model summary

PowerMac is a single-user desktop app with powerful OS capabilities (it can move other apps' windows, read screen regions the user selects, synthesize key presses and edit `/etc/hosts` with the user's admin consent). The main risks are: abuse of those capabilities via malicious input, leaking clipboard/screen data, tampered downloads, and breaking the user's input (key remaps).

## 2. Identity & authentication

- No accounts, no login, no server. The macOS user session is the identity.
- Privileged operations (writing `/etc/hosts`) use the macOS administrator prompt (`NSAppleScript … with administrator privileges`). PowerMac never sees or stores the password.

## 3. Authorization (macOS TCC)

| Permission | Used by | Why |
|---|---|---|
| Accessibility | FancyZones, Workspaces, Keyboard Manager (shortcut remaps), Advanced Paste (optional auto-paste) | Move/resize other windows; event tap; synthesize ⌘V |
| Screen Recording | Text Extractor | Capture the region the user selects for OCR |
| Screen Recording | Zoom & Draw (zoom only) | One still image of the display under the pointer, taken only when the user zooms. Held in memory, never written to disk or logged, released on close. ⌘C copies the view to the clipboard. Drawing on the live screen needs no permission |
| Administrator (per action) | Hosts File Editor save/restore | `/etc/hosts` is root-owned |

Permissions are only requested when the user opens/uses a module that needs them; each module page shows a banner with an *Open Settings* button. Color Picker uses `NSColorSampler`, which needs **no** Screen Recording permission. Key-to-key remaps use Apple's `hidutil` and need no permission.

The app is **not sandboxed**: Accessibility-based window management and `/etc/hosts` editing cannot work inside the App Sandbox. This is a deliberate tradeoff; it is why the build should be Developer ID–signed and notarized for distribution.

## 4. Data protection

- Settings are local (`UserDefaults`). No telemetry; no analytics; no update pings. Workspaces stores captured window titles (which can include document names) locally so it can match windows on restore; deleting a workspace removes them.
- Clipboard text, OCR results, file names/contents and AI prompts are **never logged**.
- OCR screenshots are written to a UUID-named temp file and deleted immediately after recognition.
- Network egress is limited to: (a) the branding logo URL the user enters, fetched with a 10 s timeout and size cap; (b) the Ollama endpoint, only if the user enables AI transforms. A non-localhost endpoint shows a warning.

## 5. Input validation (in `PowerMacCore`, covered by `PowerMacSelfTest`)

- **Branding:** logo URL must be `http(s)://` with a host and no embedded credentials, or `data:image/{png,jpeg,gif,webp,tiff,bmp,heic};base64,…` ≤ 2 MB. SVG and every other scheme (`file:`, `javascript:`) are rejected. Display name: control characters stripped, 60-char cap. Accent: normalized `#RRGGBB`.
- **Calculator (Run):** hand-written recursive-descent parser with length and depth limits — no `NSExpression`, no eval.
- **Hosts file:** strict IPv4/IPv6 and RFC 1123 hostname validation; newline/NUL rejected in every field so entries cannot inject extra lines.
- **PowerRename / Image Resizer:** target names reject `/`, `:`, NUL, `.`/`..`, >255 bytes; duplicate targets detected case-insensitively; no overwrite unless explicitly enabled.
- **URLs opened by Run:** only `http`/`https`.

## 6. Subprocess and privilege safety

- Every subprocess uses `Process` with an absolute `executableURL` and an argument array (`/usr/sbin/screencapture`, `/usr/sbin/lsof`, `/usr/bin/hidutil`, `/usr/bin/pmset`). No shell strings, no user text interpolated into a shell.
- The one privileged command (hosts save/restore) never trusts the user-writable temp file: running as root it copies it into a root-only (`umask 077`) staging file in `/private/etc`, checks that copy's SHA-256 against the hash PowerMac computed before the password prompt, and only then `chown`/`chmod`s it and atomically `mv`s it over `/etc/hosts`. A swapped or symlinked temp file fails the hash check and the staging file is deleted. The temp path is validated to contain no quote/backslash/control character before being embedded with AppleScript `quoted form of`. The prompt runs via `/usr/bin/osascript` off the main thread.
- File Locksmith refuses to signal PID 0/1 or PowerMac itself, confirms before quitting any process, and re-checks the process start time (libproc) right before signalling so a reused PID is never hit.
- All HTTP (logo URL, Ollama) goes through `SafeHTTP`: ephemeral session, **no redirects followed** (a 3xx could re-send clipboard text elsewhere), streamed body with a hard size cap (logo 4 MB, Ollama 1 MB), resource timeout. Remote logos are decoded as raster images only (no PDF/EPS).
- Keyboard Manager: an emergency pause shortcut (⌃⌥⌘K) that warns if macOS refuses it, if it is cleared while remaps exist, or if a key remap would make it unpressable; key-recording suspends remaps for at most 15 s or until PowerMac loses focus.

## 7. Auditability

Module start/stop, permission-dependent failures, hosts saves and subprocess failures are recorded in unified logging (`subsystem == "com.powermac.app"`). Messages are logged **private by default** (`<private>` outside a debugging session) because they can contain file or app names; only fixed operational text (module ids, hotkey strings, status codes) is public. Hosts backups give a change history of `/etc/hosts`.

## 8. Classification & DLP

PowerMac can move sensitive data between apps via the clipboard (Advanced Paste, Text Extractor, Color Picker, Zoom & Draw's ⌘C picture). In regulated environments: keep AI transforms disabled or point them only at a local Ollama; consider disabling Text Extractor/Advanced Paste via a configuration profile setting `powermac.module.<id>.enabled` to `false`; do not grant Screen Recording where screen content is classified.

## 9. FIPS readiness

PowerMac performs no cryptography of its own (no TLS termination, no key storage). Network TLS (logo URL, remote Ollama) is provided by macOS `URLSession`/corecrypto, which has FIPS 140-validated modules on supported macOS versions. Download integrity uses SHA-256 (verification by the user with `shasum`).

## 10. Supply chain

- Zero third-party dependencies (Apple frameworks only).
- Builds are reproducible from source with `scripts/build-app.sh`; the zip's SHA-256 is published beside it.
- Every build, including ad-hoc, is signed with the **hardened runtime** (blocks `DYLD_INSERT_LIBRARIES` / unsigned dylib injection that would inherit PowerMac's TCC grants).
- The only entitlement is `com.apple.security.automation.apple-events` (`Resources/PowerMac.entitlements`), required under the hardened runtime for the two `osascript` features (Run → Empty Trash, Hosts editor admin prompt). Each target app is still approved by the user under Privacy & Security → Automation. No sandbox exceptions, JIT or library-validation exemptions are granted.
- Ad-hoc–signed builds are **not notarized**; users must approve them in Privacy & Security. The SHA-256 published next to the zip detects corruption but not tampering by whoever controls the host; compare it with the hash in git history, and prefer Developer ID + notarization. For organizational distribution, sign with Developer ID + notarize (see [DEPLOYMENT.md](DEPLOYMENT.md#10-production-checklist)).

## 11. Operator responsibilities

- Sign and notarize releases; protect signing keys.
- Serve the portal over HTTPS; keep the published SHA-256 in sync with the zip.
- On managed Macs, grant TCC permissions via PPPC profiles only for approved modules.

## 12. Secrets rotation

There are no runtime secrets. Rotate the Developer ID certificate / notary credentials per Apple's lifecycle; after rotating, rebuild, re-sign, re-notarize and republish the zip + hash.

## 13. Reporting

Report vulnerabilities privately via the repository owner's contact page (https://jessicarojas1.github.io/contact.html). Please include macOS version, PowerMac version (About page) and reproduction steps; do not open a public issue for unpatched vulnerabilities.
