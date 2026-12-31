import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query";
import { Funnel } from "lucide-react";
import { useState } from "react";
import { api, download, query } from "../api";
import { date, dateTime, words } from "../format";
import { useSession } from "../session";
import type { Structure } from "../types";
import { Actions, Check, Empty, Labelled, Load, Modal, Status, formValues, useAction, useFeedback } from "../ui";
import type { User } from "./Access";
import { useStructure } from "./Upload";

interface Event { id: string; seq: number; occurred_at: string; actor_type: string; actor_label: string; action: string; target_type: string | null; target_id: string | null; ip: string | null; auth_context: unknown; correlation_id: string | null; data: Record<string, unknown>; hash: string; prev_hash: string }
const midnight = (day: string | undefined, plus = 0) => { if (!day) return undefined; const d = new Date(`${day}T00:00:00`); d.setDate(d.getDate() + plus); return d.toISOString(); };

export function Audit() {
  const { can } = useSession();
  const [filter, setFilter] = useState<Record<string, string>>({});
  const [open, setOpen] = useState(false);
  const [shown, setShown] = useState<Event | null>(null);
  const [check, setCheck] = useState<{ ok: boolean; checked: number; broken_at?: number; reason?: string } | null>(null);
  const [busy, run] = useAction();
  const range = { start: midnight(filter.start), end: midnight(filter.end, 1) };
  const got = useInfiniteQuery({ queryKey: ["audit", filter], initialPageParam: null as number | null, queryFn: ({ pageParam }) => api.get<{ items: Event[]; next: number | null }>(`/admin/audit${query({ action: filter.action, who: filter.who, target_id: filter.target_id, ...range, before: pageParam })}`), getNextPageParam: (p) => p.next });
  const rows = got.data?.pages.flatMap((p) => p.items);
  return <>
    <p className="muted">Nobody can change or remove entries here. Each entry contains the hash of the one before it.</p>
    <div className="row toolbar"><button className={`btn btn-sm filter-btn ${open ? "active" : ""}`} aria-expanded={open} onClick={() => setOpen(!open)}><Funnel size={16} aria-hidden />Filters</button>
      {can("compliance.audit_export") && <><button className="btn btn-sm" disabled={busy} onClick={() => void run(async () => setCheck(await api.get("/admin/audit/verify")))}>Check integrity</button><button className="btn btn-sm" disabled={busy} onClick={() => void run(() => download(`/admin/audit/export${query(range)}`))}>Export</button></>}</div>
    <form className={`card filters form-grid ${open ? "open" : ""}`} onSubmit={(e) => setFilter(Object.fromEntries(Object.entries(formValues(e)).filter(([, v]) => v)) as Record<string, string>)}>
      <Labelled label="Event starts with" hint="For example document. or auth."><input name="action" /></Labelled><Labelled label="Who"><input name="who" /></Labelled><Labelled label="ID of the item"><input name="target_id" /></Labelled><Labelled label="From"><input type="date" name="start" /></Labelled><Labelled label="Until"><input type="date" name="end" /></Labelled><Actions><button type="reset" className="btn" onClick={() => setFilter({})}>Clear</button><button className="btn primary">Apply</button></Actions></form>
    {can("compliance.audit_export") && <p className="muted small">The export contains every entry between the chosen dates. The other filters do not apply to it.</p>}
    {check && <p role="status" className={`notice ${check.ok ? "good" : "bad"}`}>{check.ok ? `All ${check.checked} entries are complete and unchanged.` : `The log is damaged at entry ${check.broken_at}: an entry is ${check.reason}. Contact your security team and keep a copy of the database.`}</p>}
    <div className="card flush"><Load from={{ data: rows, error: got.error, refetch: got.refetch }}>{(l) => l.length === 0 ? <Empty title="No entries match" /> : <div className="table-wrap"><table><thead><tr><th>When</th><th>Event</th><th>Who</th><th>Address</th><th><span className="sr-only">Details</span></th></tr></thead><tbody>{l.map((e) => <tr key={e.id}><td className="nowrap">{dateTime(e.occurred_at)}</td><td>{words(e.action.replaceAll(".", ": "))}</td><td>{e.actor_label}</td><td className="nowrap">{e.ip}</td><td className="num"><button className="btn btn-sm" onClick={() => setShown(e)}>Details</button></td></tr>)}</tbody></table></div>}</Load></div>
    {got.hasNextPage && <Actions><button className="btn" disabled={got.isFetchingNextPage} onClick={() => void got.fetchNextPage()}>Show older entries</button></Actions>}
    {shown && <Modal title={`Entry ${shown.seq}`} wide onClose={() => setShown(null)}><dl className="facts"><dt>Event</dt><dd><code>{shown.action}</code></dd><dt>When (UTC)</dt><dd>{shown.occurred_at}</dd><dt>Who</dt><dd>{shown.actor_label} ({words(shown.actor_type)})</dd><dt>Item</dt><dd>{shown.target_type} <code>{shown.target_id}</code></dd><dt>Address</dt><dd>{shown.ip}</dd><dt>Request</dt><dd><code>{shown.correlation_id}</code></dd><dt>Hash</dt><dd><code>{shown.hash}</code></dd></dl><h3>Data</h3><pre className="code">{JSON.stringify({ sign_in: shown.auth_context, ...shown.data }, null, 2)}</pre></Modal>}
  </>;
}

// ------------------------------------------------------------------ classifications

type Class = Structure["classifications"][number];
const RULES: [string, string, string][] = [["allow_external", "People outside the organization can take part", ""], ["allow_link_auth", "A signing link alone is enough", "Otherwise an identity check is required"], ["restrict_to_participants", "Only participants can open the document", "Department access does not apply"], ["block_download", "Downloads are blocked", "The document can still be read on screen, so this does not stop photos or copying"], ["block_export", "Never exported automatically", "Finished documents are not copied to SharePoint"]];
export function Classifications() {
  const got = useStructure();
  const client = useQueryClient();
  const [open, setOpen] = useState<Class | null>(null);
  const [on, setOn] = useState(false);
  const [busy, run] = useAction();
  const edit = (c: Class) => { setOn(c.enabled); setOpen(c); };
  return <Load from={got}>{(s) => <><div className="card flush"><ul className="list">{s.classifications.map((c) => <li key={c.id}><span className="grow"><strong>{c.name}</strong><span className="muted small">{RULES.filter(([k]) => c.policy[k]).map(([, n]) => n).join(" · ") || "Internal people only, with an identity check"}</span></span><Status value={c.enabled ? "active" : "draft"} label={c.enabled ? "In use" : "Off"} /><button className="btn btn-sm" aria-label={`Edit ${c.name}`} onClick={() => edit(c)}>Edit</button></li>)}</ul></div>
    {open && <Modal title={`Classification “${open.name}”`} onClose={() => setOpen(null)}><form onSubmit={(e) => { const form = new FormData(e.currentTarget), v = formValues(e); void run(async () => { await api.put(`/admin/classifications/${open.id}`, { name: v.name, enabled: on, ...Object.fromEntries(RULES.map(([k]) => [k, v[k] === "on"])), allowed_departments: form.getAll("dept"), confirm_cui_authorized: v.confirm === "on" }); await client.invalidateQueries({ queryKey: ["structure"] }); setOpen(null); }, "Classification saved."); }}>
      <Labelled label="Name"><input name="name" required maxLength={60} defaultValue={open.name} /></Labelled><Check label="Can be chosen for documents" checked={on} onChange={setOn} />
      {open.key === "cui" && on && !open.enabled && <div className="notice warn"><label className="check"><input type="checkbox" name="confirm" required /><span>I confirm that this environment is authorized to process CUI.<span className="hint">Signet cannot check this, and is not approved for CUI by itself. Your confirmation is recorded.</span></span></label></div>}
      {RULES.map(([k, n, h]) => <label key={k} className="check"><input type="checkbox" name={k} defaultChecked={Boolean(open.policy[k])} /><span>{n}{h && <span className="hint">{h}</span>}</span></label>)}
      {s.departments.length > 0 && <fieldset className="condition"><legend className="label">Limit to departments</legend><p className="muted small">Without a choice, every department can use it.</p>{s.departments.map((d) => <label key={d.id} className="check"><input type="checkbox" name="dept" value={d.id} defaultChecked={((open.policy.allowed_departments as string[]) ?? []).includes(d.id)} /><span>{d.name}</span></label>)}</fieldset>}
      <Actions><button type="button" className="btn" onClick={() => setOpen(null)}>Cancel</button><button className="btn primary" disabled={busy}>Save</button></Actions></form></Modal>}</>}</Load>;
}

// ------------------------------------------------------------------ retention, holds, disposition

interface Keep { id: string; name: string; description: string | null; retain_days: number; is_default: boolean }
export function Retention() {
  const got = useQuery({ queryKey: ["retention"], queryFn: () => api.get<Keep[]>("/admin/retention-policies") });
  const client = useQueryClient();
  const [open, setOpen] = useState<Keep | "new" | null>(null);
  const [busy, run] = useAction();
  const old = open === "new" ? null : open;
  return <><div className="row toolbar"><p className="muted grow">The time starts when a document is completed. A change applies to documents that are completed later.</p><button className="btn primary" onClick={() => setOpen("new")}>Add policy</button></div>
    <div className="card flush"><Load from={got}>{(l) => l.length === 0 ? <Empty title="No retention policies">Without a policy, documents are kept until somebody removes them.</Empty> : <ul className="list">{l.map((r) => <li key={r.id}><span className="grow"><strong>{r.name}</strong><span className="muted small">{r.retain_days} days{r.description && ` · ${r.description}`}</span></span>{r.is_default && <span className="badge info">Default</span>}<button className="btn btn-sm" aria-label={`Edit ${r.name}`} onClick={() => setOpen(r)}>Edit</button></li>)}</ul>}</Load></div>
    {open && <Modal title={old ? `Edit ${old.name}` : "Add retention policy"} onClose={() => setOpen(null)}><form onSubmit={(e) => { const v = formValues(e); void run(async () => { const body = { name: v.name, description: v.description || null, retain_days: Number(v.retain_days), is_default: v.is_default === "on" }; await (old ? api.put(`/admin/retention-policies/${old.id}`, body) : api.post("/admin/retention-policies", body)); await client.invalidateQueries({ queryKey: ["retention"] }); setOpen(null); }, "Policy saved."); }}>
      <Labelled label="Name"><input name="name" required maxLength={120} defaultValue={old?.name} /></Labelled><Labelled label="Description"><textarea name="description" rows={2} maxLength={1000} defaultValue={old?.description ?? ""} /></Labelled><Labelled label="Keep for … days" hint="7 years are 2,557 days"><input name="retain_days" type="number" min={1} max={36500} required defaultValue={old?.retain_days} /></Labelled><label className="check"><input type="checkbox" name="is_default" defaultChecked={old?.is_default} /><span>Use for new documents</span></label>
      <Actions><button type="button" className="btn" onClick={() => setOpen(null)}>Cancel</button><button className="btn primary" disabled={busy}>Save</button></Actions></form></Modal>}</>;
}

export function Holds() {
  const got = useQuery({ queryKey: ["holds"], queryFn: () => api.get<{ id: string; document_id: string; title: string; reason: string; created_at: string; released_at: string | null }[]>("/admin/holds") });
  const client = useQueryClient();
  const { ask } = useFeedback();
  const [adding, setAdding] = useState(false);
  const [busy, run] = useAction();
  const refresh = () => client.invalidateQueries({ queryKey: ["holds"] });
  return <><div className="row toolbar"><p className="muted grow">A document on hold cannot be destroyed, also when its retention has ended.</p><button className="btn primary" onClick={() => setAdding(true)}>Place a hold</button></div>
    <div className="card flush"><Load from={got}>{(l) => l.length === 0 ? <Empty title="No legal holds" /> : <div className="table-wrap"><table><thead><tr><th>Document</th><th>Reason</th><th>Since</th><th>State</th><th><span className="sr-only">Actions</span></th></tr></thead><tbody>{l.map((h) => <tr key={h.id}><td>{h.title}<span className="hint"><code>{h.document_id}</code></span></td><td>{h.reason}</td><td className="nowrap">{dateTime(h.created_at)}</td><td className="nowrap">{h.released_at ? `Released ${date(h.released_at)}` : <Status value="overdue" label="On hold" />}</td><td className="num">{!h.released_at && <button className="btn btn-sm" disabled={busy} onClick={async () => { if ((await ask({ title: "Release this hold?", text: `“${h.title}” can be destroyed once its retention has ended.`, action: "Release", danger: true })) !== null) void run(async () => { await api.post(`/admin/holds/${h.id}/release`); await refresh(); }, "Hold released."); }}>Release</button>}</td></tr>)}</tbody></table></div>}</Load></div>
    {adding && <Modal title="Place a legal hold" onClose={() => setAdding(false)}><form onSubmit={(e) => { const v = formValues(e); void run(async () => { await api.post("/admin/holds", { document_id: v.document_id?.trim(), reason: v.reason }); await refresh(); setAdding(false); }, "Hold placed."); }}><Labelled label="Document ID" hint="It is shown in the audit log, on the certificate of completion and in the address of the document"><input name="document_id" required pattern="\s*[0-9a-fA-F\-]{36}\s*" /></Labelled><Labelled label="Reason"><textarea name="reason" required minLength={3} maxLength={2000} rows={3} /></Labelled><Actions><button type="button" className="btn" onClick={() => setAdding(false)}>Cancel</button><button className="btn primary" disabled={busy}>Place hold</button></Actions></form></Modal>}</>;
}

export function Disposition() {
  const got = useQuery({ queryKey: ["disposition"], queryFn: () => api.get<{ id: string; title: string; status: string; retain_until: string; on_hold: boolean }[]>("/admin/disposition") });
  const client = useQueryClient();
  const { ask } = useFeedback();
  const [picked, setPicked] = useState<string[]>([]);
  const [busy, run] = useAction();
  return <><p className="muted">The retention of these documents has ended. Destroying one removes its contents for good. Its history in the audit log stays.</p>
    <div className="card flush"><Load from={got}>{(l) => l.length === 0 ? <Empty title="Nothing is due" /> : <div className="table-wrap"><table><thead><tr><th><span className="sr-only">Select</span></th><th>Document</th><th>Status</th><th>Kept until</th></tr></thead><tbody>{l.map((d) => <tr key={d.id}><td><input type="checkbox" aria-label={`Select ${d.title}`} disabled={d.on_hold} checked={picked.includes(d.id)} onChange={(e) => setPicked(e.target.checked ? [...picked, d.id].slice(0, 100) : picked.filter((x) => x !== d.id))} /></td><td>{d.title}</td><td><Status value={d.status} /> {d.on_hold && <Status value="overdue" label="On hold" />}</td><td className="nowrap">{date(d.retain_until)}</td></tr>)}</tbody></table></div>}</Load></div>
    {picked.length > 0 && <Actions><button className="btn danger" disabled={busy} onClick={async () => { const reason = await ask({ title: `Destroy ${picked.length} ${picked.length === 1 ? "document" : "documents"}?`, text: "This cannot be undone. The contents cannot be recovered, except from older backups until those expire.", action: "Destroy", danger: true, reason: "Reason" }); if (reason !== null) void run(async () => { await api.post("/admin/disposition", { ids: picked, reason }); setPicked([]); await client.invalidateQueries({ queryKey: ["disposition"] }); }, "Documents destroyed."); }}>Destroy {picked.length} selected</button></Actions>}</>;
}

// ------------------------------------------------------------------ access review

export function AccessReview() {
  const got = useQuery({ queryKey: ["access-review"], queryFn: () => api.get<{ last_review: { at: string; by: string; note: string } | null; items: (User & { exceptions: string[] })[] }>("/admin/access-review") });
  const client = useQueryClient();
  const { ask } = useFeedback();
  const [busy, run] = useAction();
  return <Load from={got}>{(r) => <><div className="row toolbar"><p className="muted grow">{r.last_review ? `Last review: ${dateTime(r.last_review.at)} by ${r.last_review.by}. ${r.last_review.note}` : "Access has not been reviewed yet."}</p><button className="btn primary" disabled={busy} onClick={async () => { const note = await ask({ title: "Record this review?", text: "Confirm that you checked who has access. Your note is kept in the audit log.", action: "Record review", reason: "Note" }); if (note !== null) void run(async () => { await api.post("/admin/access-review", { note }); await client.invalidateQueries({ queryKey: ["access-review"] }); }, "Review recorded."); }}>Record review</button></div>
    <div className="card flush"><div className="table-wrap"><table><thead><tr><th>Person</th><th>Department</th><th>Roles</th><th>Own permissions</th><th>Last sign-in</th></tr></thead><tbody>{r.items.map((u) => <tr key={u.id}><td>{u.full_name}<span className="hint">{u.email}{u.kind !== "person" && ` · ${words(u.kind)}`}</span></td><td>{u.department}</td><td>{u.roles.map((x) => x.name).join(", ")}</td><td>{u.exceptions.map((x) => <code key={x} className="block">{x}</code>)}</td><td className="nowrap">{u.last_login_at ? date(u.last_login_at) : "Never"}</td></tr>)}</tbody></table></div></div></>}</Load>;
}
