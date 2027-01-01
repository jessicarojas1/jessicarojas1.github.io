# Administrator guide

Everything is in *Administration*. You only see the parts your permissions allow.

## First day

1. Sign in with the account from `bootstrap` and choose a new password.
2. **Settings and branding**: name, logo (address or upload), colour, time zone, date format.
3. **Signing rules**: outside signing, public verification, consent text, reminders, how long links live.
   Have your lawyers read the consent text.
4. **Classifications**: what each one allows. CUI is off. Switch it on only if the environment is authorized.
5. **Departments and groups**, then **People and permissions**.
6. **Holidays**, **Retention**, **Integrations**.
7. Add the sample templates under *Templates*. Their texts are examples, not legal advice.

## People

| Role | For |
|---|---|
| Super Administrator | Everything except opening other people's documents |
| System Administrator | Health, jobs, settings, integrations |
| Security Administrator | People, permissions, signing rules, API |
| Compliance Administrator | Classification, retention, holds, audit evidence |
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

## Compliance

- **Audit log**: search, check the chain, export. Nobody can change it.
- **Retention**: days after completion. Changes apply to documents from then on.
- **Legal holds** stop disposal, whatever the retention says.
- **Disposition** lists what may be destroyed. Disposal destroys the contents for good and keeps the history.

## Security

- **Certificates**: authorities whose certificate signatures Signet shows as trusted. This has no effect in
  Adobe Acrobat, see [ACROBAT_COMPATIBILITY](ACROBAT_COMPATIBILITY.md).
- **API access**: credentials with scopes, tied to a person whose rights limit them. Shown once.
- **Webhooks**: see [API](API.md#webhooks).

## System

- **Email texts**: words in double braces are filled in.
- **Integrations**: each can be switched off on its own. Choose the right Microsoft cloud,
  see [GCC_HIGH](GCC_HIGH.md). When you change where data goes, enter the secret again.
- **Health and jobs**: what is set up, the length of the queue, failed jobs and *Retry*. Look here first when
  an email did not arrive.

## Documents that are stuck

With `workflow.administer` you can open the page of any running document. You see people and status, not the
contents, and can remind, reassign, recall or cancel. The reason you give is recorded.
