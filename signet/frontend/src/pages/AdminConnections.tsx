import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { UserError, api } from "../api";
import { date, dateTime, words } from "../format";
import { useMe } from "../session";
import { Actions, Check, Empty, Labelled, Load, Modal, Status, formValues, useAction, useFeedback } from "../ui";
import { useCatalog, useUsers } from "./Access";

/** A secret that the server shows only once. */
function Secret({ title, value, onClose }: { title: string; value: string; onClose: () => void }) {
  const [, run] = useAction();
  return <Modal title={title} onClose={onClose}><p className="notice warn">Copy this now and keep it safe. It cannot be shown again.</p><input readOnly className="mono" aria-label="Secret" value={value} onFocus={(e) => e.target.select()} /><Actions><button className="btn" onClick={() => void run(() => navigator.clipboard.writeText(value), "Copied.")}>Copy</button><button className="btn primary" onClick={onClose}>Done</button></Actions></Modal>;
}

// ------------------------------------------------------------------ API credentials

export function ApiAccess() {
  const got = useQuery({ queryKey: ["credentials"], queryFn: () => api.get<{ id: string; name: string; prefix: string; scopes: string[]; user: string; expires_at: string; last_used_at: string | null; revoked_at: string | null }[]>("/admin/api-credentials") });
  const me = useMe(), users = useUsers(), catalog = useCatalog();
  const client = useQueryClient();
  const { ask } = useFeedback();
  const [adding, setAdding] = useState(false), [token, setToken] = useState<string | null>(null);
  const [scopes, setScopes] = useState<string[]>([]);
  const [busy, run] = useAction();
  const refresh = () => client.invalidateQueries({ queryKey: ["credentials"] });
  return <><div className="row toolbar"><p className="muted grow">A credential acts as its account, limited to the chosen scopes. The <a href="/api/v1/openapi.json" target="_blank" rel="noreferrer">OpenAPI description</a> lists every request.</p><button className="btn primary" onClick={() => setAdding(true)}>New credential</button></div>
    <div className="card flush"><Load from={got}>{(l) => l.length === 0 ? <Empty title="No API credentials" /> : <div className="table-wrap"><table><thead><tr><th>Name</th><th>Account</th><th>Scopes</th><th>Last used</th><th>Expires</th><th><span className="sr-only">Actions</span></th></tr></thead><tbody>{l.map((c) => <tr key={c.id}><td>{c.name}<span className="hint"><code>{c.prefix}…</code></span></td><td>{c.user}</td><td>{c.scopes.map((s) => <code key={s} className="block">{s}</code>)}</td><td className="nowrap">{c.last_used_at ? dateTime(c.last_used_at) : "Never"}</td><td className="nowrap">{c.revoked_at ? <Status value="voided" label="Revoked" /> : date(c.expires_at)}</td><td className="num">{!c.revoked_at && <button className="btn btn-sm" disabled={busy} onClick={async () => { if ((await ask({ title: `Revoke “${c.name}”?`, text: "Programs that use it stop working at once. Schedules and unfinished batches that it started stop too.", action: "Revoke", danger: true })) !== null) void run(async () => { await api.del(`/admin/api-credentials/${c.id}`); await refresh(); }, "Credential revoked."); }}>Revoke</button>}</td></tr>)}</tbody></table></div>}</Load></div>
    {adding && <Modal title="New API credential" onClose={() => setAdding(false)}><form onSubmit={(e) => { const v = formValues(e); void run(async () => { const r = await api.post<{ token: string }>("/admin/api-credentials", { name: v.name, user_id: v.user_id, scopes, days: Number(v.days) }); await refresh(); setAdding(false); setScopes([]); setToken(r.token); }); }}>
      <Labelled label="Name"><input name="name" required maxLength={120} /></Labelled><Labelled label="Account" hint="Use a service account for programs. You can add one under People and permissions."><select name="user_id" required>{users.data?.items.filter((u) => u.kind === "service" && u.status === "active").map((u) => <option key={u.id} value={u.id}>{u.full_name}</option>)}<option value={me.id}>{me.full_name} (you)</option></select></Labelled>
      <fieldset className="condition"><legend className="label">Scopes</legend>{catalog.data?.scopes.map((s) => <Check key={s} label={s} checked={scopes.includes(s)} onChange={(on) => setScopes(on ? [...scopes, s] : scopes.filter((x) => x !== s))} />)}</fieldset>
      <Labelled label="Valid for … days"><input name="days" type="number" min={1} max={365} defaultValue={90} required /></Labelled>
      <Actions><button type="button" className="btn" onClick={() => setAdding(false)}>Cancel</button><button className="btn primary" disabled={busy}>Create</button></Actions></form></Modal>}
    {token && <Secret title="Your new credential" value={token} onClose={() => setToken(null)} />}</>;
}

// ------------------------------------------------------------------ webhooks

interface Hook { id: string; url: string; events: string[]; active: boolean }
export function Webhooks() {
  const got = useQuery({ queryKey: ["webhooks"], queryFn: () => api.get<{ events: string[]; items: Hook[] }>("/webhooks") });
  const client = useQueryClient();
  const { ask } = useFeedback();
  const [edit, setEdit] = useState<Hook | "new" | null>(null), [secret, setSecret] = useState<string | null>(null), [log, setLog] = useState<Hook | null>(null);
  const [events, setEvents] = useState<string[]>([]);
  const [busy, run] = useAction();
  const refresh = () => client.invalidateQueries({ queryKey: ["webhooks"] });
  const open = (h: Hook | "new") => { setEvents(h === "new" ? ["*"] : h.events); setEdit(h); };
  return <><div className="row toolbar"><p className="muted grow">Signet calls your address when something happens. Each call is signed with a secret. Document contents are never sent.</p><button className="btn primary" onClick={() => open("new")}>Add webhook</button></div>
    <Load from={got}>{(d) => <><div className="card flush">{d.items.length === 0 ? <Empty title="No webhooks" /> : <ul className="list">{d.items.map((h) => <li key={h.id}><span className="grow"><strong className="wrap">{h.url}</strong><span className="muted small">{h.events.includes("*") ? "All events" : `${h.events.length} events`}</span></span><Status value={h.active ? "active" : "draft"} label={h.active ? "On" : "Off"} /><button className="btn btn-sm" onClick={() => setLog(h)}>Deliveries</button><button className="btn btn-sm" disabled={busy} onClick={() => void run(() => api.post(`/webhooks/${h.id}/test`), "A test is on its way. See Deliveries.")}>Test</button><button className="btn btn-sm" onClick={() => open(h)}>Edit</button></li>)}</ul>}</div>
      {edit && <Modal title={edit === "new" ? "Add webhook" : "Edit webhook"} onClose={() => setEdit(null)}><form onSubmit={(e) => { const v = formValues(e); void run(async () => { const body = { url: v.url, events, active: v.active === "on" }; if (edit === "new") setSecret((await api.post<{ secret: string }>("/webhooks", body)).secret); else await api.put(`/webhooks/${edit.id}`, body); await refresh(); setEdit(null); }, "Webhook saved."); }}>
        <Labelled label="Address"><input name="url" type="url" required maxLength={2000} placeholder="https://" defaultValue={edit === "new" ? "" : edit.url} /></Labelled><label className="check"><input type="checkbox" name="active" defaultChecked={edit === "new" || edit.active} /><span>Turned on</span></label>
        <fieldset className="condition"><legend className="label">Events</legend><Check label="All events" checked={events.includes("*")} onChange={(on) => setEvents(on ? ["*"] : [])} />{!events.includes("*") && d.events.map((x) => <Check key={x} label={x} checked={events.includes(x)} onChange={(on) => setEvents(on ? [...events, x] : events.filter((y) => y !== x))} />)}</fieldset>
        <Actions>{edit !== "new" && <><button type="button" className="btn danger" disabled={busy} onClick={async () => { if ((await ask({ title: "Delete this webhook?", text: edit.url, action: "Delete", danger: true })) !== null) void run(async () => { await api.del(`/webhooks/${edit.id}`); await refresh(); setEdit(null); }, "Webhook deleted."); }}>Delete</button><button type="button" className="btn" disabled={busy} onClick={async () => { if ((await ask({ title: "Create a new secret?", text: "The old secret stops working at once.", action: "New secret", danger: true })) !== null) void run(async () => { setSecret((await api.post<{ secret: string }>(`/webhooks/${edit.id}/rotate`)).secret); setEdit(null); }); }}>New secret</button></>}<button className="btn primary" disabled={busy}>Save</button></Actions></form></Modal>}</>}</Load>
    {secret && <Secret title="Signing secret" value={secret} onClose={() => setSecret(null)} />}{log && <Deliveries hook={log} onClose={() => setLog(null)} />}</>;
}
function Deliveries({ hook, onClose }: { hook: Hook; onClose: () => void }) {
  const got = useQuery({ queryKey: ["webhooks", hook.id], queryFn: () => api.get<{ id: string; event: string; status_code: number | null; error: string | null; at: string }[]>(`/webhooks/${hook.id}/deliveries`), refetchInterval: 5000 });
  return <Modal title="Last deliveries" wide onClose={onClose}><Load from={got}>{(l) => l.length === 0 ? <Empty title="Nothing was sent yet" /> : <div className="table-wrap"><table><thead><tr><th>When</th><th>Event</th><th>Answer</th></tr></thead><tbody>{l.map((x) => <tr key={x.id}><td className="nowrap">{dateTime(x.at)}</td><td>{x.event}</td><td className={x.error ? "late" : ""}>{x.status_code} {x.error}</td></tr>)}</tbody></table></div>}</Load></Modal>;
}

// ------------------------------------------------------------------ integrations

interface Spec { kind: string; label: string; required: string[]; optional: string[]; secret: string; clouds: string[]; enabled: boolean; config: Record<string, unknown>; has_secret: boolean; last_ok_at: string | null; last_error: string | null }
const ABOUT: Record<string, string> = { teams: "Posts a message to a channel when a document is completed or needs attention.", sharepoint: "Imports from one folder and stores completed documents in a library.", graph_mail: "Sends emails through Microsoft 365 instead of SMTP.", sentinel: "Sends the audit log to a Log Analytics workspace.", siem: "Sends the audit log to any HTTP collector as JSON." };
const CLOUD: Record<string, string> = { commercial: "Commercial and GCC", gcc_high: "GCC High", dod: "DoD" };
const NAMES: Record<string, string> = { tenant_id: "Tenant ID", client_id: "Application (client) ID", drive_id: "Drive ID of the library", rule_id: "Data collection rule ID", stream: "Stream name", endpoint: "Data collection endpoint", url: "Address of the collector", sender: "Mailbox that sends", export_folder: "Folder for completed documents", import_folder: "Folder for imports", cloud: "Microsoft cloud", auto_export: "Store every completed document automatically", include_title: "Show document titles in the channel" };
export function Integrations() {
  const got = useQuery({ queryKey: ["integrations"], queryFn: () => api.get<Spec[]>("/integrations") });
  const client = useQueryClient();
  const [open, setOpen] = useState<Spec | null>(null);
  const [on, setOn] = useState(false);
  const [busy, run] = useAction();
  const flag = (k: string) => k === "auto_export" || k === "include_title";
  return <Load from={got}>{(l) => <><p className="muted">Everything is off until you turn it on. Secrets are stored encrypted and are never shown again.</p><div className="halves">{l.map((i) => <div key={i.kind} className="card"><header><h2>{i.label}</h2><Status value={i.enabled ? "active" : "draft"} label={i.enabled ? "On" : "Off"} /></header><p>{ABOUT[i.kind]}</p>{i.last_error && <p className="notice bad">{i.last_error}</p>}{i.last_ok_at && <p className="muted small">Last success {dateTime(i.last_ok_at)}</p>}<Actions><button className="btn btn-sm" aria-label={`Set up ${i.label}`} onClick={() => { setOn(i.enabled); setOpen(i); }}>Set up</button></Actions></div>)}</div>
    {open && <Modal title={open.label} onClose={() => setOpen(null)}><form onSubmit={(e) => { const v = formValues(e); void run(async () => { const config: Record<string, unknown> = {}; for (const k of [...open.required, ...open.optional]) { if (flag(k)) config[k] = v[k] === "on"; else if (v[k]?.trim()) config[k] = v[k]!.trim(); } await api.put(`/integrations/${open.kind}`, { enabled: on, config, secret: v.secret || null }); await client.invalidateQueries({ queryKey: ["integrations"] }); setOpen(null); }, "Integration saved."); }}>
      <Check label="Turned on" checked={on} onChange={setOn} />
      {[...open.required, ...open.optional].map((k) => flag(k) ? <label key={k} className="check"><input type="checkbox" name={k} defaultChecked={Boolean(open.config[k])} /><span>{NAMES[k]}</span></label> : <Labelled key={k} label={NAMES[k] ?? words(k)} hint={open.required.includes(k) ? undefined : "Optional"}>{k === "cloud" ? <select name="cloud" defaultValue={String(open.config.cloud ?? open.clouds[0])}>{open.clouds.map((c) => <option key={c} value={c}>{CLOUD[c] ?? c}</option>)}</select> : <input name={k} required={on && open.required.includes(k)} defaultValue={String(open.config[k] ?? "")} />}</Labelled>)}
      <Labelled label={open.secret} hint={open.has_secret ? "A secret is stored. Leave this empty to keep it." : undefined}><input name="secret" type="password" autoComplete="new-password" required={on && !open.has_secret} maxLength={4000} /></Labelled>
      <Actions><button type="button" className="btn" onClick={() => setOpen(null)}>Cancel</button><button className="btn primary" disabled={busy}>Save</button></Actions></form></Modal>}</>}</Load>;
}

// ------------------------------------------------------------------ certificates

export function Certificates() {
  const got = useQuery({ queryKey: ["trusted"], queryFn: () => api.get<{ seal: { subject: string; issuer: string; not_after: string } | null; timestamps: boolean; items: { id: string; name: string; kind: string; fingerprint: string; not_after: string }[] }>("/trusted-certificates") });
  const client = useQueryClient();
  const { ask } = useFeedback();
  const [adding, setAdding] = useState(false), [pem, setPem] = useState("");
  const [busy, run] = useAction();
  const refresh = () => client.invalidateQueries({ queryKey: ["trusted"] });
  return <Load from={got}>{(d) => <>
    <div className="card"><header><h2>Organization seal</h2><Status value={d.seal ? "active" : "draft"} label={d.seal ? "Set up" : "Not set up"} /></header>{d.seal ? <dl className="facts"><dt>Certificate</dt><dd>{d.seal.subject}</dd><dt>Issued by</dt><dd>{d.seal.issuer}</dd><dt>Valid until</dt><dd>{date(d.seal.not_after)}</dd><dt>Trusted timestamps</dt><dd>{d.timestamps ? "Added" : "Not set up"}</dd></dl> : <p>Completed documents get no cryptographic seal. An operator sets the seal up on the server.</p>}<p className="muted small">The seal belongs to the organization. It is not the personal signature of a signer. Other programs, such as Adobe Acrobat, decide themselves whether they trust its issuer.</p></div>
    <div className="card flush"><header><h2>Trusted issuers</h2><button className="btn btn-sm" onClick={() => { setPem(""); setAdding(true); }}>Add certificate</button></header>{d.items.length === 0 ? <Empty title="No trusted issuers">Add the root certificate of your certificate authority to validate personal certificates.</Empty> : <ul className="list">{d.items.map((c) => <li key={c.id}><span className="grow"><strong>{c.name}</strong><span className="muted small">{words(c.kind)} · until {date(c.not_after)}</span><code className="wrap small">{c.fingerprint}</code></span><button className="btn btn-sm" disabled={busy} aria-label={`Remove ${c.name}`} onClick={async () => { if ((await ask({ title: `Remove “${c.name}”?`, text: "Certificates from this issuer are no longer trusted. Nobody can sign with them.", action: "Remove", danger: true })) !== null) void run(async () => { await api.del(`/trusted-certificates/${c.id}`); await refresh(); }, "Certificate removed."); }}>Remove</button></li>)}</ul>}</div>
    {adding && <Modal title="Add a trusted issuer" onClose={() => setAdding(false)}><form onSubmit={(e) => { const v = formValues(e); void run(async () => { await api.post("/trusted-certificates", { name: v.name, pem }); await refresh(); setAdding(false); }, "Certificate added."); }}><Labelled label="Name"><input name="name" required maxLength={120} /></Labelled><Labelled label="Certificate file" hint="A CA certificate in PEM format (.pem or .crt). Never upload a private key."><input type="file" accept=".pem,.crt,.cer" onChange={(e) => { const f = e.target.files?.[0]; if (f) void run(async () => { const t = await f.text(); if (t.includes("PRIVATE KEY")) throw new UserError("This file contains a private key. Choose a file with only the certificate."); setPem(t); }); }} /></Labelled><Labelled label="Or paste the text"><textarea className="mono" rows={6} required value={pem} onChange={(e) => setPem(e.target.value)} placeholder="-----BEGIN CERTIFICATE-----" /></Labelled><dl className="facts field-key"><dt>File types</dt><dd>PEM, CRT or CER, as text</dd><dt>Contents</dt><dd>One certificate of a certificate authority</dd></dl><Actions><button type="button" className="btn" onClick={() => setAdding(false)}>Cancel</button><button className="btn primary" disabled={busy}>Add</button></Actions></form></Modal>}</>}</Load>;
}
