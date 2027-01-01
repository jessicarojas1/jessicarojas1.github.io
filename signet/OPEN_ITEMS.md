# Open items and roadmap

Honest state before production. Sorted by importance.

## Before production

| Item | Impact | Action |
|---|---|---|
| **Adobe Acrobat not tested** | Acceptance criterion of the brief. Signatures could be shown differently than expected | Work through the [matrix](docs/ACROBAT_COMPATIBILITY.md) |
| No seal and no timestamp service chosen | Without a seal, completed files carry no signature of the organization | Get a document signing certificate; choose a service |
| Single sign-on, S3, Azure, Key Vault, ClamAV, SMTP, SharePoint, Outlook, Teams, Sentinel never used against the real service | Errors may only appear then | Try each one you need in a test environment |
| No independent penetration test | Reviews were done by the developing side only | Commission one, above all for PDF handling and outside signing |
| No legal review of consent and sample texts | Could be insufficient in your country | Have them checked |
| Kubernetes manifests never applied; Render never deployed | May need corrections | Trial deployment |

## Security

| Item | Impact | Action |
|---|---|---|
| Not FIPS-validated | Excludes uses where this is mandatory | [SECURITY](docs/SECURITY.md#fips-readiness) |
| Two-step sign-in for local accounts can be phished, like every code that a person types | Weaker than single sign-on with a phishing-resistant method | Use single sign-on, or add passkeys |
| Provisioning (SCIM) never used with a real Entra ID or Okta | Attribute mappings may need corrections | Try it in a test tenant |
| A PDF process shares the kernel with the web process | A kernel exploit would reach the keys | gVisor or Kata; or a separate PDF service |
| Base images in Compose use tags, except the application's own | An update can change them unnoticed | Pin digests, sign images |
| Kubernetes: outgoing traffic not limited by the manifest | Depends on your cluster | Add an egress policy, set `SIGNET_OUTBOUND_ALLOWLIST` |
| Pillow CVE-2026-137940 has no fixed version | Not reachable from Signet's code as far as reviewed | Remove the exception in CI when there is a fix |
| GitHub's private vulnerability reporting is off | No confidential channel for finders | Turn it on in the repository settings |

## Operation and quality

| Item | Impact | Action |
|---|---|---|
| Load measured on one developer computer with small PDFs only, [TESTING](TESTING.md#load) | Your servers, networks and large files will differ | Repeat `backend/tests/load.py` in your environment |
| While a bulk sending runs, each of its documents holds the organization's audit chain for about a third of a second | Others wait that long when they sign or send | Send large batches outside busy hours |
| For people who see every document, lists read all rows of the organization: about 0.1 s for 100,000 documents, 0.25 s for a search | Slower with millions of documents | Measure; separate index |
| Accessibility was checked with automated rules only | They find a part of the problems. WCAG 2.2 AA is not proven | Test with people who use screen readers |
| Browser tests run in Chromium only, and not in the workflow builder, templates and certificate signing | Regressions there, in Safari or in Firefox are found by hand | Extend `frontend/e2e` |
| Choosing a certificate file in the browser was not tried by hand | The signing itself is tested with the same code outside the browser | Try it during the Acrobat test |
| Failover and large restores not tested | Recovery times are estimates | Yearly exercise |

## Roadmap

1. Results of the Acrobat test, and corrections.
2. Local signing program for smart cards, CAC/PIV and the Windows store.
3. Passkeys. Accessibility test with people. Browser tests for the builder, templates and other browsers.
4. Archive timestamps (B-LTA), PKCS#11 seal, SAML, identity verification services.
5. Fonts for Chinese, Japanese and Korean. A default saved signature, and document descriptions in the interface.

With every milestone: security review, interface review, `database/schema.sql`, documentation.
