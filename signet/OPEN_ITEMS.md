# Open items and roadmap

Honest state before production. Sorted by importance.

## Before production

| Item | Impact | Action |
|---|---|---|
| Adobe Acrobat checked once by hand, without version, platform or results per case | Other versions could show something differently. Long-term validation, offline use and editing in Pro were not checked | Make the files with one command and work through the [matrix](docs/ACROBAT_COMPATIBILITY.md) |
| No seal and no timestamp service chosen | Without a seal, completed files carry no signature of the organization | Get a document signing certificate; choose a service |
| Entra ID, AWS S3 and KMS, Azure identities, Key Vault, SharePoint, Outlook, Teams, Sentinel never used against the real service | Errors may only appear then. Keycloak, an S3-compatible store, the Azure storage emulator, ClamAV, a mail server and a public timestamp service were used and work | Try each one you need in a test environment |
| No independent penetration test | Reviews were done by the developing side only | Commission one, above all for PDF handling and outside signing |
| No legal review. Consent text, privacy draft and document rules are examples by the developers | They could be insufficient where you and your signers are | Let a lawyer check them, the 14 samples, retention periods, signer data such as IP addresses, and which documents may not be signed electronically |
| Render, AWS and Azure never deployed | May need corrections. For Render, CI starts the image with the values of the blueprint, but Render's disk owner, database account, kernel and proxy are only known from documentation and reports. The Kubernetes manifest runs on a local cluster in CI, without an ingress controller | Trial deployment, for Render with the [guide](docs/RENDER.md), then *Check now* |

## Security

| Item | Impact | Action |
|---|---|---|
| Not FIPS-validated | Excludes uses where this is mandatory | [SECURITY](docs/SECURITY.md#fips-readiness) |
| Two-step sign-in for local accounts can be phished, also when somebody has a passkey, because password and code remain | Weaker than single sign-on with a phishing-resistant method | Use single sign-on; an option to demand passkeys |
| Passkeys tried only with a simulated device in Chromium | Real phones, security keys, Safari and Firefox could behave differently | Add one on each kind of device you use |
| Provisioning (SCIM) never used with a real Entra ID or Okta | Attribute mappings may need corrections | Try it in a test tenant |
| A PDF process shares the kernel with the web process | A kernel exploit would reach the keys | gVisor or Kata; or a separate PDF service |
| Base images in Compose use tags, except the application's own | An update can change them unnoticed | Pin digests, sign images |
| Kubernetes: the manifest limits outgoing traffic by port, not by address | Any host can be reached on ports such as 443 | Add your addresses to the policy, set `SIGNET_OUTBOUND_ALLOWLIST` |
| Pillow CVE-2026-137940 has no fixed version | Not reachable from Signet's code as far as reviewed | Remove the exception in CI when there is a fix |

## Legal and privacy

| Item | Impact | Action |
|---|---|---|
| Names and addresses in evidence and the audit log cannot be erased for one person | A request for deletion can be met only in part | Decide with your lawyer; limit what is recorded |
| Document rules look for words in title and type, in the languages you enter | A document with another title is not noticed | Add your own words; train senders |
| Legal texts exist once per organization, not per language or country | Signers abroad see the same text | Put both languages into one text |
| Requests for paper are messages only | Nobody checks that the copy was sent | Agree on who sends it |

## Operation and quality

| Item | Impact | Action |
|---|---|---|
| Load measured on one developer computer with small PDFs only, [TESTING](TESTING.md#load) | Your servers, networks and large files will differ | Repeat `backend/tests/load.py` in your environment |
| For people who see every document, lists read all rows of the organization: about 0.1 s for 100,000 documents, 0.25 s for a search | Slower with millions of documents | Measure; separate index |
| Accessibility was checked with automated rules only | They find a part of the problems. WCAG 2.2 AA is not proven | Test with people who use screen readers |
| Browser tests do not cover the workflow builder, templates and certificate signing. Safari is tested with its engine (WebKit), not with the program | Regressions there are found by hand | Extend `frontend/e2e` |
| Choosing a certificate file in the browser was not tried by hand | The signing itself is tested with the same code outside the browser | Try it once in Safari and Chrome |
| Failover and large restores not tested | Recovery times are estimates | Yearly exercise |

## Roadmap

1. The complete Acrobat table, with versions.
2. Local signing program for smart cards, CAC/PIV and the Windows store.
3. Option to demand passkeys. Accessibility test with people. Browser tests for the builder and templates.
4. Archive timestamps (B-LTA), PKCS#11 seal, SAML, identity verification services.
5. Fonts for Chinese, Japanese and Korean. A default saved signature, and document descriptions in the interface.

With every milestone: security review, interface review, `database/schema.sql`, documentation.
