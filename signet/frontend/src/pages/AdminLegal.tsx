/** Consent and privacy texts, rules for kinds of documents, signer data, and requests about a person. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../api";
import { dateTime } from "../format";
import { useSession } from "../session";
import { Actions, Empty, Labelled, Load, Modal, Tabs, Wide, formValues, useAction, useFeedback } from "../ui";

interface Rule { name: string; action: "warn" | "block"; words: string[]; note: string }
interface Legal {
  consent_text: string; consent_default: string; consent_shown: string; privacy_notice: string; privacy_draft: string; privacy_shown: string | null;
  contact: string; ip: "full" | "short" | "none"; device: boolean; session_days: number | null; rules: Rule[]; default_rules: Rule[]; version: string;
  review: { reviewer: string; note: string; recorded_by: string; at: string; current: boolean } | null;
}
const KEY = ["admin-legal"];
const TABS: [string, string][] = [["texts", "Texts"], ["rules", "Kinds of documents"], ["data", "Signer data"], ["history", "Earlier texts"]];

export function LegalPage() {
  const { can } = useSession();
  const [tab, setTab] = useState(can("compliance.legal") ? "texts" : "person");
  const tabs = [...(can("compliance.legal") ? TABS : []), ...(can("compliance.privacy") ? [["person", "Requests about a person"] as [string, string]] : [])];
  return <><Tabs label="Legal and privacy" value={tab} items={tabs} onChange={setTab} />
    {tab === "person" ? <PersonData /> : tab === "history" ? <History /> : <Settings tab={tab} />}</>;
}

function Settings({ tab }: { tab: string }) {
  const got = useQuery({ queryKey: KEY, queryFn: () => api.get<Legal>("/admin/legal"), refetchOnWindowFocus: false });
  const client = useQueryClient();
  const save = async (changes: Partial<Record<keyof Legal, unknown>>) => { client.setQueryData(KEY, await api.patch<Legal>("/admin/legal", changes)); void client.invalidateQueries({ queryKey: ["legal-texts"] }); };
  return <Load from={got}>{(l) => <>
    <Review l={l} />
    {tab === "texts" ? <Texts key={l.version} l={l} save={save} /> : tab === "rules" ? <Rules l={l} save={save} /> : <SignerData l={l} save={save} />}
  </>}</Load>;
}
type Part = { l: Legal; save: (changes: Partial<Record<keyof Legal, unknown>>) => Promise<void> };

function Review({ l }: { l: Legal }) {
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const [busy, run] = useAction();
  const r = l.review;
  return <><div className={`notice ${r?.current ? "" : "warn"}`}>
    <p>{r?.current ? <>Reviewed by <strong>{r.reviewer}</strong>, recorded {dateTime(r.at)} by {r.recorded_by}.{r.note && ` ${r.note}`}</> : r ? <>The texts or rules changed after the last review by <strong>{r.reviewer}</strong> ({dateTime(r.at)}).</> : <>No legal review is recorded. The texts and rules that come with Signet are examples and not legal advice. Have a lawyer check them before real use.</>}</p>
    {!r?.current && <button className="btn btn-sm" onClick={() => setOpen(true)}>Record a review</button>}</div>
    {open && <Modal title="Record a legal review" small onClose={() => setOpen(false)}><form onSubmit={(e) => { const v = formValues(e); void run(async () => { client.setQueryData(KEY, await api.post<Legal>("/admin/legal/review", { version: l.version, reviewer: v.reviewer, note: v.note ?? "" })); setOpen(false); }, "Review recorded."); }}>
      <p className="muted">This covers the saved consent text, privacy notice and document rules. A later change makes it outdated.</p>
      <Labelled label="Who reviewed it?" hint="Name and firm or department"><input name="reviewer" required minLength={2} maxLength={200} /></Labelled><Labelled label="Note"><textarea name="note" rows={3} maxLength={1000} /></Labelled>
      <Actions><button type="button" className="btn" onClick={() => setOpen(false)}>Cancel</button><button className="btn primary" disabled={busy}>Save</button></Actions></form></Modal>}</>;
}

const Preview = ({ title, text }: { title: string; text: string }) => <details><summary>{title}</summary><div className="disclosure prose" tabIndex={0} role="region" aria-label={title}>{text}</div></details>;

function Texts({ l, save }: Part) {
  const [consent, setConsent] = useState(l.consent_text);
  const [privacy, setPrivacy] = useState(l.privacy_notice);
  const [busy, run] = useAction();
  return <form onSubmit={(e) => { const v = formValues(e); void run(() => save({ contact: v.contact ?? "", consent_text: consent.trim() === l.consent_default.trim() ? null : consent, privacy_notice: privacy }), "Texts saved."); }}>
    <div className="card"><header><h2>Contact</h2></header><Labelled label="Contact for legal and privacy questions" hint="An email address, phone number or postal address. It replaces {contact} in the texts."><input name="contact" maxLength={200} defaultValue={l.contact} /></Labelled></div>
    <div className="card"><header><h2>Consent to electronic signing</h2><button type="button" className="btn btn-sm" disabled={consent === l.consent_default} onClick={() => setConsent(l.consent_default)}>Use the default</button></header>
      <Labelled label="Text that everybody accepts before signing" hint="{organization} and {contact} are filled in. The exact text that was accepted is kept as evidence."><textarea rows={14} required minLength={40} maxLength={10000} value={consent} onChange={(e) => setConsent(e.target.value)} /></Labelled>
      <Preview title="What signers see now" text={l.consent_shown} /></div>
    <div className="card"><header><h2>Privacy notice</h2>{!privacy && <button type="button" className="btn btn-sm" onClick={() => setPrivacy(l.privacy_draft)}>Start from the draft</button>}</header>
      <Labelled label="Notice for signers" hint="Shown when somebody opens a link and before they sign. {organization}, {contact} and {recorded} are filled in. Leave it empty to show none."><textarea rows={14} maxLength={20000} value={privacy} onChange={(e) => setPrivacy(e.target.value)} /></Labelled>
      {l.privacy_shown ? <Preview title="What signers see now: privacy" text={l.privacy_shown} /> : <p className="muted small">Signers see no privacy notice yet.</p>}</div>
    <Actions><button className="btn primary" disabled={busy}>Save texts</button></Actions></form>;
}

function Rules({ l, save }: Part) {
  const [edit, setEdit] = useState<number | null>(null);
  const [busy, run] = useAction();
  const { ask } = useFeedback();
  const old = edit === null ? undefined : l.rules[edit];
  return <><div className="row toolbar"><p className="muted grow">When the title or type of a document contains one of these words, the sender is warned or stopped. Bulk, recurring and API sending cannot answer a question: there a warning is only recorded, a block still stops.</p>
    <button className="btn" disabled={busy} onClick={async () => { if ((await ask({ title: "Use the default rules?", text: "This replaces all rules below.", action: "Replace", danger: true })) !== null) void run(() => save({ rules: null }), "Default rules restored."); }}>Use the defaults</button><button className="btn primary" onClick={() => setEdit(l.rules.length)}>Add rule</button></div>
    <div className="card flush">{l.rules.length === 0 ? <Empty title="No rules">Every kind of document can be sent.</Empty> : <Wide><table><thead><tr><th>Kind</th><th>Words</th><th>Effect</th><th><span className="sr-only">Actions</span></th></tr></thead><tbody>{l.rules.map((r, i) => <tr key={r.name + i}><td><strong>{r.name}</strong><span className="hint">{r.note}</span></td><td>{r.words.join(", ")}</td><td><span className={`badge ${r.action === "block" ? "bad" : "warn"}`}>{r.action === "block" ? "Blocked" : "Warning"}</span></td>
      <td className="num nowrap"><button className="btn btn-sm" aria-label={`Edit ${r.name}`} onClick={() => setEdit(i)}>Edit</button> <button className="btn btn-sm" disabled={busy} aria-label={`Remove ${r.name}`} onClick={async () => { if ((await ask({ title: `Remove “${r.name}”?`, text: "Senders are no longer warned about these documents.", action: "Remove", danger: true })) !== null) void run(() => save({ rules: l.rules.filter((_, n) => n !== i) }), "Rule removed."); }}>Remove</button></td></tr>)}</tbody></table></Wide>}</div>
    {edit !== null && <Modal title={old ? `Edit ${old.name}` : "Add rule"} onClose={() => setEdit(null)}><form onSubmit={(e) => { const v = formValues(e); void run(async () => {
      const rule = { name: v.name, action: v.action, note: v.note ?? "", words: (v.words ?? "").split("\n").map((w) => w.trim()).filter(Boolean) };
      await save({ rules: old ? l.rules.map((r, n) => (n === edit ? rule : r)) : [...l.rules, rule] }); setEdit(null);
    }, "Rule saved."); }}>
      <Labelled label="Name"><input name="name" required maxLength={80} defaultValue={old?.name} /></Labelled><Labelled label="Words or phrases, one per line" hint="Whole words, upper and lower case do not matter"><textarea name="words" required rows={5} defaultValue={old?.words.join("\n")} /></Labelled>
      <Labelled label="Effect"><select name="action" defaultValue={old?.action ?? "warn"}><option value="warn">Warn, and let the sender confirm</option><option value="block">Block sending</option></select></Labelled><Labelled label="Explanation for the sender"><textarea name="note" rows={2} maxLength={300} defaultValue={old?.note} /></Labelled>
      <Actions><button type="button" className="btn" onClick={() => setEdit(null)}>Cancel</button><button className="btn primary" disabled={busy}>Save rule</button></Actions></form></Modal>}</>;
}

function SignerData({ l, save }: Part) {
  const [busy, run] = useAction();
  return <form onSubmit={(e) => { const v = formValues(e); void run(() => save({ ip: v.ip, device: v.device === "on", session_days: v.session_days ? Number(v.session_days) : null }), "Settings saved."); }}>
    <div className="card"><header><h2>What is recorded from now on</h2></header>
      <p className="muted">Evidence and the audit log cannot be changed later, so decide here what enters them. Less data protects people, but makes disputes and attacks harder to investigate.</p>
      <Labelled label="IP addresses" hint="Shortened addresses show the network, not the device. Rate limits use the full address for up to two days."><select name="ip" defaultValue={l.ip}><option value="full">Record in full</option><option value="short">Record shortened</option><option value="none">Do not record</option></select></Labelled>
      <label className="check"><input type="checkbox" name="device" defaultChecked={l.device} /><span>Record the browser<span className="hint">The browser and system that a signer or colleague used</span></span></label></div>
    <div className="card"><header><h2>What is deleted</h2></header><Labelled label="Delete ended sign-in sessions after … days" hint="Leave empty to keep them. Documents follow their retention policy. Notes about sign-ins in the audit log stay."><input name="session_days" type="number" min={1} max={3650} defaultValue={l.session_days ?? ""} /></Labelled></div>
    <Actions><button className="btn primary" disabled={busy}>Save settings</button></Actions></form>;
}

function History() {
  const got = useQuery({ queryKey: ["legal-texts"], queryFn: () => api.get<{ kind: string; sha256: string; text: string; created_at: string }[]>("/admin/legal/texts") });
  return <><p className="muted">Every text that was published or accepted. The certificate of completion names the accepted text by its SHA-256.</p>
    <Load from={got}>{(list) => list.length === 0 ? <div className="card"><Empty title="No texts yet" /></div> : <>{list.map((t) => <div key={t.kind + t.sha256} className="card"><header><h2>{t.kind === "consent" ? "Consent" : "Privacy notice"}</h2><span className="muted small">{dateTime(t.created_at)}</span></header><p className="small wrap"><code>{t.sha256}</code></p><Preview title={`Show text ${t.sha256.slice(0, 8)}`} text={t.text} /></div>)}</>}</Load></>;
}

function PersonData() {
  const [busy, run] = useAction();
  const [done, setDone] = useState<string | null>(null);
  return <form className="card" onSubmit={(e) => { const v = formValues(e); setDone(null); void run(async () => {
    const got = await api.post<{ email: string; account: unknown; taken_part_in: unknown[]; activity: unknown[]; incomplete: boolean }>("/admin/legal/person", { email: v.email, reason: v.reason });
    const url = URL.createObjectURL(new Blob([JSON.stringify(got, null, 2)], { type: "application/json" }));
    const a = Object.assign(document.createElement("a"), { href: url, download: "person-data.json" });
    a.click(); setTimeout(() => URL.revokeObjectURL(url), 60_000);
    setDone(`${got.email}: ${got.account ? "has an account" : "no account"}, ${got.taken_part_in.length} documents, ${got.activity.length} entries in the audit log.${got.incomplete ? " There is more than one file can hold. Ask your operator for a database export." : ""}`);
  }); }}>
    <header><h2>What is stored about a person</h2></header>
    <p className="muted">Creates a file for answering an access request. It leaves out document contents and entered values. Check who is asking before you hand it over, and remove what concerns other people. Each export is recorded in the audit log.</p>
    <Labelled label="Email address"><input name="email" type="email" required maxLength={254} /></Labelled><Labelled label="Reason" hint="For example the number of the request"><input name="reason" required minLength={3} maxLength={500} /></Labelled>
    <Actions><button className="btn primary" disabled={busy}>Create file</button></Actions>{done && <p className="notice" role="status">{done}</p>}</form>;
}
