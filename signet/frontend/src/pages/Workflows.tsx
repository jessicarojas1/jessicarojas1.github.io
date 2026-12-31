import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api";
import { date } from "../format";
import { useSession } from "../session";
import type { Workflow } from "../types";
import { Actions, Empty, Labelled, Load, Modal, Page, Status, formValues, useAction } from "../ui";

export const useWorkflows = (enabled = true) => useQuery({ queryKey: ["workflows"], queryFn: () => api.get<Workflow[]>("/workflows"), enabled });

export function Workflows() {
  const { can } = useSession();
  const list = useWorkflows();
  const [creating, setCreating] = useState<{ copy?: Workflow } | null>(null);
  const [busy, run] = useAction();
  const client = useQueryClient();
  const go = useNavigate();
  return (
    <Page title="Workflows" intro="A workflow decides who acts on a document, in which order and under which conditions." actions={can("workflow.manage") && <button className="btn primary" onClick={() => setCreating({})}>New workflow</button>}>
      <div className="card flush"><Load from={list}>{(items) => items.length === 0 ? <Empty title="No workflows yet">Without a workflow, people act in the order set on the document.</Empty> : (
        <div className="table-wrap"><table><thead><tr><th>Name</th><th>Category</th><th>State</th><th>Changed</th><th><span className="sr-only">Actions</span></th></tr></thead><tbody>
          {items.map((w) => (
            <tr key={w.id}><td><Link className="title-link" to={`/workflows/${w.id}`}>{w.name}</Link>{w.description && <span className="hint">{w.description}</span>}</td><td>{w.category}</td>
              <td className="nowrap">{w.published ? <Status value={w.active ? "active" : "retired"} label={w.active ? `Version ${w.published.number} in use` : "Turned off"} /> : <Status value="draft" />} {w.published && w.has_draft && can("workflow.manage") && <Status value="returned" label="Unpublished changes" />}</td>
              <td className="nowrap">{date(w.updated_at)}</td>
              <td className="num nowrap">{can("workflow.manage") && <button className="btn btn-sm" onClick={() => setCreating({ copy: w })}>Duplicate</button>}</td></tr>))}
        </tbody></table></div>)}</Load></div>
      {creating && (
        <Modal title={creating.copy ? `Duplicate “${creating.copy.name}”` : "New workflow"} onClose={() => setCreating(null)}>
          <form onSubmit={(e) => { const v = formValues(e); void run(async () => { const w = await api.post<Workflow>("/workflows", { ...v, copy_of: creating.copy?.id ?? null }); await client.invalidateQueries({ queryKey: ["workflows"] }); go(`/workflows/${w.id}`); }); }}>
            <Labelled label="Name"><input name="name" required maxLength={120} defaultValue={creating.copy ? `${creating.copy.name} (copy)` : ""} /></Labelled>
            <Labelled label="Description"><textarea name="description" rows={2} maxLength={1000} defaultValue={creating.copy?.description ?? ""} /></Labelled>
            <Labelled label="Category"><input name="category" maxLength={80} defaultValue={creating.copy?.category ?? ""} /></Labelled>
            <Actions><button type="button" className="btn" onClick={() => setCreating(null)}>Cancel</button><button className="btn primary" disabled={busy}>Create</button></Actions>
          </form></Modal>)}
    </Page>
  );
}
