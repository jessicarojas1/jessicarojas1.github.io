#!/usr/bin/env bash
# Builds dist/PowerMac.app (+ a zip and its SHA-256) from source.
#
#   scripts/build-app.sh            # release build (version from ./VERSION), ad-hoc signed
#   VERSION=1.2.0 scripts/build-app.sh
#   SIGN_IDENTITY="Developer ID Application: …" scripts/build-app.sh   # real signing
#
# Works with Xcode or with Command Line Tools only. With CLT only, the macOS 27
# SDK exposes SwiftUI's @State as a macro whose compiler plugin CLT does not
# ship, so this script falls back to an installed macOS 26.x SDK. Set SDKROOT
# yourself to override.
set -euo pipefail

cd "$(dirname "$0")/.."
ROOT="$(pwd)"
# The release version lives in the VERSION file (bump it for every release);
# the VERSION env var still overrides it for one-off builds.
VERSION="${VERSION:-$(tr -d '[:space:]' < "$ROOT/VERSION" 2>/dev/null || true)}"
if ! [[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo "error: VERSION must be MAJOR.MINOR.PATCH (got '${VERSION}'); set it in PowerMac/VERSION" >&2
    exit 1
fi
BUILD="${BUILD:-$(git rev-list --count HEAD 2>/dev/null || echo 1)}"
SIGN_IDENTITY="${SIGN_IDENTITY:--}"   # "-" = ad-hoc
DIST="$ROOT/dist"
# Hardened-runtime entitlements (Apple Events for osascript-based features).
ENTITLEMENTS="$ROOT/Resources/PowerMac.entitlements"
# Assemble + sign in a temp folder OUTSIDE the repo: when the repo lives in an
# iCloud-synced folder (e.g. Desktop), File Provider keeps re-attaching
# com.apple.FinderInfo to bundles there, which codesign rejects.
STAGE="$(mktemp -d "${TMPDIR:-/tmp}/powermac-build.XXXXXX")"
trap 'rm -rf "$STAGE"' EXIT
APP="$STAGE/PowerMac.app"

pick_sdk() {
  if [[ -n "${SDKROOT:-}" ]]; then return; fi
  if xcodebuild -version >/dev/null 2>&1; then return; fi   # full Xcode: default SDK has macro plugins
  local clt=/Library/Developer/CommandLineTools/SDKs
  local fallback
  fallback="$(ls -d "$clt"/MacOSX26.*.sdk 2>/dev/null | sort -V | tail -1 || true)"
  if [[ -n "$fallback" ]]; then
    export SDKROOT="$fallback"
    echo "==> Command Line Tools only: using $SDKROOT"
  fi
}
pick_sdk

ARCH_FLAGS=()
if [[ "${UNIVERSAL:-1}" == "1" ]]; then
  ARCH_FLAGS=(--arch arm64 --arch x86_64)
fi

echo "==> Self-test (PowerMacCore)"
swift run -c release PowerMacSelfTest

echo "==> Building PowerMac $VERSION ($BUILD)"
if ! swift build -c release "${ARCH_FLAGS[@]}" --product PowerMac; then
  if [[ ${#ARCH_FLAGS[@]} -gt 0 ]]; then
    echo "!! Universal build failed (needs full Xcode); building for $(uname -m) only"
    ARCH_FLAGS=()
    swift build -c release --product PowerMac
  else
    exit 1
  fi
fi
BIN_DIR="$(swift build -c release "${ARCH_FLAGS[@]}" --show-bin-path)"

echo "==> Assembling $APP"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN_DIR/PowerMac" "$APP/Contents/MacOS/PowerMac"
sed -e "s/__VERSION__/$VERSION/" -e "s/__BUILD__/$BUILD/" Resources/Info.plist > "$APP/Contents/Info.plist"
plutil -lint "$APP/Contents/Info.plist" >/dev/null

ICONSET="$(mktemp -d)/AppIcon.iconset"
swift scripts/make-icon.swift "$ICONSET" >/dev/null
iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/AppIcon.icns"
rm -rf "$(dirname "$ICONSET")"

echo "==> Signing (identity: $SIGN_IDENTITY)"
# codesign rejects Finder info / quarantine xattrs picked up while copying.
xattr -cr "$APP"
if [[ "$SIGN_IDENTITY" == "-" ]]; then
  # Hardened runtime even for ad-hoc builds: blocks DYLD_INSERT_LIBRARIES / unsigned dylib injection,
  # which would otherwise inherit PowerMac's Accessibility and Screen Recording grants.
  codesign --force --options runtime --entitlements "$ENTITLEMENTS" --sign - --timestamp=none "$APP"
else
  codesign --force --options runtime --entitlements "$ENTITLEMENTS" --timestamp --sign "$SIGN_IDENTITY" "$APP"
fi
codesign --verify --strict --verbose=1 "$APP"
codesign -d --entitlements - --xml "$APP" 2>/dev/null | grep -q "com.apple.security.automation.apple-events" \
  || { echo "error: Apple Events entitlement missing from the signature" >&2; exit 1; }

echo "==> Packaging"
mkdir -p "$DIST"
ZIP="$DIST/PowerMac-macOS.zip"
rm -f "$ZIP" "$ZIP.sha256"
ditto -c -k --sequesterRsrc --keepParent "$APP" "$STAGE/PowerMac-macOS.zip"
# Verify the archive itself: unpack it and check the signature of what users get.
mkdir "$STAGE/verify"
ditto -x -k "$STAGE/PowerMac-macOS.zip" "$STAGE/verify"
codesign --verify --strict "$STAGE/verify/PowerMac.app"
cp "$STAGE/PowerMac-macOS.zip" "$ZIP"
shasum -a 256 "$ZIP" | awk '{print $1}' > "$ZIP.sha256"
# Local copy for `open dist/PowerMac.app` (git-ignored). Its directory may pick up
# FinderInfo again in a synced folder; the zip above is the signed artifact.
rm -rf "$DIST/PowerMac.app"
ditto --noextattr "$APP" "$DIST/PowerMac.app"
lipo -info "$APP/Contents/MacOS/PowerMac"
echo "==> Done: $ZIP ($(du -h "$ZIP" | cut -f1)), sha256 $(cat "$ZIP.sha256")"
