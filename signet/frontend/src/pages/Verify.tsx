/** Check a document. The public page never uploads the file: the browser calculates its hash. */
import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ApiError, api } from "../api";
import { dateTime } from "../format";
import { Logo, applyBranding, useMe } from "../session";
import type { Branding } from "../types";
import { Labelled, Load, Page, Status, formValues, useAction } from "../ui";
import { SignatureList } from "./Document";
import type { Signature } from "./Document";

interface Result { organization: Branding; state: string; completed_at: string | null; completed_steps: number | null; match: string | null }
const STATE: Record<string, [string, string]> = { completed: ["completed", "Completed"], not_completed: ["sent", "Not completed"], voided: ["voided", "Voided"] };
const MATCH: Record<string, [string, string]> = {
  final: ["good", "This file is exactly the completed document."], certificate: ["good", "This file is exactly the certificate of completion."],
  earlier_version: ["warn", "This file is an earlier version, not the completed document."], none: ["bad", "This file is not a version of this document. It may have been changed after it was completed."],
};
async function hash(file: File): Promise<string> {
  if (!crypto.subtle) throw new ApiError(400, "insecure", "Your browser can only check files over a secure (https) connection.");
  return [...new Uint8Array(await crypto.subtle.digest("SHA-256", await file.arrayBuffer()))].map((b) => b.toString(16).padStart(2, "0")).join("");
}

export function PublicVerify() {
  const { code = "" } = useParams();
  const go = useNavigate();
  const got = useQuery({ queryKey: ["verify", code], queryFn: () => api.get<Result>(`/verify/${encodeURIComponent(code)}`), enabled: !!code });
  const [checked, setChecked] = useState<{ sha: string; match: string } | null>(null);
  const [busy, run] = useAction();
  useEffect(() => { document.title = "Check a document"; if (got.data) applyBranding(got.data.organization); }, [got.data]);
  return (
    <main className="center"><div className="panel wide">
      <Logo brand={got.data?.organization ?? {}} /><h1>Check a document</h1>
      {!code ? <form onSubmit={(e) => { const v = formValues(e); go(`/verify/${encodeURIComponent(v.code ?? "")}`); }}><Labelled label="Verification code" hint="You find it on the certificate of completion"><input name="code" required maxLength={40} autoCapitalize="characters" /></Labelled><button className="btn primary">Continue</button></form> : (
        <Load from={got}>{(r) => <div className="stack">
          <dl className="facts"><dt>Code</dt><dd><code>{code.toUpperCase()}</code></dd><dt>Status</dt><dd><Status value={STATE[r.state]![0]} label={STATE[r.state]![1]} /></dd>{r.completed_at && <><dt>Completed</dt><dd>{dateTime(r.completed_at)}</dd><dt>Completed steps</dt><dd>{r.completed_steps}</dd></>}</dl>
          <Labelled label="Compare your file" hint="PDF of any size. The file stays on your device. Only its SHA-256 hash is sent."><input type="file" accept="application/pdf" disabled={busy} onChange={(e) => { const f = e.target.files?.[0]; setChecked(null); if (f) void run(async () => { const sha = await hash(f); const x = await api.get<Result>(`/verify/${encodeURIComponent(code)}?sha256=${sha}`); setChecked({ sha, match: x.match ?? "none" }); }); }} /></Labelled>
          {checked && <div role="status"><p className={`notice ${MATCH[checked.match]![0]}`}>{MATCH[checked.match]![1]}</p><p className="small muted">SHA-256 <code>{checked.sha}</code></p></div>}
        </div>}</Load>)}
    </div></main>
  );
}

export function VerifyFile() {
  const [result, setResult] = useState<{ name: string; sha256: string; document: { id: string; title: string } | null; signatures: Signature[] } | null>(null);
  const [busy, run] = useAction();
  const me = useMe();
  return (
    <Page title="Verify a file" intro="Check the digital signatures of a PDF, and whether it is a document of your organization.">
      <div className="card"><Labelled label="PDF file" hint="The file is checked on your organization's server and is not kept."><input type="file" accept="application/pdf" disabled={busy} onChange={(e) => { const f = e.target.files?.[0]; setResult(null); if (f) void run(async () => { const form = new FormData(); form.set("file", f); setResult({ name: f.name, ...(await api.post<Omit<NonNullable<typeof result>, "name">>("/verify-file", form)) }); }); }} /></Labelled>{busy && <p role="status">Checking…</p>}
        <dl className="facts field-key"><dt>File type</dt><dd>PDF, without a password</dd><dt>Size</dt><dd>Up to {me.max_upload_mb} MB</dd><dt>What is checked</dt><dd>Each digital signature, its certificate, and changes made after signing. Whether a certificate was revoked later is not checked.</dd></dl>
        <p className="muted small">To check a document by its code, open <Link to="/check">the verification page</Link>.</p></div>
      {result && <div role="status">{result.document ? <p className="notice good"><span>This file is an unchanged version of <Link to={`/documents/${result.document.id}`}>{result.document.title}</Link>.</span></p> : <p className="notice warn">This exact file is not one of the documents that you can see.</p>}
        <div className="card"><header><h2>Signatures in “{result.name}”</h2></header><SignatureList items={result.signatures} /><p className="small muted">SHA-256 <code>{result.sha256}</code></p></div></div>}
    </Page>
  );
}
