# Microsoft 365 and GCC High

**State:** written and tested against simulated services, including a test that the government clouds only use
government addresses. Not tested against a real tenant. Plan a trial with a test tenant.

## Clouds

An administrator chooses the cloud; addresses cannot be typed in.

| Cloud | Sign-in | Graph | Azure Monitor | SharePoint files |
|---|---|---|---|---|
| Commercial | `login.microsoftonline.com` | `graph.microsoft.com` | `monitor.azure.com` | `*.sharepoint.com` |
| GCC High | `login.microsoftonline.us` | `graph.microsoft.us` | `monitor.azure.us` | `*.sharepoint.us` |
| DoD | `login.microsoftonline.us` | `dod-graph.microsoft.us` | `monitor.azure.us` | `*.sharepoint-mil.us` |

GCC (without High) uses the commercial addresses.

## Single sign-on with Entra ID

1. Register an application in the right portal: `portal.azure.com` or `portal.azure.us`.
2. Redirect address, type Web: `https://<signet>/api/v1/auth/sso/callback`
3. Create a client secret. Under Token configuration, add the groups claim if you use groups.
4. Settings:

       SIGNET_OIDC_ISSUER=https://login.microsoftonline.us/<tenant id>/v2.0     # GCC High
       SIGNET_OIDC_CLIENT_ID=…
       SIGNET_OIDC_CLIENT_SECRET=…

5. Demand MFA with Conditional Access. `SIGNET_OIDC_REQUIRED_AMR=mfa` also refuses sign-ins without it. Check first
   that your tokens contain `amr`; not all do.
6. Keep one local emergency account.
7. Entra ID can also create and disable the accounts, see [ADMIN_GUIDE](ADMIN_GUIDE.md#provisioning). Not tested with
   Entra ID, in any cloud.

## SharePoint, Outlook, Teams, Sentinel

Use one application registration per purpose, with application permissions and the consent of an administrator:

| Integration | Permission | Limit it further |
|---|---|---|
| SharePoint | `Sites.Selected`, with write access to one site | One library. Import only reads one folder |
| Outlook mail | `Mail.Send` | An Exchange application access policy for the one sender address |
| Sentinel | Role *Monitoring Metrics Publisher* on the data collection rule | One stream |
| Teams | None. Create a workflow "When a Teams webhook request is received" and paste its address | One channel. The title is only included if you choose so |

Enter them in Administration, Integrations. Secrets are encrypted and cannot be shown again. Documents whose
classification blocks exports or downloads, or restricts them to participants, are never copied to SharePoint
automatically.

The Sentinel table needs the columns of Signet's events and `TimeGenerated`. Events arrive in order, and a failed
transfer continues where it stopped, so an event can arrive twice: compare `id`.

## Differences to check in your tenant

- Teams workflows, Conditional Access templates and Graph features reach government clouds later, or not at all.
- Use Azure Government for hosting and storage: [AZURE](../deployments/AZURE.md).
- Using GCC High does not authorize Signet for CUI. That is the decision of your organization.
