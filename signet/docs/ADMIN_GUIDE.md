# Administrator guide

Everything is in *Administration*. You only see the parts your permissions allow.

## First day

Open **Health and jobs** and choose *Check now* as soon as you can sign in. It writes a file, runs a job, starts a PDF process, and
sends you an email, and says in words what is wrong.

1. Sign in with the account from `bootstrap`, choose a new password and set up two-step sign-in. You need an
   authenticator app.
2. **Settings and branding**: name, logo (address or upload), colour, time zone, date format.
3. **Signing rules**: outside signing, public verification, reminders, how long links live, and
   whether everybody who signs in with a password needs two-step sign-in. New installations require it.
4. **Legal and privacy**: contact, consent text, privacy notice, document rules. Have a lawyer check them, then record
   the review there.
5. **Classifications**: what each one allows. CUI is off. Switch it on only if the environment is authorized.
6. **Departments and groups**, then **People and permissions**.
7. **Holidays**, **Retention**, **Integrations**.
8. Add the sample templates under *Templates*. Their texts are examples, not legal advice.

## People

| Role | For |
|---|---|
| Super Administrator | Everything except opening other people's documents |
| System Administrator | Health, jobs, settings, integrations |
| Security Administrator | People, permissions, signing rules, API |
| Compliance Administrator | Classification, retention, holds, legal texts, requests about a person, audit evidence |
| Workflow, Template Administrator | Workflows; templates |
| Department Administrator | Documents of their own department |
| Document Manager | All documents, **including contents** |
| Standard User | Prepares, sends, signs |
| Approver, Signer | Only act on what they receive |
| Auditor | Audit log and status, no contents |
| Read-Only User | What is shared with them |

Outside recipients are not accounts. Choose a person to see every permission: green comes from a role, orange
was granted to this person, grey is missing. A denial beats every role.

You cannot change your own access, or grant what you do not hold. For a person with more rights than you,
*Send password link* is the only way to reset the password: the link goes to them. The last Super
Administrator cannot be removed. With single sign-on, people have no password here.

**Access review** lists everybody with their rights and records your decision. Do it every quarter.

**Somebody leaves:** disable the account. Their sessions end at once. Transfer their documents on the document's
page, and reassign open tasks.

**Lost phone:** this also removes their passkeys. Open the person and choose *Reset two-step sign-in*, after you made sure who is asking. Their
sessions end, and the password alone is enough until they set it up again. For people with more rights than you, a super
administrator has to do it.

## Provisioning

Your identity provider can create, change and disable accounts with SCIM 2.0. It was tested against the protocol, not yet
with a real provider, so start with a few people.

1. Create an account of the kind *service*. Give it a role with `user.view`, `user.manage` and `user.structure`, for example
   Security Administrator.
2. Administration, API access: create a credential for it with only the scope `scim:manage`. It expires after at most a
   year, so note the date.
3. At the provider enter the address `https://<your Signet>/api/v1/scim/v2` and the credential as the secret token.
   In Entra ID that is an enterprise application, *Provisioning*, *Automatic*.
4. Map `userName` to the **email address** (`mail`), not to the login name. The address must match the one of single
   sign-on. Map `department`, `title`, `employeeNumber` and `manager` if you need them.
5. Assign a few people, start, and look at the audit log.

New people get the role *Signer*. Give further rights with a role on a group that the directory manages; then the directory
decides who has them. Departments that do not exist are created. Department administrators see the documents of
their department, so check where that value comes from. Groups made in Signet, super administrators, and the address of people
with administrative permissions are out of reach. Deleted people are disabled and lose all rights; their name stays on what
they signed.

## Compliance

- **Audit log**: search, check the chain, export. Nobody can change it.
- **Retention**: days after completion. Changes apply to documents from then on.
- **Legal holds** stop disposal, whatever the retention says.
- **Disposition** lists what may be destroyed. Disposal destroys the contents for good and keeps the history.

## Legal and privacy

The permissions are `compliance.legal` and `compliance.privacy`. Every change is in the audit log. What comes with Signet is
an example and not legal advice.

| Part | What it does |
|---|---|
| Consent text | Everybody accepts it before signing. Signet keeps each wording that was used; the certificate of completion names it by SHA-256, and *Earlier texts* shows it |
| Privacy notice | Shown when somebody opens a link and before they sign. None is shown until you publish one. A draft is there |
| Review | Who checked the texts and rules, and when. A later change marks it as outdated |
| Kinds of documents | Words in the title or type that warn the sender or stop sending. The examples follow the exceptions in the US ESIGN Act. Other countries have other lists. They find words, not meaning: a document with an unusual title is not noticed |
| Signer data | Store addresses in full, shortened (/24, or /48 for IPv6) or not at all; store the browser or not; delete ended sign-in sessions after some days |
| Requests about a person | A JSON file with what is stored about one email address, without document contents |

Evidence and the audit log cannot be changed, so a name or address in them **cannot be deleted for one person**. Limits apply
only to what is recorded afterwards. Disposal at the end of retention destroys document contents and keeps the history.
Logs of your web server or proxy are outside Signet.

Signers can ask for a paper copy, or withdraw their consent until they have signed. The owner of the document gets a message
and has to act on it: Signet sends no paper.

## Security

- **Certificates**: authorities whose certificate signatures Signet shows as trusted. This has no effect in
  Adobe Acrobat, see [ACROBAT_COMPATIBILITY](ACROBAT_COMPATIBILITY.md).
- **API access**: credentials with scopes, tied to a person whose rights limit them. Shown once. Revoking one stops
  the batches and schedules it started.
- **Webhooks**: see [API](API.md#webhooks).

## System

- **Email texts**: words in double braces are filled in.
- **Integrations**: each can be switched off on its own. Choose the right Microsoft cloud,
  see [GCC_HIGH](GCC_HIGH.md). When you change where data goes, enter the secret again.
- **Health and jobs**: *Check now* tries every part for real; what is set up, the length of the queue, failed jobs and *Retry*. Look here first when
  an email did not arrive.

## Documents that are stuck

With `workflow.administer` you can open the page of any running document. You see people and status, not the
contents, and can remind, reassign, recall or cancel. The reason you give is recorded.
