# User guide

## Sign in

Use *Continue with single sign-on* if it is offered. Otherwise use your email address and password. Five
wrong passwords lock the account for 15 minutes. Under your picture, *Profile* holds your signatures,
time zone, notifications and the devices that are signed in.

### Two-step sign-in

If you use a password, turn this on under *Profile*. Scan the picture with an authenticator app and type the code it shows.
Keep the ten recovery codes somewhere safe, not on the same phone: each replaces the app once. Most organizations
require this; then it is the first thing you see. If you lose both, ask your administrator.

### Passkeys

With a passkey you sign in with your fingerprint, face or device PIN instead of password and code. Set up two-step sign-in first,
then choose *Add passkey* under *Profile*. On the sign-in page choose *Sign in with a passkey*. Passkeys do not work on
false websites, so a page that suddenly asks for your password and code instead deserves a second look at its address.

## Sign or approve something

1. Open the link in the email, or *My tasks*.
2. Read the document. Text in it can be selected and searched.
3. The first time, agree to sign electronically.
4. Fill in your fields. *Next field* takes you to the one that is missing.
5. Draw, type or upload your signature, or use a saved one. Confirm that you intend to sign.
6. *Sign*, *Approve* or *Mark as reviewed*. When everybody is done, you receive the completed document.

*Other options* lets you decline or reject, request changes, return to the previous step or, if it is
allowed, delegate the task to a colleague, who then signs with their own name. If somebody else signed while you were reading, Signet shows you the new version first.

People outside the organization do the same through the link in their email. They may have to enter a code
that Signet sends them, or one that the sender gave them another way. A forwarded link does not include
that code.

### Paper, or no consent

You can ask for a paper copy or decline before you open the document. While signing, *Other options* also lets you withdraw
your consent. The sender is told. You can agree again later.

### Certificate signature

If the sender asks for a certificate signature, choose your `.p12` or `.pfx` file and enter its password.
The browser signs with it. **Neither the file nor the password is sent to Signet.** The email address in
the certificate normally has to be yours. Smart cards cannot be used yet.

## Send a document

1. *New document*: choose one or more PDFs, a title and a classification. The classification decides who
   may see it and how outsiders prove who they are.
2. **People**: add them in order, with what they have to do: sign, approve, review, acknowledge, receive a
   copy, observe.
3. **Fields**: choose a person, then place fields. Fields of existing forms can be imported.
4. **Pages**, if needed: turn, move, remove or add pages, before the first signature.
5. **Review and send**: message, deadline, expiration, effective date, and a workflow if your organization
   has one.

Changes are saved by themselves. What happens next is on the document's page: who is at work, the history,
and buttons to remind, recall, cancel or correct an address.

After a recall or a request for changes, edit the document and send it again. Everybody signs again.
A completed document never changes. Send a new one to correct something.

Signet asks you to confirm when the title or type suggests a document that may need paper, such as a will. Your administrator
can also block such documents.

### Kinds of fields

| Group | Kinds | Filled by |
|---|---|---|
| Signing | Signature, initials, certificate signature | The person |
| Automatic | Name, first and last name, email, job title, department, company, employee number, date signed, current date, time, approval, rejection, stamp | Signet. Nobody can type into them |
| Input | Text, long text, number, currency, checkbox, radio buttons, list, date, own date format, comments, attachment, own kind | The person |
| Other | Calculated, read-only | A formula, or you |

Signet fills *Date signed* from its own clock. For the date a contract takes effect, use *Effective date*.

Settings per field: required, default, hint, length, pattern, font size, colour, alignment, and rules for when
it is shown or required.

### Editor shortcuts

| Keys (Ctrl on Windows, ⌘ on Mac) | Action |
|---|---|
| Ctrl Z, Ctrl Shift Z or Ctrl Y | Undo, redo |
| Ctrl C, Ctrl V, Ctrl D | Copy, paste, duplicate |
| Ctrl A, Shift + click | Select all, add to the selection |
| Arrow keys, with Shift | Move by 1, by 10 |
| Alt + arrow keys | Change the size |
| Delete, Escape | Remove, clear the selection |

Position and size can also be typed in, and Enter on a field kind adds it to the current page.

## Templates, many recipients, repeated documents

*Templates*, *Use* fills a template for named people. To send it to many, choose *Bulk sending*, download the
CSV example, fill in one line per document and upload it. Signet checks all lines before anything is sent.
Every person gets their own document and sees no other. *Recurring* sends a template on a schedule.

To make a template, prepare a document and choose *Save as template*. Usually somebody else has to approve it.

## Check a document

Every completed document has a code and a QR code in its certificate. *Verify a file*, or the link in the
certificate, compares your file with the original. Your browser calculates the comparison, so the file
stays on your computer. Any PDF program that knows digital signatures can also check the seal, without Signet.

## Find things

Search covers titles and contents that you may see. Filters can be saved as a view. Stars mark favourites.
