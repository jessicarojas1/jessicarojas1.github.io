# Decisions

| # | Decision | Why | Consequence |
|---|---|---|---|
| 1 | FastAPI, PostgreSQL, React with Vite | Same stack as Sentinel QMS. pyHanko, the strongest open PAdES library, is Python | Next.js is not used: there is nothing to render on a server |
| 2 | Modular monolith plus a worker | One team, one database, transactional consistency | PDF parsing is isolated by process, not by service |
| 3 | Jobs in PostgreSQL, no Redis | A job commits with the change that needs it. One less system to secure and back up | Throughput is bounded by the database |
| 4 | Create every field as a read-only form field before the first signature, then fill incrementally | Filling fields after a signature is permitted by DocMDP; adding page content is not | This is what lets several people sign in turn. Proven in `test_pdf_signing.py` |
| 5 | Final seal is a certification signature if it is the first one, otherwise an approval signature that locks all fields | A certification signature must come first | Any later change is reported by validators |
| 6 | Split signing: sandbox computes the digest, parent signs it | A parser exploit finds no key | The same path serves smart cards and remote keys |
| 7 | A PDF that arrives signed only accepts certificate signature fields | Adding other fields would invalidate the existing signatures | Electronic fields will be refused with an explanation |
| 8 | Active content is refused unless the uploader asks to remove it | Never change a document silently | The change is recorded on the version |
| 9 | Encrypt objects in the application, one key per object | The storage provider only sees ciphertext | Losing `SIGNET_MASTER_KEY` loses every document |
| 10 | Row-level security with `FORCE`, on top of query filters | A forgotten filter returns nothing instead of another tenant's data | The application role must not be a superuser |
| 11 | Workflow graph stored as one validated JSON document per version | A version is immutable and always read whole | Differs from the brief, which lists node and connection tables |
| 12 | Administrators cannot open documents by default | Separation of duties | `document.view_all` has to be granted |

## Libraries

Evaluated versions and licences: pyHanko 0.38 (MIT), pikepdf 10.21 (MPL-2.0), pypdfium2 5.16
(BSD-3/Apache-2.0), reportlab 5.2 (BSD), cryptography 51 (Apache-2.0/BSD-3), FastAPI 0.170 (MIT),
SQLAlchemy 2.1 (MIT), psycopg 3.3 (LGPL-3.0, used unmodified as a library), DejaVu fonts (free
licence in `backend/app/assets/fonts`). No AGPL component is used.
