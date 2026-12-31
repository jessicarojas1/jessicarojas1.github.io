/** Draw a workflow. Everything possible with the mouse is also possible in the side panel. */
import "@xyflow/react/dist/style.css";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Background, Controls, Handle, MarkerType, Position, ReactFlow, ReactFlowProvider, useReactFlow } from "@xyflow/react";
import type { Edge, Node, NodeProps } from "@xyflow/react";
import { Plus, Redo2, Trash2, Undo2, Wand2 } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api";
import { dateTime, words } from "../format";
import { HUMAN, STEPS, clean, connect, freeId, outcomes, tidy } from "../graph";
import type { Branch } from "../graph";
import { RulesEditor } from "../RulesEditor";
import { useSession } from "../session";
import type { Graph, GraphNode, Participant, Rule, Structure, Workflow } from "../types";
import { Actions, Check, Empty, Labelled, Load, Modal, Page, PersonPicker, Status, Tabs, formValues, useAction, useFeedback } from "../ui";
import { useStructure } from "./Upload";

interface Problem { node: string | null; message: string }
type Step = Node<{ step: GraphNode; bad: boolean; who: string }, "step">;

function StepNode({ data, selected }: NodeProps<Step>) {
  const { step } = data, ways = outcomes(step);
  return (
    <div className={`step s-${STEPS[step.type]?.group.toLowerCase() || "ends"} ${selected ? "picked" : ""} ${data.bad ? "bad" : ""}`}>
      {step.type !== "start" && <Handle type="target" position={Position.Left} />}
      <span className="small muted">{STEPS[step.type]?.label ?? step.type}</span><strong>{step.label || STEPS[step.type]?.label}</strong>{data.who && <span className="small">{data.who}</span>}
      {ways.map((w, i) => (
        <div key={w.branch ?? ""} className="way">{ways.length > 1 && <span>{w.label}</span>}<Handle type="source" id={w.branch ?? ""} position={Position.Right} style={ways.length > 1 ? undefined : { top: "50%" }} className={ways.length > 1 ? "inline" : ""} data-i={i} /></div>))}
    </div>
  );
}
const TYPES = { step: StepNode };

export default function BuilderPage() {
  const { id = "" } = useParams();
  const flow = useQuery({ queryKey: ["workflow", id], queryFn: () => api.get<Workflow>(`/workflows/${id}`), staleTime: Infinity });
  return flow.data ? <ReactFlowProvider><Builder key={id} flow={flow.data} /></ReactFlowProvider> : <Page title="Workflow" crumbs={[["Workflows", "/workflows"]]}><Load from={flow}>{() => null}</Load></Page>;
}

function Builder({ flow }: { flow: Workflow }) {
  const { can } = useSession();
  const editable = can("workflow.manage");
  const client = useQueryClient();
  const structure = useStructure();
  const view = useReactFlow();
  const { ask } = useFeedback();
  const [graph, setGraph] = useState<Graph>(flow.graph!);
  const [saved, setSaved] = useState<Graph>(flow.graph!);
  const [picked, setPicked] = useState<string | null>(null);
  const [problems, setProblems] = useState<Problem[]>([]);
  const [tab, setTab] = useState("step");
  const [dialog, setDialog] = useState<"simulate" | "runs" | "details" | null>(null);
  const [busy, run] = useAction();
  const past = useRef<Graph[]>([]), future = useRef<Graph[]>([]);
  const dirty = graph !== saved;
  const edit = useCallback((next: Graph) => { if (!editable) return; past.current = [...past.current.slice(-49), graph]; future.current = []; setGraph(clean(next)); }, [graph, editable]);
  const swap = (from: typeof past, to: typeof past) => { const g = from.current.at(-1); if (!g) return; from.current = from.current.slice(0, -1); to.current = [...to.current, graph]; setGraph(g); };
  useEffect(() => { if (!dirty) return; const warn = (e: BeforeUnloadEvent) => e.preventDefault(); window.addEventListener("beforeunload", warn); return () => window.removeEventListener("beforeunload", warn); }, [dirty]);

  const step = graph.nodes.find((n) => n.id === picked) ?? null;
  const patch = (p: Partial<GraphNode>) => edit({ ...graph, nodes: graph.nodes.map((n) => (n.id === picked ? { ...n, ...p } : n)) });
  const conf = (c: Record<string, unknown>) => patch({ config: { ...step!.config, ...c } });
  const add = (type: string, at?: { x: number; y: number }) => {
    const id = freeId(type, graph);
    const from = graph.nodes.find((n) => n.id === picked);
    const node: GraphNode = { id, type, label: STEPS[type]!.label, x: at?.x ?? (from ? from.x + 250 : 250), y: at?.y ?? (from ? from.y : 260), config: type === "condition" ? { branches: [{ id: "rule_1", label: "Rule 1", logic: { match: "all", rules: [{ field: "document.amount", op: "gt", value: "10000" }] } }] } : {} };
    let next: Graph = { ...graph, nodes: [...graph.nodes, node] };
    // Continue from the chosen step when it still has a way out that leads nowhere.
    const free = from && !at ? outcomes(from).find((o) => from.type === "parallel" || !graph.edges.some((e) => e.source === from.id && e.branch === o.branch)) : undefined;
    if (from && free) next = connect(next, from.id, free.branch, id);
    edit(next);
    setPicked(id);
    setTimeout(() => void view.fitView({ maxZoom: 1, padding: 0.15 }), 50);
    setTab("step");
  };
  const remove = (ids: string[]) => { const out = ids.filter((i) => graph.nodes.find((n) => n.id === i)?.type !== "start"); if (out.length) { edit({ ...graph, nodes: graph.nodes.filter((n) => !out.includes(n.id)) }); setPicked(null); } };
  const save = async () => { const g = graph; const r = await api.put<{ problems: Problem[] }>(`/workflows/${flow.id}/draft`, g); setSaved(g); setProblems(r.problems); return r.problems; };
  const refresh = async () => { await client.invalidateQueries({ queryKey: ["workflows"] }); await client.invalidateQueries({ queryKey: ["workflow", flow.id] }); };

  const people = useMemo(() => new Map(graph.participants.map((p) => [p.key, p.label])), [graph.participants]);
  // While a step is dragged, only the canvas moves it. The drawing changes when it is dropped.
  const [drag, setDrag] = useState<{ id: string; x: number; y: number } | null>(null);
  const nodes: Step[] = useMemo(() => graph.nodes.map((n) => ({
    id: n.id, type: "step", position: drag?.id === n.id ? { x: drag.x, y: drag.y } : { x: n.x, y: n.y }, selected: n.id === picked, deletable: n.type !== "start",
    ariaLabel: `${STEPS[n.type]?.label}: ${n.label}`,
    data: { step: n, bad: problems.some((p) => p.node === n.id), who: ((n.config.participants as string[]) ?? []).map((k) => people.get(k) ?? k).join(", ") },
  })), [graph.nodes, picked, problems, people, drag]);
  const edges: Edge[] = useMemo(() => graph.edges.map((e) => ({ id: e.id, source: e.source, target: e.target, sourceHandle: e.branch ?? "", markerEnd: { type: MarkerType.ArrowClosed } })), [graph.edges]);
  const live = flow.published;
  return (
    <Page title={flow.name} crumbs={[["Workflows", "/workflows"]]} intro={live ? `Version ${live.number} ${flow.active ? "is in use" : "is turned off"}${flow.has_draft || dirty ? ", with unpublished changes" : ""}. Documents in progress keep the version they started with.` : "Not published yet."}
      actions={<>
        {can("workflow.administer") && <button className="btn" onClick={() => setDialog("runs")}>Runs</button>}
        {editable && <><button className="btn" onClick={() => setDialog("details")}>Details</button><button className="btn" onClick={() => setDialog("simulate")}>Test</button>
          <button className="btn" disabled={busy || !dirty} onClick={() => void run(async () => { await save(); await refresh(); }, "Draft saved.")}>{dirty ? "Save draft" : "Saved"}</button></>}
        {can("workflow.publish") && live && <button className="btn" disabled={busy} onClick={() => void run(async () => { await api.put(`/workflows/${flow.id}/active`, { active: !flow.active }); await refresh(); }, flow.active ? "Workflow turned off." : "Workflow turned on.")}>{flow.active ? "Turn off" : "Turn on"}</button>}
        {editable && can("workflow.publish") && <button className="btn primary" disabled={busy || (!dirty && !flow.has_draft)} onClick={() => void run(async () => {
          if (dirty && (await save()).length) throw new (await import("../api")).ApiError(422, "workflow", "Fix the listed problems before publishing.");
          if ((await ask({ title: "Publish this workflow?", text: "New documents use this version. Documents in progress do not change.", action: "Publish" })) === null) return;
          await api.post(`/workflows/${flow.id}/publish`);
          setProblems([]);
          await refresh();
        })}>Publish</button>}</>}>
      {problems.length > 0 && <div className="notice warn" role="alert"><ul className="problems">{problems.map((p, i) => <li key={i}>{p.node ? <button className="link" onClick={() => { setPicked(p.node); setTab("step"); }}>{p.message}</button> : p.message}</li>)}</ul></div>}
      <div className="builder">
        <div className="canvas-box" onKeyDown={(e) => { if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "z") { e.preventDefault(); if (e.shiftKey) swap(future, past); else swap(past, future); } }}
          onDragOver={(e) => { if (e.dataTransfer.types.includes("text/x-signet-step")) e.preventDefault(); }}
          onDrop={(e) => { const type = e.dataTransfer.getData("text/x-signet-step"); if (!STEPS[type]) return; e.preventDefault(); add(type, view.screenToFlowPosition({ x: e.clientX - 80, y: e.clientY - 25 })); }}>
          <ReactFlow<Step> nodes={nodes} edges={edges} nodeTypes={TYPES} fitView fitViewOptions={{ maxZoom: 1, padding: 0.15 }} minZoom={0.2} nodesConnectable={editable} nodesDraggable={editable} edgesReconnectable={false} deleteKeyCode={editable ? ["Backspace", "Delete"] : null}
            onNodeClick={(_, n) => { setPicked(n.id); setTab("step"); }} onPaneClick={() => setPicked(null)}
            onNodesChange={(all) => { for (const c of all) { if (c.type === "select" && c.selected) setPicked(c.id); if (c.type === "position" && c.position) { if (c.dragging) setDrag({ id: c.id, ...c.position }); else { setDrag(null); const n = graph.nodes.find((x) => x.id === c.id); const to = c.position; if (n && (n.x !== to.x || n.y !== to.y)) edit({ ...graph, nodes: graph.nodes.map((x) => (x.id === c.id ? { ...x, x: Math.round(to.x), y: Math.round(to.y) } : x)) }); } } } }}
            onNodesDelete={(gone) => remove(gone.map((n) => n.id))} onEdgesDelete={(gone) => edit({ ...graph, edges: graph.edges.filter((e) => !gone.some((g) => g.id === e.id)) })}
            onConnect={(c) => edit(connect(graph, c.source, c.sourceHandle || null, c.target))}>
            <Background gap={20} /><Controls showInteractive={false} />
          </ReactFlow>
        </div>
        <aside className="card builder-side">
          <Tabs label="Panel" value={tab} onChange={setTab} items={[["step", "Step"], ["people", "Participants"]]} />
          {tab === "people" ? <Participants graph={graph} edit={edit} editable={editable} structure={structure.data} /> : (
            <fieldset disabled={!editable} className="plain">
              <div className="row tool-row"><button type="button" className="icon-btn" aria-label="Undo" disabled={!past.current.length} onClick={() => swap(past, future)}><Undo2 size={18} /></button><button type="button" className="icon-btn" aria-label="Redo" disabled={!future.current.length} onClick={() => swap(future, past)}><Redo2 size={18} /></button><button type="button" className="btn btn-sm" onClick={() => { edit(tidy(graph)); setTimeout(() => void view.fitView({ maxZoom: 1, padding: 0.15 }), 50); }}><Wand2 size={16} aria-hidden />Arrange</button></div>
              <Labelled label="Selected step"><select value={picked ?? ""} onChange={(e) => setPicked(e.target.value || null)}><option value="">None</option>{graph.nodes.map((n) => <option key={n.id} value={n.id}>{n.label || n.id}</option>)}</select></Labelled>
              {step ? <StepPanel key={step.id} step={step} graph={graph} patch={patch} conf={conf} edit={edit} remove={() => remove([step.id])} toPeople={() => setTab("people")} /> : editable && <p className="muted small">Choose a step in the drawing, or add one below.</p>}
              {editable && <div className="add-steps"><h3>Add a step</h3>{["People", "Route", "Time", "System"].map((g) => <div key={g} className="chips" role="group" aria-label={g}>{Object.entries(STEPS).filter(([, s]) => s.group === g).map(([k, s]) => <button key={k} type="button" className={`chip s-${g.toLowerCase()}`} title={s.about} draggable onDragStart={(e) => e.dataTransfer.setData("text/x-signet-step", k)} onClick={() => add(k)}>{s.label}</button>)}</div>)}</div>}
            </fieldset>)}
        </aside>
      </div>
      {dialog === "simulate" && <Simulate graph={graph} onClose={() => setDialog(null)} />}
      {dialog === "runs" && <Runs id={flow.id} onClose={() => setDialog(null)} />}
      {dialog === "details" && (
        <Modal title="Workflow details" onClose={() => setDialog(null)}><form onSubmit={(e) => { const v = formValues(e); void run(async () => { await api.patch(`/workflows/${flow.id}`, v); await refresh(); setDialog(null); }, "Details saved."); }}>
          <Labelled label="Name"><input name="name" required maxLength={120} defaultValue={flow.name} /></Labelled><Labelled label="Description"><textarea name="description" rows={2} maxLength={1000} defaultValue={flow.description ?? ""} /></Labelled><Labelled label="Category"><input name="category" maxLength={80} defaultValue={flow.category ?? ""} /></Labelled>
          <h3>Versions</h3><ul className="list">{flow.versions?.toReversed().map((v) => <li key={v.id}><span className="grow">Version {v.number}{v.published_at && <span className="muted small">Published {dateTime(v.published_at)}</span>}</span><Status value={v.status} /></li>)}</ul>
          <Actions><button type="button" className="btn" onClick={() => setDialog(null)}>Cancel</button><button className="btn primary" disabled={busy}>Save</button></Actions></form></Modal>)}
    </Page>
  );
}

function Days({ label, value, onChange, hint, min = 0 }: { label: string; value: unknown; onChange: (n: number | null) => void; hint?: string; min?: number }) {
  return <Labelled label={label} hint={hint}><input type="number" min={min} max={3650} value={typeof value === "number" ? value : ""} onChange={(e) => onChange(e.target.value === "" ? null : Number(e.target.value))} /></Labelled>;
}

function StepPanel({ step, graph, patch, conf, edit, remove, toPeople }: { step: GraphNode; graph: Graph; patch: (p: Partial<GraphNode>) => void; conf: (c: Record<string, unknown>) => void; edit: (g: Graph) => void; remove: () => void; toPeople: () => void }) {
  const c = step.config, type = step.type, chosen = (c.participants as string[]) ?? [], branches = (c.branches as Branch[]) ?? [];
  const human = HUMAN.includes(type);
  const setBranch = (i: number, b: Partial<Branch>) => conf({ branches: branches.map((x, j) => (j === i ? { ...x, ...b } : x)) });
  const earlier = graph.nodes.filter((n) => HUMAN.includes(n.type) && n.id !== step.id);
  return (
    <>
      <p className="muted small">{STEPS[type]?.about}</p>
      <Labelled label="Name of the step"><input value={step.label} maxLength={120} onChange={(e) => patch({ label: e.target.value })} /></Labelled>
      {(human || type === "notification") && <fieldset className="condition"><legend className="label">{human ? "Who acts" : "Who is told"}</legend>{graph.participants.length === 0 ? <button type="button" className="btn btn-sm" onClick={toPeople}>Add participants</button> : graph.participants.map((p) => <Check key={p.key} label={p.label} checked={chosen.includes(p.key)} onChange={(on) => conf({ participants: on ? [...chosen, p.key] : chosen.filter((k) => k !== p.key) })} />)}</fieldset>}
      {human && <>
        {chosen.length > 1 && <Labelled label="Order"><select value={String(c.order ?? "parallel")} onChange={(e) => conf({ order: e.target.value })}><option value="parallel">All at the same time</option><option value="sequential">One after the other</option></select></Labelled>}
        {type !== "signature" && <Labelled label="Done when"><select value={String(c.mode ?? "all")} onChange={(e) => conf({ mode: e.target.value, quorum: e.target.value === "quorum" ? 2 : null })}><option value="all">Everybody has agreed</option><option value="any">One person has agreed</option><option value="quorum">A set number has agreed</option></select></Labelled>}
        {c.mode === "quorum" && <Days label="Number of people" min={1} value={c.quorum} onChange={(quorum) => conf({ quorum })} />}
        <Labelled label="When somebody rejects"><select value={String(c.on_reject ?? "stop")} onChange={(e) => conf({ on_reject: e.target.value })}><option value="stop">End the document</option><option value="return_to_sender">Return it to the sender</option>{type === "approval" && <option value="branch">Follow a separate path</option>}</select></Labelled>
        <Days label="Days to finish" value={c.due_days} onChange={(due_days) => conf({ due_days })} />
        {typeof c.due_days === "number" && <><Check label="Count business days only" hint="Skips weekends and your organization's holidays" checked={c.business_days !== false} onChange={(business_days) => conf({ business_days })} /><Days label="Extra days before it counts as overdue" value={c.grace_days} onChange={(n) => conf({ grace_days: n ?? 0 })} />
          <Days label="Remind this many days before" value={c.remind_before_days} onChange={(remind_before_days) => conf({ remind_before_days })} /><Days label="Escalate this many days after" value={c.escalate_after_days} onChange={(escalate_after_days) => conf({ escalate_after_days })} /></>}
        <Days label="Remind every … days" min={1} value={c.reminder_every_days} onChange={(reminder_every_days) => conf({ reminder_every_days })} /></>}
      {(type === "escalation" || (human && typeof c.escalate_after_days === "number")) && <Labelled label="Escalate to"><select value={String(c.escalate_to ?? "manager")} onChange={(e) => conf({ escalate_to: e.target.value })}><option value="manager">The person's manager</option><option value="owner">The sender</option><option value="administrators">Workflow administrators</option></select></Labelled>}
      {type === "deadline" && <><Days label="Days until the deadline" value={c.due_days} onChange={(due_days) => conf({ due_days })} /><Check label="Count business days only" checked={c.business_days !== false} onChange={(business_days) => conf({ business_days })} /></>}
      {type === "wait" && <><Days label="Days to wait" value={c.wait_days} onChange={(wait_days) => conf({ wait_days })} /><Labelled label="Or wait until the date in" hint="For example document.effective_date or field.Start date"><input value={String(c.wait_until_field ?? "")} maxLength={120} onChange={(e) => conf({ wait_until_field: e.target.value || null })} /></Labelled></>}
      {["notification", "reminder", "escalation"].includes(type) && <Labelled label="Message"><textarea rows={3} maxLength={2000} value={String(c.message ?? "")} onChange={(e) => conf({ message: e.target.value || null })} /></Labelled>}
      {type === "condition" && branches.map((b, i) => (
        <fieldset key={b.id} className="condition"><legend className="label">{b.label || `Rule ${i + 1}`}</legend>
          <div className="row"><input aria-label="Name of this path" value={b.label} maxLength={80} onChange={(e) => setBranch(i, { label: e.target.value })} /><button type="button" className="icon-btn" aria-label={`Remove ${b.label}`} onClick={() => conf({ branches: branches.filter((_, j) => j !== i) })}><Trash2 size={16} /></button></div>
          <RulesEditor value={b.logic} steps={earlier} onChange={(logic) => setBranch(i, { logic })} /></fieldset>))}
      {type === "condition" && <button type="button" className="btn btn-sm" onClick={() => { let n = branches.length + 1; while (branches.some((b) => b.id === `rule_${n}`)) n++; conf({ branches: [...branches, { id: `rule_${n}`, label: `Rule ${n}`, logic: { match: "all", rules: [{ field: "document.amount", op: "gt", value: "" }] } }] }); }}><Plus size={14} aria-hidden />Add a path</button>}
      {outcomes(step).map((o) => {
        const to = graph.edges.filter((e) => e.source === step.id && e.branch === o.branch).map((e) => e.target);
        const targets = graph.nodes.filter((n) => n.id !== step.id && n.type !== "start");
        return type === "parallel"
          ? <fieldset key="p" className="condition"><legend className="label">Branches start with</legend>{targets.map((n) => <Check key={n.id} label={n.label || n.id} checked={to.includes(n.id)} onChange={(on) => edit(on ? connect(graph, step.id, null, n.id) : { ...graph, edges: graph.edges.filter((e) => !(e.source === step.id && e.target === n.id)) })} />)}</fieldset>
          : <Labelled key={o.branch ?? ""} label={o.label === "Next" ? "Next step" : `“${o.label}” leads to`}><select value={to[0] ?? ""} onChange={(e) => edit(connect(graph, step.id, o.branch, e.target.value || null))}><option value="">Not connected</option>{targets.map((n) => <option key={n.id} value={n.id}>{n.label || n.id}</option>)}</select></Labelled>;
      })}
      {type !== "start" && <button type="button" className="btn btn-sm danger" onClick={remove}><Trash2 size={14} aria-hidden />Remove step</button>}
    </>
  );
}

const RESOLVE: [string, string][] = [["ask", "Chosen when sending"], ["requestor", "The sender"], ["requestor_manager", "The sender's manager"], ["department_head", "Head of the document's department"], ["user", "A certain person"], ["group", "Everybody in a group"]];
function Participants({ graph, edit, editable, structure }: { graph: Graph; edit: (g: Graph) => void; editable: boolean; structure?: Structure }) {
  const [names, setNames] = useState<Record<string, string>>({});
  const set = (i: number, p: Partial<Participant>) => edit({ ...graph, participants: graph.participants.map((x, j) => (j === i ? { ...x, ...p } : x)) });
  return (
    <fieldset disabled={!editable} className="plain">
      <p className="muted small">Participants are roles, such as “Finance”. For roles chosen when sending, the sender adds a person with the same role on the document.</p>
      {graph.participants.map((p, i) => (
        <fieldset key={p.key} className="condition"><legend className="label">{p.label || p.key}</legend>
          <div className="row"><input aria-label="Name of the role" value={p.label} maxLength={80} onChange={(e) => set(i, { label: e.target.value })} /><button type="button" className="icon-btn" aria-label={`Remove ${p.label}`} onClick={() => edit({ ...graph, participants: graph.participants.filter((_, j) => j !== i), nodes: graph.nodes.map((n) => ({ ...n, config: { ...n.config, ...(n.config.participants ? { participants: (n.config.participants as string[]).filter((k) => k !== p.key) } : {}) } })) })}><Trash2 size={16} /></button></div>
          <select aria-label="Who this is" value={p.resolve} onChange={(e) => set(i, { resolve: e.target.value, target_id: null })}>{RESOLVE.map(([k, n]) => <option key={k} value={k}>{n}</option>)}</select>
          {p.resolve === "group" && <select aria-label="Group" value={p.target_id ?? ""} onChange={(e) => set(i, { target_id: e.target.value || null })}><option value="">Choose a group</option>{structure?.groups.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}</select>}
          {p.resolve === "user" && (p.target_id ? <div className="row"><span className="grow">{names[p.target_id] ?? "Person chosen"}</span><button type="button" className="btn btn-sm quiet" onClick={() => set(i, { target_id: null })}>Change</button></div> : <PersonPicker label={`Person for ${p.label}`} onPick={(x) => { setNames({ ...names, [x.id]: x.name }); set(i, { target_id: x.id }); }} />)}
        </fieldset>))}
      <button type="button" className="btn btn-sm" onClick={() => { let n = graph.participants.length + 1; while (graph.participants.some((p) => p.key === `role_${n}`)) n++; edit({ ...graph, participants: [...graph.participants, { key: `role_${n}`, label: `Role ${n}`, resolve: "ask", target_id: null }] }); }}><Plus size={14} aria-hidden />Add a participant</button>
    </fieldset>
  );
}

function Simulate({ graph, onClose }: { graph: Graph; onClose: () => void }) {
  const [result, setResult] = useState<{ problems: Problem[]; steps: { node: string; type: string; label: string; result: string }[]; stopped?: boolean } | null>(null);
  const [busy, run] = useAction();
  const used = [...new Set(graph.nodes.flatMap((n) => ((n.config.branches as Branch[]) ?? []).flatMap((b) => b.logic.rules.filter((r): r is Rule => "field" in r).map((r) => r.field))))].filter((f) => !f.startsWith("outcome."));
  const deciders = graph.nodes.filter((n) => ["approval", "review"].includes(n.type));
  const branch = (s: { node: string; result: string }) => { const n = graph.nodes.find((x) => x.id === s.node); return n?.type === "condition" ? outcomes(n).find((o) => o.branch === s.result)?.label ?? s.result : s.result === "approved" && n?.type !== "approval" ? "Done" : words(s.result); };
  return (
    <Modal title="Test the workflow" onClose={onClose}>
      <p className="muted">This walks through the drawing with sample values. Nothing is saved and nobody is notified.</p><br />
      <form onSubmit={(e) => {
        const v = formValues(e);
        const context: Record<string, Record<string, unknown>> = {};
        for (const f of used) { const [head, ...rest] = f.split("."); (context[head!] ??= {})[rest.join(".")] = v[f]; }
        void run(async () => setResult(await api.post("/workflows/simulate", { graph, context, decisions: Object.fromEntries(deciders.map((n) => [n.id, v[`d:${n.id}`]])) })));
      }}>
        <div className="form-grid">{used.map((f) => <Labelled key={f} label={words(f.replace(".", ": "))}><input name={f} /></Labelled>)}{deciders.map((n) => <Labelled key={n.id} label={n.label || n.id}><select name={`d:${n.id}`}><option value="approved">Approved</option><option value="rejected">Rejected</option></select></Labelled>)}</div>
        <Actions><button className="btn primary" disabled={busy}>Run test</button></Actions>
      </form>
      {result && (result.problems.length ? <div className="notice warn" role="alert"><ul className="problems">{result.problems.map((p, i) => <li key={i}>{p.message}</li>)}</ul></div> : <div role="status"><h3>Path taken</h3><ol className="timeline">{result.steps.map((s, i) => <li key={i} className={s.result === "rejected" ? "bad" : "good"}><strong>{s.label}</strong><div className="muted small">{branch(s)}</div></li>)}</ol>{result.stopped && <p className="notice bad">The document ends here because it was rejected.</p>}</div>)}
    </Modal>
  );
}

function Runs({ id, onClose }: { id: string; onClose: () => void }) {
  const runs = useQuery({ queryKey: ["workflow", id, "runs"], queryFn: () => api.get<{ counts: Record<string, number>; items: { id: string; document_id: string; status: string; started_at: string; ended_at: string | null }[] }>(`/workflows/${id}/runs`) });
  return (
    <Modal title="Runs" wide onClose={onClose}><Load from={runs}>{(r) => r.items.length === 0 ? <Empty title="This workflow has not been used yet" /> : <>
      <p>{Object.entries(r.counts).map(([k, n]) => `${words(k)}: ${n}`).join(" · ")}</p><div className="table-wrap"><table><thead><tr><th>Started</th><th>Ended</th><th>Status</th><th>Document</th></tr></thead><tbody>{r.items.map((i) => <tr key={i.id}><td className="nowrap">{dateTime(i.started_at)}</td><td className="nowrap">{dateTime(i.ended_at)}</td><td><Status value={i.status} /></td><td><Link to={`/documents/${i.document_id}`}>Open</Link></td></tr>)}</tbody></table></div></>}</Load></Modal>
  );
}
