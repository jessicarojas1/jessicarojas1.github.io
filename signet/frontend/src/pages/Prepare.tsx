/** Three steps: who acts, where they act, and when it is due. Everything saves by itself. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlignCenterHorizontal, AlignStartHorizontal, AlignStartVertical, Copy, Grid3x3, Redo2, RotateCw, Trash2, Undo2 } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { CSSProperties, KeyboardEvent, PointerEvent as Pointer } from "react";
import { Navigate, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { UserError, ApiError, api } from "../api";
import { words } from "../format";
import { TYPES, freeKey, newField, place, snap, uid } from "../fields";
import type { Draft } from "../fields";
import { useLegalSend } from "../legal";
import { PdfPage, usePdf, useWidth } from "../pdf";
import { useSession } from "../session";
import type { Doc, Field, Logic, PageSize, Recipient, Workflow } from "../types";
import { Check, Empty, Labelled, Load, Page, PersonPicker, Tabs, message, useAction, useFeedback, useUnsaved } from "../ui";
import { AUTH, EDITABLE, useDoc } from "./Document";
import { SaveTemplate } from "./Templates";
import { useStructure } from "./Upload";

type Person = Omit<Recipient, "id"> & { id: string | null; uid: string; access_code?: string };
const STEPS: [string, string][] = [["people", "1. People"], ["fields", "2. Fields"], ["pages", "Pages"], ["send", "3. Review and send"]];

export default function PreparePage() {
  const { id = "" } = useParams();
  const doc = useDoc(id);
  if (doc.data && (doc.data.access !== "manage" || !EDITABLE.includes(doc.data.status))) return <Navigate to={`/documents/${id}`} replace />;
  return doc.data ? <Prepare key={doc.data.id} doc={doc.data} /> : <Page title="Prepare"><Load from={doc} rows={8}>{() => null}</Load></Page>;
}

/** Save in the background shortly after the last change. One request runs at a time. */
function useAutosave<T>(value: T, save: (v: T) => Promise<void>, ready: (v: T) => boolean = () => true) {
  const [state, setState] = useState<"saved" | "waiting" | "saving" | "failed">("saved");
  const [error, setError] = useState<unknown>(null);
  const latest = useRef(value), stored = useRef(value), running = useRef<Promise<boolean> | null>(null);
  const write = useRef(save), can = useRef(ready);
  latest.current = value; write.current = save; can.current = ready;
  const flush = useCallback(async (): Promise<boolean> => {
    if (running.current) await running.current;
    if (latest.current === stored.current) return true;
    if (!can.current(latest.current)) return false;
    const work = (async () => {
      const sending = latest.current;
      setState("saving");
      try { await write.current(sending); stored.current = sending; setError(null); setState(latest.current === sending ? "saved" : "waiting"); return true; }
      catch (e) { setError(e); setState("failed"); return false; }
    })();
    running.current = work;
    const good = await work;
    running.current = null;
    return good && (latest.current === stored.current || flush());
  }, []);
  useEffect(() => {
    if (value === stored.current) return;
    setState("waiting");
    const timer = setTimeout(() => void flush(), 900);
    return () => clearTimeout(timer);
  }, [value, flush]);
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => { if (latest.current !== stored.current) e.preventDefault(); };
    window.addEventListener("beforeunload", warn);
    return () => { window.removeEventListener("beforeunload", warn); void flush(); };
  }, [flush]);
  return { state, error, flush };
}

function Prepare({ doc }: { doc: Doc }) {
  const [step, setStep] = useState(doc.recipients.length ? "fields" : "people");
  const [reviewed, setReviewed] = useState(false); // the last step stays in the page, so its form keeps what was typed
  const [details, setDetails] = useState(false);
  useUnsaved(details, "The details in “Review and send” were changed but not saved. People and fields are saved.");
  const client = useQueryClient();
  const { fail } = useFeedback();
  const [people, setPeople] = useState<Person[]>(() => doc.recipients.filter((r) => r.status !== "delegated").map((r) => ({ ...r, uid: r.id })));
  const [fields, setFields] = useState<Draft[]>(() => doc.fields.map((f) => ({ ...f, uid: f.id! })));
  const past = useRef<Draft[][]>([]), future = useRef<Draft[][]>([]);
  const ids = useRef(new Map<string, string>(doc.fields.map((f) => [f.id!, f.id!]))); // editor id → stored id
  const change = useCallback((next: Draft[] | ((f: Draft[]) => Draft[]), remember = true) => {
    setFields((now) => {
      const out = typeof next === "function" ? next(now) : next;
      if (remember && out !== now) { past.current = [...past.current.slice(-99), now]; future.current = []; }
      return out;
    });
  }, []);
  const step_ = (from: typeof past, to: typeof past) => setFields((now) => { const last = from.current.at(-1); if (!last) return now; from.current = from.current.slice(0, -1); to.current = [...to.current, now]; return last; });
  const undo = () => step_(past, future), redo = () => step_(future, past);

  const savedPeople = useAutosave(people, async (list) => {
    const got = await api.put<Recipient[]>(`/documents/${doc.id}/recipients`, list.map((p) => ({ id: p.id, role_key: p.role_key || null, name: p.name, email: p.email, position: p.position, action: p.action, auth_method: p.auth_method, access_code: p.access_code || null, due_days: p.due_days })));
    const byEmail = new Map(got.map((r) => [r.email.toLowerCase(), r]));
    // Take over what the server decided. An unchanged list keeps its identity, or this would save forever.
    setPeople((now) => {
      const next = now.map((p) => {
        const r = byEmail.get(p.email.trim().toLowerCase());
        if (!r) return p;
        const sent = list.find((x) => x.uid === p.uid);
        const got = { id: r.id, role_key: r.role_key, user_id: r.user_id, auth_method: sent?.auth_method === p.auth_method ? r.auth_method : p.auth_method, has_access_code: r.has_access_code, access_code: sent?.access_code === p.access_code ? undefined : p.access_code, name: r.user_id ? r.name : p.name };
        return Object.entries(got).every(([k, v]) => p[k as keyof Person] === v) ? p : { ...p, ...got };
      });
      return next.some((p, i) => p !== now[i]) ? next : now;
    });
    const alive = new Set(got.map((r) => r.id));
    setFields((now) => (now.some((f) => f.recipient_id && !alive.has(f.recipient_id)) ? now.map((f) => (f.recipient_id && !alive.has(f.recipient_id) ? { ...f, recipient_id: null } : f)) : now));
  }, (list) => list.every((p) => p.name.trim() && /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(p.email.trim())));
  const savedFields = useAutosave(fields, async (list) => {
    const got = await api.put<Field[]>(`/documents/${doc.id}/fields`, list.map(({ uid: u, ...f }) => ({ ...f, id: ids.current.get(u) ?? null })));
    const byKey = new Map(got.map((f) => [f.key, f.id!]));
    for (const f of list) ids.current.set(f.uid, byKey.get(f.key)!);
  });
  const flush = async () => (await savedPeople.flush()) && (await savedFields.flush());
  const problem = savedPeople.error ?? savedFields.error;
  const waiting = savedPeople.state !== "saved" || savedFields.state !== "saved";
  const go = async (to: string) => { if (!(await savedPeople.flush())) return fail(savedPeople.error ?? new ApiError(422, "people", "Enter a name and a valid email address for every person.")); const open = people.find((p) => p.auth_method === "access_code" && !p.user_id && !p.has_access_code); if (to !== "people" && open) return fail(new UserError(`Enter an access code of at least 6 characters for ${open.name}.`)); if (to === "send") setReviewed(true); setStep(to); };
  return (
    <Page crumbs={[["Documents", "/documents"], [doc.title, `/documents/${doc.id}`]]} title={`Prepare “${doc.title}”`} actions={<span className="muted small" role="status">{problem ? "Not saved" : waiting ? "Saving…" : details ? "Details not saved yet" : "All changes saved"}</span>}>
      {doc.closed_reason && <p className="notice warn">Reason from the last round: {doc.closed_reason}</p>}
      {problem ? <p className="notice bad" role="alert">Your last change is not saved. {message(problem)}</p> : null}
      <Tabs label="Steps" value={step} onChange={(s) => void go(s)} items={STEPS} />
      {step === "people" && <People people={people} setPeople={setPeople} doc={doc} onNext={() => void go("fields")} />}
      {step === "fields" && <Editor doc={doc} people={people} fields={fields} change={change} undo={undo} redo={redo} canUndo={past.current.length > 0} canRedo={future.current.length > 0} />}
      {step === "pages" && <Pages doc={doc} flush={flush} hasFields={fields.length > 0} onChanged={async () => { await client.invalidateQueries({ queryKey: ["document", doc.id] }); }} />}
      {(reviewed || step === "send") && <div hidden={step !== "send"}><Send doc={doc} people={people} setPeople={setPeople} fields={fields} flush={flush} onDirty={setDetails} /></div>}
    </Page>
  );
}

// ------------------------------------------------------------------ people

function People({ people, setPeople, doc, onNext }: { people: Person[]; setPeople: (f: (p: Person[]) => Person[]) => void; doc: Doc; onNext: () => void }) {
  const [, run] = useAction();
  const client = useQueryClient();
  const add = (p: Partial<Person>) => setPeople((l) => [...l, { uid: uid(), id: null, role_key: "", name: "", email: "", user_id: null, position: (l.at(-1)?.position ?? 0) + 1, action: "sign", status: "waiting", due_days: null, auth_method: "email_otp", has_access_code: false, viewed_at: null, completed_at: null, delegated_from_id: null, ...p }]);
  const edit = (u: string, patch: Partial<Person>) => setPeople((l) => l.map((p) => (p.uid === u ? { ...p, ...patch } : p)));
  return (
    <div className="card">
      <header><h2>Who takes part?</h2></header>
      <div className="row" style={{ alignItems: "flex-start", marginBottom: 12 }}>
        <div style={{ flex: "1 1 260px" }}><PersonPicker label="Add a colleague" placeholder="Add a colleague by name" onPick={(p) => { if (!people.some((x) => x.email.toLowerCase() === p.email.toLowerCase())) add({ name: p.name, email: p.email, user_id: p.id, auth_method: "account" }); }} /></div>
        <button className="btn" onClick={() => add({})}>Add somebody by email</button>
      </div>
      {people.length === 0 ? <Empty title="Nobody was added yet">Add everybody who signs, approves or gets a copy.</Empty> : (
        <>
          <Tabs label="Order" value={doc.routing} onChange={(routing) => void run(async () => { await api.patch(`/documents/${doc.id}`, { routing }); await client.invalidateQueries({ queryKey: ["document", doc.id] }); })} items={[["sequential", "In order"], ["parallel", "All at the same time"]]} />
          <ul className="list">{people.map((p) => (
            <li key={p.uid} className={`person-row c${people.indexOf(p) % 8}`}>
              <div className="form-grid grow">
                {doc.routing === "sequential" && <Labelled label="Step"><input type="number" min={1} max={100} value={p.position} onChange={(e) => edit(p.uid, { position: Math.max(1, Number(e.target.value) || 1) })} /></Labelled>}
                <Labelled label="Name"><input value={p.name} readOnly={!!p.user_id} onChange={(e) => edit(p.uid, { name: e.target.value })} required /></Labelled>
                <Labelled label="Email"><input type="email" value={p.email} readOnly={!!p.user_id} onChange={(e) => edit(p.uid, { email: e.target.value })} required /></Labelled>
                <Labelled label="Task"><select value={p.action} onChange={(e) => edit(p.uid, { action: e.target.value })}><option value="sign">Signs</option><option value="approve">Approves</option><option value="review">Reviews</option><option value="acknowledge">Acknowledges</option><option value="cc">Gets a copy</option><option value="observe">Observes</option></select></Labelled>
                <Labelled label="Days to finish"><input type="number" min={0} max={3650} value={p.due_days ?? ""} placeholder="No limit" onChange={(e) => edit(p.uid, { due_days: e.target.value === "" ? null : Number(e.target.value) })} /></Labelled>
                {p.user_id ? <Labelled label="Identity check"><input readOnly value={AUTH.account} /></Labelled> : (
                  <Labelled label="Identity check"><select value={p.auth_method} onChange={(e) => edit(p.uid, { auth_method: e.target.value })}>{["email_otp", "access_code", "link"].map((m) => <option key={m} value={m}>{AUTH[m]}</option>)}</select></Labelled>)}
                {p.auth_method === "access_code" && !p.user_id && <Labelled label="Access code" hint={p.has_access_code ? "A code is set. Enter a new one to replace it." : "At least 6 characters. Tell them by phone, not by email."}><CodeInput set={p.has_access_code} onSave={(access_code) => edit(p.uid, { access_code, has_access_code: true })} /></Labelled>}
              </div>
              <button className="icon-btn" aria-label={`Remove ${p.name || "this person"}`} onClick={() => setPeople((l) => l.filter((x) => x.uid !== p.uid))}><Trash2 size={18} /></button>
            </li>))}
          </ul>
          <div className="actions"><button className="btn primary" onClick={onNext}>Continue to fields</button></div>
        </>
      )}
    </div>
  );
}

/** Saved when the person leaves the field, so that half a code is never stored. */
function CodeInput({ set, onSave }: { set: boolean; onSave: (code: string) => void }) {
  const [text, setText] = useState("");
  const short = text.length > 0 && text.length < 6;
  return <input value={text} maxLength={64} autoComplete="off" required={!set} aria-invalid={short} placeholder={set ? "Set" : ""} onChange={(e) => setText(e.target.value)} onBlur={() => { if (text.length >= 6) { onSave(text); setText(""); } }} />;
}

// ------------------------------------------------------------------ field editor

const GRID = 8; // points
const BIG = 200; // fields at least this tall in points get no centre handle

interface EditorProps { doc: Doc; people: Person[]; fields: Draft[]; change: (n: Draft[] | ((f: Draft[]) => Draft[]), remember?: boolean) => void; undo: () => void; redo: () => void; canUndo: boolean; canRedo: boolean }

function Editor({ doc, people, fields, change, undo, redo, canUndo, canRedo }: EditorProps) {
  const version = doc.current_version!;
  const { pdf, error } = usePdf(`/documents/${doc.id}/versions/${version.number}/content`, null, version.sha256);
  const [area, room] = useWidth<HTMLDivElement>();
  const [zoom, setZoom] = useState(1);
  const [picked, setPicked] = useState<string[]>([]);
  const [who, setWho] = useState<string | null>(people.find((p) => p.action === "sign")?.id ?? people[0]?.id ?? null);
  const [tool, setTool] = useState<string | null>(null);
  const [grid, setGrid] = useState(false);
  const [guides, setGuides] = useState<{ page: number; x: number | null; y: number | null } | null>(null);
  const [band, setBand] = useState<{ page: number; x: number; y: number; w: number; h: number } | null>(null);
  const clip = useRef<Draft[]>([]);
  const signed = version.signatures.length > 0;
  const color = useMemo(() => new Map(people.map((p, i) => [p.id, i % 8])), [people]);
  const widest = Math.max(...version.pages.map((p) => p.width));
  const base = Math.max(260, Math.min(room - 8, 820)) * zoom;
  const chosen = fields.filter((f) => picked.includes(f.uid));
  const keys = () => new Set(fields.map((f) => f.key));

  const add = (type: string, page: number, at: { x: number; y: number }) => {
    const f = newField(type, page, version.pages[page]!, at, who, keys());
    change((l) => [...l, f]);
    setPicked([f.uid]);
    setTool(null);
  };
  const paste = (items: Draft[], shift: number, pages?: number[]) => {
    const taken = keys();
    const out = (pages ?? [null]).flatMap((page) => items.map((f) => {
      const key = freeKey(f.type, taken);
      taken.add(key);
      return place({ ...f, uid: uid(), id: null, key, source_name: null, page: page ?? f.page, x: f.x + shift, y: f.y + shift, config: structuredClone(f.config) });
    }));
    change((l) => [...l, ...out]);
    setPicked(out.map((f) => f.uid));
  };
  const align = (how: "left" | "top" | "center") => change((l) => l.map((f) => {
    if (!picked.includes(f.uid) || !chosen[0]) return f;
    const first = chosen[0];
    return place({ ...f, ...(how === "left" ? { x: first.x } : how === "top" ? { y: first.y } : { y: first.y + first.h / 2 - f.h / 2 }) });
  }));
  const patch = (p: Partial<Draft>) => change((l) => l.map((f) => (picked.includes(f.uid) ? { ...f, ...p } : f)));

  const drag = (e: Pointer<HTMLElement>, field: Draft, resize: boolean) => {
    if (e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    e.currentTarget.focus();
    const page = e.currentTarget.closest<HTMLElement>(".pdf-page")!.getBoundingClientRect();
    let moving = picked.includes(field.uid) ? picked : [field.uid];
    if (e.shiftKey || e.metaKey || e.ctrlKey) { moving = picked.includes(field.uid) ? picked.filter((u) => u !== field.uid) : [...picked, field.uid]; setPicked(moving); if (!moving.includes(field.uid)) return; } else if (!picked.includes(field.uid)) setPicked(moving);
    const start = fields, from = { x: e.clientX, y: e.clientY }, size = version.pages[field.page]!;
    const others = start.filter((f) => f.page === field.page && !moving.includes(f.uid));
    let moved = false;
    const at = (ev: globalThis.PointerEvent) => {
      let dx = (ev.clientX - from.x) / page.width, dy = (ev.clientY - from.y) / page.height;
      if (!moved && Math.hypot(ev.clientX - from.x, ev.clientY - from.y) < 3) return;
      if (!moved) { moved = true; change((l) => [...l]); } // one undo step for the whole drag
      if (resize) {
        change(start.map((f) => (f.uid === field.uid ? place({ ...f, w: Math.max(8 / size.width, Math.min(1 - f.x, f.w + dx)), h: Math.max(8 / size.height, Math.min(1 - f.y, f.h + dy)) }) : f)), false);
        return;
      }
      if (grid) {
        dx = Math.round(((field.x + dx) * size.width) / GRID) * GRID / size.width - field.x;
        dy = Math.round(((field.y + dy) * size.height) / GRID) * GRID / size.height - field.y;
      } else if (!ev.altKey) {
        const s = snap({ ...field, x: field.x + dx, y: field.y + dy }, others, 5 / page.width, 5 / page.height);
        dx += s.dx; dy += s.dy;
        setGuides({ page: field.page, x: s.gx, y: s.gy });
      }
      change(start.map((f) => (moving.includes(f.uid) ? place({ ...f, x: f.x + dx, y: f.y + dy }) : f)), false);
    };
    const end = () => { setGuides(null); window.removeEventListener("pointermove", at); window.removeEventListener("pointerup", end); window.removeEventListener("pointercancel", end); };
    window.addEventListener("pointermove", at);
    window.addEventListener("pointerup", end);
    window.addEventListener("pointercancel", end);
  };

  const select = (e: Pointer<HTMLElement>, page: number) => {
    if (e.button !== 0) return;
    const box = e.currentTarget.getBoundingClientRect();
    const at = (x: number, y: number) => ({ x: Math.min(1, Math.max(0, (x - box.left) / box.width)), y: Math.min(1, Math.max(0, (y - box.top) / box.height)) });
    const a = at(e.clientX, e.clientY);
    if (tool) return add(tool, page, a);
    setPicked([]);
    if (e.pointerType === "touch") return; // leave touch free for scrolling
    const move = (ev: globalThis.PointerEvent) => {
      const b = at(ev.clientX, ev.clientY);
      const r = { page, x: Math.min(a.x, b.x), y: Math.min(a.y, b.y), w: Math.abs(a.x - b.x), h: Math.abs(a.y - b.y) };
      setBand(r);
      setPicked(fields.filter((f) => f.page === page && f.x < r.x + r.w && f.x + f.w > r.x && f.y < r.y + r.h && f.y + f.h > r.y).map((f) => f.uid));
    };
    const end = () => { setBand(null); window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", end); };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", end);
  };

  const keyboard = (e: KeyboardEvent) => {
    if (/^(INPUT|TEXTAREA|SELECT)$/.test((e.target as HTMLElement).tagName)) return;
    const mod = e.metaKey || e.ctrlKey, k = e.key.toLowerCase();
    const done = () => e.preventDefault();
    if (mod && k === "z") { done(); if (e.shiftKey) redo(); else undo(); }
    else if (mod && k === "y") { done(); redo(); }
    else if (mod && k === "a") { done(); setPicked(fields.map((f) => f.uid)); }
    else if (mod && k === "c" && chosen.length) { done(); clip.current = chosen; }
    else if (mod && k === "v" && clip.current.length) { done(); paste(clip.current, 0.02); }
    else if (mod && k === "d" && chosen.length) { done(); paste(chosen, 0.02); }
    else if ((k === "delete" || k === "backspace") && chosen.length) { done(); change((l) => l.filter((f) => !picked.includes(f.uid))); setPicked([]); }
    else if (k === "escape") { setTool(null); setPicked([]); }
    else if (k.startsWith("arrow") && chosen.length) {
      done();
      const by = e.shiftKey ? 10 : 1, dx = k === "arrowleft" ? -by : k === "arrowright" ? by : 0, dy = k === "arrowup" ? -by : k === "arrowdown" ? by : 0;
      change((l) => l.map((f) => { if (!picked.includes(f.uid)) return f; const s = version.pages[f.page]!; return place(e.altKey ? { ...f, w: Math.max(8 / s.width, f.w + dx / s.width), h: Math.max(8 / s.height, f.h + dy / s.height) } : { ...f, x: f.x + dx / s.width, y: f.y + dy / s.height }); }));
    }
  };
  const visiblePage = () => {
    const boxes = [...(area.current?.querySelectorAll<HTMLElement>(".pdf-page") ?? [])];
    const middle = window.innerHeight / 2;
    return Math.max(0, boxes.findLastIndex((b) => b.getBoundingClientRect().top < middle));
  };
  const groups = [...new Set(Object.values(TYPES).map((t) => t.group))];
  return (
    <div className="editor" onKeyDown={keyboard}>
      <div className="side">
      <aside className="card inspector" aria-label="Field settings">
        {chosen.length === 0 ? <Empty title="No field selected">Choose a field to change its settings.</Empty> : <Inspector key={picked.join()} items={chosen} all={fields} people={people} pages={version.pages} patch={patch} />}
      </aside>
      <aside className="card palette" aria-label="Add fields">
        <Labelled label="Fields for"><select value={who ?? ""} onChange={(e) => { setWho(e.target.value || null); }}>{people.length === 0 && <option value="">Add people first</option>}{people.filter((p) => !["cc", "observe"].includes(p.action)).map((p) => <option key={p.uid} value={p.id ?? ""}>{p.name}</option>)}</select></Labelled>
        <p className="muted small">Drag a field onto the page, or choose it and click the page. With the keyboard, press Enter to add it to the current page.</p>
        <p className="muted small">Arrow keys move a selected field, Alt and arrows change its size, and Shift makes bigger steps.</p>
        {groups.map((g) => (
          <div key={g}><h2>{g}</h2><div className="tools">{Object.entries(TYPES).filter(([key, t]) => t.group === g && (!signed || key === "digital_signature")).map(([key, t]) => (
            <button key={key} type="button" className={`tool c${color.get(who) ?? 0}`} aria-pressed={tool === key} draggable
              onDragStart={(e) => { e.dataTransfer.setData("text/x-signet-field", key); e.dataTransfer.effectAllowed = "copy"; }}
              onClick={(e) => { if (e.detail === 0) add(key, visiblePage(), { x: 0.5, y: 0.5 }); else setTool(tool === key ? null : key); }}>{t.label}</button>))}</div></div>))}
        <FormFields doc={doc} fields={fields} who={who} add={(items) => change((l) => [...l, ...items])} />
      </aside>
      </div>
      <div className="work">
        <div className="viewer-bar card">
          <button className="icon-btn" aria-label="Undo" disabled={!canUndo} onClick={undo}><Undo2 size={18} /></button><button className="icon-btn" aria-label="Redo" disabled={!canRedo} onClick={redo}><Redo2 size={18} /></button>
          <button className="icon-btn" aria-label="Snap to grid" aria-pressed={grid} onClick={() => setGrid(!grid)}><Grid3x3 size={18} /></button>
          <button className="icon-btn" aria-label="Align left edges" disabled={chosen.length < 2} onClick={() => align("left")}><AlignStartVertical size={18} /></button>
          <button className="icon-btn" aria-label="Align top edges" disabled={chosen.length < 2} onClick={() => align("top")}><AlignStartHorizontal size={18} /></button>
          <button className="icon-btn" aria-label="Align middles" disabled={chosen.length < 2} onClick={() => align("center")}><AlignCenterHorizontal size={18} /></button>
          <button className="icon-btn" aria-label="Duplicate" disabled={!chosen.length} onClick={() => paste(chosen, 0.02)}><Copy size={18} /></button>
          {version.pages.length > 1 && <button className="btn btn-sm" disabled={!chosen.length} onClick={() => paste(chosen.filter((f) => f.page === chosen[0]!.page), 0, version.pages.map((_, i) => i).filter((i) => i !== chosen[0]!.page))}>Copy to all pages</button>}
          <button className="icon-btn" aria-label="Delete selected fields" disabled={!chosen.length} onClick={() => { change((l) => l.filter((f) => !picked.includes(f.uid))); setPicked([]); }}><Trash2 size={18} /></button>
          <span className="right" /><select aria-label="Zoom" style={{ width: 90 }} value={zoom} onChange={(e) => setZoom(Number(e.target.value))}>{[0.5, 0.75, 1, 1.25, 1.5, 2].map((z) => <option key={z} value={z}>{z * 100}%</option>)}</select>
        </div>
        {signed && <p className="notice warn">This PDF already has a digital signature. Only certificate signature fields can be added, because anything else would break it.</p>}
        <div className={`sheet ${tool ? "placing" : ""}`} ref={area}>
          {error ? <p className="notice bad">{message(error)}</p> : room > 0 && version.pages.map((p, i) => (
            <PdfPage key={i} pdf={pdf} index={i} width={Math.round((p.width / widest) * base)} ratio={p.height / p.width}>
              <div className="layer" onPointerDown={(e) => select(e, i)} onDragOver={(e) => { if (e.dataTransfer.types.includes("text/x-signet-field")) e.preventDefault(); }}
                onDrop={(e) => { const type = e.dataTransfer.getData("text/x-signet-field"); if (!TYPES[type]) return; e.preventDefault(); const b = e.currentTarget.getBoundingClientRect(); add(type, i, { x: (e.clientX - b.left) / b.width, y: (e.clientY - b.top) / b.height }); }}>
                {fields.filter((f) => f.page === i).map((f) => (
                  <div key={f.uid} role="button" tabIndex={0} aria-pressed={picked.includes(f.uid)} aria-label={`${TYPES[f.type]?.label}: ${f.label || f.key}, page ${i + 1}`}
                    className={`placed c${f.recipient_id ? (color.get(f.recipient_id) ?? 0) : "none"} ${picked.includes(f.uid) ? "picked" : ""}`} style={boxStyle(f)}
                    onPointerDown={(e) => drag(e, f, false)} onFocus={(e) => { if (e.currentTarget.matches(":focus-visible") && !picked.includes(f.uid)) setPicked([f.uid]); }}>
                    <span>{f.label || f.key}{f.required && " *"}</span>
                    {picked.length === 1 && picked[0] === f.uid && f.h * p.height < BIG * 5 && <i className="handle" onPointerDown={(e) => drag(e as unknown as Pointer<HTMLElement>, f, true)} />}
                  </div>))}
                {band?.page === i && <div className="band" style={boxStyle(band)} />}
                {guides?.page === i && guides.x !== null && <div className="guide v" style={{ left: `${guides.x * 100}%` }} />}{guides?.page === i && guides.y !== null && <div className="guide h" style={{ top: `${guides.y * 100}%` }} />}
              </div>
            </PdfPage>))}
        </div>
      </div>
    </div>
  );
}
export const boxStyle = (f: { x: number; y: number; w: number; h: number }): CSSProperties => ({ left: `${f.x * 100}%`, top: `${f.y * 100}%`, width: `${f.w * 100}%`, height: `${f.h * 100}%` });

/** Offer the fillable fields that the PDF already contains. */
function FormFields({ doc, fields, who, add }: { doc: Doc; fields: Draft[]; who: string | null; add: (items: Draft[]) => void }) {
  const found = useQuery({ queryKey: ["form-fields", doc.current_version!.sha256], queryFn: () => api.get<{ source_name: string; type: string; page: number; x: number; y: number; w: number; h: number; options: string[] | null; required: boolean; max_length: number | null; tooltip: string | null; filled: boolean }[]>(`/documents/${doc.id}/form-fields`), staleTime: Infinity });
  const used = new Set(fields.map((f) => f.source_name));
  const open = found.data?.filter((f) => !f.filled && !used.has(f.source_name)) ?? [];
  if (!open.length) return null;
  return (
    <div className="notice"><div><p>This PDF has {open.length} fillable {open.length === 1 ? "field" : "fields"}.</p>
      <button className="btn btn-sm" disabled={!who} onClick={() => {
        const taken = new Set(fields.map((f) => f.key));
        add(open.map((f) => {
          let key = f.source_name.replace(/[{}]/g, "").slice(0, 70) || "Field";
          for (let i = 2; taken.has(key); i++) key = `${key.replace(/ \d+$/, "")} ${i}`;
          taken.add(key);
          return { uid: uid(), id: null, key, label: f.tooltip?.slice(0, 200) ?? null, type: f.type === "dropdown" && !f.options?.length ? "text" : f.type, page: f.page, x: f.x, y: f.y, w: f.w, h: f.h, required: f.required, recipient_id: who, source_name: f.source_name, config: { ...(f.options?.length ? { options: f.options } : {}), ...(f.max_length ? { max_length: f.max_length } : {}), ...(f.type === "radio" ? { group: f.source_name.split(".")[0] } : {}) } };
        }));
      }}>Use these fields</button></div></div>
  );
}

function Inspector({ items, all, people, pages, patch }: { items: Draft[]; all: Draft[]; people: Person[]; pages: PageSize[]; patch: (p: Partial<Draft>) => void }) {
  const f = items[0]!, one = items.length === 1, t = TYPES[f.type]!;
  const [key, setKey] = useState(f.key);
  const conf = (c: Record<string, unknown>) => patch({ config: Object.fromEntries(Object.entries({ ...f.config, ...c }).filter(([, v]) => v !== null && v !== "" && v !== undefined)) });
  const taken = all.some((x) => x.key === key.trim() && x.uid !== f.uid), badKey = !key.trim() || /[{}]/.test(key) || taken;
  const textual = !["checkbox", "radio", "signature", "initials", "digital_signature", "attachment", "stamp"].includes(f.type);
  return (
    <form onSubmit={(e) => e.preventDefault()}>
      <header><h2>{one ? t.label : `${items.length} fields`}</h2></header>
      <Labelled label="Filled by"><select value={f.recipient_id ?? ""} onChange={(e) => patch({ recipient_id: e.target.value || null })}><option value="">{f.type === "readonly" || f.type === "stamp" ? "Nobody, set when sent" : "Choose a person"}</option>{people.filter((p) => p.id && !["cc", "observe"].includes(p.action)).map((p) => <option key={p.uid} value={p.id!}>{p.name}</option>)}</select></Labelled>
      <Check label="Required" checked={f.required} onChange={(required) => patch({ required })} />
      {one && (
        <>
          <Labelled label="Name" hint={badKey ? <span className="late">{taken ? "Another field has this name." : "Enter a name without braces."}</span> : "Used in rules, formulas and exports"}><input value={key} maxLength={80} aria-invalid={badKey} onChange={(e) => { setKey(e.target.value); const v = e.target.value.trim(); if (v && !/[{}]/.test(v) && !all.some((x) => x.key === v && x.uid !== f.uid)) patch({ key: v }); }} /></Labelled>
          <Labelled label="Label for the signer"><input value={f.label ?? ""} maxLength={200} onChange={(e) => patch({ label: e.target.value || null })} /></Labelled>
          <Labelled label="Help text"><input value={f.config.tooltip ?? ""} maxLength={300} onChange={(e) => conf({ tooltip: e.target.value })} /></Labelled>
          {t.input && !["checkbox", "radio", "attachment"].includes(f.type) && <>
            <Labelled label={f.type.includes("date") ? "Default date" : "Default value"}><input type={f.type === "date" || f.type === "custom_date" ? "date" : "text"} value={f.config.default ?? ""} onChange={(e) => conf({ default: e.target.value })} /></Labelled>
            {!f.type.includes("date") && f.type !== "dropdown" && <Labelled label="Placeholder"><input value={f.config.placeholder ?? ""} onChange={(e) => conf({ placeholder: e.target.value })} /></Labelled>}
            <Check label="Signer cannot change it" checked={!!f.config.read_only} onChange={(read_only) => conf({ read_only: read_only || null })} /></>}
          {f.type === "readonly" && <Labelled label="Text"><input value={f.config.default ?? ""} onChange={(e) => conf({ default: e.target.value })} /></Labelled>}
          {f.type === "dropdown" && <Labelled label="Options, one per line"><textarea rows={4} defaultValue={f.config.options?.join("\n")} onChange={(e) => conf({ options: [...new Set(e.target.value.split("\n").map((x) => x.trim()).filter(Boolean))] })} /></Labelled>}
          {f.type === "radio" && <Labelled label="Group" hint="Only one button of a group can be chosen"><input value={f.config.group ?? ""} onChange={(e) => conf({ group: e.target.value })} /></Labelled>}
          {f.type === "calculated" && <Labelled label="Formula" hint="For example {Quantity} * {Unit price}"><textarea rows={2} value={f.config.formula ?? ""} onChange={(e) => conf({ formula: e.target.value })} /></Labelled>}
          {["number", "currency"].includes(f.type) && <div className="form-grid"><Labelled label="Lowest"><input type="number" value={f.config.min ?? ""} onChange={(e) => conf({ min: e.target.value === "" ? null : Number(e.target.value) })} /></Labelled><Labelled label="Highest"><input type="number" value={f.config.max ?? ""} onChange={(e) => conf({ max: e.target.value === "" ? null : Number(e.target.value) })} /></Labelled></div>}
          {["text", "multiline", "comments", "custom"].includes(f.type) && <><Labelled label="Character limit"><input type="number" min={1} max={5000} value={f.config.max_length ?? ""} onChange={(e) => conf({ max_length: e.target.value === "" ? null : Number(e.target.value) })} /></Labelled>
            <Labelled label="Pattern" hint="Regular expression, for example [A-Z]{2}\d{6}"><input className="mono" value={f.config.pattern ?? ""} maxLength={200} onChange={(e) => conf({ pattern: e.target.value })} /></Labelled>
            {f.config.pattern && <Labelled label="Message when it does not match"><input value={f.config.pattern_message ?? ""} onChange={(e) => conf({ pattern_message: e.target.value })} /></Labelled>}</>}
          <Condition label="Show only if" value={f.config.visible_if} fields={all.filter((x) => x.uid !== f.uid && x.recipient_id === f.recipient_id)} onChange={(visible_if) => conf({ visible_if })} />
          <Condition label="Required only if" value={f.config.required_if} fields={all.filter((x) => x.uid !== f.uid && x.recipient_id === f.recipient_id)} onChange={(required_if) => conf({ required_if })} />
        </>
      )}
      {one && <fieldset className="condition"><legend className="label">Position and size, in points</legend><div className="form-grid">{([["x", "From the left", "width"], ["y", "From the top", "height"], ["w", "Width", "width"], ["h", "Height", "height"]] as const).map(([k, n, side]) => {
        const whole = pages[f.page]![side];
        return <Labelled key={k} label={n}><input type="number" min={k === "w" || k === "h" ? 8 : 0} max={Math.round(whole)} value={Math.round(f[k] * whole)} onChange={(e) => { if (e.target.value === "") return; const v = Math.max(k === "w" || k === "h" ? 8 : 0, Number(e.target.value)) / whole; patch(place({ ...f, [k]: v })); }} /></Labelled>;
      })}</div></fieldset>}
      {textual && <>
        {["date", "custom_date", "date_signed", "current_date"].includes(f.type) && <Labelled label="Date format"><select value={f.config.date_format ?? "iso"} onChange={(e) => conf({ date_format: e.target.value })}><option value="iso">2026-12-31</option><option value="us">12/31/2026</option><option value="eu">31/12/2026</option><option value="medium">31 Dec 2026</option><option value="long">31 December 2026</option></select></Labelled>}
        <div className="form-grid"><Labelled label="Text size"><input type="number" min={5} max={48} value={f.config.font_size ?? ""} placeholder="Fits" onChange={(e) => conf({ font_size: e.target.value === "" ? null : Number(e.target.value) })} /></Labelled>
          <Labelled label="Alignment"><select value={f.config.align ?? "left"} onChange={(e) => conf({ align: e.target.value })}><option value="left">Left</option><option value="center">Center</option><option value="right">Right</option></select></Labelled>
          <Labelled label="Text color"><input type="color" value={f.config.color ?? "#000000"} onChange={(e) => conf({ color: e.target.value })} /></Labelled></div></>}
    </form>
  );
}

const OPS: [string, string][] = [["eq", "is"], ["ne", "is not"], ["is_not_empty", "is filled"], ["is_empty", "is empty"], ["contains", "contains"], ["gt", "is more than"], ["lt", "is less than"]];
function Condition({ label, value, fields, onChange }: { label: string; value?: Logic; fields: Draft[]; onChange: (l: Logic | null) => void }) {
  const rule = value?.rules[0];
  if (!fields.length) return null;
  const set = (p: { field?: string; op?: string; value?: string }) => onChange({ match: "all", rules: [{ field: rule?.field ?? `field.${fields[0]!.key}`, op: rule?.op ?? "eq", value: rule?.value ?? "", ...p }] });
  return (
    <fieldset className="condition"><legend className="label">{label}</legend>
      <select aria-label={`${label}: field`} value={rule?.field ?? ""} onChange={(e) => (e.target.value ? set({ field: e.target.value }) : onChange(null))}><option value="">No condition</option>{fields.map((f) => <option key={f.uid} value={`field.${f.key}`}>{f.label || f.key}</option>)}</select>
      {rule && <><select aria-label={`${label}: comparison`} value={rule.op} onChange={(e) => set({ op: e.target.value })}>{OPS.map(([k, n]) => <option key={k} value={k}>{n}</option>)}</select>{!rule.op.endsWith("empty") && <input aria-label={`${label}: value`} value={String(rule.value ?? "")} placeholder="Value, or true for a ticked box" onChange={(e) => set({ value: e.target.value })} />}</>}
    </fieldset>
  );
}

// ------------------------------------------------------------------ pages

function Pages({ doc, flush, hasFields, onChanged }: { doc: Doc; flush: () => Promise<boolean>; hasFields: boolean; onChanged: () => Promise<void> }) {
  const version = doc.current_version!;
  const { pdf } = usePdf(`/documents/${doc.id}/versions/${version.number}/content`, null, version.sha256);
  const initial = useMemo(() => version.pages.map((_, index) => ({ index, rotate: 0 })), [version]);
  const [pages, setPages] = useState(initial);
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [from, setFrom] = useState<number | null>(null);
  const [busy, run] = useAction();
  const go = useNavigate();
  const signed = version.signatures.length > 0;
  const move = (a: number, b: number) => { if (b < 0 || b >= pages.length || a === b) return; const l = [...pages]; l.splice(b, 0, ...l.splice(a, 1)); setPages(l); setPicked(new Set([b])); };
  const only = picked.size === 1 ? [...picked][0]! : null;
  const changed = pages !== initial;
  if (signed) return <p className="notice warn">Pages of a digitally signed PDF cannot be changed, because that would break its signature.</p>;
  return (
    <div className="card">
      <header><h2>Pages</h2><div className="row">
        <button className="btn btn-sm" disabled={!picked.size} onClick={() => setPages(pages.map((p, i) => (picked.has(i) ? { ...p, rotate: (p.rotate + 90) % 360 } : p)))}><RotateCw size={16} aria-hidden />Rotate</button>
        <button className="btn btn-sm" disabled={!only} onClick={() => move(only!, only! - 1)}>Move earlier</button>
        <button className="btn btn-sm" disabled={only === null || only === pages.length - 1} onClick={() => move(only!, only! + 1)}>Move later</button>
        <button className="btn btn-sm" disabled={!picked.size || picked.size === pages.length} onClick={() => { setPages(pages.filter((_, i) => !picked.has(i))); setPicked(new Set()); }}>Remove</button>
        <button className="btn btn-sm" disabled={!picked.size || busy} onClick={() => void run(async () => { const d = await api.post<Doc>(`/documents/${doc.id}/extract`, { pages: pages.filter((_, i) => picked.has(i)) }); go(`/documents/${d.id}`); }, "Copied to a new draft.")}>Copy to a new document</button>
        <button className="btn btn-sm" disabled={!changed} onClick={() => { setPages(initial); setPicked(new Set()); }}>Undo changes</button>
        <button className="btn btn-sm primary" disabled={!changed || busy} onClick={() => void run(async () => { if (!(await flush())) throw new ApiError(409, "unsaved", "Fix the unsaved changes first."); await api.put(`/documents/${doc.id}/pages`, { pages }); await onChanged(); window.location.reload(); })}>Save pages</button></div></header>
      <p className="muted small">Select pages to rotate, remove or copy them. Drag a page to move it, or select one and use the buttons. The original file stays in the version history.{hasFields && " Check your fields after changing pages."}</p>
      <div className="page-grid">{pages.map((p, i) => { const s = version.pages[p.index]!; const side = p.rotate % 180 !== 0; return (
        <button key={p.index} className={`page-card ${picked.has(i) ? "picked" : ""}`} aria-pressed={picked.has(i)} draggable onDragStart={() => setFrom(i)} onDragOver={(e) => e.preventDefault()} onDrop={() => { if (from !== null) move(from, i); setFrom(null); }}
          onClick={() => { const n = new Set(picked); if (!n.delete(i)) n.add(i); setPicked(n); }} onKeyDown={(e) => { if (e.key === "ArrowLeft") { e.preventDefault(); move(i, i - 1); } if (e.key === "ArrowRight") { e.preventDefault(); move(i, i + 1); } }}>
          <PdfPage pdf={pdf} index={p.index} width={side ? 150 : 130} ratio={side ? s.width / s.height : s.height / s.width} rotate={p.rotate} label={`Page ${p.index + 1}`} /><span className="small">{i + 1}{p.index !== i && ` (was ${p.index + 1})`}</span></button>); })}</div>
    </div>
  );
}

// ------------------------------------------------------------------ send

function Send({ doc, people, setPeople, fields, flush, onDirty }: { doc: Doc; people: Person[]; setPeople: (f: (p: Person[]) => Person[]) => void; fields: Draft[]; flush: () => Promise<boolean>; onDirty: (d: boolean) => void }) {
  const { can } = useSession();
  const client = useQueryClient();
  const go = useNavigate();
  const [busy, run] = useAction();
  const structure = useStructure();
  const key = useRef(crypto.randomUUID());
  const legalSend = useLegalSend();
  const workflows = useQuery({ queryKey: ["workflows"], queryFn: () => api.get<Workflow[]>("/workflows"), enabled: can("workflow.view") });
  const [params] = useSearchParams();
  const [templating, setTemplating] = useState<Doc | null>(null);
  const [flow, setFlow] = useState(doc.workflow_version_id ?? "");
  // Drafts for editing a template hold stand-ins instead of people, so they are never sent.
  const forTemplate = params.has("template") || people.some((p) => p.email.endsWith("@role.example"));
  const asks = workflows.data?.find((w) => w.published?.id === flow)?.asks ?? [];
  const appoint = (key: string, who: string) => { onDirty(true); setPeople((l) => l.map((p) => (p.uid === who ? { ...p, role_key: key } : p.role_key === key ? { ...p, role_key: "" } : p))); };
  const usable = workflows.data?.filter((w) => w.active && w.published) ?? [];
  const local = (v: string | null) => { if (!v) return ""; const d = new Date(v); return new Date(d.getTime() - d.getTimezoneOffset() * 60_000).toISOString().slice(0, 16); };
  const save = async (form: HTMLFormElement) => {
    const v = Object.fromEntries([...new FormData(form)].map(([k, x]) => [k, String(x).trim() || null])) as Record<string, string | null>;
    if (!(await flush())) throw new ApiError(409, "unsaved", "Some changes could not be saved. Check the people and fields first.");
    const metadata = Object.fromEntries((v.metadata ?? "").split("\n").map((l) => l.split(/:(.*)/s)).filter((p) => p[0]?.trim() && p[1]?.trim()).map((p) => [p[0]!.trim(), p[1]!.trim()]));
    await api.patch(`/documents/${doc.id}`, { title: v.title, message: v.message, doc_type: v.doc_type, classification_id: v.classification_id, department_id: v.department_id, amount: v.amount, currency: v.currency, effective_date: v.effective_date, expiration_date: v.expiration_date, due_at: v.due_at ? new Date(v.due_at).toISOString() : null, metadata });
    await api.put(`/documents/${doc.id}/workflow`, { workflow_version_id: flow || null });
    onDirty(false);
  };
  const form = useRef<HTMLFormElement>(null);
  const missing = people.filter((p) => p.action === "sign" && !fields.some((f) => f.recipient_id === p.id && ["signature", "initials", "digital_signature"].includes(f.type)));
  const loose = fields.filter((f) => !f.recipient_id && !["readonly", "stamp"].includes(f.type));
  return (
    <>
    <form ref={form} className="split" onChange={() => onDirty(true)} onSubmit={(e) => { e.preventDefault(); void run(async () => { await save(form.current!); await legalSend((confirmed) => api.once(`/documents/${doc.id}/send`, confirmed ? `${key.current}-confirmed` : key.current, { confirm_legal: confirmed })); await client.invalidateQueries(); go(`/documents/${doc.id}`); }, "Document sent."); }}>
      <div className="card"><header><h2>Details</h2></header><div className="form-grid">
        <Labelled wide label="Title"><input name="title" defaultValue={doc.title} required maxLength={300} /></Labelled>
        <Labelled wide label="Message to recipients"><textarea name="message" rows={4} maxLength={4000} defaultValue={doc.message ?? ""} /></Labelled>
        <Labelled label="Classification"><select name="classification_id" defaultValue={doc.classification_id} key={structure.data ? "a" : "b"}>{structure.data?.classifications.filter((c) => c.enabled || c.id === doc.classification_id).map((c) => <option key={c.id} value={c.id}>{c.name}</option>) ?? <option value={doc.classification_id}>{doc.classification.name}</option>}</select></Labelled>
        <Labelled label="Department"><select name="department_id" defaultValue={doc.department_id ?? ""} key={structure.data ? "c" : "d"}><option value="">None</option>{structure.data?.departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></Labelled>
        <Labelled label="Document type"><input name="doc_type" maxLength={80} defaultValue={doc.doc_type ?? ""} placeholder="For example Contract" /></Labelled>
        <Labelled label="Deadline"><input name="due_at" type="datetime-local" defaultValue={local(doc.due_at)} /></Labelled>
        <Labelled label="Effective date" hint="Separate from the signing dates, which the server sets"><input name="effective_date" type="date" defaultValue={doc.effective_date ?? ""} /></Labelled>
        <Labelled label="Expires on" hint="Open tasks end on this day"><input name="expiration_date" type="date" defaultValue={doc.expiration_date ?? ""} /></Labelled>
        <Labelled label="Amount"><input name="amount" type="number" step="0.01" defaultValue={doc.amount ?? ""} /></Labelled>
        <Labelled label="Currency"><input name="currency" pattern="[A-Z]{3}" maxLength={3} placeholder="USD" defaultValue={doc.currency ?? ""} /></Labelled>
        <Labelled wide label="Additional information" hint="One per line, for example “Risk: high”. Workflows can use these values."><textarea name="metadata" rows={2} defaultValue={Object.entries(doc.metadata).map(([k, v]) => `${k}: ${v}`).join("\n")} /></Labelled>
      </div></div>
      <aside>
        <div className="card"><header><h2>Workflow</h2></header>
          <Labelled label="Route" hint={flow ? "The workflow decides the order and can add its own participants." : `People act ${doc.routing === "parallel" ? "at the same time" : "in the order of their steps"}.`}><select value={flow} onChange={(e) => setFlow(e.target.value)}><option value="">Use the order of people</option>{doc.workflow_version_id && !usable.some((w) => w.published!.id === doc.workflow_version_id) && <option value={doc.workflow_version_id}>Current workflow (outdated)</option>}{usable.map((w) => <option key={w.id} value={w.published!.id}>{w.name}</option>)}</select></Labelled>
          {asks.map((a) => <Labelled key={a.key} label={a.label} hint={people.some((p) => p.role_key === a.key) ? undefined : "The workflow needs somebody here. Add them under “People” first."}><select value={people.find((p) => p.role_key === a.key)?.uid ?? ""} onChange={(e) => appoint(a.key, e.target.value)}><option value="">Choose a person</option>{people.map((p) => <option key={p.uid} value={p.uid}>{p.name || p.email}</option>)}</select></Labelled>)}
        </div>
        <div className="card"><header><h2>Check before sending</h2></header>
          <ul className="list">{people.toSorted((a, b) => a.position - b.position).map((p) => <li key={p.uid}><span className="avatar" aria-hidden>{doc.routing === "parallel" ? "•" : p.position}</span><span className="grow"><strong>{p.name}</strong><span className="muted small">{words(p.action)} · {AUTH[p.auth_method]} · {fields.filter((f) => f.recipient_id === p.id).length} fields</span></span></li>)}</ul>
          {!people.length && !flow && <p className="notice warn">Add at least one person who signs or approves.</p>}
          {missing.length > 0 && <p className="notice warn">Place a signature field for {missing.map((p) => p.name).join(", ")}.</p>}
          {loose.length > 0 && <p className="notice warn">Choose who fills {loose.map((f) => `“${f.label || f.key}”`).join(", ")}.</p>}
          {forTemplate && <p className="notice">This draft is for a template, so it cannot be sent.</p>}
          <div className="actions"><button type="button" className="btn" disabled={busy} onClick={() => { if (form.current!.reportValidity()) void run(() => save(form.current!), "Draft saved."); }}>Save draft</button>
            {can("template.manage") && <button type="button" className="btn" disabled={busy} onClick={() => { if (form.current!.reportValidity()) void run(async () => { await save(form.current!); setTemplating(await api.get<Doc>(`/documents/${doc.id}`)); }); }}>Save as template</button>}
            {can("document.send") && !forTemplate && <button className="btn primary" disabled={busy}>{busy ? "Working…" : "Send"}</button>}</div>
        </div>
      </aside>
    </form>
      {templating && <SaveTemplate doc={templating} into={params.get("template")} onClose={() => setTemplating(null)} />}
    </>
  );
}
