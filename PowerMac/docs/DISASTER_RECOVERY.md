# PowerMac — Disaster Recovery

## 1. What holds state

| State | Location | Criticality |
|---|---|---|
| User settings, zone layouts, workspaces, color history, key remaps, branding | `~/Library/Preferences/com.powermac.app.plist` (UserDefaults, keys `powermac.*`) | Medium — user convenience |
| Hosts-file backups | `~/Library/Application Support/PowerMac/hosts-backups/` | High when the hosts file is customized |
| `/etc/hosts` | system file (edited by Hosts File Editor) | High — affects name resolution |
| Active key remaps | `hidutil` (in-memory, kernel) | Low — re-applied at launch, cleared on disable |
| Release artifacts | `dist/PowerMac-macOS.zip` + `.sha256` in git; portal host | Medium |
| Source | git (`main`) | High |

The app holds no server-side data; losing a Mac loses only that user's preferences.

## 2. RPO / RTO targets

| Asset | RPO | RTO |
|---|---|---|
| User settings | Last Time Machine / `defaults export` | 5 min (import + relaunch) |
| `/etc/hosts` | Last save (automatic backup before every write) | 2 min |
| Download portal | Last git push | 15 min (GitHub Pages rebuild or container redeploy) |
| App binary | Last tagged build in git | 10 min (rebuild) |

## 3. Backups

```bash
# Settings
defaults export com.powermac.app ~/Backups/powermac-settings.plist
# Hosts backups (also covered by Time Machine)
ls ~/Library/Application\ Support/PowerMac/hosts-backups/
```
Hosts File Editor keeps the 20 most recent backups automatically.

## 4. Restore runbook

1. Quit PowerMac (menu-bar icon → Quit).
2. Restore settings:
   ```bash
   defaults import com.powermac.app ~/Backups/powermac-settings.plist
   ```
3. Relaunch PowerMac: `open -a PowerMac`.
4. If typing behaves oddly after a crash with Keyboard Manager enabled: relaunching PowerMac re-applies (if Keyboard Manager is on) or automatically clears (if it is off) the remaps it left behind. To clear them manually:
   ```bash
   hidutil property --set '{"UserKeyMapping":[]}'
   ```
5. Restore `/etc/hosts` from a backup (or use Hosts File Editor → Restore backup…):
   ```bash
   sudo cp ~/Library/Application\ Support/PowerMac/hosts-backups/<file>.bak /etc/hosts
   sudo dscacheutil -flushcache; sudo killall -HUP mDNSResponder
   ```
6. If Accessibility stops working after reinstalling an unsigned build, remove PowerMac from System Settings → Privacy & Security → Accessibility with “–” and add it again.
7. Corrupt settings: Settings → General → Reset all settings, or `defaults delete com.powermac.app`.
8. Portal outage: redeploy the image (`docker compose up -d`) or re-push to `main` for GitHub Pages; verify `curl -fsS https://<host>/healthz` and that the SHA-256 on the page matches `shasum -a 256` of the downloaded zip.

## 5. Verification cadence

- **Quarterly restore drill:** export settings on one Mac, import on a clean user account, confirm zone layouts and workspaces appear.
- **Per release:** download the zip from the live portal, verify SHA-256, install on a clean user account, run the smoke test in [LOCAL_DEVELOPMENT](../deployments/LOCAL_DEVELOPMENT.md#7-verification).
- **Hosts editor:** after any hosts change, `dscacheutil -q host -a name <host>` resolves as expected.

## 6. High availability

Not applicable to the app (single-user desktop process; macOS relaunches it at login if *Launch at login* is on). For the portal, serve from GitHub Pages or a CDN (S3+CloudFront / Blob+Front Door), or run ≥2 container replicas behind a load balancer (see [KUBERNETES](../deployments/KUBERNETES.md)).
