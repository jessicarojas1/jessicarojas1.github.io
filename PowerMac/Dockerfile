# PowerMac — download portal image (+ Linux CI gate for the portable core)
# =============================================================================
# PowerMac itself is a native macOS app; it cannot run in a container. This image:
#   stage 1 (test):   compiles the Foundation-only PowerMacCore library on Linux and
#                     runs PowerMacSelfTest. The build FAILS if any check fails.
#   stage 2 (portal): serves the download/install page and the prebuilt, signed
#                     dist/PowerMac-macOS.zip (+ .sha256) with unprivileged nginx.
# The .app is built on macOS by scripts/build-app.sh — never inside Docker.
#
# Build context: this PowerMac/ directory.
#   docker build -t powermac-portal .
#   docker run --rm -p 8080:8080 powermac-portal
# =============================================================================

FROM swift:6.1-jammy AS test
WORKDIR /src
COPY Package.swift ./
COPY Sources/PowerMacCore ./Sources/PowerMacCore
COPY Sources/PowerMacSelfTest ./Sources/PowerMacSelfTest
# Package.swift only declares the AppKit app target under `#if os(macOS)`, so on
# Linux the package is exactly PowerMacCore + PowerMacSelfTest.
RUN swift build --product PowerMacSelfTest -c release \
 && .build/release/PowerMacSelfTest

FROM nginxinc/nginx-unprivileged:1.27-alpine AS portal
# Fails the image build if the self-test stage did not succeed.
COPY --from=test /src/Package.swift /tmp/selftest-passed
COPY deploy/nginx.conf /etc/nginx/conf.d/default.conf
COPY deploy/security-headers.conf /etc/nginx/snippets/security-headers.conf
# The page links ../theme.css on GitHub Pages; in the container it is the web root, so ship a copy.
COPY --chown=101:101 site/theme.css /usr/share/nginx/html/theme.css
COPY --chown=101:101 index.html /usr/share/nginx/html/index.html
COPY --chown=101:101 site/ /usr/share/nginx/html/site/
COPY --chown=101:101 dist/PowerMac-macOS.zip dist/PowerMac-macOS.zip.sha256 /usr/share/nginx/html/dist/
USER 101
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s --retries=3 CMD wget -qO- http://127.0.0.1:8080/healthz || exit 1
