import { useQuery, useQueryClient } from "@tanstack/react-query";
import { FileUp } from "lucide-react";
import { useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError, api } from "../api";
import { size } from "../format";
import { useMe } from "../session";
import type { Doc, Structure } from "../types";
import { Actions, Check, Labelled, Modal, message, useFeedback } from "../ui";

export const useStructure = () => useQuery({ queryKey: ["structure"], queryFn: () => api.get<Structure>("/admin/structure"), staleTime: 60_000 });

export function UploadDialog({ onClose }: { onClose: () => void }) {
  const [files, setFiles] = useState<File[]>([]);
  const [over, setOver] = useState(false);
  const [merge, setMerge] = useState(false);
  const [clean, setClean] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const structure = useStructure();
  const { ok, fail } = useFeedback();
  const me = useMe();
  const client = useQueryClient();
  const go = useNavigate();
  const sharepoint = useQuery({ queryKey: ["integrations", "available"], queryFn: () => api.get<{ sharepoint_import: boolean }>("/integrations/available") });
  const [remote, setRemote] = useState<{ id: string; name: string; size: number }[] | null>(null);
  const take = (list: FileList | null) => { setFiles([...files, ...(list ?? [])].slice(0, 20)); setError(null); };
  const opened = (docs: Doc[]) => {
    void client.invalidateQueries();
    onClose();
    if (docs.length === 1) go(`/documents/${docs[0]!.id}`);
    else { ok(`${docs.length} documents uploaded.`); go("/documents?view=drafts"); }
  };
  return (
    <Modal title="New document" onClose={onClose}>
      <form onSubmit={async (e) => {
        e.preventDefault();
        const body = new FormData(e.currentTarget);
        body.delete("files");
        for (const f of files) body.append("files", f);
        body.set("merge", String(merge));
        body.set("remove_active_content", String(clean));
        if (!body.get("classification_id")) body.delete("classification_id");
        if (!body.get("title")) body.delete("title");
        setBusy(true);
        setError(null);
        try { opened((await api.post<{ items: Doc[] }>("/documents", body)).items); }
        catch (x) { if (x instanceof ApiError) setError(x); else fail(x); }
        finally { setBusy(false); }
      }}>
        <div className={`drop ${over ? "over" : ""}`}
          onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
          onDrop={(e) => { e.preventDefault(); setOver(false); take(e.dataTransfer.files); }}>
          <FileUp size={28} aria-hidden />
          <strong>Drop PDF files here</strong>
          <button type="button" className="btn" onClick={() => input.current?.click()}>Choose files</button>
          <input ref={input} name="files" type="file" accept="application/pdf,.pdf" multiple hidden onChange={(e) => { take(e.target.files); e.target.value = ""; }} />
        </div>
        <dl className="facts small" style={{ margin: "10px 0 14px" }}>
          <dt>File type</dt><dd>PDF, checked by content and not by name</dd>
          <dt>Limits</dt><dd>Up to 20 files at a time, {me.max_upload_mb} MB together</dd>
          <dt>Protected files</dt><dd>You are asked for the password after the upload. The stored copy is encrypted by Signet instead.</dd>
        </dl>
        {files.length > 0 && (
          <ul className="list">
            {files.map((f, i) => (
              <li key={`${f.name}${i}`}><span className="grow">{f.name}</span><span className="muted">{size(f.size)}</span>
                <button type="button" className="btn btn-sm quiet" onClick={() => setFiles(files.filter((_, n) => n !== i))} aria-label={`Remove ${f.name}`}>Remove</button></li>
            ))}
          </ul>
        )}
        {error && <p className="notice bad" role="alert">{message(error)}</p>}
        {error?.code === "pdf_password" && <Labelled label="PDF password"><input name="password" type="password" autoComplete="off" autoFocus /></Labelled>}
        {(error?.code === "pdf_active_content" || clean) && <Check checked={clean} onChange={setClean} label="Remove scripts and actions from the file" hint="Signet stores a cleaned copy. The original file on your computer does not change." />}
        {files.length > 1 && <Check checked={merge} onChange={setMerge} label="Combine into one document" />}
        <div className="form-grid">
          {(files.length === 1 || merge) && <Labelled label="Title" hint="Leave empty to use the file name"><input name="title" maxLength={300} /></Labelled>}
          <Labelled label="Classification">
            <select name="classification_id" defaultValue=""><option value="">Default</option>
              {structure.data?.classifications.filter((c) => c.enabled).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select>
          </Labelled>
        </div>
        {sharepoint.data?.sharepoint_import && !remote && <button type="button" className="btn quiet" onClick={() => api.get<typeof remote>("/import/sharepoint").then(setRemote, fail)}>Import from SharePoint</button>}
        {remote && <ul className="list">{remote.length === 0 && <li className="muted">The import folder has no PDF files.</li>}{remote.map((f) => (
          <li key={f.id}><span className="grow">{f.name}</span><span className="muted">{size(f.size)}</span>
            <button type="button" className="btn btn-sm" disabled={busy} onClick={async () => { setBusy(true); try { opened([await api.post<Doc>("/import/sharepoint", { item_id: f.id })]); } catch (x) { fail(x); } finally { setBusy(false); } }}>Import</button></li>))}</ul>}
        <Actions>
          <button type="button" className="btn" onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={busy || files.length === 0}>{busy ? "Checking files…" : "Upload"}</button>
        </Actions>
      </form>
    </Modal>
  );
}
