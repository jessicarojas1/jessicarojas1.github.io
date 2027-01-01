# Dependencies and licences

Runtime packages, read from the lock files. Machine-readable lists are in [`sbom/`](../sbom). CI also
creates an SBOM of the finished image, including its operating system packages.

- No AGPL or GPL package is used.
- MPL-2.0 (pikepdf, certifi) and LGPL-3.0 (psycopg) are used unmodified as libraries. Changes to
  their own files would have to be published.
- For development only, not shipped: among others Playwright (Apache-2.0) and axe-core (MPL-2.0) for the browser tests.
- Fonts: the signature fonts are OFL-1.1. DejaVu has its own free licence, in
  `backend/app/assets/fonts`.
- Known vulnerability without a fixed release: CVE-2026-137940 in Pillow, a crash in `ImageMath`.
  Signet and its libraries do not call it.

| Backend package | Version | Licence |
|---|---|---|
| Mako | 1.4.3 | MIT |
| MarkupSafe | 3.0.4 | BSD-3-Clause |
| PyJWT | 2.15.1 | MIT |
| PyYAML | 6.0.5 | MIT; MIT License |
| SQLAlchemy | 2.1.10 | MIT |
| aiohappyeyeballs | 2.7.1 | PSF-2.0; Python Software Foundation License |
| aiohttp | 3.14.5 | Apache-2.0 AND MIT |
| aiosignal | 1.4.0 | Apache 2.0; Apache Software License |
| alembic | 1.20.1 | MIT |
| annotated-doc | 0.0.7 | MIT |
| annotated-types | 0.9.0 | MIT |
| anyio | 4.17.0 | MIT |
| argon2-cffi | 25.1.0 | MIT |
| argon2-cffi-bindings | 26.2.0 | MIT |
| asn1crypto | 1.5.1 | MIT; MIT License |
| attrs | 26.2.0 | MIT |
| azure-core | 1.41.0 | MIT |
| azure-identity | 1.27.1 | MIT |
| azure-keyvault-keys | 4.12.0 | MIT |
| azure-storage-blob | 12.31.1 | MIT License |
| boto3 | 1.45.11 | Apache-2.0 |
| botocore | 1.45.11 | Apache-2.0 |
| cbor2 | 6.4.0 | MIT |
| certifi | 2026.11.20 | MPL-2.0; Mozilla Public License 2.0 (MPL 2.0) |
| cffi | 2.1.1 | MIT-0 |
| charset-normalizer | 3.5.3 | MIT |
| click | 8.5.1 | BSD-3-Clause |
| croniter | 8.0.1 | MIT |
| cryptography | 51.0.1 | Apache-2.0 OR BSD-3-Clause |
| dnspython | 2.9.2 | ISC |
| email-validator | 2.4.0 | The Unlicense (Unlicense); Unlicense |
| et_xmlfile | 2.0.0 | MIT; MIT License |
| fastapi | 0.170.9 | MIT |
| frozenlist | 1.8.0 | Apache-2.0 |
| google-re2 | 1.1.20261208 | BSD-3-Clause |
| h11 | 0.16.0 | MIT; MIT License |
| httpcore | 1.0.9 | BSD-3-Clause |
| httptools | 0.9.0 | MIT |
| httpx | 0.29.0 | BSD-3-Clause |
| idna | 3.22 | BSD-3-Clause |
| isodate | 0.7.2 | BSD-3-Clause |
| jmespath | 1.1.0 | MIT; MIT License |
| lxml | 6.2.1 | BSD-3-Clause |
| msal | 1.40.0 | MIT; MIT License |
| msal-extensions | 1.3.1 | MIT License |
| multidict | 7.3.0 | Apache-2.0 |
| openpyxl | 3.1.5 | MIT; MIT License |
| opentelemetry-api | 1.46.2 | Apache-2.0 |
| oscrypto | 1.3.0 | MIT; MIT License |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause |
| pikepdf | 10.21.0 | MPL-2.0 |
| pillow | 13.0.0 | MIT-CMU |
| prometheus-client | 0.27.0 | Apache-2.0 AND BSD-2-Clause |
| propcache | 0.5.4 | Apache-2.0 |
| psycopg | 3.3.11 | LGPL-3.0-only |
| psycopg-binary | 3.3.11 | LGPL-3.0-only |
| pyHanko | 0.38.3 | MIT |
| pyOpenSSL | 26.5.1 | Apache-2.0 |
| pyasn1 | 0.6.5 | BSD-2-Clause |
| pyasn1-modules | 0.4.2 | BSD-2-Clause |
| pycparser | 3.12 | BSD-3-Clause |
| pydantic | 2.14.4 | MIT |
| pydantic-settings | 2.16.4 | MIT |
| pydantic_core | 2.50.5 | MIT |
| pyhanko-certvalidator | 0.33.2 | MIT |
| pypdfium2 | 5.16.1 | BSD-3-Clause, Apache-2.0, dependency licenses |
| python-dateutil | 4.0.0 | BSD-3-Clause |
| python-dotenv | 1.2.5 | BSD-3-Clause |
| python-multipart | 0.0.37 | Apache-2.0 |
| qrcode | 8.3.1 | BSD-3-Clause |
| reportlab | 5.2.0 | BSD License; BSD license (see license.txt for details), Copyright (c) 2000-2025, ReportLab Inc. |
| requests | 2.34.2 | Apache Software License; Apache-2.0 |
| s3transfer | 0.19.5 | Apache License 2.0; Apache Software License |
| starlette | 1.11.2 | BSD-3-Clause |
| typing-inspection | 0.4.5 | MIT |
| typing_extensions | 4.16.0 | PSF-2.0 |
| tzdata | 2026.6 | Apache-2.0 |
| tzlocal | 5.4.5 | MIT |
| uritools | 7.0.3 | MIT |
| urllib3 | 2.8.1 | MIT |
| uvicorn | 0.58.0 | BSD-3-Clause |
| uvloop | 0.24.0 | Apache Software License; MIT License |
| watchfiles | 1.3.0 | MIT; MIT License |
| webauthn | 3.1.0 | BSD-3-Clause |
| websockets | 17.4 | BSD-3-Clause |
| yarl | 1.25.1 | Apache-2.0 |

| Frontend package | Version | Licence |
|---|---|---|
| @fontsource/caveat | 6.0.2 | OFL-1.1 |
| @fontsource/dancing-script | 6.0.2 | OFL-1.1 |
| @fontsource/great-vibes | 6.0.3 | OFL-1.1 |
| @napi-rs/canvas | 1.2.1 | MIT |
| @napi-rs/canvas-android-arm64 | 1.2.1 | MIT |
| @napi-rs/canvas-darwin-arm64 | 1.2.1 | MIT |
| @napi-rs/canvas-darwin-x64 | 1.2.1 | MIT |
| @napi-rs/canvas-linux-arm-gnueabihf | 1.2.1 | MIT |
| @napi-rs/canvas-linux-arm64-gnu | 1.2.1 | MIT |
| @napi-rs/canvas-linux-arm64-musl | 1.2.1 | MIT |
| @napi-rs/canvas-linux-riscv64-gnu | 1.2.1 | MIT |
| @napi-rs/canvas-linux-x64-gnu | 1.2.1 | MIT |
| @napi-rs/canvas-linux-x64-musl | 1.2.1 | MIT |
| @napi-rs/canvas-win32-arm64-msvc | 1.2.1 | MIT |
| @napi-rs/canvas-win32-x64-msvc | 1.2.1 | MIT |
| @noble/hashes | 2.5.1 | MIT |
| @peculiar/utils | 4.2.0 | MIT |
| @tanstack/query-core | 5.109.0 | MIT |
| @tanstack/react-query | 5.109.0 | MIT |
| @types/d3-color | 3.1.3 | MIT |
| @types/d3-drag | 3.0.7 | MIT |
| @types/d3-interpolate | 3.0.4 | MIT |
| @types/d3-selection | 3.0.14 | MIT |
| @types/d3-transition | 3.0.9 | MIT |
| @types/d3-zoom | 3.0.9 | MIT |
| @xyflow/react | 13.1.0 | MIT |
| @xyflow/system | 1.0.2 | MIT |
| asn1js | 4.1.0 | BSD-3-Clause |
| bytestreamjs | 3.0.0 | BSD-3-Clause |
| classcat | 5.0.5 | MIT |
| cookie | 1.1.1 | MIT |
| d3-color | 3.1.1 | ISC |
| d3-dispatch | 3.0.2 | ISC |
| d3-drag | 3.0.1 | ISC |
| d3-ease | 3.0.2 | BSD-3-Clause |
| d3-interpolate | 3.0.2 | ISC |
| d3-selection | 3.0.1 | ISC |
| d3-timer | 3.0.2 | ISC |
| d3-transition | 3.0.2 | ISC |
| d3-zoom | 3.0.1 | ISC |
| lucide-react | 1.98.0 | ISC |
| pdfjs-dist | 6.5.438 | Apache-2.0 |
| pkijs | 4.0.1 | BSD-3-Clause |
| react | 19.3.1 | MIT |
| react-compiler-runtime | 1.0.0 | MIT |
| react-dom | 19.3.1 | MIT |
| react-router | 7.18.8 | MIT |
| react-router-dom | 7.18.8 | MIT |
| scheduler | 0.28.0 | MIT |
| set-cookie-parser | 2.7.3 | MIT |
| zustand | 5.1.1 | MIT |
