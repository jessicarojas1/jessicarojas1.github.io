# Troubleshooting

Every error shows a reference. Search for it in the log (`correlation_id`).

| Symptom | Likely cause | What to do |
|---|---|---|
| Something does not work after the installation | | Administration, Health and jobs, *Check now* |
| "cannot write to /data" | The disk belongs to another user | Make user 10001 the owner. On Render: [RENDER](RENDER.md#when-something-does-not-work) |
| No button for passkeys | The browser does not support them, `SIGNET_BASE_URL` is a bare IP address, or local sign-in is off | Use a name |
| Signet stops at once | A secret is missing, weak or used twice | The last log line names the variable |
| `/health/ready` answers 503 | Database not reachable, or migration missing | Check `SIGNET_DATABASE_URL`, run `migrate` |
| Documents stay "being sealed" | The worker does not run, or the seal cannot be used | Start it. Health and jobs shows the error; then *Retry* |
| No email arrives | SMTP wrong, or the message is in spam | Health and jobs, failed jobs; SPF and DKIM of the sender |
| Signing link does not work | Expired, recalled, or the task went to somebody else | *Remind* sends a new link |
| A code does not arrive | See email. Codes last 10 minutes | Ask for a new one |
| "Not allowed" for outsiders | Classification or signing rules | Administration, Classifications |
| Upload: active content | The PDF has scripts or attached files | Choose *Remove*, or export the file again |
| Upload: scanner unavailable | ClamAV is set up but does not answer | Start it. Uploads are refused on purpose |
| Upload: too large | Limits of Signet and of the proxy | `SIGNET_MAX_UPLOAD_MB`, `max_size` in the Caddyfile |
| Text cannot be written | Characters without a glyph, for example Chinese | Put the text into the PDF before the upload |
| "Too many requests" for everybody | All requests seem to come from the proxy | `SIGNET_TRUSTED_PROXIES` or `SIGNET_CLIENT_IP_HEADER` |
| The code from the app is refused | The clock of the phone or server is wrong by more than 30 seconds, or the code was used | Correct the clock, wait for the next code |
| Phone lost, no recovery codes | | An administrator resets two-step sign-in under People. For the last administrator: `python -m app.cli reset-mfa --email …` on the server |
| Provisioning: 403 | The credential lacks `scim:manage`, its account lacks the rights, or the person is an administrator | [ADMIN_GUIDE](ADMIN_GUIDE.md#provisioning) |
| Provisioning: "userName has to be the person's email address" | The provider sends a login name | Map `userName` to the mail attribute |
| `/metrics` answers 404 | No token is set, or a wrong one was sent | `SIGNET_METRICS_TOKEN` |
| Single sign-on returns an error | Redirect address, issuer or clock | The sign-in page names the reason; compare the issuer exactly |
| Integration "private address" | The target is inside your network | `SIGNET_ALLOW_PRIVATE_WEBHOOKS=true`, if you accept that |
| "… did not answer" | Name, port or firewall. On Kubernetes, the NetworkPolicy only lets the listed ports out | Look for `outbound request failed` in the log; add the port |
| "The TLS certificate of … is not trusted" | Internal authority | `SIGNET_CA_FILE` |
| Certificate refused | Other email address, expired, revoked, or not for signing | The message says which. [DIGITAL_SIGNATURES](DIGITAL_SIGNATURES.md) |
| Certificate file refused | Old encryption (RC2, 3DES) | Export it again, same guide |
| Acrobat: "identity is unknown" | Acrobat does not know the authority | [ACROBAT_COMPATIBILITY](ACROBAT_COMPATIBILITY.md) |
| Log: "this kernel has no Landlock" | Old kernel | Update it, or accept weaker isolation |
| `backup.sh`: other version | `pg_dump` does not match the server | Use the `backup` container |
| Audit check fails | Changed rows, or another `SIGNET_AUDIT_KEY` | Compare the key. If it is right, treat it as an incident and compare with your SIEM |
| Development on a Mac: files vanish from `dist` or get a "2" in their name | The folder is synchronized with iCloud | Keep the project outside Desktop and Documents |
