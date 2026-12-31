import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, Bookmark, Funnel, Star } from "lucide-react";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, query } from "../api";
import { date, dateTime, words } from "../format";
import type { DocSummary, Paged } from "../types";
import { Empty, Labelled, Load, Modal, Page, Pager, Status, formValues, useAction, useFeedback, Actions } from "../ui";
import { useStructure } from "./Upload";

const RUNNING = ["sent", "viewed", "pending_review", "pending_approval", "pending_signature", "partially_approved", "partially_signed"];
const STATUSES = ["draft", "preparing", "ready_to_send", ...RUNNING, "changes_requested", "returned", "rejected", "declined", "expired", "completed", "recalled", "cancelled", "voided", "archived"];
const TITLES: Record<string, string> = { mine: "My documents", sent: "Sent", drafts: "Drafts", completed: "Completed", all: "All documents", favorites: "Favorites", shared: "From others" };
const KEYS = ["q", "status", "department_id", "doc_type", "created_from", "created_to"];

export function Documents() {
  const [params, setParams] = useSearchParams();
  const [open, setOpen] = useState(KEYS.slice(1).some((k) => params.has(k)));
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [naming, setNaming] = useState(false);
  const structure = useStructure();
  const client = useQueryClient();
  const { ask, ok, fail } = useFeedback();
  const [busy, run] = useAction();
  const view = params.get("view") ?? "all";
  const page = Number(params.get("page") ?? 1);
  const sort = params.get("sort") ?? "updated", order = params.get("order") ?? "desc";
  const set = (changes: Record<string, string | null>) => {
    const next = new URLSearchParams(params);
    if (!("page" in changes)) next.delete("page");
    for (const [k, v] of Object.entries(changes)) if (v) next.set(k, v); else next.delete(k);
    setPicked(new Set());
    setParams(next);
  };
  const status = params.get("status") ?? (view === "sent" || params.get("state") === "running" ? "running" : null);
  const list = useQuery({
    queryKey: ["documents", params.toString()], placeholderData: keepPreviousData,
    queryFn: () => api.get<Paged<DocSummary>>(`/documents${query({
      ...Object.fromEntries(KEYS.map((k) => [k, params.get(k)])),
      view: view === "sent" ? "mine" : view, sort, order, page,
      status: status === "running" ? (view === "sent" && params.get("state") !== "running" && !params.get("status") ? STATUSES.slice(3) : RUNNING) : status,
    })}`),
  });
  const views = useQuery({ queryKey: ["saved-views"], queryFn: () => api.get<{ id: string; name: string; query: Record<string, string> }[]>("/saved-views") });
  const refresh = () => client.invalidateQueries({ queryKey: ["documents"] });

  const bulk = async (label: string, work: (id: string) => Promise<unknown>) => {
    const failed: unknown[] = [];
    await run(async () => {
      for (const id of picked) try { await work(id); } catch (e) { failed.push(e); }
      setPicked(new Set());
      await refresh();
    });
    const done = picked.size - failed.length;
    if (done) ok(`${label}: ${done} of ${picked.size}.`);
    if (failed.length) fail(failed[0]);
  };
  const Head = ({ name, by }: { name: string; by: string }) => (
    <th aria-sort={sort === by ? (order === "asc" ? "ascending" : "descending") : "none"}>
      <button onClick={() => set({ sort: by, order: sort === by && order === "desc" ? "asc" : "desc" })}>{name}{sort === by && (order === "asc" ? <ArrowUp size={14} aria-hidden /> : <ArrowDown size={14} aria-hidden />)}</button>
    </th>
  );
  return (
    <Page title={TITLES[view] ?? "Documents"} actions={
      <>
        {views.data?.length ? (
          <select aria-label="Saved views" value="" onChange={(e) => { const v = views.data.find((x) => x.id === e.target.value); if (v) setParams(new URLSearchParams(v.query)); }}>
            <option value="">Saved views</option>{views.data.map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}
          </select>) : null}
        <button className="btn btn-sm" onClick={() => setNaming(true)}><Bookmark size={16} aria-hidden />Save view</button>
        <button className="btn btn-sm filter-btn" aria-expanded={open} onClick={() => setOpen(!open)}><Funnel size={16} aria-hidden />Filters</button>
      </>}>
      <form className={`card filters form-grid ${open ? "open" : ""}`} key={params.toString()} onSubmit={(e) => set(formValues(e))}>
        <Labelled label="Search"><input name="q" type="search" defaultValue={params.get("q") ?? ""} /></Labelled>
        <Labelled label="Status"><select name="status" defaultValue={params.get("status") ?? ""}><option value="">Any</option><option value="running">In progress</option>{STATUSES.map((s) => <option key={s} value={s}>{words(s)}</option>)}</select></Labelled>
        <Labelled label="Department"><select name="department_id" defaultValue={params.get("department_id") ?? ""}><option value="">Any</option>{structure.data?.departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></Labelled>
        <Labelled label="Document type"><input name="doc_type" defaultValue={params.get("doc_type") ?? ""} /></Labelled>
        <Labelled label="Created from"><input name="created_from" type="date" defaultValue={params.get("created_from") ?? ""} /></Labelled>
        <Labelled label="Created to"><input name="created_to" type="date" defaultValue={params.get("created_to") ?? ""} /></Labelled>
        <div className="wide row"><button className="btn primary btn-sm">Apply</button><button type="button" className="btn btn-sm" onClick={() => setParams({ view })}>Clear</button></div>
      </form>
      <div className="row" style={{ marginBottom: 12 }}>
        {(["all", "mine", "shared", "favorites"] as const).map((v) => <button key={v} className="btn btn-sm" aria-pressed={view === v} onClick={() => set({ view: v })}>{v === "all" ? "All" : TITLES[v]}</button>)}
        {picked.size > 0 && (
          <span className="row right"><strong>{picked.size} selected</strong>
            <button className="btn btn-sm" disabled={busy} onClick={() => void bulk("Reminded", (id) => api.post(`/documents/${id}/remind`))}>Remind</button>
            <button className="btn btn-sm" disabled={busy} onClick={async () => { if (await ask({ title: "Archive documents?", text: `Move ${picked.size} selected documents to the archive? This works for your own documents that are finished or stopped. You can restore completed ones.`, action: "Archive" }) !== null) await bulk("Archived", (id) => api.post(`/documents/${id}/archive`)); }}>Archive</button>
            <button className="btn btn-sm" disabled={busy} onClick={async () => { if (await ask({ title: "Delete drafts?", text: `Delete ${picked.size} selected documents? Only drafts that were never sent can be deleted. Their contents cannot be restored.`, action: "Delete drafts", danger: true }) !== null) await bulk("Deleted", (id) => api.del(`/documents/${id}`)); }}>Delete drafts</button>
          </span>
        )}
      </div>
      <div className="card flush">
        <Load from={list} rows={8}>
          {(d) => (
            <>
              <div className="table-wrap"><table>
                <thead><tr>
                  <th><input type="checkbox" aria-label="Select all on this page" checked={d.items.length > 0 && picked.size === d.items.length} onChange={(e) => setPicked(new Set(e.target.checked ? d.items.map((x) => x.id) : []))} /></th>
                  <Head name="Title" by="title" /><Head name="Status" by="status" /><th className="hide-sm">Owner</th><Head name="Due" by="due" /><Head name="Updated" by="updated" /><th><span className="sr-only">Favorite</span></th>
                </tr></thead>
                <tbody>
                  {d.items.length === 0 && <tr><td colSpan={7} className="empty-row"><Empty title="No documents match">{params.get("q") ? "Try other words or clear the filters." : "Documents appear here once they exist."}</Empty></td></tr>}
                  {d.items.map((x) => (
                    <tr key={x.id}>
                      <td><input type="checkbox" aria-label={`Select ${x.title}`} checked={picked.has(x.id)} onChange={() => { const n = new Set(picked); if (!n.delete(x.id)) n.add(x.id); setPicked(n); }} /></td>
                      <td><Link className="title-link" to={`/documents/${x.id}`}>{x.title}</Link><span className="hint">{[x.doc_type, x.classification.name].filter(Boolean).join(" · ")}</span></td>
                      <td><Status value={x.status} /></td><td className="hide-sm">{x.owner.name}</td>
                      <td className={`nowrap ${x.due_at && !x.completed_at && new Date(x.due_at) < new Date() ? "late" : ""}`}>{date(x.due_at)}</td><td className="nowrap">{dateTime(x.updated_at)}</td>
                      <td><button className="icon-btn" aria-pressed={x.favorite} aria-label={`${x.favorite ? "Remove from" : "Add to"} favorites: ${x.title}`} onClick={() => void run(async () => { await api.put(`/documents/${x.id}/favorite?on=${!x.favorite}`); await refresh(); })}><Star size={18} fill={x.favorite ? "currentColor" : "none"} /></button></td>
                    </tr>
                  ))}
                </tbody>
              </table></div>
              <Pager page={d.page} size={d.size} total={d.total} onPage={(p) => set({ page: String(p) })} />
            </>
          )}
        </Load>
      </div>
      {naming && (
        <Modal title="Save this view" small onClose={() => setNaming(false)}>
          <form onSubmit={(e) => { const name = formValues(e).name; void run(async () => { await api.post("/saved-views", { name, query: Object.fromEntries(params) }); await views.refetch(); setNaming(false); }, "View saved."); }}>
            <Labelled label="Name"><input name="name" required maxLength={80} autoFocus /></Labelled>
            {views.data?.map((v) => <div className="row" key={v.id}><span>{v.name}</span><button type="button" className="btn btn-sm quiet right" onClick={() => void run(async () => { await api.del(`/saved-views/${v.id}`); await views.refetch(); })}>Delete</button></div>)}
            <Actions><button className="btn primary" disabled={busy}>Save view</button></Actions>
          </form>
        </Modal>
      )}
    </Page>
  );
}
