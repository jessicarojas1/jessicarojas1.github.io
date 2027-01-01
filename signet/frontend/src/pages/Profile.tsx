import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../api";
import { dateTime, localZone } from "../format";
import { useMe, useSession } from "../session";
import { SignaturePad, picture } from "../SignaturePad";
import type { Mark, Saved } from "../SignaturePad";
import { Actions, Check, Empty, Labelled, Load, Modal, Page, Status, useAction, useFeedback } from "../ui";
import { PasswordForm } from "./SignIn";
import { Passkeys } from "./Passkeys";
import { TwoStep } from "./TwoStep";

const MAILS: [string, string][] = [["reminder", "Reminders"], ["overdue", "Overdue tasks"], ["escalation", "Escalations"], ["completed", "Completed documents"], ["rejected", "Rejections"], ["declined", "Declined signatures"], ["changes_requested", "Requested changes"], ["delegated", "Delegated tasks"], ["expired", "Expired documents"], ["cancelled", "Cancelled documents"], ["message", "Messages from workflows"]];
export const zones = () => ["UTC", ...Intl.supportedValuesOf("timeZone").filter((z) => z !== "UTC")];

export function Profile() {
  const me = useMe();
  const { reload } = useSession();
  const client = useQueryClient();
  const { ask } = useFeedback();
  const [busy, run] = useAction();
  const [adding, setAdding] = useState<"signature" | "initials" | null>(null);
  const [mark, setMark] = useState<Mark | null>(null);
  const saved = useQuery({ queryKey: ["my-signatures"], queryFn: () => api.get<Saved[]>("/me/signatures") });
  const sessions = useQuery({ queryKey: ["my-sessions"], queryFn: () => api.get<{ id: string; ip: string | null; user_agent: string | null; last_seen_at: string; current: boolean }[]>("/me/sessions") });
  const set = (changes: Record<string, unknown>) => run(async () => { await api.patch("/me", changes); await reload(); }, "Saved.");
  const muted = me.prefs.email_muted ?? [];
  return (
    <Page title="Profile and signatures" intro={[me.full_name, me.job_title, me.department, me.email].filter(Boolean).join(" · ")}>
      <div className="halves">
        <div className="card"><header><h2>Display</h2></header>
          <Labelled label="Theme"><select value={me.prefs.theme ?? "system"} onChange={(e) => void set({ theme: e.target.value })}><option value="system">Same as my device</option><option value="light">Light</option><option value="dark">Dark</option></select></Labelled>
          <Labelled label="Time zone" hint={me.timezone ? undefined : `Your organization uses ${me.organization.timezone}. This device uses ${localZone()}.`}><select value={me.timezone ?? ""} onChange={(e) => void set({ timezone: e.target.value || null })}><option value="">Same as my organization</option>{zones().map((z) => <option key={z}>{z}</option>)}</select></Labelled>
          <Labelled label="Dates"><select value={me.prefs.date_format ?? "medium"} onChange={(e) => void set({ date_format: e.target.value })}><option value="medium">31 Dec 2026</option><option value="iso">2026-12-31</option><option value="us">12/31/2026</option><option value="eu">31/12/2026</option></select></Labelled>
        </div>
        <div className="card"><header><h2>Emails</h2></header><p className="muted small">Requests to sign, approve or review are always sent. Everything also appears in your inbox here.</p>{MAILS.map(([k, n]) => <Check key={k} label={n} checked={!muted.includes(k)} onChange={(on) => void set({ email_muted: on ? muted.filter((m) => m !== k) : [...muted, k] })} />)}</div>
        <div className="card"><header><h2>Saved signatures</h2><div className="row"><button className="btn btn-sm" onClick={() => setAdding("signature")}>Add signature</button><button className="btn btn-sm" onClick={() => setAdding("initials")}>Add initials</button></div></header>
          <p className="muted small">Only you can use them, and only after you sign in.</p><Load from={saved}>{(l) => l.length === 0 ? <Empty title="Nothing saved yet" /> : <ul className="list">{l.map((s) => <li key={s.id}><span className="mark grow"><img src={picture(s.image)} alt={s.kind === "initials" ? "Saved initials" : "Saved signature"} /></span><button className="btn btn-sm" onClick={async () => { if ((await ask({ title: "Delete this signature?", text: "Documents that you already signed do not change.", action: "Delete", danger: true })) !== null) void run(async () => { await api.del(`/me/signatures/${s.id}`); await client.invalidateQueries({ queryKey: ["my-signatures"] }); }); }}>Delete</button></li>)}</ul>}</Load></div>
        <div className="card"><header><h2>Devices signed in</h2></header><Load from={sessions}>{(l) => <ul className="list">{l.map((s) => <li key={s.id}><span className="grow"><strong>{device(s.user_agent)}</strong><span className="muted small">{[s.ip, `active ${dateTime(s.last_seen_at)}`].filter(Boolean).join(" · ")}</span></span>{s.current ? <Status value="active" label="This device" /> : <button className="btn btn-sm" onClick={() => void run(async () => { await api.del(`/me/sessions/${s.id}`); await client.invalidateQueries({ queryKey: ["my-sessions"] }); }, "Signed out.")}>Sign out</button>}</li>)}</ul>}</Load></div>
        {me.mfa.available && <TwoStep />}
        {me.mfa.passkeys && <Passkeys />}
        {me.has_password && <div className="card"><header><h2>Password</h2></header><PasswordForm label="Change password" onDone={() => void client.invalidateQueries({ queryKey: ["my-sessions"] })} /></div>}
      </div>
      {adding && <Modal title={adding === "initials" ? "Add initials" : "Add signature"} onClose={() => setAdding(null)}><SignaturePad kind={adding} name={me.full_name} onChange={setMark} /><Actions><button className="btn" onClick={() => setAdding(null)}>Cancel</button><button className="btn primary" disabled={!mark || busy} onClick={() => void run(async () => { await api.post("/me/signatures", { kind: adding, method: mark!.method, style: mark!.style, image: mark!.image }); await client.invalidateQueries({ queryKey: ["my-signatures"] }); setAdding(null); }, "Saved.")}>Save</button></Actions></Modal>}
    </Page>
  );
}
function device(agent: string | null): string {
  if (!agent) return "Unknown device";
  const browser = /Edg\//.test(agent) ? "Edge" : /Firefox\//.test(agent) ? "Firefox" : /Chrome\//.test(agent) ? "Chrome" : /Safari\//.test(agent) ? "Safari" : "Browser";
  const system = /iPhone|iPad/.test(agent) ? "iOS" : /Android/.test(agent) ? "Android" : /Windows/.test(agent) ? "Windows" : /Mac OS/.test(agent) ? "macOS" : /Linux/.test(agent) ? "Linux" : "";
  return [browser, system].filter(Boolean).join(" on ");
}
