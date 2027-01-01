import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Pencil } from "lucide-react";
import { useState } from "react";
import type { ReactNode } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ApiError, api, download } from "../api";
import { date, dateTime, due, size, words } from "../format";
import { useMe, useSession } from "../session";
import type { Doc, Recipient } from "../types";
import { Actions, Empty, Labelled, Load, Modal, Page, PersonPicker, Status, Tabs, formValues, message, useAction, useFeedback, Wide } from "../ui";
import { Viewer } from "../Viewer";
import { useStructure } from "./Upload";

export const EDITABLE = ["draft", "preparing", "ready_to_send", "changes_requested", "returned", "recalled"];
const RUNNING = ["sent", "viewed", "pending_review", "pending_approval", "pending_signature", "partially_approved", "partially_signed"];
const ACTIONS: Record<string, string> = { sign: "Signs", approve: "Approves", review: "Reviews", acknowledge: "Acknowledges", cc: "Gets a copy", observe: "Observes" };
export const AUTH: Record<string, string> = { account: "Signet account", link: "Link only", email_otp: "One-time code by email", access_code: "Access code" };

interface Progress {
  graph: unknown; steps: { id: string; type: string; label: string; status: string; outcome: string | null; started_at: string; ended_at: string | null; due_at: string | null }[];
  tasks: { id: string; step_id: string; status: string; outcome: string | null; recipient: string; due_at: string | null; decided_at: string | null }[];
}
interface Event { id: string; at: string; action: string; actor: string | null; actor_type: string; data: Record<string, unknown> }
export interface Signature {
  field: string; subject: string | null; issuer: string | null; intact: boolean | null; valid?: boolean; trusted?: boolean; revoked?: boolean;
  changes_allowed?: boolean; claimed_time?: string | null; timestamp?: { time: string; valid: boolean; trusted: boolean } | null;
  docmdp: number | null; timestamp_only: boolean; error?: string;
}

export const useDoc = (id: string) => useQuery({
  queryKey: ["document", id], queryFn: () => api.get<Doc>(`/documents/${id}`),
  refetchInterval: (q) => (q.state.data && (q.state.data.finalizing || RUNNING.includes(q.state.data.status)) ? 8000 : false),
});

export default function DocumentPage() {
  const { id = "" } = useParams();
  const doc = useDoc(id);
  if (!doc.data) return <Page title={doc.error instanceof ApiError && doc.error.status === 404 ? "Document not found" : "Document"} crumbs={[["Documents", "/documents"]]}><Load from={doc} rows={10}>{() => null}</Load></Page>;
  return <Detail doc={doc.data} />;
}

function Detail({ doc }: { doc: Doc }) {
  const me = useMe();
  const { can } = useSession();
  const client = useQueryClient();
  const go = useNavigate();
  const { ask } = useFeedback();
  const [busy, run] = useAction();
  const [tab, setTab] = useState("document");
  const [dialog, setDialog] = useState<"share" | "transfer" | null>(null);
  const [version, setVersion] = useState<number | null>(null);
  const refresh = () => client.invalidateQueries();
  const manage = doc.access === "manage", readable = doc.access !== "metadata";
  const editable = EDITABLE.includes(doc.status), running = RUNNING.includes(doc.status);
  const steer = can("workflow.administer"), files = readable && (!doc.block_download || doc.owner.id === me.id);
  const shown = doc.versions?.find((v) => v.number === version) ?? doc.current_version;
  const mine = doc.recipients?.find((r) => r.user_id === me.id && ["active", "viewed"].includes(r.status));
  const stop = async (action: "recall" | "cancel" | "void", title: string, text: string) => {
    await ask({ title, text, action: title.replace("?", ""), cancel: "Keep document", danger: action !== "recall", reason: "Reason, shown to recipients", work: async (reason) => { await api.post(`/documents/${doc.id}/stop`, { action, reason }); await refresh(); } });
  };
  const stops = <>
    {running && <button className="btn btn-sm" onClick={() => void stop("recall", "Recall document?", "Recipients can no longer act. The owner can change the document and send it again.")}>Recall</button>}
    {(running || editable) && <button className="btn btn-sm" onClick={() => void stop("cancel", "Cancel document?", "The document stops for everybody and cannot be sent again.")}>Cancel document</button>}
  </>;
  const certificate = doc.versions?.find((v) => v.id === doc.certificate_version_id);
  return (
    <Page title={doc.title} crumbs={[["Documents", "/documents"]]}
      intro={<><Status value={doc.status} />{doc.finalizing && " Sealing the finished document…"}{doc.closed_reason && ` ${doc.closed_reason}`}</>}
      actions={
        <>
          {mine && <Link className="btn primary" to={`/sign/${mine.id}`}>Open my task</Link>}
          {manage && editable && <Link className="btn primary" to={`/documents/${doc.id}/prepare`}><Pencil size={16} aria-hidden />Prepare and send</Link>}
          {files && <button className="btn" disabled={busy} onClick={() => void run(() => download(`/documents/${doc.id}/versions/${doc.current_version!.number}/content?download=true`))}><Download size={16} aria-hidden />Download</button>}
          {files && certificate && <button className="btn" disabled={busy} onClick={() => void run(() => download(`/documents/${doc.id}/versions/${certificate.number}/content?download=true`))}>Certificate</button>}
          {files && doc.completed_at && <button className="btn" disabled={busy} onClick={() => void run(() => download(`/documents/${doc.id}/evidence`))}>Evidence</button>}
          {manage && running && <button className="btn" disabled={busy} onClick={() => void run(() => api.post(`/documents/${doc.id}/remind`), "Reminder sent.")}>Remind</button>}
        </>
      }>
      {!readable ? (
        <div className={steer ? "split" : undefined}>
          <div><div className="card"><Empty title="You can see the status of this document, not its contents" /></div>{steer && <ProgressTab id={doc.id} />}</div>
          {steer && <aside>
            <section className="card"><header><h2>People</h2></header>{doc.recipients?.length ? <ul className="list">{doc.recipients.map((r) => <Person key={r.id} doc={doc} r={r} manage onChange={refresh} />)}</ul> : <p className="muted">Nobody was added yet.</p>}</section>
            {running && <section className="card"><header><h2>Manage</h2></header><div className="row">{stops}</div></section>}
          </aside>}
        </div>
      ) : (
        <>
          <Tabs label="Sections" value={tab} onChange={setTab} items={[["document", "Document"], ["progress", "Progress"], ["history", "History"], ["integrity", "Signatures and integrity"]]} />
          <div className="split">
            <div>
              {tab === "document" && shown && (
                <Viewer key={shown.id} path={`/documents/${doc.id}/versions/${shown.number}/content`} version={shown.sha256} pages={shown.pages} extra={doc.versions.length > 1 && (
                  <select aria-label="Version" value={shown.number} onChange={(e) => setVersion(Number(e.target.value))}>{doc.versions.map((v) => <option key={v.id} value={v.number}>Version {v.number}, {words(v.kind).toLowerCase()}</option>)}</select>)} />
              )}
              {tab === "progress" && <ProgressTab id={doc.id} />}
              {tab === "history" && <History id={doc.id} />}
              {tab === "integrity" && <Integrity doc={doc} />}
            </div>
            <aside>
              <section className="card">
                <header><h2>People</h2></header>
                {doc.recipients.length === 0 ? <p className="muted">Nobody was added yet.</p> : (
                  <ul className="list">{doc.recipients.map((r) => <Person key={r.id} doc={doc} r={r} manage={manage || steer} onChange={refresh} />)}</ul>
                )}
              </section>
              <section className="card">
                <header><h2>Details</h2></header>
                <dl className="facts">
                  <dt>Owner</dt><dd>{doc.owner.name}</dd><dt>Classification</dt><dd>{doc.classification.name}</dd>
                  {doc.doc_type && <><dt>Type</dt><dd>{doc.doc_type}</dd></>}{doc.department && <><dt>Department</dt><dd>{doc.department}</dd></>}
                  {doc.amount && <><dt>Amount</dt><dd>{doc.amount} {doc.currency}</dd></>}
                  <dt>Created</dt><dd>{dateTime(doc.created_at)}</dd>{doc.sent_at && <><dt>Sent</dt><dd>{dateTime(doc.sent_at)}</dd></>}
                  {doc.due_at && <><dt>Deadline</dt><dd>{dateTime(doc.due_at)}</dd></>}{doc.completed_at && <><dt>Completed</dt><dd>{dateTime(doc.completed_at)}</dd></>}
                  {doc.effective_date && <><dt>Effective</dt><dd>{date(doc.effective_date)}</dd></>}{doc.expiration_date && <><dt>Expires</dt><dd>{date(doc.expiration_date)}</dd></>}
                  {doc.retain_until && <><dt>Keep until</dt><dd>{date(doc.retain_until)}</dd></>}
                  <dt>Verification</dt><dd><a className="mono" target="_blank" href={`/verify/${doc.verification_code}`}>{doc.verification_code}</a></dd>
                  <dt>File size</dt><dd>{size(doc.current_version?.size ?? 0)}</dd>
                </dl>
              </section>
              {(manage || can("document.transfer") || (steer && running)) && (
                <section className="card">
                  <header><h2>Manage</h2></header>
                  <div className="row">
                    {manage && can("document.share") && <button className="btn btn-sm" onClick={() => setDialog("share")}>Share</button>}
                    <button className="btn btn-sm" onClick={() => setDialog("transfer")}>Transfer ownership</button>
                    {(manage || steer) && stops}
                    {manage && ["completed", "rejected", "declined", "expired", "cancelled", "voided"].includes(doc.status) && <button className="btn btn-sm" onClick={() => void run(async () => { await api.post(`/documents/${doc.id}/archive`); await refresh(); }, "Archived.")}>Archive</button>}
                    {manage && doc.status === "archived" && doc.completed_at && <button className="btn btn-sm" onClick={() => void run(async () => { await api.post(`/documents/${doc.id}/archive?on=false`); await refresh(); }, "Restored.")}>Restore</button>}
                    {(manage || steer) && doc.status === "completed" && <button className="btn btn-sm" onClick={() => void stop("void", "Void document?", "The signed file stays unchanged, but verification will show that it was voided.")}>Void</button>}
                    {manage && editable && !doc.sent_at && <button className="btn btn-sm" onClick={async () => { if (await ask({ title: "Delete draft?", text: `“${doc.title}” will be deleted. Its contents cannot be restored.`, action: "Delete draft", danger: true }) !== null && await run(() => api.del(`/documents/${doc.id}`), "Draft deleted.")) { await client.invalidateQueries({ queryKey: ["documents"] }); go("/documents?view=drafts"); } }}>Delete draft</button>}
                  </div>
                </section>
              )}
            </aside>
          </div>
        </>
      )}
      {dialog === "share" && <Share id={doc.id} onClose={() => setDialog(null)} />}
      {dialog === "transfer" && (
        <Modal title="Transfer ownership" small onClose={() => setDialog(null)}>
          <p className="muted">The new owner manages this document. You may lose access to it.</p><br />
          <PersonPicker label="New owner" onPick={(p) => void ask({ title: "Transfer ownership?", text: `${p.name} becomes the owner of “${doc.title}”.`, action: "Transfer" }).then((yes) => { if (yes !== null) void run(async () => { await api.post(`/documents/${doc.id}/transfer`, { user_id: p.id }); setDialog(null); await refresh(); }, "Ownership transferred."); })} />
        </Modal>
      )}
    </Page>
  );
}

function Person({ doc, r, manage, onChange }: { doc: Doc; r: Recipient; manage: boolean; onChange: () => Promise<unknown> }) {
  const [mode, setMode] = useState<"reassign" | "correct" | null>(null);
  const [busy, run] = useAction();
  const { ask, ok } = useFeedback();
  const waiting = ["waiting", "active", "viewed"].includes(r.status), sent = RUNNING.includes(doc.status);
  return (
    <li>
      <span className="avatar" aria-hidden>{r.name.charAt(0).toUpperCase()}</span>
      <div className="grow"><strong>{r.name}</strong><span className="muted small">{r.email}</span><span className="muted small">{ACTIONS[r.action]}{r.completed_at ? ` · ${dateTime(r.completed_at)}` : r.viewed_at ? ` · Opened ${dateTime(r.viewed_at)}` : ""}</span>
        {manage && sent && waiting && <span className="row"><button className="btn btn-sm quiet" onClick={() => setMode("reassign")}>Reassign</button>{!r.user_id && !r.viewed_at && doc.access === "manage" && <button className="btn btn-sm quiet" onClick={() => setMode("correct")}>Correct address</button>}</span>}
      </div>
      <Status value={r.status} />
      {mode === "reassign" && (
        <Modal title={`Reassign ${r.name}'s task`} small onClose={() => setMode(null)}>
          <PersonPicker label="Colleague" onPick={async (p) => { const done = await ask({ title: "Reassign task?", text: `${p.name} will act instead of ${r.name}. The history shows both.`, action: "Reassign", reason: "Reason", work: async (reason) => { await api.post(`/documents/${doc.id}/recipients/${r.id}/reassign`, { user_id: p.id, reason }); await onChange(); } }); if (done !== null) { setMode(null); ok("Task reassigned."); } }} />
        </Modal>
      )}
      {mode === "correct" && (
        <Modal title="Correct address" small onClose={() => setMode(null)}>
          <form onSubmit={(e) => { const v = formValues(e); void run(async () => { await api.post(`/documents/${doc.id}/recipients/${r.id}/correct`, v); setMode(null); await onChange(); }, "Address changed. The old link no longer works."); }}>
            <Labelled label="Name"><input name="name" defaultValue={r.name} required /></Labelled><Labelled label="Email"><input name="email" type="email" defaultValue={r.email} required /></Labelled>
            <Actions><button className="btn primary" disabled={busy}>Save and send again</button></Actions>
          </form>
        </Modal>
      )}
    </li>
  );
}

function ProgressTab({ id }: { id: string }) {
  const data = useQuery({ queryKey: ["document", id, "progress"], queryFn: () => api.get<Progress>(`/documents/${id}/progress`), refetchInterval: 8000 });
  return (
    <div className="card"><Load from={data}>
      {(p) => p.steps.length === 0 ? <Empty title="This document was not sent yet" /> : (
        <ol className="timeline">{p.steps.filter((s) => s.type !== "start").map((s) => (
          <li key={s.id} className={s.outcome === "rejected" ? "bad" : s.status === "completed" ? "good" : "info"}>
            <div className="row"><strong>{s.label || words(s.type)}</strong><Status value={s.outcome && s.outcome !== "done" ? s.outcome : s.status} /></div>
            <span className="muted small">Started {dateTime(s.started_at)}{s.ended_at ? `, finished ${dateTime(s.ended_at)}` : s.due_at ? `, ${due(s.due_at).toLowerCase()}` : ""}</span>
            {p.tasks.filter((t) => t.step_id === s.id).map((t) => <div key={t.id} className="small">{t.recipient}: {words(t.status === "done" ? (t.outcome ?? "done") : t.status).toLowerCase()}{t.decided_at && `, ${dateTime(t.decided_at)}`}</div>)}
          </li>))}
        </ol>
      )}
    </Load></div>
  );
}

const LABELS: Record<string, string> = {
  "document.sign": "Signed", "document.approve": "Approved", "document.review": "Reviewed", "document.acknowledge": "Acknowledged", "document.viewed": "Opened",
  "document.fields_saved": "Fields saved", "signer.code_sent": "One-time code sent", "signer.code_rejected": "Wrong code entered", "signer.authenticated": "Identity confirmed",
  "signer.consented": "Agreed to sign electronically", "signer.consent_withdrawn": "Withdrew consent", "signer.paper_requested": "Asked for a paper copy", "document.legal_warning": "Sent despite a legal warning", "document.version_created": "New file version", "signer.certificate_presented": "Certificate presented",
};
const label = (e: Event) => e.action === "document.status" ? `Status changed to ${words(String(e.data.after)).toLowerCase()}` : (LABELS[e.action] ?? words(e.action.replace(/^document\./, "").replaceAll(".", " ")));

function History({ id }: { id: string }) {
  const data = useQuery({ queryKey: ["document", id, "timeline"], queryFn: () => api.get<Event[]>(`/documents/${id}/timeline`) });
  return (
    <div className="card"><Load from={data} rows={8}>
      {(events) => <ol className="timeline">{events.toReversed().map((e) => (
        <li key={e.id} className={/reject|decline|voided/.test(e.action) ? "bad" : /\.(sign|approve|acknowledge|review)$/.test(e.action) ? "good" : ""}>
          <strong>{label(e)}</strong><div className="muted small">{dateTime(e.at)} · {e.actor ?? words(e.actor_type)}</div>{typeof e.data.comment === "string" && <div className="prose small">{e.data.comment}</div>}
        </li>))}</ol>}
    </Load></div>
  );
}

export function SignatureList({ items, note }: { items: Signature[]; note?: string }) {
  if (!items.length) return <Empty title="This file has no cryptographic signature">{note}</Empty>;
  return (
    <ul className="list">{items.map((s, i) => {
      const good = s.intact && s.valid && s.changes_allowed;
      return (
        <li key={i}><div className="grow"><strong>{s.subject ?? "Unknown signer"}</strong><span className="muted small">Issued by {s.issuer ?? "an unknown authority"}</span>
          <span className="muted small">{s.timestamp?.valid ? `Trusted timestamp service: ${dateTime(s.timestamp.time)}` : s.claimed_time ? `Time stated by the signer: ${dateTime(s.claimed_time)}` : ""}{s.docmdp === 1 && " · No changes allowed after this signature"}</span>
          {s.revoked && <span className="small late">The certificate was revoked.</span>}{s.error && !s.timestamp_only && <span className="small late">This signature could not be checked.</span>}</div>
          {s.timestamp_only ? <Status value="info" label="Document timestamp" /> : <><Status value={good ? "active" : "failed"} label={good ? "Unchanged" : "Changed or invalid"} /><Status value={s.trusted ? "active" : "returned"} label={s.trusted ? "Trusted" : "Not trusted here"} /></>}
        </li>);
    })}</ul>
  );
}

function Integrity({ doc }: { doc: Doc }) {
  const data = useQuery({ queryKey: ["document", doc.id, "validate", doc.current_version?.sha256], queryFn: () => api.get<{ sha256: string; signatures: Signature[] }>(`/documents/${doc.id}/validate`), staleTime: Infinity });
  return (
    <>
      <div className="card"><header><h2>Signatures in the file</h2></header><Load from={data}>{(d) => <><SignatureList items={d.signatures} note={doc.completed_at ? "No organization seal was set up when this document was completed. Compare its SHA-256 hash with the certificate of completion to check it." : "If an organization seal is set up, it is added once the document is completed."} /><p className="muted small">“Trusted” means that the certificate leads to an authority this organization trusts. Other programs, such as Adobe Acrobat, use their own list. Whether a certificate was revoked is checked when it signs, not again here.</p></>}</Load></div>
      <div className="card flush"><header><h2>Versions</h2></header><Wide><table><thead><tr><th>Version</th><th>Created</th><th>SHA-256</th></tr></thead><tbody>
        {doc.versions.map((v) => <tr key={v.id}><td>{v.number}, {words(v.kind).toLowerCase()}{v.note && <span className="hint">{v.note}</span>}</td><td className="nowrap">{dateTime(v.created_at)}</td><td><code>{v.sha256}</code></td></tr>)}
      </tbody></table></Wide></div>
    </>
  );
}

function Share({ id, onClose }: { id: string; onClose: () => void }) {
  const shares = useQuery({ queryKey: ["document", id, "shares"], queryFn: () => api.get<{ id: string; level: string; name: string }[]>(`/documents/${id}/shares`) });
  const [level, setLevel] = useState("view");
  const [, run] = useAction();
  const { fail } = useFeedback();
  const structure = useStructure();
  const give = (to: object) => api.put(`/documents/${id}/shares`, { ...to, level }).then(() => shares.refetch(), fail);
  let content: ReactNode = null;
  if (shares.error) content = <p className="notice bad">{message(shares.error)}</p>;
  return (
    <Modal title="Share with colleagues" onClose={onClose}>
      {content}
      <div className="row" style={{ alignItems: "flex-end" }}>
        <div style={{ flex: 1 }}><PersonPicker label="Colleague" onPick={(p) => void give({ user_id: p.id })} /></div>
        <select aria-label="Access" value={level} onChange={(e) => setLevel(e.target.value)} style={{ width: 150 }}><option value="view">Can view</option><option value="manage">Can manage</option></select>
        {!!structure.data?.groups.length && <select aria-label="Share with a group" value="" style={{ width: 170 }} onChange={(e) => { if (e.target.value) void give({ group_id: e.target.value }); }}><option value="">Share with a group</option>{structure.data.groups.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}</select>}
      </div>
      <Load from={shares}>{(s) => s.length ? <ul className="list">{s.map((x) => <li key={x.id}><span className="grow">{x.name}</span><span className="muted">{x.level === "manage" ? "Can manage" : "Can view"}</span><button className="btn btn-sm quiet" onClick={() => void run(async () => { await api.del(`/documents/${id}/shares/${x.id}`); await shares.refetch(); })}>Remove</button></li>)}</ul> : <Empty title="Not shared with anybody" />}</Load>
    </Modal>
  );
}
