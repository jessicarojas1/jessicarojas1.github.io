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
| Local accounts have no second factor | Weaker than single sign-on | Use single sign-on, or add TOTP or passkeys |
| A PDF process shares the kernel with the web process | A kernel exploit would reach the keys | gVisor or Kata; or a separate PDF service |
| API credentials: `/me`, `/verify-file` and the list of available integrations need no scope | A credential can read its own profile and check files | Give them scopes |
| Revoking an API credential does not stop batches and schedules it started | They belong to the person and go on. Disabling the account stops them | Delete the schedules, or disable the account |
| Base images in Compose use tags, except the application's own | An update can change them unnoticed | Pin digests, sign images |
| Kubernetes: outgoing traffic not limited by the manifest | Depends on your cluster | Add an egress policy, set `SIGNET_OUTBOUND_ALLOWLIST` |
| Pillow CVE-2026-137940 has no fixed version | Not reachable from Signet's code as far as reviewed | Remove the exception in CI when there is a fix |
| GitHub's private vulnerability reporting is off | No confidential channel for finders | Turn it on in the repository settings |

## Operation and quality

| Item | Impact | Action |
|---|---|---|
| No load test | Sizes in the guides are estimates | Measure with your documents |
| No metrics endpoint | Monitoring needs the log and the health page | Add Prometheus metrics |
| Full-text search reads one organization's rows | Slow with very many documents | Measure; separate index |
| No audit with accessibility tools or screen readers | WCAG 2.2 AA is not proven | Audit, then fix |
| No automated browser test | Regressions in the interface are found by hand. One was, when saving templates | Add Playwright for the main path |
| Choosing a certificate file in the browser was not tried by hand | The signing itself is tested with the same code outside the browser | Try it during the Acrobat test |
| Failover and large restores not tested | Recovery times are estimates | Yearly exercise |

## Roadmap

1. Results of the Acrobat test, and corrections.
2. Local signing program for smart cards, CAC/PIV and the Windows store.
3. Passkeys, metrics, automated browser tests, accessibility audit.
4. Archive timestamps (B-LTA), PKCS#11 seal, SAML, identity verification services.
5. Fonts for Chinese, Japanese and Korean. A default saved signature, and document descriptions in the interface.

With every milestone: security review, interface review, `database/schema.sql`, documentation.
