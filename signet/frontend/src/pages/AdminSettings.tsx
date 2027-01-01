import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { UserError, api } from "../api";
import { date, dateTime, words } from "../format";
import { applyBranding, safeLogo, useMe, useSession } from "../session";
import type { Branding, Structure } from "../types";
import { Actions, Check, Empty, Labelled, Load, Modal, PersonPicker, Status, formValues, useAction, useFeedback, Wide } from "../ui";
import { useUsers } from "./Access";
import { zones } from "./Profile";
import { useStructure } from "./Upload";

interface Text { subject?: string | null; body?: string | null }
interface OrgSettings { name: string; timezone: string; branding: Branding; email_templates: Record<string, Text>; email_defaults: Record<string, { subject: string; body: string }> }
/** Fresh when a form opens. Later answers would replace what somebody is typing. */
const FORM = { staleTime: 0, refetchOnWindowFocus: false, refetchOnReconnect: false };
const useSettings = () => useQuery({ queryKey: ["admin-settings"], queryFn: () => api.get<OrgSettings>("/admin/settings"), ...FORM });
const readImage = (f: File) => new Promise<string>((ok, bad) => { const r = new FileReader(); r.onload = () => ok(String(r.result)); r.onerror = () => bad(new UserError("The image could not be read.")); r.readAsDataURL(f); });

// ------------------------------------------------------------------ settings and branding

export function Settings() {
  const got = useSettings();
  return <Load from={got}>{(s) => <SettingsForm key={got.dataUpdatedAt} s={s} />}</Load>;
}

function SettingsForm({ s }: { s: OrgSettings }) {
  const { me, reload } = useSession();
  const brand = useRef(me!.organization.branding);
  brand.current = me!.organization.branding;
  useEffect(() => () => applyBranding(brand.current), []); // end the preview of a colour that was not saved
  const client = useQueryClient();
  const [logo, setLogo] = useState(s.branding.logo_url ?? "");
  const [accent, setAccent] = useState(s.branding.accent ?? "");
  const [broken, setBroken] = useState(false);
  const [busy, run] = useAction();
  const shown = safeLogo(logo);
  const recolour = (a: string) => { setAccent(a); applyBranding({ ...s.branding, accent: a || null }); };
  return (
    <form onSubmit={(e) => { const v = formValues(e); void run(async () => {
      await api.patch("/admin/settings", { name: v.name, timezone: v.timezone, branding: { display_name: v.display_name || null, logo_url: logo.trim() || null, accent: accent || null, email_footer: v.email_footer || null } });
      await client.invalidateQueries({ queryKey: ["admin-settings"] });
      await reload();
    }, "Settings saved."); }}>
      <div className="card"><header><h2>Organization</h2></header><div className="form-grid"><Labelled label="Organization name" hint="Used on certificates of completion"><input name="name" required maxLength={200} defaultValue={s.name} /></Labelled><Labelled label="Time zone" hint="For deadlines, schedules and everybody without their own"><select name="timezone" defaultValue={s.timezone}>{zones().map((z) => <option key={z}>{z}</option>)}</select></Labelled></div></div>
      <div className="card"><header><h2>Branding</h2></header>
        <div className="form-grid">
          <Labelled label="Display name" hint="Replaces “Signet” in the header, emails and browser title"><input name="display_name" maxLength={80} defaultValue={s.branding.display_name ?? ""} /></Labelled>
          <div className="field"><label className="label" htmlFor="accent">Accent color</label><div className="row"><input id="accent" type="color" value={accent || "#1d4ed8"} onChange={(e) => recolour(e.target.value)} /><code>{accent || "Default"}</code>{accent && <button type="button" className="btn btn-sm quiet" onClick={() => recolour("")}>Use default</button>}</div></div>
          <Labelled label="Logo address" hint="An https address, or upload an image below"><input value={logo.startsWith("data:") ? "" : logo} placeholder={logo.startsWith("data:") ? "Uploaded image" : "https://…"} onChange={(e) => { setBroken(false); setLogo(e.target.value); }} /></Labelled>
          <Labelled label="Upload a logo"><input type="file" accept="image/png,image/jpeg,image/gif,image/webp,image/svg+xml" onChange={(e) => { const f = e.target.files?.[0]; if (f) void run(async () => { if (f.size > 500_000) throw new UserError("Choose an image smaller than 500 KB."); setBroken(false); setLogo(await readImage(f)); }); }} /></Labelled>
        </div>
        <dl className="facts field-key"><dt>File types</dt><dd>PNG, JPEG, GIF, WebP or SVG</dd><dt>Size</dt><dd>Up to 500 KB</dd><dt>Shape</dt><dd>A wide logo on a transparent background works best</dd></dl>
        {logo && <div className="row">{shown && !broken ? <span className="mark"><img src={shown} alt="Logo preview" onError={() => setBroken(true)} /></span> : <p className="notice warn">This logo cannot be shown. The default mark is used instead.</p>}<button type="button" className="btn btn-sm" onClick={() => setLogo("")}>Remove logo</button></div>}
        <Labelled label="Footer of emails"><textarea name="email_footer" rows={2} maxLength={500} defaultValue={s.branding.email_footer ?? ""} /></Labelled></div>
      <Actions><button className="btn primary" disabled={busy}>Save settings</button></Actions>
    </form>
  );
}

export function Emails() {
  const got = useSettings();
  const client = useQueryClient();
  const [open, setOpen] = useState<string | null>(null);
  const [busy, run] = useAction();
  const save = (all: Record<string, Text>) => run(async () => { await api.patch("/admin/settings", { email_templates: all }); await client.invalidateQueries({ queryKey: ["admin-settings"] }); setOpen(null); }, "Email text saved.");
  return <Load from={got}>{(s) => <>
    <p className="muted">Words in braces, such as <code>{"{title}"}</code>, are filled in when the email is sent.</p>
    <div className="card flush"><ul className="list">{Object.entries(s.email_defaults).map(([k, d]) => <li key={k}><span className="grow"><strong>{words(k)}</strong><span className="muted small">{s.email_templates[k]?.subject || d.subject}</span></span>{s.email_templates[k] && <span className="badge info">Changed</span>}<button className="btn btn-sm" onClick={() => setOpen(k)}>Edit</button></li>)}</ul></div>
    {open && <Modal title={words(open)} onClose={() => setOpen(null)}><form onSubmit={(e) => { const v = formValues(e); void save({ ...s.email_templates, [open]: { subject: v.subject, body: v.body } }); }}>
      <Labelled label="Subject"><input name="subject" required maxLength={200} defaultValue={s.email_templates[open]?.subject ?? s.email_defaults[open]!.subject} /></Labelled><Labelled label="Text"><textarea name="body" required rows={8} maxLength={4000} defaultValue={s.email_templates[open]?.body ?? s.email_defaults[open]!.body} /></Labelled>
      <Actions><button type="button" className="btn" disabled={busy} onClick={() => { const { [open]: _, ...rest } = s.email_templates; void save(rest); }}>Use the default</button><button className="btn primary" disabled={busy}>Save</button></Actions></form></Modal>}
  </>}</Load>;
}

// ------------------------------------------------------------------ signing rules

interface Rules { external_signing: boolean; public_verification: boolean; template_four_eyes: boolean; allow_bulk_send: boolean; require_mfa: boolean; certificate_email_must_match: boolean; link_days: number; reminders: Record<string, number | null> }
export function Policy() {
  const got = useQuery({ queryKey: ["admin-policy"], queryFn: () => api.get<Rules>("/admin/policy"), ...FORM });
  const client = useQueryClient();
  const [busy, run] = useAction();
  const num = (x?: string | null) => (x ? Number(x) : null);
  const SWITCHES: [keyof Rules, string, string][] = [["require_mfa", "Two-step sign-in for everyone with a password", "People without it have to set it up before they can continue. Single sign-on is not affected: require the second factor at your identity provider"], ["external_signing", "People outside the organization can sign", "Classifications can restrict this further"], ["public_verification", "Public verification page", "Anybody with a code can check a completed document. Contents and names are never shown."], ["template_four_eyes", "Somebody else approves templates", "The author of a template cannot publish it"], ["allow_bulk_send", "Bulk sending", "People with the permission can send a template to many recipients"], ["certificate_email_must_match", "Certificates must belong to the invited person", "A certificate that names another email address is refused. Without an address in the certificate, the evidence says so."]];
  return <Load from={got}>{(p) => <form key={got.dataUpdatedAt} onSubmit={(e) => { const v = formValues(e); void run(async () => {
    await api.patch("/admin/policy", { ...Object.fromEntries(SWITCHES.map(([k]) => [k, v[k] === "on"])), link_days: Number(v.link_days), reminders: { every_days: num(v.every_days), before_days: num(v.before_days), escalate_after_days: num(v.escalate_after_days) } });
    await client.invalidateQueries({ queryKey: ["admin-policy"] });
  }, "Rules saved."); }}>
    <div className="card"><header><h2>What is allowed</h2></header>{SWITCHES.map(([k, label, hint]) => <label key={k} className="check"><input type="checkbox" name={k} defaultChecked={Boolean(p[k])} /><span>{label}<span className="hint">{hint}</span></span></label>)}<Labelled label="Signing links work for … days"><input name="link_days" type="number" min={1} max={90} required defaultValue={p.link_days} /></Labelled></div>
    <div className="card"><header><h2>Reminders</h2></header><p className="muted small">Used when a workflow or document has no own schedule. Leave a value empty to turn it off.</p><div className="form-grid"><Labelled label="Remind every … days"><input name="every_days" type="number" min={1} max={365} defaultValue={p.reminders.every_days ?? ""} /></Labelled><Labelled label="Remind … days before the deadline"><input name="before_days" type="number" min={0} max={365} defaultValue={p.reminders.before_days ?? ""} /></Labelled><Labelled label="Escalate … days after the deadline"><input name="escalate_after_days" type="number" min={0} max={365} defaultValue={p.reminders.escalate_after_days ?? ""} /></Labelled></div></div>
    <p className="muted">The consent text is under Compliance, Legal and privacy.</p>
    <Actions><button className="btn primary" disabled={busy}>Save rules</button></Actions></form>}</Load>;
}

// ------------------------------------------------------------------ holidays

export function Holidays() {
  const got = useQuery({ queryKey: ["holidays"], queryFn: () => api.get<{ id: string; day: string; name: string }[]>("/admin/holidays") });
  const client = useQueryClient();
  const [busy, run] = useAction();
  const refresh = () => client.invalidateQueries({ queryKey: ["holidays"] });
  return <><p className="muted">Deadlines in business days skip weekends and these days.</p>
    <form className="card row" onSubmit={(e) => { const form = e.currentTarget, v = formValues(e); void run(async () => { await api.post("/admin/holidays", v); await refresh(); form.reset(); }, "Holiday added."); }}><Labelled label="Day"><input type="date" name="day" required /></Labelled><Labelled label="Name"><input name="name" required maxLength={120} /></Labelled><button className="btn primary" disabled={busy}>Add</button></form>
    <div className="card flush"><Load from={got}>{(l) => l.length === 0 ? <Empty title="No holidays yet" /> : <ul className="list">{l.map((h) => <li key={h.id}><span className="grow"><strong>{h.name}</strong><span className="muted small">{date(h.day)}</span></span><button className="btn btn-sm" disabled={busy} aria-label={`Remove ${h.name}`} onClick={() => void run(async () => { await api.del(`/admin/holidays/${h.id}`); await refresh(); })}>Remove</button></li>)}</ul>}</Load></div></>;
}

// ------------------------------------------------------------------ departments, business units, groups

type Kind = "departments" | "business-units" | "groups";
const ONE: Record<Kind, string> = { departments: "department", "business-units": "business unit", groups: "group" };
type Item = { id: string; name: string; business_unit_id?: string | null; head_user_id?: string | null; external_id?: string | null; role_id?: string | null; member_ids?: string[] };

export function StructurePage() {
  const got = useStructure();
  const client = useQueryClient();
  const { ask } = useFeedback();
  const [edit, setEdit] = useState<{ kind: Kind; item: Item | null } | null>(null);
  const [busy, run] = useAction();
  const refresh = () => client.invalidateQueries({ queryKey: ["structure"] });
  const about = (kind: Kind, i: Item, s: Structure) => kind === "departments" ? s.business_units.find((u) => u.id === i.business_unit_id)?.name : kind === "groups" ? `${i.member_ids?.length ?? 0} members${i.role_id ? " · gives a role" : ""}` : `${s.departments.filter((d) => d.business_unit_id === i.id).length} departments`;
  return <Load from={got}>{(s) => <div className="halves">{(["departments", "business-units", "groups"] as Kind[]).map((kind) => { const items: Item[] = kind === "departments" ? s.departments : kind === "groups" ? s.groups : s.business_units; return (
    <div key={kind} className="card"><header><h2>{words(kind.replace("-", "_"))}</h2><button className="btn btn-sm" onClick={() => setEdit({ kind, item: null })}>Add {ONE[kind]}</button></header>
      {items.length === 0 ? <Empty title="None yet" /> : <ul className="list">{items.map((i) => <li key={i.id}><span className="grow"><strong>{i.name}</strong><span className="muted small">{about(kind, i, s)}</span></span><button className="btn btn-sm" aria-label={`Edit ${i.name}`} onClick={() => setEdit({ kind, item: i })}>Edit</button><button className="btn btn-sm" disabled={busy} aria-label={`Delete ${i.name}`} onClick={async () => { if ((await ask({ title: `Delete “${i.name}”?`, text: "People and documents stay, but lose this assignment.", action: "Delete", danger: true })) !== null) void run(async () => { await api.del(`/admin/${kind}/${i.id}`); await refresh(); }, "Deleted."); }}>Delete</button></li>)}</ul>}</div>); })}
    {edit && <StructureForm {...edit} s={s} onClose={() => setEdit(null)} onSaved={async () => { await refresh(); setEdit(null); }} />}</div>}</Load>;
}

function StructureForm({ kind, item, s, onClose, onSaved }: { kind: Kind; item: Item | null; s: Structure; onClose: () => void; onSaved: () => Promise<void> }) {
  const { can } = useSession();
  const users = useUsers();
  const roles = useQuery({ queryKey: ["roles"], queryFn: () => api.get<{ id: string; key: string; name: string }[]>("/admin/roles"), staleTime: 60_000 });
  const [picked, setPicked] = useState<Record<string, string>>({});
  const [head, setHead] = useState(item?.head_user_id ?? null);
  const [members, setMembers] = useState(item?.member_ids ?? []);
  const [busy, run] = useAction();
  const name = (id: string) => picked[id] ?? users.data?.items.find((u) => u.id === id)?.full_name ?? "Person";
  const add = (p: { id: string; name: string }) => setPicked((x) => ({ ...x, [p.id]: p.name }));
  return <Modal title={item ? `Edit ${item.name}` : `Add ${ONE[kind]}`} onClose={onClose}><form onSubmit={(e) => { const v = formValues(e); void run(async () => {
    const body = kind === "departments" ? { name: v.name, business_unit_id: v.business_unit_id || null, head_user_id: head } : kind === "groups" ? { name: v.name, external_id: v.external_id || null, role_id: v.role_id === undefined ? item?.role_id ?? null : v.role_id || null, member_ids: members } : { name: v.name };
    await (item ? api.put(`/admin/${kind}/${item.id}`, body) : api.post(`/admin/${kind}`, body));
    await onSaved();
  }, "Saved."); }}>
    <Labelled label="Name"><input name="name" required maxLength={120} defaultValue={item?.name} /></Labelled>
    {kind === "departments" && <><Labelled label="Business unit"><select name="business_unit_id" defaultValue={item?.business_unit_id ?? ""}><option value="">None</option>{s.business_units.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}</select></Labelled>
      <div className="field"><span className="label">Head of the department</span>{head ? <div className="row"><span className="grow">{name(head)}</span><button type="button" className="btn btn-sm quiet" onClick={() => setHead(null)}>Change</button></div> : <PersonPicker label="Head of the department" onPick={(p) => { add(p); setHead(p.id); }} />}</div></>}
    {kind === "groups" && <><Labelled label="Role for members" hint={can("user.roles") ? undefined : "You need the permission to assign roles to change this."}><select name={can("user.roles") ? "role_id" : undefined} disabled={!can("user.roles")} key={roles.data ? 1 : 0} defaultValue={item?.role_id ?? ""}><option value="">None</option>{roles.data?.filter((r) => r.key !== "external_recipient").map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}</select></Labelled>
      <Labelled label="Group ID of the identity provider" hint="Membership then follows single sign-on"><input name="external_id" maxLength={200} defaultValue={item?.external_id ?? ""} /></Labelled>
      <div className="field"><span className="label">Members</span><PersonPicker label="Add a member" onPick={(p) => { add(p); setMembers((m) => (m.includes(p.id) ? m : [...m, p.id])); }} /><ul className="list">{members.map((m) => <li key={m}><span className="grow">{name(m)}</span><button type="button" className="btn btn-sm quiet" aria-label={`Remove ${name(m)}`} onClick={() => setMembers(members.filter((x) => x !== m))}>Remove</button></li>)}</ul></div></>}
    <Actions><button type="button" className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy}>Save</button></Actions></form></Modal>;
}

// ------------------------------------------------------------------ health

interface Finding { name: string; status: "ok" | "warn" | "fail" | "off"; detail: string }
const FOUND: Record<Finding["status"], [string, string]> = { ok: ["active", "Works"], warn: ["returned", "Look at this"], fail: ["rejected", "Problem"], off: ["draft", "Not set up"] };

/** Tries each part for real, so a new installation does not have to be trusted blindly. */
function SelfCheck() {
  const me = useMe();
  const [busy, run] = useAction();
  const [email, setEmail] = useState(true);
  const [found, setFound] = useState<Finding[] | null>(null);
  return (
    <div className="card">
      <header><h2>Check this installation</h2><button className="btn btn-sm primary" disabled={busy} onClick={() => void run(async () => setFound(await api.post<Finding[]>("/admin/health/check", { email })))}>{busy ? "Checking…" : "Check now"}</button></header>
      <p className="muted small">Writes a test file, runs a background job, and contacts the services that are set up. Takes up to a minute.</p>
      <Check label={`Send a test email to ${me.email}`} checked={email} onChange={setEmail} />
      <div role="status">{found && <ul className="list" aria-label="Results">{found.map((f) => <li key={f.name}><span className="grow"><strong>{f.name}</strong><span className="muted small">{f.detail}</span></span><Status value={FOUND[f.status][0]} label={FOUND[f.status][1]} /></li>)}</ul>}</div>
    </div>
  );
}

export function Health() {
  const { can } = useSession();
  const client = useQueryClient();
  const [busy, run] = useAction();
  const [status, setStatus] = useState("dead");
  const health = useQuery({ queryKey: ["health"], queryFn: () => api.get<Record<string, unknown> & { jobs: Record<string, number> }>("/admin/health"), enabled: can("system.health"), refetchInterval: 15_000 });
  const jobs = useQuery({ queryKey: ["jobs", status], queryFn: () => api.get<{ id: string; kind: string; status: string; attempts: number; last_error: string | null; updated_at: string }[]>(`/admin/jobs?status=${status}`), enabled: can("system.jobs"), refetchInterval: 15_000 });
  const OPTIONS: [string, string][] = [["email", "Email delivery"], ["single_sign_on", "Single sign-on"], ["organization_seal", "Organization seal"], ["trusted_timestamps", "Trusted timestamps"], ["malware_scanning", "Malware scanning"]];
  return <>{can("system.health") && <Load from={health}>{(h) => <>
    <div className="stats"><div><strong>{String(h.active_sessions)}</strong><span>Active sessions</span></div><div><strong>{h.jobs.queued ?? 0}</strong><span>Jobs waiting</span></div><div className={`${h.jobs.dead ? "late" : ""}`}><strong>{h.jobs.dead ?? 0}</strong><span>Jobs failed</span></div><div><strong>{String(h.queue_delay_seconds)} s</strong><span>Queue delay</span></div></div>
    {Number(h.queue_delay_seconds) > 300 && <p className="notice warn">Jobs are waiting for more than five minutes. Check that the worker is running.</p>}
    <SelfCheck />
    <div className="card"><header><h2>Set up on the server</h2></header><ul className="list"><li><span className="grow">Storage</span><code>{String(h.storage)}</code></li>{OPTIONS.map(([k, n]) => <li key={k}><span className="grow">{n}</span><Status value={h[k] ? "active" : "draft"} label={h[k] ? "Set up" : "Not set up"} /></li>)}</ul></div></>}</Load>}
    {can("system.jobs") && <div className="card flush"><header><h2>Background jobs</h2><select aria-label="Job status" value={status} onChange={(e) => setStatus(e.target.value)}><option value="dead">Failed</option><option value="queued">Waiting</option><option value="running">Running</option><option value="done">Done</option></select></header><Load from={jobs}>{(l) => l.length === 0 ? <Empty title="No jobs here" /> : <Wide><table><thead><tr><th>Job</th><th>Changed</th><th className="num">Attempts</th><th>Last error</th><th><span className="sr-only">Actions</span></th></tr></thead><tbody>{l.map((j) => <tr key={j.id}><td>{words(j.kind)}</td><td className="nowrap">{dateTime(j.updated_at)}</td><td className="num">{j.attempts}</td><td>{j.last_error}</td><td className="num">{j.status === "dead" && <button className="btn btn-sm" disabled={busy} onClick={() => void run(async () => { await api.post(`/admin/jobs/${j.id}/retry`); await client.invalidateQueries({ queryKey: ["jobs"] }); }, "The job runs again.")}>Retry</button>}</td></tr>)}</tbody></table></Wide>}</Load></div>}</>;
}
