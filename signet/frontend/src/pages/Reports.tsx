import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Funnel } from "lucide-react";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, download, query } from "../api";
import { dateTime, localZone, words } from "../format";
import { useSession } from "../session";
import { Actions, Empty, Labelled, Load, Modal, Page, PersonPicker, formValues, useAction, useFeedback } from "../ui";
import { When, every } from "./Templates";
import { useStructure } from "./Upload";
import { useWorkflows } from "./Workflows";

interface Spec { key: string; name: string; columns: string[] }
type Cell = string | number | null;
const KEYS = ["start", "end", "department_id", "workflow_id", "user_id", "doc_type"];
const CODES = ["Status", "Event", "Action", "Task", "Identity check"];
const show = (c: Cell, column: string) => (typeof c === "string" && CODES.includes(column) ? words(c.replaceAll(".", ": ")) : typeof c === "string" && /^\d{4}-\d\d-\d\dT/.test(c) ? dateTime(c) : c);

export function Reports() {
  const { can } = useSession();
  const [params, setParams] = useSearchParams();
  const catalog = useQuery({ queryKey: ["reports"], queryFn: () => api.get<Spec[]>("/reports"), staleTime: Infinity });
  const structure = useStructure(), workflows = useWorkflows(can("workflow.view"));
  const key = params.get("report") ?? catalog.data?.[0]?.key ?? "";
  const spec = catalog.data?.find((r) => r.key === key);
  const chosen = params.getAll("columns");
  const filters = { ...Object.fromEntries(KEYS.map((k) => [k, params.get(k)])), columns: chosen };
  const [open, setOpen] = useState(KEYS.some((k) => params.has(k)));
  const [who, setWho] = useState<string | null>(null);
  const [planning, setPlanning] = useState(false);
  const [busy, run] = useAction();
  const data = useQuery({ queryKey: ["reports", key, params.toString()], queryFn: () => api.get<{ columns: string[]; rows: Cell[][] }>(`/reports/${key}${query(filters)}`), enabled: !!key });
  const set = (k: string, v: string | null) => { const p = new URLSearchParams(params); if (v) p.set(k, v); else p.delete(k); if (k === "report") p.delete("columns"); setParams(p); };
  const column = (name: string, on: boolean) => { const now = chosen.length ? chosen : spec!.columns; const next = spec!.columns.filter((c) => (c === name ? on : now.includes(c))); const p = new URLSearchParams(params); p.delete("columns"); if (next.length && next.length < spec!.columns.length) next.forEach((c) => p.append("columns", c)); setParams(p); };
  const numeric = data.data?.columns.map((_, i) => data.data!.rows.length > 0 && data.data!.rows.every((r) => r[i] === null || typeof r[i] === "number"));
  // A bar next to the only number of a two-column report makes the sizes easy to compare.
  const bars = data.data?.columns.length === 2 && numeric?.[1] ? Math.max(1, ...data.data.rows.map((r) => Number(r[1]))) : 0;
  return (
    <Page title="Reports" intro="Reports contain only documents that you may see." actions={can("report.export") && <><button className="btn" onClick={() => setPlanning(true)}>Schedule</button>{["csv", "xlsx", "pdf"].map((f) => <button key={f} className="btn" disabled={busy || !key} onClick={() => void run(() => download(`/reports/${key}${query({ ...filters, format: f })}`))}><Download size={16} aria-hidden />{f === "xlsx" ? "Excel" : f.toUpperCase()}</button>)}</>}>
      <div className="row toolbar"><select aria-label="Report" value={key} onChange={(e) => set("report", e.target.value)}>{catalog.data?.map((r) => <option key={r.key} value={r.key}>{r.name}</option>)}</select>
        <button className={`btn btn-sm filter-btn ${open ? "active" : ""}`} aria-expanded={open} onClick={() => setOpen(!open)}><Funnel size={16} aria-hidden />Filters</button></div>
      <div className={`card filters form-grid ${open ? "open" : ""}`}>
        <Labelled label="From"><input type="date" value={params.get("start") ?? ""} onChange={(e) => set("start", e.target.value)} /></Labelled><Labelled label="Until"><input type="date" value={params.get("end") ?? ""} onChange={(e) => set("end", e.target.value)} /></Labelled>
        <Labelled label="Department"><select value={params.get("department_id") ?? ""} onChange={(e) => set("department_id", e.target.value)}><option value="">All</option>{structure.data?.departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></Labelled>
        {workflows.data && <Labelled label="Workflow"><select value={params.get("workflow_id") ?? ""} onChange={(e) => set("workflow_id", e.target.value)}><option value="">All</option>{workflows.data.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}</select></Labelled>}
        <Labelled label="Document type"><input defaultValue={params.get("doc_type") ?? ""} onBlur={(e) => set("doc_type", e.target.value.trim())} /></Labelled>
        <div className="field"><span className="label">Sender</span>{params.get("user_id") ? <div className="row"><span className="grow">{who ?? "One person"}</span><button className="btn btn-sm quiet" onClick={() => set("user_id", null)}>Clear</button></div> : <PersonPicker label="Sender" onPick={(p) => { setWho(p.name); set("user_id", p.id); }} />}</div>
        {spec && <fieldset className="wide plain"><legend className="label">Columns</legend><div className="row">{spec.columns.map((c) => <label key={c} className="check"><input type="checkbox" checked={!chosen.length || chosen.includes(c)} onChange={(e) => column(c, e.target.checked)} /><span>{c}</span></label>)}</div></fieldset>}
      </div>
      <div className="card flush"><Load from={{ data: data.data, error: catalog.error ?? data.error, refetch: catalog.error ? catalog.refetch : data.refetch }}>{(t) => t.rows.length === 0 ? <Empty title="No data for these filters" /> : <div className="table-wrap"><table><thead><tr>{t.columns.map((c, i) => <th key={c} className={numeric?.[i] ? "num" : ""}>{c}</th>)}{bars > 0 && <th aria-hidden />}</tr></thead><tbody>{t.rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j} className={numeric?.[j] ? "num" : ""}>{show(c, t.columns[j]!)}</td>)}{bars > 0 && <td className="bar-cell" aria-hidden><span className="bar" style={{ width: `${(Number(r[1]) / bars) * 100}%` }} /></td>}</tr>)}</tbody></table></div>}</Load></div>
      {can("report.export") && <Schedules names={Object.fromEntries((catalog.data ?? []).map((r) => [r.key, r.name]))} />}
      {planning && spec && <Plan spec={spec} columns={chosen} onClose={() => setPlanning(false)} />}
    </Page>
  );
}

function Plan({ spec, columns, onClose }: { spec: Spec; columns: string[]; onClose: () => void }) {
  const [busy, run] = useAction();
  const client = useQueryClient();
  return <Modal title={`Schedule “${spec.name}”`} onClose={onClose}><form onSubmit={(e) => { const v = formValues(e); void run(async () => { await api.post("/reports/schedules", { name: v.name, report: spec.key, format: v.format, cron: v.cron, timezone: localZone(), filters: { last_days: Number(v.last_days), ...(columns.length ? { columns } : {}) } }); await client.invalidateQueries({ queryKey: ["report-schedules"] }); onClose(); }, "Schedule created."); }}>
    <Labelled label="Name"><input name="name" required maxLength={120} defaultValue={spec.name} /></Labelled><When />
    <div className="form-grid"><Labelled label="Covers the last … days"><input name="last_days" type="number" min={1} max={3650} defaultValue={30} required /></Labelled><Labelled label="Format"><select name="format"><option value="xlsx">Excel</option><option value="csv">CSV</option><option value="pdf">PDF</option></select></Labelled></div>
    <p className="muted small">You get a notification when a file is ready. It always follows your current permissions.</p>
    <Actions><button type="button" className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy}>Create schedule</button></Actions></form></Modal>;
}

function Schedules({ names }: { names: Record<string, string> }) {
  const client = useQueryClient();
  const { ask } = useFeedback();
  const [, run] = useAction();
  const got = useQuery({ queryKey: ["report-schedules"], queryFn: () => api.get<{ schedules: { id: string; name: string; report: string; format: string; cron: string; next_run_at: string }[]; files: { id: string; filename: string; created_at: string }[] }>("/reports/schedules") });
  if (!got.data?.schedules.length && !got.data?.files.length) return null;
  return <div className="halves"><div className="card"><header><h2>Schedules</h2></header><ul className="list">{got.data.schedules.map((s) => <li key={s.id}><span className="grow"><strong>{s.name}</strong><span className="muted small">{names[s.report]} · {every(s.cron)} · next {dateTime(s.next_run_at)}</span></span><button className="btn btn-sm" onClick={async () => { if ((await ask({ title: `Delete “${s.name}”?`, text: "Files that already exist stay.", action: "Delete", danger: true })) !== null) void run(async () => { await api.del(`/reports/schedules/${s.id}`); await client.invalidateQueries({ queryKey: ["report-schedules"] }); }); }}>Delete</button></li>)}</ul></div>
    <div className="card"><header><h2>Finished reports</h2></header>{got.data.files.length ? <ul className="list">{got.data.files.map((f) => <li key={f.id}><span className="grow"><strong>{f.filename}</strong><span className="muted small">{dateTime(f.created_at)}</span></span><button className="btn btn-sm" onClick={() => void run(() => download(`/reports/files/${f.id}`))}>Download</button></li>)}</ul> : <Empty title="No reports yet" />}</div></div>;
}
