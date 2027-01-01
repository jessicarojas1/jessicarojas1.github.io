# Workflow guide

A workflow says who has to do what, in which order. Without one, Signet uses the order of the people you add.

Design needs the permission `workflow.manage`, publication `workflow.publish`.

## Build one

*Workflows*, *New workflow*. Drag steps onto the canvas and connect them, or use the lists in the side panel,
which do the same with the keyboard. Problems are listed next to the canvas. *Test* runs the workflow
with example values and sends nothing. *Publish* makes a version that senders can choose.

Changes to a published workflow create a new draft. Running documents stay on their version.

## People

| Setting | Who that is |
|---|---|
| Chosen when sending | The sender chooses |
| The sender | The owner of the document |
| The sender's manager | From the directory |
| Head of the document's department | From *Departments and groups* |
| A person, everybody in a group | Fixed |

Except for *Chosen when sending*, the sender cannot replace these people. Only somebody with
`workflow.administer` can reassign them. An approver can still delegate.

## Steps

| Step | What it does |
|---|---|
| Start, End | Every workflow has one Start and at least one End |
| Approval | Approve or reject. *All*, *any one* or a *number of* people. After a rejection: stop, return to the sender, or follow the rejected path |
| Signature | Everyone signs, one after the other or together |
| Review, Acknowledgement | Confirm having read it |
| Condition | The first rule that is true decides the path, otherwise *otherwise* |
| Parallel, Merge | Several paths at the same time; Merge waits for all of them |
| Wait | A number of days, or until a date in a field |
| Deadline | Sets the deadline of the whole document |
| Reminder | Reminds everybody who still has to act |
| Escalation | Tells somebody that the document is waiting |
| Notification | Tells participants something |
| Webhook | Sends the event `workflow.webhook` to your webhooks |
| Archive | Archives the document when it is completed |

Uploading, preparing and filling templates happen before a workflow starts, so there are no steps for them.
Loops are not possible; use *return to sender*.

## Deadlines

A step can have a due date in calendar or business days. Business days skip weekends and the holidays in
Administration. Deadlines end at 23:59:59 in the organization's time zone. A step can also have days of grace,
a reminder before the due date, repeated reminders, and escalation to the manager, the owner or the
administrators. No message is sent twice for the same occasion, even after a restart.

## Rules

| Compare | Examples |
|---|---|
| Document | type, title, amount, currency, department, business unit, classification, effective date |
| Your own document data | `metadata.risk` |
| A field that somebody filled in | `field.Budget` |
| Requestor | email, name, job title, department |
| Earlier steps | the outcome of a step |
| Now | date, weekday, hour (UTC) |

Operators: equals, not equals, greater, less, one of, contains, is empty. Rules can be combined with *all*
and *any*.

## Example: contract over 50,000

1. Start, then *Approval* by the sender's manager.
2. *Approval* by the group Finance, any one person, due in 3 business days, escalation after 2.
3. *Condition*: document amount greater than 50000. Yes: *Approval* by the executive. Otherwise: go on.
4. Both paths lead to *Signature* by "Employee", chosen when sending.
5. *Archive*, End.

Try it with 10000 and with 60000 before you publish it.
