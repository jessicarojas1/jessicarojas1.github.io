import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Fragment, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, download } from "../api";
import { TYPES } from "../fields";
import { date, dateTime, localZone, words } from "../format";
import { useMe, useSession } from "../session";
import { useLegalSend } from "../legal";
import type { Doc, Role, Template } from "../types";
import { Actions, Empty, Labelled, Load, Modal, Page, PersonPicker, Status, Tabs, formValues, useAction, useFeedback, Wide } from "../ui";
import { Viewer } from "../Viewer";
import { AUTH } from "./Document";
import { useStructure } from "./Upload";

const useTemplates = () => useQuery({ queryKey: ["templates"], queryFn: () => api.get<Template[]>("/templates") });

export function Templates() {
  const { can } = useSession();
  const [tab, setTab] = useState("templates");
  const list = useTemplates();
  const client = useQueryClient();
  const [busy, run] = useAction();
  const [text, setText] = useState(""), [category, setCategory] = useState("");
  const tabs: [string, string][] = [["templates", "Templates"], ...(can("document.bulk_send") ? [["batches", "Bulk sending"] as [string, string]] : []), ...(can("document.send") ? [["recurring", "Recurring"] as [string, string]] : [])];
  return (
    <Page title="Templates" intro="Reusable documents with fields, roles and settings." actions={can("template.manage") && can("template.publish") && tab === "templates" && <button className="btn" disabled={busy} onClick={() => void run(async () => { await api.post("/templates/samples"); await client.invalidateQueries({ queryKey: ["templates"] }); }, "Sample templates added.")}>Add samples</button>}>
      <Tabs label="Section" value={tab} onChange={setTab} items={tabs} />
      {tab === "templates" && <Load from={list}>{(items) => {
        const found = items.filter((t) => (!category || t.category === category) && `${t.name} ${t.description}`.toLowerCase().includes(text.toLowerCase()));
        return items.length === 0 ? <div className="card"><Empty title="No templates yet">Prepare a document, then choose “Save as template” in its last step.</Empty></div> : <>
          <div className="row toolbar"><input type="search" aria-label="Search templates" placeholder="Search templates" value={text} onChange={(e) => setText(e.target.value)} /><select aria-label="Category" value={category} onChange={(e) => setCategory(e.target.value)}><option value="">All categories</option>{[...new Set(items.map((t) => t.category).filter(Boolean))].map((c) => <option key={c}>{c}</option>)}</select></div>
          <div className="card flush"><Wide><table><thead><tr><th>Name</th><th>Category</th><th>State</th><th>Changed</th><th><span className="sr-only">Actions</span></th></tr></thead><tbody>
            {found.map((t) => <tr key={t.id}><td><Link className="title-link" to={`/templates/${t.id}`}>{t.name}</Link>{t.description && <span className="hint">{t.description}</span>}</td><td>{t.category}</td>
              <td className="nowrap">{t.published ? <Status value={t.active ? "published" : "retired"} label={t.active ? "Ready to use" : "Turned off"} /> : <Status value={t.latest?.status ?? "draft"} label={t.latest?.status === "submitted" ? "Waiting for approval" : "Draft"} />}{t.published && t.latest && t.latest.number !== t.published.number && <> <Status value="returned" label={t.latest.status === "submitted" ? "Change waiting for approval" : "Draft change"} /></>}</td><td className="nowrap">{date(t.updated_at)}</td>
              <td className="num">{t.published && t.active && can("document.create") && <Link className="btn btn-sm" to={`/templates/${t.id}?use`}>Use</Link>}</td></tr>)}
            {found.length === 0 && <tr><td colSpan={5} className="empty-row"><Empty title="No template matches" /></td></tr>}
          </tbody></table></Wide></div></>;
      }}</Load>}
      {tab === "batches" && <Batches templates={list.data ?? []} />}
      {tab === "recurring" && <Recurring templates={list.data ?? []} />}
    </Page>
  );
}

export function TemplatePage() {
  const { id = "" } = useParams();
  const { can } = useSession();
  const me = useMe();
  const { ask } = useFeedback();
  const client = useQueryClient();
  const structure = useStructure();
  const go = useNavigate();
  const [busy, run] = useAction();
  const [dialog, setDialog] = useState<"use" | "settings" | null>(window.location.search === "?use" ? "use" : null);
  const got = useQuery({ queryKey: ["templates", id], queryFn: () => api.get<Template>(`/templates/${id}`) });
  const refresh = () => client.invalidateQueries({ queryKey: ["templates"] });
  const t = got.data;
  if (!t) return <Page title="Template" crumbs={[["Templates", "/templates"]]}><Load from={got}>{() => null}</Load></Page>;
  const shown = t.published ?? t.versions?.at(-1);
  const act = (path: string, done: string) => run(async () => { await api.post(`/templates/${id}/${path}`); await refresh(); }, done);
  return (
    <Page title={t.name} crumbs={[["Templates", "/templates"]]} intro={t.description} actions={<>
      {can("template.manage") && <><button className="btn" onClick={() => setDialog("settings")}>Settings</button><button className="btn" disabled={busy} onClick={() => void run(async () => { const d = await api.post<Doc>(`/templates/${id}/edit`); go(`/documents/${d.id}/prepare?template=${id}`); })}>Edit</button></>}
      {can("template.manage") && t.latest?.status === "draft" && <button className="btn" disabled={busy} onClick={() => void act("submit", "Submitted for approval.")}>Submit for approval</button>}
      {can("template.publish") && t.latest?.status === "submitted" && <button className="btn primary" disabled={busy} onClick={async () => { if ((await ask({ title: `Approve version ${t.latest!.number}?`, text: "Everybody who can use this template gets the new version.", action: "Approve" })) !== null) void act("publish", "Template published."); }}>Approve and publish</button>}
      {t.published && t.active && can("document.create") && <button className="btn primary" onClick={() => setDialog("use")}>Use template</button>}</>}>
      {t.latest?.status === "submitted" && <p className="notice">Version {t.latest.number} waits for approval.{t.versions?.at(-1)?.submitted_by === me.id && " Your organization can require that somebody else approves it."}</p>}
      <div className="split"><div>{shown && <Viewer path={`/templates/${id}/content`} pages={shown.page_sizes} version={shown.id} />}</div>
        <aside><div className="card"><header><h2>Roles</h2></header>{shown?.roles.length ? <ul className="list">{shown.roles.map((r) => <li key={r.key}><span className="grow"><strong>{r.label}</strong><span className="muted small">{words(r.action)} · {shown.fields.filter((f) => f.role === r.key).length} fields</span></span></li>)}</ul> : <Empty title="No roles" />}</div>
          <div className="card"><header><h2>Versions</h2></header><ul className="list">{t.versions?.toReversed().map((v) => <li key={v.id}><span className="grow">Version {v.number}</span><Status value={v.status} /></li>)}</ul></div></aside></div>
      {dialog === "use" && t.published && <UseTemplate t={t} onClose={() => setDialog(null)} />}
      {dialog === "settings" && <Modal title="Template settings" onClose={() => setDialog(null)}><form onSubmit={(e) => { const v = formValues(e); void run(async () => { await api.patch(`/templates/${id}`, { ...v, shared: v.shared === "on", active: v.active === "on" }); await refresh(); setDialog(null); }, "Settings saved."); }}>
        <Labelled label="Name"><input name="name" required maxLength={120} defaultValue={t.name} /></Labelled><Labelled label="Description"><textarea name="description" rows={2} maxLength={1000} defaultValue={t.description ?? ""} /></Labelled>
        <div className="form-grid"><Labelled label="Category"><input name="category" maxLength={80} defaultValue={t.category ?? ""} /></Labelled><Labelled label="Department" hint="Limits a shared template to this department"><select name="department_id" defaultValue={t.department_id ?? ""}><option value="">Everybody</option>{structure.data?.departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></Labelled></div>
        <label className="check"><input type="checkbox" name="shared" defaultChecked={t.shared} /><span>Share with colleagues</span></label><label className="check"><input type="checkbox" name="active" defaultChecked={t.active} /><span>Can be used</span></label>
        <Actions><button type="button" className="btn" onClick={() => setDialog(null)}>Cancel</button><button className="btn primary" disabled={busy}>Save</button></Actions></form></Modal>}
    </Page>
  );
}

type Chosen = Record<string, { name: string; email: string; auth_method: string; access_code?: string }>;
function RolePeople({ roles, value, onChange, required, codes = true }: { codes?: boolean; roles: Role[]; value: Chosen; onChange: (c: Chosen) => void; required?: boolean }) {
  const set = (k: string, p: Partial<Chosen[string]>) => onChange({ ...value, [k]: { ...(value[k] ?? { name: "", email: "", auth_method: "email_otp" }), ...p } });
  return <>{roles.map((r) => { const p = value[r.key]; return (
    <fieldset key={r.key} className="condition"><legend className="label">{r.label} ({words(r.action).toLowerCase()})</legend>
      <PersonPicker label={`Colleague for ${r.label}`} placeholder="Find a colleague, or fill in below" onPick={(x) => set(r.key, { name: x.name, email: x.email, auth_method: "account" })} />
      <div className="form-grid"><Labelled label="Name"><input value={p?.name ?? ""} required={required} onChange={(e) => set(r.key, { name: e.target.value })} /></Labelled><Labelled label="Email"><input type="email" value={p?.email ?? ""} required={required} onChange={(e) => set(r.key, { email: e.target.value, ...(p?.auth_method === "account" ? { auth_method: "email_otp" } : {}) })} /></Labelled>
        <Labelled label="Identity check"><select value={p?.auth_method ?? "email_otp"} onChange={(e) => set(r.key, { auth_method: e.target.value })}>{Object.entries(AUTH).filter(([k]) => (codes || k !== "access_code") && (k !== "account" || p?.auth_method === "account")).map(([k, n]) => <option key={k} value={k}>{n}</option>)}</select></Labelled>
        {p?.auth_method === "access_code" && <Labelled label="Access code"><input value={p.access_code ?? ""} required minLength={6} maxLength={64} autoComplete="off" onChange={(e) => set(r.key, { access_code: e.target.value })} /></Labelled>}</div>
    </fieldset>); })}</>;
}
const complete = (c: Chosen) => Object.fromEntries(Object.entries(c).filter(([, p]) => p.name.trim() && p.email.trim()));

function UseTemplate({ t, onClose }: { t: Template; onClose: () => void }) {
  const { can } = useSession();
  const go = useNavigate();
  const client = useQueryClient();
  const [people, setPeople] = useState<Chosen>({});
  const [busy, run] = useAction();
  const fields = t.published!.fields.filter((f) => (TYPES[f.type]?.input && !["attachment", "checkbox", "radio"].includes(f.type)) || f.type === "readonly");
  const key = useMemo(() => [crypto.randomUUID(), crypto.randomUUID()], []);
  const legalSend = useLegalSend();
  return (
    <Modal title={`Use “${t.name}”`} onClose={onClose}><form onSubmit={(e) => {
      const send = (e.nativeEvent as SubmitEvent).submitter?.getAttribute("value") === "send";
      const v = formValues(e);
      void run(async () => {
        const d = await legalSend((confirmed) => api.once<Doc>(`/templates/${t.id}/use`, key[send ? 1 : 0]! + (confirmed ? "-confirmed" : ""), { confirm_legal: confirmed, title: v.title, people: complete(people), values: Object.fromEntries(fields.filter((f) => v[`f:${f.key}`]).map((f) => [f.key, v[`f:${f.key}`]])), send }));
        await client.invalidateQueries();
        go(send ? `/documents/${d.id}` : `/documents/${d.id}/prepare`);
      }, send ? "Document sent." : undefined);
    }}>
      <Labelled label="Title"><input name="title" required maxLength={300} defaultValue={t.name} /></Labelled>
      <RolePeople roles={t.published!.roles} value={people} onChange={setPeople} />
      {fields.length > 0 && <details><summary>Fill fields in advance</summary><div className="form-grid">{fields.map((f) => <Labelled key={f.key} label={f.label || f.key}><input name={`f:${f.key}`} type={f.type.includes("date") ? "date" : "text"} /></Labelled>)}</div></details>}
      <Actions><button className="btn" value="draft" disabled={busy}>Create draft</button>{can("document.send") && <button className="btn primary" value="send" disabled={busy}>Send now</button>}</Actions>
    </form></Modal>
  );
}

/** Turn a prepared draft into a template, or into a new version of one. */
export function SaveTemplate({ doc, into, onClose }: { doc: Doc; into: string | null; onClose: () => void }) {
  const list = useTemplates();
  const me = useMe();
  const client = useQueryClient();
  const go = useNavigate();
  const [target, setTarget] = useState(into ?? "");
  const [labels, setLabels] = useState<Record<string, string>>(() => Object.fromEntries(doc.recipients.map((r, i) => [r.id, r.email.endsWith("@role.example") ? r.name : `Role ${i + 1}`])));
  const [busy, run] = useAction();
  return (
    <Modal title="Save as template" onClose={onClose}><form onSubmit={(e) => { const v = formValues(e); void run(async () => {
      const t = target ? await api.post<Template>(`/templates/${target}/versions`, { document_id: doc.id, labels }) : await api.post<Template>("/templates", { name: v.name, description: v.description, category: v.category, shared: v.shared === "on", document_id: doc.id, labels });
      await client.invalidateQueries({ queryKey: ["templates"] });
      go(`/templates/${t.id}`);
    }, "Template saved as a draft."); }}>
      <Labelled label="Save as"><select value={target} onChange={(e) => setTarget(e.target.value)}><option value="">A new template</option>{list.data?.filter((t) => t.owner_id === me.id || t.shared).map((t) => <option key={t.id} value={t.id}>New version of “{t.name}”</option>)}</select></Labelled>
      {!target && <><Labelled label="Name"><input name="name" required maxLength={120} defaultValue={doc.title} /></Labelled><Labelled label="Description"><textarea name="description" rows={2} maxLength={1000} /></Labelled><Labelled label="Category"><input name="category" maxLength={80} /></Labelled><label className="check"><input type="checkbox" name="shared" defaultChecked /><span>Share with colleagues once it is approved</span></label></>}
      {doc.recipients.length > 0 && <fieldset className="condition"><legend className="label">Names of the roles</legend><p className="muted small">The template keeps roles, not the people on this document.</p>{doc.recipients.map((r) => <Labelled key={r.id} label={r.name}><input required maxLength={80} value={labels[r.id] ?? ""} onChange={(e) => setLabels({ ...labels, [r.id]: e.target.value })} /></Labelled>)}</fieldset>}
      <Actions><button type="button" className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy}>Save template</button></Actions>
    </form></Modal>
  );
}

// ------------------------------------------------------------------ bulk and recurring

interface Batch { id: string; name: string; total: number; created_at: string; completed: number; queued?: number; sent?: number; failed?: number }
interface Problem { row: number; message: string }
function Batches({ templates }: { templates: Template[] }) {
  const list = useQuery({ queryKey: ["batches"], queryFn: () => api.get<Batch[]>("/batches"), refetchInterval: (q) => (q.state.data?.some((b) => b.queued) ? 4000 : false) });
  const [open, setOpen] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  return (
    <div className="card flush"><header><h2>Bulk sending</h2><button className="btn primary" onClick={() => setAdding(true)}>New bulk sending</button></header>
      <Load from={list}>{(items) => items.length === 0 ? <Empty title="Nothing was sent in bulk yet">Send a template to many people with a CSV file. Everybody gets their own document.</Empty> : <Wide><table><thead><tr><th>Name</th><th>Created</th><th className="num">Documents</th><th className="num">Sent</th><th className="num">Completed</th><th className="num">Failed</th></tr></thead><tbody>{items.map((b) => <tr key={b.id}><td><button className="link" onClick={() => setOpen(b.id)}>{b.name}</button></td><td className="nowrap">{dateTime(b.created_at)}</td><td className="num">{b.total}</td><td className="num">{b.sent ?? 0}</td><td className="num">{b.completed}</td><td className={`num ${b.failed ? "late" : ""}`}>{b.failed ?? 0}</td></tr>)}</tbody></table></Wide>}</Load>
      {adding && <NewBatch templates={templates} onClose={() => setAdding(false)} />}{open && <BatchDetail id={open} onClose={() => setOpen(null)} />}
    </div>
  );
}

function NewBatch({ templates, onClose }: { templates: Template[]; onClose: () => void }) {
  const [id, setId] = useState("");
  const [checked, setChecked] = useState<{ total: number; problems: Problem[] } | null>(null);
  const [busy, run] = useAction();
  const client = useQueryClient();
  const columns = useQuery({ queryKey: ["templates", id, "columns"], queryFn: () => api.get<{ name: string; about: string }[]>(`/templates/${id}/bulk-columns`), enabled: !!id });
  const example = () => { const cell = (s: string) => (/[",\n]/.test(s) ? `"${s.replaceAll('"', '""')}"` : s); const url = URL.createObjectURL(new Blob([`\uFEFF${columns.data!.map((c) => cell(c.name)).join(",")}\r\n`], { type: "text/csv" })); const a = Object.assign(document.createElement("a"), { href: url, download: "recipients.csv" }); a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000); };
  return (
    <Modal title="New bulk sending" onClose={onClose}><form onChange={(e) => { if ((e.target as HTMLElement).getAttribute("name") !== "name") setChecked(null); }} onSubmit={(e) => {
      e.preventDefault();
      const form = new FormData(e.currentTarget);
      const sending = checked !== null && checked.problems.length === 0;
      form.set("check_only", String(!sending));
      void run(async () => { const r = await api.post<{ id: string | null; total: number; problems: Problem[] }>("/batches", form); if (r.id) { await client.invalidateQueries({ queryKey: ["batches"] }); onClose(); } else setChecked(r); }, sending ? "Sending has started." : undefined);
    }}>
      <Labelled label="Name"><input name="name" required maxLength={120} /></Labelled>
      <Labelled label="Template"><select name="template_id" required value={id} onChange={(e) => setId(e.target.value)}><option value="">Choose a template</option>{templates.filter((t) => t.published && t.active).map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}</select></Labelled>
      <Labelled label="CSV file" hint="UTF-8, one row for each document"><input name="file" type="file" accept=".csv,text/csv" required /></Labelled>
      {columns.data && <details open><summary>Columns of the file</summary><button type="button" className="btn btn-sm" onClick={example}>Download an empty file</button><dl className="facts field-key">{columns.data.map((c) => <Fragment key={c.name}><dt><code>{c.name}</code></dt><dd>{c.about}</dd></Fragment>)}</dl></details>}
      {checked && (checked.problems.length ? <div className="notice bad" role="alert"><ul className="problems">{checked.problems.map((p, i) => <li key={i}>Row {p.row}: {p.message}</li>)}</ul></div> : <p className="notice good" role="status">The file is correct. {checked.total} {checked.total === 1 ? "document" : "documents"} will be sent.</p>)}
      <Actions><button type="button" className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy}>{busy ? "Working…" : checked && !checked.problems.length ? `Send ${checked.total}` : "Check file"}</button></Actions>
    </form></Modal>
  );
}

function BatchDetail({ id, onClose }: { id: string; onClose: () => void }) {
  const [busy, run] = useAction();
  const got = useQuery({ queryKey: ["batches", id], queryFn: () => api.get<{ name: string; rows: { row: number; status: string; error: string | null; document_id: string | null; title: string | null; document_status: string | null }[] }>(`/batches/${id}`) });
  return <Modal title={got.data?.name ?? "Bulk sending"} wide onClose={onClose}><Load from={got}>{(b) => <><Wide tall><table><thead><tr><th className="num">Row</th><th>Document</th><th>Status</th></tr></thead><tbody>{b.rows.map((r) => <tr key={r.row}><td className="num">{r.row}</td><td>{r.document_id ? <Link to={`/documents/${r.document_id}`}>{r.title ?? "Open"}</Link> : r.error}</td><td><Status value={r.document_status ?? r.status} /></td></tr>)}</tbody></table></Wide>
    <Actions><button className="btn" disabled={busy} onClick={() => void run(() => download(`/batches/${id}/export`))}>Download completed documents</button><button className="btn" disabled={busy} onClick={() => void run(() => api.post(`/batches/${id}/remind`), "Reminders are on their way.")}>Remind everybody who is open</button></Actions></>}</Load></Modal>;
}

export const EVERY: [string, string][] = [["0 8 * * 1-5", "Every weekday at 08:00"], ["0 8 * * 1", "Every Monday at 08:00"], ["0 8 1 * *", "On the 1st of each month at 08:00"], ["0 8 1 1,4,7,10 *", "Every quarter"], ["0 8 1 1 *", "Every year on 1 January"]];
export function When() {
  const [own, setOwn] = useState(false);
  return <Labelled label="When" hint={`Time zone: ${localZone()}`}>{own ? <input name="cron" required className="mono" placeholder="0 8 * * 1" aria-label="Cron expression: minute, hour, day, month, weekday" autoFocus /> : <select name="cron" onChange={(e) => { if (e.target.value === "own") setOwn(true); }}>{EVERY.map(([k, n]) => <option key={k} value={k}>{n}</option>)}<option value="own">Own cron expression…</option></select>}{own && <button type="button" className="link small" onClick={() => setOwn(false)}>Back to the list</button>}</Labelled>;
}
export const every = (cron: string) => EVERY.find(([k]) => k === cron)?.[1] ?? cron;

function Recurring({ templates }: { templates: Template[] }) {
  const client = useQueryClient();
  const { ask } = useFeedback();
  const list = useQuery({ queryKey: ["recurrences"], queryFn: () => api.get<{ id: string; name: string; template_id: string; cron: string; timezone: string; active: boolean; next_run_at: string; last_error: string | null }[]>("/recurrences") });
  const [adding, setAdding] = useState(false), [id, setId] = useState(""), [people, setPeople] = useState<Chosen>({});
  const [busy, run] = useAction();
  const refresh = () => client.invalidateQueries({ queryKey: ["recurrences"] });
  const usable = templates.filter((t) => t.published && t.active);
  return (
    <div className="card flush"><header><h2>Recurring documents</h2><button className="btn primary" onClick={() => setAdding(true)}>New schedule</button></header>
      <Load from={list}>{(items) => items.length === 0 ? <Empty title="No schedules">Send the same template again and again, for example a yearly policy acknowledgment.</Empty> : <Wide><table><thead><tr><th>Name</th><th>Template</th><th>When</th><th>Next time</th><th><span className="sr-only">Actions</span></th></tr></thead><tbody>{items.map((r) => <tr key={r.id}><td>{r.name}{r.last_error && <span className="hint late">{r.last_error}</span>}</td><td>{templates.find((t) => t.id === r.template_id)?.name}</td><td>{every(r.cron)}<span className="hint">{r.timezone}</span></td><td className="nowrap">{r.active ? dateTime(r.next_run_at) : "Stopped"}</td><td className="num"><button className="btn btn-sm" onClick={async () => { if ((await ask({ title: `Delete “${r.name}”?`, text: "Documents that were already sent stay.", action: "Delete", danger: true })) !== null) void run(async () => { await api.del(`/recurrences/${r.id}`); await refresh(); }); }}>Delete</button></td></tr>)}</tbody></table></Wide>}</Load>
      {adding && <Modal title="New schedule" onClose={() => setAdding(false)}><form onSubmit={(e) => { const v = formValues(e); void run(async () => { await api.post("/recurrences", { name: v.name, template_id: id, cron: v.cron, timezone: localZone(), people: complete(people) }); await refresh(); setAdding(false); }, "Schedule created."); }}>
        <Labelled label="Name"><input name="name" required maxLength={120} /></Labelled><Labelled label="Template"><select required value={id} onChange={(e) => { setId(e.target.value); setPeople({}); }}><option value="">Choose a template</option>{usable.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}</select></Labelled><When />
        <RolePeople required codes={false} roles={usable.find((t) => t.id === id)?.published?.roles ?? []} value={people} onChange={setPeople} />
        <Actions><button type="button" className="btn" onClick={() => setAdding(false)}>Cancel</button><button className="btn primary" disabled={busy}>Create</button></Actions></form></Modal>}
    </div>
  );
}
