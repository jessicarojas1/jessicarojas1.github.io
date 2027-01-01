# Signet on Render, step by step

[`render.yaml`](../render.yaml) describes everything: one service that runs the web process and the worker, a 10 GB disk
for documents, and a PostgreSQL 16 database. CI starts the image the way Render does, with the values of that file
(`scripts/test_render.sh`). **A deployment on Render itself has not been tried yet.**

Render is a shared public cloud. Do not use it for CUI, and check whether your documents may be stored there.

## Before you start

- A Render workspace that is connected to this GitHub repository. The service, disk and database are paid plans; see
  [Render's prices](https://render.com/pricing). The free plan cannot be used: it has no disk.
- A mail service: server name, user name, password, and a sender address of a domain that is set up for it. Use port 587. You
  can add this later, but until then people outside get no signing link.
- A temporary password of at least 14 characters for the first administrator, and an authenticator app on your phone.

## Deploy

1. In the Render Dashboard choose **New > Blueprint** and connect the repository.
2. Choose the branch `main`. Set **Blueprint Path** to `signet/render.yaml`. This matters: the file at the top of the
   repository belongs to other projects.
3. Fill in the fields that Render asks for:

   | Field | Example | Notes |
   |---|---|---|
   | `SIGNET_BOOTSTRAP_ORGANIZATION` | `Example Company` | Shown to signers |
   | `SIGNET_BOOTSTRAP_NAME` | `Alex Admin` | First administrator |
   | `SIGNET_BOOTSTRAP_EMAIL` | `alex@example.com` | Their sign-in name |
   | `SIGNET_BOOTSTRAP_PASSWORD` | | Temporary, at least 14 characters |
   | `SIGNET_SMTP_HOST` | `smtp.example.com` | May stay empty at first |
   | `SIGNET_SMTP_USERNAME`, `SIGNET_SMTP_PASSWORD` | | From your mail service |
   | `SIGNET_MAIL_FROM` | `signet@example.com` | Has to be allowed by the mail service |

4. Choose **Deploy Blueprint**. The first build takes several minutes. The service is ready when Render shows it as live.

## Right after the first start

1. **Save the keys.** Open the service, **Environment**, and copy `SIGNET_MASTER_KEY` and `SIGNET_AUDIT_KEY` into a password
   manager. Without the master key nobody can read the stored documents, not even from a backup. Never change them there.
2. Open the address of the service (`https://….onrender.com`) and sign in. Choose your own password and set up two-step sign-in.
3. Delete `SIGNET_BOOTSTRAP_PASSWORD` under **Environment**. The other three may go as well.
4. Open **Administration > Health and jobs** and choose **Check now**. Every line except seal, timestamps and malware scanning
   should say *Works*. Compare the address under *Web address* with your own public address.
5. Send yourself a test document before you invite anybody.

## Your own domain

Add it under **Settings > Custom Domains** and wait until Render shows it as verified. Then add the variable
`SIGNET_BASE_URL` with `https://sign.example.com`. Without that variable, links use the `onrender.com` address. Do this before
you send documents, because links in emails that were sent earlier keep the old address. Passkeys belong to one
address too, so people have to add them again after a change.

## Seal and timestamps

Add the certificate file (`.p12`) as a **secret file** named `seal.p12` under **Environment**, and set:

| Variable | Value | Purpose |
|---|---|---|
| `SIGNET_SEAL_P12_PATH` | `/run/signet/seal.p12` | The start script copies secret files there, readable for Signet only |
| `SIGNET_SEAL_P12_PASSWORD` | | Password of the file |
| `SIGNET_TSA_URL` | address of the service | Trusted timestamps |

## Updates

Automatic deployment is off, because an update can change the database. Read [CHANGELOG](../CHANGELOG.md), make a backup, then
choose **Manual Deploy**. The service is away for a short time, because a disk can only belong to one running copy. Pushing a
change of `render.yaml` itself does make Render apply it.

To go back: deploy the earlier commit. That is only safe when no migration ran in between; otherwise restore the database too.

## Backups

- **Database:** Render keeps point-in-time recovery for paid databases, 3 or 7 days depending on the workspace.
  **Recovery > Create export** gives a file to keep elsewhere.
- **Documents:** Render makes a snapshot of the disk every 24 hours and keeps it for seven days.
- Restore both to about the same time, the **database to the earlier one**. After restoring, a document may be missing its file when the
  disk is older; Signet says so and does not hide it. Before you restore, turn the service off, and read
  [DISASTER_RECOVERY](DISASTER_RECOVERY.md).
- Both stay at Render, in the same region. For an independent copy use [`scripts/backup.sh`](../scripts/backup.sh) or S3 storage.

## Growing

The blueprint starts small: 2 GB of memory for both processes, one PDF at a time. Sealing large files is slow on it. First choose a
larger plan for the service and raise `SIGNET_PDF_PARALLEL`, `SIGNET_WORKER_THREADS` and `WEB_WORKERS`. Plan
`SIGNET_PDF_MEMORY_MB` times `SIGNET_PDF_PARALLEL` for each process. To run several copies, move the documents to S3
(`SIGNET_STORAGE_BACKEND=s3`) and run `web` and `worker` as services of their own.

## When something does not work

| Symptom | Likely cause | What to do |
|---|---|---|
| Render does not find a Blueprint, or shows other projects | Wrong path | `signet/render.yaml` in **Blueprint Path** |
| "The password needs at least 14 characters" in the log | Temporary password too short | Change it under **Environment**, deploy again |
| "cannot write to /data" | `SIGNET_IMAGE_USER` is missing, so the disk still belongs to root | Set it to `0` and deploy again. It is used while building |
| *Database account: Problem* | The account can bypass row-level security | Create an ordinary account in the database, make it the owner, use it in `SIGNET_DATABASE_URL` |
| No email | Port 25 is blocked at Render, or the sender is not allowed | Port 587; *Check now* shows the answer of the mail service |
| The log warns about Landlock | The kernel cannot confine PDF processes | See [SECURITY](SECURITY.md). The other limits still apply |
| Everybody has the same address in *Devices signed in* | The header is missing | Check `SIGNET_CLIENT_IP_HEADER=CF-Connecting-IP` |

Render's web shell runs as root in this image. Signet itself does not: the start script gives up root before any of its code
runs.
