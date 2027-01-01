# Adobe Acrobat compatibility

**State: first check passed, details open.** On 2027-01-01 the project owner opened the sample files in Adobe Acrobat and
reported that all looked right. Product, version and operating system were not recorded, nor the result of each row, so the
table below stays open. That includes whether the test authority was imported (file 3). Rows 5, 10 and 11 were not part of it,
and the QR code in sample 8 leads to a test address.

Signet follows ISO 32000 and PAdES, and OpenSSL, Poppler (`pdfsig`) and pyHanko accept its signatures. Say "checked by hand
with sample files", not "compatible with every Acrobat", until the table is filled in.

## Trust

Acrobat shows two separate results: whether the document was changed, and whether it knows the signer.

| Certificate from | What Acrobat should say without setup |
|---|---|
| An authority on the Adobe Approved Trust List or the EU Trusted Lists | Known, valid |
| Your company's authority | Unchanged, but the identity is unknown |
| Self-made | Unchanged, but the identity is unknown |

**A self-made certificate never becomes trusted by itself.** To trust your own authority, either install its root in
every Acrobat (Preferences, Signatures, Identities & Trusted Certificates, Import, then "Use this certificate as a
trusted root"), or distribute it with your device management, or on Windows let Acrobat trust the Windows store.
Signet's own list of trusted certificates has no effect on Acrobat.

## Test matrix

Make the files with this command, in `backend`, with the test database from [TESTING](../TESTING.md#run-the-tests):

    SIGNET_KIT_DIR=/some/folder python -m pytest tests/acrobat_kit.py

Everything in them is made up, and the signing keys are thrown away. Their numbers match the table. File 3 is file 2 after you
imported `test-authority.cer`. **Remove that authority from Acrobat afterwards.** File 10 needs a certificate of a real
authority, and file 5 is made in Acrobat Pro.

Fill in version, date, name and result. Keep the files.

| # | File | Expected | Reader, Windows | Reader, Mac | Pro |
|---|---|---|---|---|---|
| 1 | Electronic signatures, sealed | Opens, looks like the original, panel shows the seal | pending | pending | pending |
| 2 | Two certificate signatures and the seal | Three signatures, all unchanged | pending | pending | pending |
| 3 | File 2 after importing the root | All three valid | pending | pending | pending |
| 4 | File 2 with one byte changed | Changed or invalid | pending | pending | pending |
| 5 | File 2, edited and saved in Pro | The change is reported | not applicable | not applicable | pending |
| 6 | Document that arrived signed, then signed here | The old signature stays valid | pending | pending | pending |
| 7 | Turned pages, and A4, Letter, A3 in one file | Signatures and values in the right place | pending | pending | pending |
| 8 | Certificate of Completion | Opens, seal valid, QR code works | pending | pending | pending |
| 9 | With a timestamp service | Panel names the time source | pending | pending | pending |
| 10 | With OCSP or CRL stored | "Long term validation" is enabled | pending | pending | pending |
| 11 | No network, no access to Signet | Results 1 to 8 are the same | pending | pending | pending |

Acrobat may run no script and show no warning about one. Compare each page with the original next to it.
