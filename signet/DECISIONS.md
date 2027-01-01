# Decisions

## Architecture

| # | Decision | Why | Consequence |
|---|---|---|---|
| 1 | FastAPI, PostgreSQL, React with Vite | Same stack as Sentinel QMS. pyHanko, the strongest open PAdES library, is Python | Next.js is not used: there is nothing to render on a server |
| 2 | Modular monolith plus a worker, one image | One team, one database, transactional consistency | PDF parsing is isolated by process, not by service |
| 3 | Jobs in PostgreSQL, no Redis | A job commits with the change that needs it. One less system to secure and back up | Throughput is bounded by the database |
| 4 | Workflow graph stored as one validated JSON document per version | A version is immutable and always read whole | Differs from the brief, which lists node and connection tables |
| 5 | Plain CSS with custom properties instead of Tailwind and shadcn/ui | Fewer packages, and branding is one variable | Components are our own and need our own accessibility checks |
| 6 | Row-level security with `FORCE`, on top of query filters | A forgotten filter returns nothing instead of another tenant's data | The application role must not be a superuser |
| 7 | PDF.js assets are served by Signet, without WebAssembly | No outside requests, strict content security policy | Some image formats decode more slowly |
| 8 | A tab that is open during an update reloads once | Its old files no longer exist | Unsaved work in that tab can be lost |

## Documents and signatures

| # | Decision | Why | Consequence |
|---|---|---|---|
| 9 | Create every field as a read-only form field before the first signature, then fill incrementally | Filling fields after a signature is permitted by DocMDP; adding page content is not | Several people can sign in turn. Proven in `test_pdf_signing.py` |
| 10 | The final seal is a certification signature if it is the first one, otherwise an approval signature that locks all fields | A certification signature must come first | Any later change is reported by validators |
| 11 | Split signing: the confined process computes the digest, another process signs it | The process that parses a hostile file is never given a key | The same path serves browser-held and remote keys. An attacker who escapes the confinement is a residual risk, see the threat model |
| 12 | Certificate signing from a .p12 or .pfx file opened in the browser | Key and password never reach the server. Browsers cannot reach smart cards or the system store | Smart cards need a local agent, which does not exist. Files with RC2 or 3DES have to be exported again |
| 13 | The certificate's email address has to match the recipient, by default | Otherwise anybody's certificate would do | Can be switched off. The result is in the evidence either way |
| 14 | A PDF that arrives signed only accepts certificate signature fields | Adding other fields would invalidate the existing signatures | Electronic fields are refused with an explanation |
| 15 | Active content is refused unless the uploader asks to remove it | Never change a document silently | The change is recorded on the version |
| 16 | A recall or change request starts a new round from the last unsigned version | Signatures of the old round belong to the old text | Everybody signs again |
| 17 | Parallel signers get a conflict when the document changed while they were reading | Nobody signs something they have not seen | They review it again |
| 18 | The public verification page compares hashes and never shows names or contents | Codes get passed on | Certificate details need an account |
| 19 | Disposal destroys the object's key and keeps the history | Backups become unreadable too, except through the old database backup | Cannot be undone |

## Access and sign-in

| # | Decision | Why | Consequence |
|---|---|---|---|
| 20 | Administrators cannot open documents, not even a Super Administrator | Separation of duties | `document.view_all` has to be granted by somebody who holds it |
| 21 | Administrators can set the password or address only of accounts whose permissions they hold | Otherwise a user manager could take over any account | For others, a link goes to the account's owner |
| 22 | The access token stays in memory; the refresh token is an `HttpOnly` cookie that rotates | Script injection finds no lasting credential | A reload refreshes the session |
| 23 | The token of a signing link is in the URL fragment | Fragments do not reach server logs or `Referer` headers | The page needs JavaScript |
| 24 | Workflows decide who approves, every round; senders cannot replace them | Otherwise a sender could appoint a friend | Only `workflow.administer` can reassign |
| 25 | Workflow administrators see people and status, no contents | They need them to unblock a document | |
| 26 | SAML is not implemented | Entra ID and its government clouds offer OpenID Connect | Identity providers with SAML only need a bridge |

## Operation

| # | Decision | Why | Consequence |
|---|---|---|---|
| 27 | Encrypt objects in the application, one key per object | The storage provider only sees ciphertext | Losing `SIGNET_MASTER_KEY` loses every document |
| 28 | Keyed audit chain with a protected head | Changes and a cut-off end are noticed | Independent proof needs the export to a SIEM |
| 29 | Patterns run on RE2 | A pattern cannot block the server | No lookarounds or backreferences |
| 30 | All dates are compared in UTC; deadlines end in the organization's time zone | One answer on every server | Retention can end a few hours from local midnight |
| 31 | Recurring documents and reports do not catch up on missed runs | No flood after an outage | A missed run has to be started by hand |
| 32 | Integrations choose a Microsoft cloud, never a host name | An administrator cannot redirect data by mistake | New clouds need a code change |
| 33 | Backups are encrypted to a certificate with OpenSSL | The server cannot read its own backups | The private key has to be kept safe elsewhere |
| 34 | Backup tools must match the server's major version | A dump of a newer client does not restore into an older server. Found by CI | The scripts refuse other versions |
| 35 | One bucket or container per deployment | A sweep removes objects that no row refers to | After restoring only the database, reconcile before starting the worker |
| 36 | On Render, web and worker share a container | A disk attaches to one service | Scale out with S3 instead |
| 37 | Authenticator app codes (TOTP) as the second factor for local accounts | Works offline and without a provider; the function comes from `cryptography` | Codes can be phished. Single sign-on stays the recommendation. Passkeys: 55 |
| 38 | Wrong codes and wrong passwords share one failure count, which only a complete sign-in resets | A known password must not allow unlimited guesses at codes | Somebody who knows the address can lock the account for a while, as before |
| 39 | SCIM manages people and its own groups, never roles, super administrators or the address of other administrators | A leaked provisioning credential must not become an administrator | Administrators' addresses are changed by hand |
| 40 | SCIM deletion disables the account and removes its access | Signatures and the audit log refer to the person | The name stays. The person comes back without old rights |
| 41 | Metrics are off until a token is set, and contain no names or identifiers | They show how busy an organization is | The scraper needs the token |
| 42 | Revoking an API credential stops what it started; expiry does not | Revocation means distrust, expiry is routine | Recreate the schedules after revoking |
| 43 | Access rules are id lists, and every query is planned for its values | Measured: 5 times more requests with 100,000 documents | About 1 ms of planning per query |
| 44 | Slow PDF work happens before the first audit record of a transaction | The audit chain of an organization is locked until the commit | `add_version(record=False)` where the order matters. A test watches it. Bulk sending, schedules and templates collect their events with `audit.gathered` |
| 45 | Browser tests with Playwright and axe-core, for development only | They found defects that people had missed | axe-core is MPL-2.0 and is not shipped |
| 46 | New organizations require two-step sign-in | Secure by default; whoever uses only single sign-on is not affected | The first administrator needs an authenticator app |
| 47 | Two PDF processes at a time per process | Four could need more memory than a container has. Measured: no difference in speed | `SIGNET_PDF_PARALLEL` |
| 48 | Outgoing requests try up to four checked addresses, and only before a connection exists | Nothing is sent twice; every address passes the same checks | A host that is down takes longer to fail |
| 49 | Real services for tests run in containers in CI, not in the normal test run | Nobody needs Docker to develop | `tests/real_services.py` has to be started on purpose |
| 50 | The exact legal wording is stored once per text, append-only | A hash alone proves nothing when the text is gone | Migration `0003` also stores the earlier default and each present custom text |
| 51 | Signer data is limited before it is stored, not deleted afterwards | Evidence and audit log are a chain that cannot be changed | Erasing one person is not possible |
| 52 | A legal warning stops people, and is only recorded for bulk, recurring and API sending | Nobody is there to answer; existing API clients keep working | Use a block where sending must stop |
| 53 | The privacy notice is off until published | Signet must not make statements for an organization that has not read them | Administrators have to act |
| 54 | Legal texts belong to compliance, not to security administrators | Separation of duties. `PATCH /admin/policy` still accepts `consent_text` | Security administrators lose the field on their page |
| 55 | Passkeys are an addition to the authenticator app, never the only way in | A lost device must not lock somebody out, and there is one clear rule for resets | Code phishing stays possible. An option to allow passkeys only could follow |
| 56 | `webauthn` (Duo Labs, BSD-3-Clause) checks passkeys | No self-written cryptography | Five small packages |
| 57 | On Render the image starts as root, hands over the disk and gives root up for good | A mounted disk can belong to root, and the host offers no way to choose its owner | Built only with `SIGNET_IMAGE_USER=0`. All other deployments never have root. The web shell there is root |
| 58 | The visitor's address can come from one named header | On Render, `X-Forwarded-For` can be forged and the number of proxies is not documented. Cloudflare overwrites `CF-Connecting-IP` | Wrong if somebody can reach the service around that proxy |
| 59 | The installation check does real work instead of showing settings | "Set up" does not mean "works" | It contacts the services that are set up, and sends one email if asked |

## Libraries

Chosen for standards support, maintenance and licence: pyHanko (MIT), pikepdf (MPL-2.0), pypdfium2
(BSD-3/Apache-2.0), reportlab (BSD), cryptography (Apache-2.0/BSD-3), webauthn (BSD-3), PDF.js (Apache-2.0). No AGPL or
GPL component is used. Versions: [docs/DEPENDENCIES.md](docs/DEPENDENCIES.md).
