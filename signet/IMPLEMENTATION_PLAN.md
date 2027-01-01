# Implementation plan

Updated 2027-01-01. Details per requirement: [REQUIREMENTS](REQUIREMENTS.md).

| Phase | State | What is left |
|---|---|---|
| 1 Foundation | Done | |
| 2 Documents | Done | |
| 3 Electronic signing | Done | |
| 4 Workflow | Done | |
| 5 Digital signatures | Done for certificate files and the seal | Full Acrobat table; smart cards, PKCS#11, B-LTA |
| 6 Administration | Done | |
| 7 Integrations | Written | Trials against the real services; SAML |
| 8 Production readiness | Partly | Penetration test, trial deployments, accessibility test with people, load on real servers |

## Definition of done (brief, section 35)

| # | An authorized user can | State |
|---|---|---|
| 1 | Sign in securely | Yes, also in two steps. Single sign-on tested with Keycloak, not with Entra ID |
| 2-8 | Upload, prepare, assign, choose a workflow, add people, set deadlines, send | Yes |
| 9 | Route sequential and parallel approvals | Yes |
| 10 | Collect electronic or certificate signatures | Yes |
| 11, 12 | Follow progress, be notified, escalate | Yes. Pages refresh by themselves; email tested with a real mail server |
| 13, 14 | Complete and download | Yes |
| 15 | Open it in Adobe Acrobat | Yes, checked by hand by the owner. Versions and platforms still to be recorded |
| 16 | Validate signatures independently | Yes, with OpenSSL and Poppler |
| 17, 18 | Certificate of completion, audit history | Yes |
| 19 | Archive according to retention | Yes |
| 20 | Check integrity without Signet | Yes, with the seal set up, or by hash |

Number 15 rests on one check by hand. The phases above and [OPEN_ITEMS](OPEN_ITEMS.md) say what is left.
