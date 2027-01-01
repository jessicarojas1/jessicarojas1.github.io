/** Shared building blocks. */
import { ChevronLeft, ChevronRight, CircleAlert, CircleCheck, Inbox, X } from "lucide-react";
import { createContext, useCallback, useContext, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { createPortal } from "react-dom";
import { Link, useNavigate } from "react-router-dom";
import { ApiError, UserError, api, message } from "./api";
import { words } from "./format";
import type { Person } from "./types";

// ------------------------------------------------------------------ messages

interface Toast { id: number; text: string; bad: boolean }
interface Ask { title: string; text: ReactNode; action: string; danger?: boolean; reason?: string; cancel?: string;
  /** Runs while the question is open. When it fails, the question stays and keeps the text. */
  work?: (reason: string) => Promise<unknown>;
}
interface Feedback {
  ok: (text: string) => void;
  fail: (error: unknown) => void;
  /** Resolves to null when cancelled, otherwise to the reason ("" when none was asked). */
  ask: (question: Ask) => Promise<string | null>;
}
const Context = createContext<Feedback>(null!);
export const useFeedback = () => useContext(Context);

export { message };

// Everything outside an open dialog is hidden from assistive technology, so messages move into it.
let dialogs: HTMLElement[] = [];
const host = document.createElement("div");
document.body.append(host);
const setDialogs = (next: HTMLElement[]) => {
  dialogs = next;
  (dialogs.at(-1) ?? document.body).append(host);
  const tray = host.firstElementChild as HTMLElement | null; // moving an element closes its popover
  if (tray?.childElementCount && !tray.matches(":popover-open")) tray.showPopover();
};

export function FeedbackProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [question, setQuestion] = useState<(Ask & { done: (v: string | null) => void }) | null>(null);
  const next = useRef(0);
  const add = useCallback((text: string, bad: boolean) => {
    const id = next.current++;
    setToasts((t) => [...t.slice(-3), { id, text, bad }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), bad ? 9000 : 4500);
  }, []);
  const value = useMemo<Feedback>(() => ({
    ok: (text) => add(text, false),
    fail: (error) => {
      if (!(error instanceof ApiError || error instanceof UserError)) console.error(error);
      add(message(error), true);
    },
    ask: (q) => new Promise((done) => setQuestion({ ...q, done })),
  }), [add]);
  const [problem, setProblem] = useState<string | null>(null);
  const [working, setWorking] = useState(false);
  const answer = async (v: string | null) => {
    if (working) return;
    setProblem(null);
    if (v !== null && question?.work) {
      setWorking(true);
      try { await question.work(v); } catch (e) { return setProblem(message(e)); } finally { setWorking(false); }
    }
    question?.done(v);
    setQuestion(null);
  };
  const tray = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // Raise the messages above an open dialog, which the browser draws in its top layer.
    if (tray.current?.matches(":popover-open")) tray.current.hidePopover();
    if (toasts.length) tray.current?.showPopover();
  }, [toasts]);
  return (
    <Context value={value}>
      {children}
      {question && (
        <Modal title={question.title} onClose={() => void answer(null)} small>
          <form onSubmit={(e) => { e.preventDefault(); void answer(String(new FormData(e.currentTarget).get("reason") ?? "")); }}>
            <div className="prose">{question.text}</div>
            {question.reason && <Labelled label={question.reason}><textarea name="reason" required maxLength={1000} rows={3} autoFocus /></Labelled>}
            {problem && <p className="notice bad" role="alert">{problem}</p>}
            <Actions>
              <button type="button" className="btn" onClick={() => void answer(null)}>{question.cancel ?? "Cancel"}</button>
              <button className={`btn ${question.danger ? "danger" : "primary"}`} disabled={working} autoFocus={!question.reason}>{question.action}</button>
            </Actions>
          </form>
        </Modal>
      )}
      {createPortal(<div ref={tray} popover="manual" className="toasts" role="status" aria-live="polite">
        {toasts.map((t) => (
          <div key={t.id} className={`toast ${t.bad ? "bad" : ""}`} role={t.bad ? "alert" : undefined}>
            {t.bad ? <CircleAlert size={18} aria-hidden /> : <CircleCheck size={18} aria-hidden />}
            <span>{t.text}</span>
            <button className="icon-btn" aria-label="Dismiss" onClick={() => setToasts((x) => x.filter((y) => y.id !== t.id))}><X size={16} /></button>
          </div>
        ))}
      </div>, host)}
    </Context>
  );
}

/** Ask before a link inside the app, or closing the tab, throws away unsaved changes. */
export function useUnsaved(dirty: boolean, what: string) {
  const { ask } = useFeedback();
  const go = useNavigate();
  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    const click = (e: MouseEvent) => {
      const a = (e.target as Element | null)?.closest?.("a");
      if (!a?.href || a.target || a.download || a.origin !== window.location.origin || e.button || e.metaKey || e.ctrlKey || e.shiftKey) return;
      e.preventDefault();
      e.stopPropagation();
      void ask({ title: "Discard unsaved changes?", text: what, action: "Discard", cancel: "Keep editing", danger: true }).then((v) => { if (v !== null) go(a.pathname + a.search + a.hash); });
    };
    window.addEventListener("beforeunload", warn);
    document.addEventListener("click", click, true);
    return () => { window.removeEventListener("beforeunload", warn); document.removeEventListener("click", click, true); };
  }, [dirty, what, ask, go]);
}

/** Run an action once at a time, and report how it went. */
export function useAction(): [boolean, (work: () => Promise<unknown>, done?: string) => Promise<boolean>] {
  const { ok, fail } = useFeedback();
  const [busy, setBusy] = useState(false);
  const running = useRef(false);
  const run = useCallback(async (work: () => Promise<unknown>, done?: string) => {
    if (running.current) return false;
    running.current = true;
    setBusy(true);
    try {
      await work();
      if (done) ok(done);
      return true;
    } catch (e) {
      fail(e);
      return false;
    } finally {
      running.current = false;
      setBusy(false);
    }
  }, [ok, fail]);
  return [busy, run];
}

// ------------------------------------------------------------------ layout

export function Modal({ title, children, onClose, small, wide }: { title: string; children: ReactNode; onClose: () => void; small?: boolean; wide?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  // A layout effect, because its cleanup runs while the dialog is still in the page.
  useLayoutEffect(() => {
    const d = ref.current!, before = document.activeElement as HTMLElement | null;
    if (!d.open) d.showModal();
    setDialogs([...dialogs, d]);
    // Start in the first input rather than on the close button.
    d.querySelector<HTMLElement>(":is(input:not([type=hidden], [type=radio], [type=checkbox]), select, textarea):not([readonly], [data-quiet])")?.focus();
    return () => {
      setDialogs(dialogs.filter((x) => x !== d));
      d.close();
      const back = before?.isConnected && before !== document.body ? before : (dialogs.at(-1) ?? document.getElementById("main"));
      back?.focus({ preventScroll: true });
    };
  }, []);
  return (
    <dialog ref={ref} className={`modal ${small ? "small" : ""} ${wide ? "wide" : ""}`} aria-labelledby={id}
      onCancel={(e) => { if (e.target === e.currentTarget) { e.preventDefault(); onClose(); } }}>
      <header><h2 id={id}>{title}</h2><button type="button" className="icon-btn" aria-label="Close" onClick={onClose}><X size={20} /></button></header>
      <div className="modal-body">{children}</div>
    </dialog>
  );
}
export const Actions = ({ children }: { children: ReactNode }) => <div className="actions">{children}</div>;

export function Page({ title, crumbs = [], actions, children, intro }: { title: string; crumbs?: [string, string][]; actions?: ReactNode; intro?: ReactNode; children: ReactNode }) {
  useEffect(() => { document.title = `${title} · ${document.documentElement.dataset.app ?? "Signet"}`; }, [title]);
  return (
    <>
      <nav className="crumbs" aria-label="Breadcrumb" hidden={title === "Home"}>
        <Link to="/">Home</Link>
        {crumbs.map(([name, to]) => <span key={to}><ChevronRight size={14} aria-hidden /><Link to={to}>{name}</Link></span>)}
        <span aria-current="page"><ChevronRight size={14} aria-hidden />{title}</span>
      </nav>
      <div className="page-header">
        <div><h1 className="page-title">{title}</h1>{intro && <p className="muted">{intro}</p>}</div>
        {actions && <div className="page-actions">{actions}</div>}
      </div>
      {children}
    </>
  );
}

export function Empty({ title, children, icon }: { title: string; children?: ReactNode; icon?: ReactNode }) {
  return <div className="empty-state-sm">{icon ?? <Inbox size={28} aria-hidden />}<strong>{title}</strong>{children && <div>{children}</div>}</div>;
}

interface Loadable<T> { data: T | undefined; error: unknown; refetch: () => unknown }
/** Loading, error and content of one request. */
export function Load<T>({ from, children, rows = 4 }: { from: Loadable<T>; children: (data: T) => ReactNode; rows?: number }) {
  if (from.data !== undefined) return <>{children(from.data)}</>;
  if (from.error) return <Empty title={message(from.error)} icon={<CircleAlert size={28} aria-hidden />}><button className="btn" onClick={() => void from.refetch()}>Try again</button></Empty>;
  return <div className="skeletons" role="status" aria-label="Loading">{Array.from({ length: rows }, (_, i) => <div key={i} className="skeleton" />)}</div>;
}

export function Labelled({ label, hint, children, wide }: { label: string; hint?: ReactNode; children: ReactNode; wide?: boolean }) {
  return <label className={`field ${wide ? "wide" : ""}`}><span className="label">{label}</span>{children}{hint && <span className="hint">{hint}</span>}</label>;
}
export function Check({ label, checked, onChange, hint, name }: { label: ReactNode; checked: boolean; onChange: (on: boolean) => void; hint?: string; name?: string }) {
  return <label className="check"><input type="checkbox" name={name} checked={checked} onChange={(e) => onChange(e.target.checked)} /><span>{label}{hint && <span className="hint">{hint}</span>}</span></label>;
}

/** Values of an uncontrolled form. Empty text becomes null. Passwords are kept exactly. */
export function formValues(e: FormEvent<HTMLFormElement>): Record<string, string | null> {
  e.preventDefault();
  return Object.fromEntries([...new FormData(e.currentTarget)].map(([k, v]) => [k, typeof v !== "string" || !v.trim() ? null : /password/.test(k) ? v : v.trim()]));
}

const TONES: Record<string, string> = {
  completed: "good", published: "good", active: "good", done: "good", sent: "info", viewed: "info", pending_review: "info",
  pending_approval: "info", pending_signature: "info", partially_approved: "info", partially_signed: "info", submitted: "info", running: "info",
  changes_requested: "warn", returned: "warn", recalled: "warn", expired: "bad", rejected: "bad", declined: "bad", voided: "bad", cancelled: "bad",
  overdue: "bad", failed: "bad", dead: "bad", locked: "bad", disabled: "bad",
};
export const Status = ({ value, label }: { value: string; label?: string }) => <span className={`badge ${TONES[value] ?? ""}`}>{label ?? words(value)}</span>;

export function Pager({ page, size, total, onPage }: { page: number; size: number; total: number; onPage: (p: number) => void }) {
  const last = Math.max(1, Math.ceil(total / size));
  if (last === 1) return null;
  return (
    <nav className="pager" aria-label="Pages">
      <span className="muted">{(page - 1) * size + 1} to {Math.min(page * size, total)} of {total}</span>
      <button className="icon-btn" aria-label="Previous page" disabled={page <= 1} onClick={() => onPage(page - 1)}><ChevronLeft size={18} /></button>
      <button className="icon-btn" aria-label="Next page" disabled={page >= last} onClick={() => onPage(page + 1)}><ChevronRight size={18} /></button>
    </nav>
  );
}

/** A table that may be wider than the screen. It takes the keyboard focus only while it has to scroll. */
export function Wide({ children, tall }: { children: ReactNode; tall?: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  const [scrolls, setScrolls] = useState(false);
  useEffect(() => {
    const box = ref.current!;
    const look = new ResizeObserver(() => setScrolls(box.scrollWidth > box.clientWidth || box.scrollHeight > box.clientHeight));
    look.observe(box);
    look.observe(box.firstElementChild!);
    return () => look.disconnect();
  }, []);
  return <div ref={ref} className={`table-wrap ${tall ? "tall" : ""}`} {...(scrolls && { tabIndex: 0, role: "group", "aria-label": "Table, scroll to see all of it" })}>{children}</div>;
}

export function Tabs({ value, items, onChange, label }: { value: string; items: [string, string][]; onChange: (v: string) => void; label: string }) {
  return (
    <div className="tabs" role="group" aria-label={label}>
      {items.map(([key, name]) => <button key={key} type="button" aria-pressed={value === key} onClick={() => onChange(key)}>{name}</button>)}
    </div>
  );
}

// ------------------------------------------------------------------ people

/** Type a name or email and choose a colleague. */
export function PersonPicker({ onPick, label, placeholder = "Name or email" }: { onPick: (p: Person) => void; label: string; placeholder?: string }) {
  const [text, setText] = useState("");
  const [found, setFound] = useState<Person[] | null>(null);
  const [at, setAt] = useState(0);
  const [problem, setProblem] = useState<string | null>(null);
  const id = useId();
  useEffect(() => {
    setFound(null);
    setProblem(null);
    if (text.trim().length < 2) return;
    let live = true;
    const timer = setTimeout(() => {
      api.get<Person[]>(`/people?q=${encodeURIComponent(text.trim())}`).then((r) => { if (live) { setFound(r); setAt(0); } }, (e) => { if (live) setProblem(message(e)); });
    }, 200);
    return () => { live = false; clearTimeout(timer); };
  }, [text]);
  const pick = (p: Person) => { onPick(p); setText(""); };
  return (
    <div className="picker">
      <input type="search" role="combobox" aria-label={label} aria-expanded={!!found} aria-controls={id} aria-autocomplete="list"
        aria-activedescendant={found?.[at] ? `${id}-${at}` : undefined} autoComplete="off" placeholder={placeholder} value={text} onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (!found?.length) return;
          if (e.key === "ArrowDown") { e.preventDefault(); setAt((at + 1) % found.length); }
          else if (e.key === "ArrowUp") { e.preventDefault(); setAt((at + found.length - 1) % found.length); }
          else if (e.key === "Enter") { e.preventDefault(); pick(found[at]!); }
          else if (e.key === "Escape") { e.stopPropagation(); setText(""); }
        }} />
      {problem && <span className="hint late" role="alert">{problem}</span>}
      {found && (
        <ul id={id} role="listbox" aria-label={label}>
          {found.length === 0 && <li className="muted">No colleague found</li>}
          {found.map((p, i) => (
            <li key={p.id} id={`${id}-${i}`} role="option" aria-selected={i === at} onMouseDown={(e) => { e.preventDefault(); pick(p); }}>
              <strong>{p.name}</strong><span className="muted">{[p.job_title, p.department, p.email].filter(Boolean).join(" · ")}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
