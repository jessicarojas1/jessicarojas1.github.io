/** Opening a personal link, and acting on a document. Colleagues use the same page with their account. */
import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, ChevronDown, FileCheck2, Lock, Paperclip } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, Navigate, useLocation, useParams } from "react-router-dom";
import { ApiError, api, download } from "../api";
import type { Auth } from "../api";
import { CertificateProblem, fromBase64, openIdentity } from "../certificate";
import type { Identity } from "../certificate";
import { TYPES } from "../fields";
import { dateTime, due, localZone, words } from "../format";
import { PrivacyNotice, useLegalRequest } from "../legal";
import { PdfPage, usePdf, useWidth } from "../pdf";
import { isRequired, isVisible } from "../rules";
import { Logo, applyBranding, useSession } from "../session";
import { NONE, SignaturePad, picture } from "../SignaturePad";
import type { Mark, Saved } from "../SignaturePad";
import { Popover } from "../Shell";
import type { Branding, Field, PageSize } from "../types";
import { Actions, Check, Labelled, Load, Modal, PersonPicker, message, useAction, useFeedback, useUnsaved } from "../ui";
import { boxStyle } from "./Prepare";

type SignField = Field & { id: string; automatic: string | null };
interface State {
  recipient: { id: string; name: string; email: string; action: string; status: string; external: boolean };
  document: { id: string; title: string; message: string | null; status: string; sender: string; pages: PageSize[]; sha256: string; completed: boolean; finalizing: boolean; can_download: boolean };
  task: { id: string; kind: string; due_at: string | null } | null; fields: SignField[]; attachments: { field_id: string; filename: string }[];
  consent: { text: string; hash: string; given: boolean }; privacy: string | null; can_delegate: boolean; auth_method: string; max_upload_mb: number; branding: Branding;
}
interface Opened { recipient_id: string; session: string | null; requires: string | null; branding: Branding; privacy?: string | null; email_hint?: string }
const VERB: Record<string, string> = { signature: "Sign", approval: "Approve", review: "Mark as reviewed", acknowledge: "Acknowledge" };
const DONE: Record<string, string> = { sign: "signed", approve: "approved", review: "reviewed", acknowledge: "acknowledged" };

/** Colleagues get back to the app through the logo. Guests have no other page here. */
const HomeLogo = ({ s, auth }: { s: State; auth: Auth }) => auth ? <Logo brand={s.branding} /> : <Link to="/" className="home"><Logo brand={s.branding} /><span className="sr-only"> home page</span></Link>;

// ------------------------------------------------------------------ personal link

export function OpenLink() {
  const { hash } = useLocation();
  const token = hash.slice(1);
  const [opened, setOpened] = useState<Opened | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [sent, setSent] = useState(0);
  const [code, setCode] = useState("");
  const [tries, setTries] = useState(0);
  const [busy, setBusy] = useState(false);
  const slot = `signer:${token.slice(-16)}`;
  const enter = (got: Opened) => { applyBranding(got.branding ?? {}); setOpened(got); if (got.session) sessionStorage.setItem(slot, JSON.stringify(got)); };
  useEffect(() => {
    document.title = "Open document";
    if (!token.startsWith("sl_")) return setError(new ApiError(404, "link", "This link is incomplete. Copy the whole address from your email."));
    // A reload in the same tab continues the session that was already confirmed.
    const kept = sessionStorage.getItem(slot);
    if (kept) return enter(JSON.parse(kept) as Opened);
    setError(null);
    api.post<Opened>("/signing/open", { token }).then(enter, setError);
  }, [token, tries]); // eslint-disable-line react-hooks/exhaustive-deps
  const expired = useCallback(() => { sessionStorage.removeItem(slot); window.location.reload(); }, [slot]);
  if (opened?.session) return <Signing id={opened.recipient_id} auth={`Signer ${opened.session}`} onExpired={expired} />;
  const act = async (work: () => Promise<unknown>) => { setBusy(true); setError(null); try { await work(); } catch (e) { setError(e); } finally { setBusy(false); } };
  const otp = opened?.requires === "email_otp";
  return (
    <main className="center"><div className="panel">
      {opened && <Logo brand={opened.branding} />}
      <h1>{opened ? "Confirm that it is you" : error ? (error instanceof ApiError && (error.status === 0 || error.status >= 500) ? "The document could not be opened" : "This link does not work") : "Opening…"}</h1>
      {error ? <p className="notice bad" role="alert">{message(error)}</p> : null}
      {!opened && error instanceof ApiError && (error.status === 0 || error.status >= 500) && <button className="btn primary" onClick={() => setTries(tries + 1)}>Try again</button>}
      {opened && otp && !sent && <div className="stack"><p>We will email a one-time code to <strong>{opened.email_hint}</strong>.</p><button className="btn primary" disabled={busy} onClick={() => void act(async () => { await api.post("/signing/code", { token }); setSent(1); })}>Email me a code</button></div>}
      {opened && (!otp || sent) && (
        <form onSubmit={(e) => { e.preventDefault(); void act(async () => enter({ ...opened, ...(await api.post<Opened>("/signing/verify", { token, code })) })); }}>
          <Labelled label={otp ? "Code from the email" : "Access code"} hint={otp ? "The code is valid for 10 minutes. Check your spam folder if it does not arrive." : "The sender gives you this code separately."}>
            <input value={code} onChange={(e) => setCode(e.target.value)} autoFocus required autoComplete="one-time-code" inputMode={otp ? "numeric" : "text"} maxLength={64} /></Labelled>
          <button className="btn primary" disabled={busy}>Continue</button>
          {otp && <button type="button" className="btn quiet" disabled={busy} onClick={() => void act(async () => { await api.post("/signing/code", { token }); setCode(""); setSent((n) => n + 1); })}>Send a new code</button>}{sent > 1 && !error && <p role="status" className="muted">We sent a new code. Older codes no longer work.</p>}
        </form>
      )}
      {opened && <PrivacyNotice text={opened.privacy} />}
    </div></main>
  );
}

export function SignTask() {
  const { id = "" } = useParams();
  const { me, ready } = useSession();
  const at = useLocation();
  if (!ready) return <div className="center" role="status">Loading…</div>;
  if (!me) return <Navigate to="/login" replace state={{ from: at.pathname }} />;
  return <Signing id={id} auth={null} onExpired={() => window.location.reload()} />;
}

// ------------------------------------------------------------------ signing

function Signing({ id, auth, onExpired }: { id: string; auth: Auth; onExpired: () => void }) {
  const state = useQuery({
    queryKey: ["signing", id], queryFn: () => api.get<State>(`/signing/${id}`, auth), staleTime: Infinity,
    refetchInterval: (q) => (q.state.data && !q.state.data.task && !q.state.data.document.completed ? 8000 : false),
  });
  useEffect(() => { if (state.data) { applyBranding(state.data.branding); document.title = state.data.document.title; } }, [state.data]);
  const { me } = useSession();
  const gone = state.error instanceof ApiError && state.error.status === 401;
  if (!state.data) return <main className="center"><div className="panel">{gone ? <><h1>Your session has ended</h1><p>For your safety you have to confirm your identity again.</p><div className="stack"><button className="btn primary" onClick={onExpired}>Continue</button></div></> : <><Load from={state}>{() => null}</Load>{!auth && me && state.error ? <p className="muted">You are signed in as {me.email}. If the email went to another address, sign out and use that account. <a href="/">Go to home</a></p> : null}</>}</div></main>;
  const s = state.data;
  if (!s.task) return <Finished s={s} auth={auth} />;
  if (!s.consent.given) return <Consent s={s} auth={auth} onDone={() => state.refetch()} />;
  return <Act key={s.task.id} s={s} auth={auth} reload={() => state.refetch()} />;
}

function Consent({ s, auth, onDone }: { s: State; auth: Auth; onDone: () => Promise<unknown> }) {
  const { ask } = useFeedback();
  const request = useLegalRequest(s.recipient.id, auth);
  const no = ["signature", "acknowledge"].includes(s.task!.kind) ? "decline" : "reject";
  const refuse = async () => {
    const done = await ask({ title: no === "decline" ? "Decline this document?" : "Reject this document?", text: `${s.document.sender} and the history of the document show your reason.`, reason: "Reason", action: no === "decline" ? "Decline" : "Reject", danger: true, work: (comment) => api.post(`/signing/${s.recipient.id}/refuse`, { action: no, comment, timezone: localZone() }, auth) });
    if (done !== null) void run(onDone);
  };
  const [agreed, setAgreed] = useState(false);
  const [busy, run] = useAction();
  return (
    <main className="center"><div className="panel wide">
      <HomeLogo s={s} auth={auth} />
      <h1>{s.document.title}</h1><p className="muted">{s.document.sender} asks you to {VERB[s.task!.kind]!.toLowerCase().replace("mark as reviewed", "review")} this document. {due(s.task!.due_at)}.</p>
      {s.document.message && <blockquote className="prose">{s.document.message}</blockquote>}
      <div className="stack"><h2>Electronic signature disclosure</h2><div className="disclosure prose" tabIndex={0}>{s.consent.text}</div>
        <Check label="I have read this and agree" checked={agreed} onChange={setAgreed} />
        <button className="btn primary" disabled={!agreed || busy} onClick={() => void run(async () => { await api.post(`/signing/${s.recipient.id}/consent`, { hash: s.consent.hash }, auth); await onDone(); })}>Open the document</button>
        <div className="row"><button className="btn quiet" disabled={busy} onClick={() => void request("paper_copy")}>Ask for a paper copy</button><button className="btn quiet" disabled={busy} onClick={() => void refuse()}>{no === "decline" ? "Decline" : "Reject"}</button></div>
        <PrivacyNotice text={s.privacy} /></div>
    </div></main>
  );
}

function Finished({ s, auth }: { s: State; auth: Auth }) {
  const [busy, run] = useAction();
  const ended = !s.document.completed && ["rejected", "declined", "cancelled", "voided", "expired", "recalled", "changes_requested", "returned"].includes(s.document.status);
  const did = s.recipient.status === "completed" ? DONE[s.recipient.action] : null;
  return (
    <main className="center"><div className="panel">
      <HomeLogo s={s} auth={auth} />
      <div className="finished">{s.document.completed ? <FileCheck2 size={40} aria-hidden /> : <CheckCircle2 size={40} aria-hidden />}</div>
      <h1>{s.document.completed ? "Document completed" : ended ? `This document was ${words(s.document.status).toLowerCase()}` : did ? `You ${did} this document` : "Nothing to do right now"}</h1>
      <p className="muted">{s.document.title}</p>
      <div className="stack">
        {s.document.completed ? s.document.can_download ? <><button className="btn primary" disabled={busy} onClick={() => void run(() => download(`/signing/${s.recipient.id}/content?download=true`, auth))}>Download document</button>
          <button className="btn" disabled={busy} onClick={() => void run(() => download(`/signing/${s.recipient.id}/content?kind=certificate&download=true`, auth))}>Download certificate</button></>
          : <p>Files with this classification cannot be downloaded.</p> : ended ? null : <p>{s.document.finalizing ? "The finished document is being sealed. This page updates by itself." : "We will email you when everybody is done."}</p>}
        {!auth && <a className="btn" href="/tasks">Back to my tasks</a>}
      </div>
    </div></main>
  );
}

type Values = Record<string, string | boolean>;
const MARKS = ["signature", "initials"];
const shows = (f: SignField, v: Values) => f.type !== "rejection" && isVisible(f, v);

function Act({ s, auth, reload }: { s: State; auth: Auth; reload: () => Promise<unknown> }) {
  const doc = s.document, kind = s.task!.kind, id = s.recipient.id;
  const { pdf, error } = usePdf(`/signing/${id}/content`, auth, doc.sha256);
  const [area, room] = useWidth<HTMLDivElement>();
  const [values, setValues] = useState<Values>(() => Object.fromEntries(s.fields.filter((f) => f.config.default).map((f) => [f.id, f.config.default!])));
  const [marks, setMarks] = useState<Record<string, Mark | undefined>>({});
  const [files, setFiles] = useState<Record<string, string>>(() => Object.fromEntries(s.attachments.map((a) => [a.field_id, a.filename])));
  const [dialog, setDialog] = useState<null | "signature" | "initials" | "finish" | "delegate" | "certificate" | { field: SignField } | { attach: SignField }>(null);
  const [refusing, setRefusing] = useState<string | null>(null);
  const [focus, setFocus] = useState<string | null>(null);
  const [busy, run] = useAction();
  const { fail, ok } = useFeedback();
  const saved = useQuery({ queryKey: ["signing", id, "saved"], queryFn: () => api.get<Saved[]>(`/signing/${id}/saved`, auth), enabled: !auth, staleTime: Infinity });
  const byKey = useMemo(() => Object.fromEntries(s.fields.map((f) => [f.key, f.automatic ?? values[f.id] ?? null])), [s.fields, values]);
  const todo = s.fields.filter((f) => shows(f, byKey as Values)).toSorted((a, b) => a.page - b.page || a.y - b.y || a.x - b.x);
  const filled = (f: SignField): boolean => {
    if (MARKS.includes(f.type)) return !!marks[f.type];
    if (f.type === "attachment") return !!files[f.id];
    if (f.type === "radio" && f.config.group) return s.fields.some((g) => g.type === "radio" && g.config.group === f.config.group && values[g.id] === true);
    return f.type === "digital_signature" || !!f.config.read_only || (!TYPES[f.type]?.input ? true : values[f.id] === true || (typeof values[f.id] === "string" && String(values[f.id]).trim() !== ""));
  };
  const needed = todo.filter((f) => (TYPES[f.type]?.input || MARKS.includes(f.type) || f.type === "digital_signature") && !f.config.read_only && isRequired(f, byKey as Values));
  const missing = needed.filter((f) => !filled(f));
  const digital = s.fields.some((f) => f.type === "digital_signature");
  const compact = room > 0 && room < 640;
  const width = Math.min(room, 900);
  const widest = Math.max(...doc.pages.map((p) => p.width));
  const dirty = Object.keys(values).length + Object.keys(marks).length > 0;
  useUnsaved(dirty, "What you filled in here is not saved until you finish.");

  const visit = (f: SignField) => {
    setFocus(f.id);
    const el = document.getElementById(`field-${f.id}`);
    el?.scrollIntoView({ block: "center", behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    if (MARKS.includes(f.type) && !marks[f.type]) setDialog(f.type as "signature");
    else if (f.type === "attachment") setDialog({ attach: f });
    else if (compact && TYPES[f.type]?.input && !["checkbox", "radio"].includes(f.type)) setDialog({ field: f });
    else el?.querySelector<HTMLElement>("input, select, textarea, button")?.focus({ preventScroll: true });
  };
  const failed = async (e: unknown) => {
    fail(e);
    if (!(e instanceof ApiError)) return;
    if (e.code === "document_changed") { setDialog(null); await reload(); }
    const bad = (e.details as { field_id?: string } | null)?.field_id;
    const field = s.fields.find((f) => f.id === bad);
    if (field) { setDialog(null); setTimeout(() => visit(field), 50); }
  };
  const body = (comment: string | null) => ({
    version_sha256: doc.sha256, timezone: localZone(), intent: true, comment,
    values: Object.fromEntries(todo.filter((f) => TYPES[f.type]?.input && f.type !== "attachment" && !f.config.read_only && values[f.id] !== undefined && values[f.id] !== "").map((f) => [f.id, values[f.id]])),
    ...Object.fromEntries(MARKS.filter((m) => marks[m] && s.fields.some((f) => f.type === m)).map((m) => [m, marks[m]!.method === "saved" ? { method: "saved", profile_id: marks[m]!.profile_id } : { method: marks[m]!.method, image: marks[m]!.image }])),
  });
  const finished = async () => { setDialog(null); setValues({}); setMarks({}); await reload(); };
  const submit = (comment: string | null) => run(async () => { try { await api.post(`/signing/${id}/complete`, body(comment), auth); } catch (e) { return void (await failed(e)); } ok(`You ${DONE[s.recipient.action] ?? "completed"} the document.`); await finished(); });
  const refusals = ({ signature: ["decline", "request_changes", "return"], approval: ["reject", "request_changes", "return"], review: ["reject", "request_changes", "return"], acknowledge: ["decline"] } as Record<string, string[]>)[kind] ?? [];
  const NAMES: Record<string, string> = { decline: "Decline", reject: "Reject", request_changes: "Request changes", return: "Return to the previous step" };
  const request = useLegalRequest(id, auth);
  const next = missing[0];
  const done = needed.length - missing.length;
  return (
    <div className="signing">
      <header className="topbar"><HomeLogo s={s} auth={auth} /><strong className="doc-title hide-sm">{doc.title}</strong>
        <div className="row right"><Popover className="btn" button={<>Other options<ChevronDown size={16} aria-hidden /></>}>
          {(close) => <div onClick={close}>{refusals.map((r) => <button key={r} className="item" onClick={() => setRefusing(r)}>{NAMES[r]}</button>)}{s.can_delegate && <button className="item" onClick={() => setDialog("delegate")}>Delegate to a colleague</button>}{doc.can_download && <button className="item" onClick={() => void run(() => download(`/signing/${id}/content?download=true`, auth))}>Download a copy</button>}<button className="item" onClick={() => void request("paper_copy")}>Ask for a paper copy</button><button className="item" onClick={() => void request("withdraw_consent").then((done) => { if (done) void reload(); })}>Withdraw consent</button></div>}</Popover></div></header>
      <main className="signing-body" ref={area}>
        <h1 className="sr-only">{doc.title}</h1>
        {error ? <p className="notice bad" role="alert">{message(error)}</p> : room > 0 && doc.pages.map((p, i) => {
          const w = Math.round(compact ? width : (p.width / widest) * width), scale = w / p.width;
          return (
            <PdfPage key={i} text pdf={pdf} index={i} width={w} ratio={p.height / p.width} label={`Page ${i + 1} of ${doc.pages.length}`}>
              <div className="layer">{todo.filter((f) => f.page === i).map((f) => (
                <Input key={f.id} f={f} scale={scale} compact={compact} required={isRequired(f, byKey as Values)} active={focus === f.id} value={values[f.id]} mark={marks[f.type]} file={files[f.id]}
                  open={() => { setFocus(f.id); setDialog(MARKS.includes(f.type) ? (f.type as "signature") : f.type === "digital_signature" ? null : f.type === "attachment" ? { attach: f } : { field: f }); }}
                  set={(v) => setValues((now) => ({ ...now, ...(f.type === "radio" ? Object.fromEntries(s.fields.filter((g) => g.type === "radio" && g.config.group === f.config.group).map((g) => [g.id, false])) : {}), [f.id]: v }))} />))}</div>
            </PdfPage>);
        })}
      </main>
      <footer className="signing-bar"><div className="signing-progress">{needed.length > 0 ? <><progress max={needed.length} value={done} aria-label="Required fields" /><span>{done} of {needed.length} required</span></> : <span>{due(s.task!.due_at)}</span>}</div>
        {next ? <button className="btn primary" onClick={() => visit(next)}>{done ? "Next field" : "Start"}</button> : <button className="btn primary" disabled={busy} onClick={() => setDialog(digital ? "certificate" : "finish")}>{digital ? "Sign with certificate" : VERB[kind]}</button>}</footer>

      {(dialog === "signature" || dialog === "initials") && <MarkDialog kind={dialog} name={s.recipient.name} saved={saved.data ?? NONE} canSave={!auth} onClose={() => setDialog(null)} onDone={(m) => { const k = dialog; setMarks((x) => ({ ...x, [k]: m })); setDialog(null); }} />}
      {dialog && typeof dialog === "object" && "attach" in dialog && (
        <Modal title={dialog.attach.label || "Attach a file"} small onClose={() => setDialog(null)}>
          <form onSubmit={(e) => { e.preventDefault(); const form = new FormData(e.currentTarget); form.set("field_id", dialog.attach.id); void run(async () => { const got = await api.post<{ filename: string }>(`/signing/${id}/attachments`, form, auth); setFiles((x) => ({ ...x, [dialog.attach.id]: got.filename })); setDialog(null); }, "File attached."); }}>
            <Labelled label={files[dialog.attach.id] ? "Replace the file" : "File"} hint={dialog.attach.config.tooltip}><input name="file" type="file" accept=".pdf,.png,.jpg,.jpeg,.docx,.xlsx" required /></Labelled>
            <dl className="facts field-key">{files[dialog.attach.id] && <><dt>Attached now</dt><dd>{files[dialog.attach.id]}</dd></>}<dt>File types</dt><dd>PDF, PNG, JPEG, Word (.docx) or Excel (.xlsx)</dd><dt>Size</dt><dd>Up to {s.max_upload_mb} MB</dd><dt>Who sees it</dt><dd>Everybody who can open this document</dd></dl>
            <Actions><button type="button" className="btn" onClick={() => setDialog(null)}>Cancel</button><button className="btn primary" disabled={busy}>{busy ? "Working…" : "Attach"}</button></Actions>
          </form></Modal>)}
      {dialog && typeof dialog === "object" && "field" in dialog && <FieldDialog f={dialog.field} value={values[dialog.field.id]} onClose={() => setDialog(null)} set={(v) => setValues((x) => ({ ...x, [dialog.field.id]: v }))} />}
      {dialog === "finish" && (
        <Modal title={`${VERB[kind]} this document?`} small onClose={() => setDialog(null)}>
          <form onSubmit={(e) => { e.preventDefault(); void submit(String(new FormData(e.currentTarget).get("comment") ?? "").trim() || null); }}>
            <p>{kind === "signature" ? `By choosing “Sign”, you, ${s.recipient.name}, sign “${doc.title}” electronically. This has the same intent as signing on paper.` : `You, ${s.recipient.name}, ${DONE[s.recipient.action] ? `confirm that you ${DONE[s.recipient.action]}` : "complete"} “${doc.title}”.`}</p><br />
            <Labelled label="Comment (optional)"><textarea name="comment" rows={2} maxLength={2000} /></Labelled>
            <Actions><button type="button" className="btn" onClick={() => setDialog(null)}>Back to the document</button><button className="btn primary" disabled={busy}>{busy ? "Working…" : VERB[kind]}</button></Actions>
          </form></Modal>)}
      {dialog === "certificate" && <CertificateDialog name={s.recipient.name} onClose={() => setDialog(null)} submit={async (who) => {
        try {
          const got = await api.post<{ session_id: string; to_be_signed: string }>(`/signing/${id}/certificate/prepare`, { ...body(null), certificate: who.certificate, chain: who.chain }, auth);
          await api.post(`/signing/${id}/certificate/complete`, { session_id: got.session_id, signature: await who.sign(fromBase64(got.to_be_signed)) }, auth);
        } catch (e) { await failed(e); return; }
        ok("You signed the document with your certificate.");
        await finished();
      }} />}
      {refusing && (
        <Modal title={NAMES[refusing]!} small onClose={() => setRefusing(null)}>
          <form onSubmit={(e) => { e.preventDefault(); const comment = String(new FormData(e.currentTarget).get("comment")); void run(async () => { await api.post(`/signing/${id}/refuse`, { action: refusing, comment, timezone: localZone() }, auth); setRefusing(null); await finished(); }); }}>
            <Labelled label="Reason" hint={`${doc.sender} and the history of the document show this reason.`}><textarea name="comment" rows={4} required maxLength={2000} autoFocus /></Labelled>
            <Actions><button type="button" className="btn" onClick={() => setRefusing(null)}>Cancel</button><button className="btn danger" disabled={busy}>{NAMES[refusing]}</button></Actions>
          </form></Modal>)}
      {dialog === "delegate" && <Delegate onClose={() => setDialog(null)} submit={(user_id, reason) => run(async () => { await api.post(`/signing/${id}/delegate`, { user_id, reason }, auth); window.location.assign("/tasks"); })} />}
    </div>
  );
}

function Input({ f, scale, compact, required, active, value, mark, file, open, set }: {
  f: SignField; scale: number; compact: boolean; required: boolean; active: boolean; value: string | boolean | undefined; mark?: Mark; file?: string;
  open: () => void; set: (v: string | boolean) => void;
}) {
  const label = f.label || f.key, t = TYPES[f.type];
  const height = f.h * 1000; // only the ratio matters below
  const font = { fontSize: `${Math.max(6, (f.config.font_size ?? 10.5) * scale)}px`, color: f.config.color, textAlign: f.config.align } as const;
  const common = { "aria-label": `${label}${required ? ", required" : ""}`, title: f.config.tooltip, style: font };
  const text = typeof value === "string" ? value : "";
  const cls = `sign-field ${active ? "active" : ""} ${required ? "required" : ""} ${value || mark || file ? "has-value" : ""}`;
  let inner;
  if (MARKS.includes(f.type)) inner = <button type="button" {...common} aria-label={`${mark ? "Change" : "Add"} your ${f.type}: ${label}`} onClick={open}>{mark ? <img src={picture(mark.image)} alt="" /> : t!.label}</button>;
  else if (f.type === "digital_signature") inner = <span style={font} className="static"><Lock size={14} aria-hidden /> Certificate signature</span>;
  else if (f.type === "calculated") inner = <span style={font} className="static" title={f.config.formula}>Calculated when you finish</span>;
  else if (!t?.input || f.config.read_only) inner = <span style={font} className="static">{f.automatic ?? f.config.default ?? ""}</span>;
  else if (f.type === "checkbox" || f.type === "radio") inner = <input type={f.type} name={f.config.group ?? f.id} aria-label={common["aria-label"]} title={f.config.tooltip} checked={value === true} onChange={(e) => set(e.target.checked)} />;
  else if (f.type === "attachment") inner = <button type="button" className="attach" {...common} aria-label={`${label}: ${file ? `${file}, replace` : "attach a file"}${required ? ", required" : ""}`} onClick={open}><Paperclip size={12} aria-hidden />{file ?? "Attach a file"}</button>;
  else if (compact) inner = <button type="button" {...common} onClick={open}>{text || f.config.placeholder || label}</button>;
  else inner = <Control f={f} value={text} set={set} common={{ ...common, "aria-required": required }} />;
  return <div id={`field-${f.id}`} className={cls} data-tall={height > 40} style={boxStyle(f)}>{inner}</div>;
}

function Control({ f, value, set, common }: { f: SignField; value: string; set: (v: string) => void; common?: object }) {
  const rest = { value, onChange: (e: { target: { value: string } }) => set(e.target.value), placeholder: f.config.placeholder, maxLength: f.config.max_length ?? undefined, ...common };
  if (f.type === "dropdown") return <select {...common} value={value} onChange={rest.onChange}><option value="">Choose…</option>{f.config.options?.map((o) => <option key={o}>{o}</option>)}</select>;
  if (f.type === "multiline" || f.type === "comments") return <textarea {...rest} rows={4} />;
  if (f.type === "date" || f.type === "custom_date") return <input type="date" {...rest} />;
  if (f.type === "number" || f.type === "currency") return <input inputMode="decimal" {...rest} />;
  return <input type="text" {...rest} />;
}

function FieldDialog({ f, value, set, onClose }: { f: SignField; value: string | boolean | undefined; set: (v: string) => void; onClose: () => void }) {
  return <Modal title={f.label || f.key} small onClose={onClose}><form onSubmit={(e) => { e.preventDefault(); onClose(); }}><Labelled label={f.label || f.key} hint={f.config.tooltip}><Control f={f} value={typeof value === "string" ? value : ""} set={set} common={{ autoFocus: true }} /></Labelled><Actions><button className="btn primary">Done</button></Actions></form></Modal>;
}

function MarkDialog({ kind, name, saved, canSave, onDone, onClose }: { kind: "signature" | "initials"; name: string; saved: Saved[]; canSave: boolean; onDone: (m: Mark) => void; onClose: () => void }) {
  const [mark, setMark] = useState<Mark | null>(null);
  const [keep, setKeep] = useState(false);
  const [busy, run] = useAction();
  return (
    <Modal title={kind === "initials" ? "Your initials" : "Your signature"} onClose={onClose}>
      <SignaturePad kind={kind} name={name} saved={saved} onChange={setMark} />
      {canSave && mark && mark.method !== "saved" && <Check label="Save for next time" checked={keep} onChange={setKeep} />}
      <Actions><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={!mark || busy} onClick={() => void run(async () => { if (keep && mark!.method !== "saved") await api.post("/me/signatures", { kind, method: mark!.method, style: mark!.style, image: mark!.image }); onDone(mark!); })}>{kind === "initials" ? "Use these initials" : "Use this signature"}</button></Actions>
    </Modal>
  );
}

function CertificateDialog({ name, submit, onClose }: { name: string; submit: (who: Identity) => Promise<void>; onClose: () => void }) {
  const [who, setWho] = useState<Identity | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  return (
    <Modal title="Sign with your certificate" onClose={onClose}>
      <form onSubmit={async (e) => {
        e.preventDefault();
        const data = new FormData(e.currentTarget);
        setBusy(true);
        setProblem(null);
        try { if (who) await submit(who); else setWho(await openIdentity(await (data.get("file") as File).arrayBuffer(), String(data.get("secret")))); }
        catch (x) { setProblem(x instanceof CertificateProblem ? x.message : "The certificate could not be used."); if (!(x instanceof CertificateProblem)) console.error(x); }
        finally { setBusy(false); }
      }}>
        <p className="notice"><Lock size={18} aria-hidden /><span>Your private key stays on this device. Signet receives only the certificate and the finished signature.</span></p>
        {problem && <p className="notice bad" role="alert">{problem}</p>}
        {who ? <><dl className="facts"><dt>Certificate of</dt><dd>{who.name}</dd><dt>Issued by</dt><dd>{who.issuer}</dd><dt>Valid until</dt><dd>{dateTime(who.until.toISOString())}</dd></dl><br /><p>By choosing “Sign”, you, {name}, sign this document digitally.</p></>
          : <><Labelled label="Certificate file" hint="Smart cards are not supported in the browser."><input name="file" type="file" accept=".p12,.pfx,application/x-pkcs12" required /></Labelled>
            <Labelled label="Password of the file"><input name="secret" type="password" autoComplete="off" /></Labelled>
            <dl className="facts field-key"><dt>File types</dt><dd>.p12 or .pfx with your certificate and private key</dd><dt>Protection</dt><dd>AES. Export files with old RC2 or 3DES protection again.</dd><dt>Certificate</dt><dd>From an authority that your organization trusts</dd></dl></>}
        <Actions><button type="button" className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy}>{busy ? "Working…" : who ? "Sign" : "Open certificate"}</button></Actions>
      </form>
    </Modal>
  );
}

function Delegate({ submit, onClose }: { submit: (id: string, reason: string) => Promise<unknown>; onClose: () => void }) {
  const [to, setTo] = useState<{ id: string; name: string } | null>(null);
  return (
    <Modal title="Delegate to a colleague" small onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); if (to) void submit(to.id, String(new FormData(e.currentTarget).get("reason"))); }}>
        <p className="muted">They act in their own name. The history shows that you delegated the task.</p><br />
        {to ? <p className="row"><strong>{to.name}</strong><button type="button" className="btn btn-sm quiet" onClick={() => setTo(null)}>Change</button></p> : <PersonPicker label="Colleague" onPick={setTo} />}<br />
        <Labelled label="Reason"><textarea name="reason" rows={2} required maxLength={1000} /></Labelled>
        <Actions><button type="button" className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={!to}>Delegate</button></Actions>
      </form>
    </Modal>
  );
}
