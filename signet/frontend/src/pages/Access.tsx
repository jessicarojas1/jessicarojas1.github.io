/** People and permissions: the list on the left, the access of the chosen person on the right. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { BarChart3, FileText, LayoutTemplate, PenLine, Scale, Server, Shield, Users, Workflow as Flow } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { api } from "../api";
import { dateTime, words } from "../format";
import { useMe, useSession } from "../session";
import { Actions, Check, Empty, Labelled, Load, Modal, PersonPicker, Status, formValues, useAction, useFeedback, useUnsaved } from "../ui";
import { useStructure } from "./Upload";

export interface User {
  id: string; email: string; full_name: string; first_name: string | null; last_name: string | null; job_title: string | null; employee_number: string | null; department_id: string | null; department: string | null;
  manager_id: string | null; status: string; kind: string; last_login_at: string | null; sso: boolean; mfa: boolean; provisioned: boolean; sso_link_allowed: boolean; roles: { id: string; key: string; name: string }[];
}
interface AccessData { role_ids: string[]; defaults: string[]; allow: string[]; deny: string[] }
interface RoleRow { id: string; key: string; name: string; description: string | null; permissions: string[] }
interface Catalog { modules: Record<string, { label: string; icon: string; actions: Record<string, string> }>; scopes: string[] }
const ICONS: Record<string, ReactNode> = { "file-text": <FileText size={18} />, "pen-line": <PenLine size={18} />, "layout-template": <LayoutTemplate size={18} />, workflow: <Flow size={18} />, "bar-chart-3": <BarChart3 size={18} />, users: <Users size={18} />, shield: <Shield size={18} />, scale: <Scale size={18} />, server: <Server size={18} /> };
export const useUsers = (q = "") => useQuery({ queryKey: ["users", q], queryFn: () => api.get<{ items: User[]; total: number }>(`/admin/users?size=200${q ? `&q=${encodeURIComponent(q)}` : ""}`), placeholderData: (old) => old });
export const useCatalog = () => useQuery({ queryKey: ["permissions"], queryFn: () => api.get<Catalog>("/admin/permissions"), staleTime: Infinity });

export function Access() {
  const { can } = useSession();
  const { ask } = useFeedback();
  const [text, setText] = useState(""), [search, setSearch] = useState("");
  const [id, setId] = useState<string | null>(null);
  const [dirty, setDirty] = useState(false);
  const [editing, setEditing] = useState<User | "new" | null>(null);
  useEffect(() => { const t = setTimeout(() => setSearch(text.trim()), 250); return () => clearTimeout(t); }, [text]);
  const users = useUsers(search);
  const [last, setLast] = useState<User | null>(null);
  const user = users.data?.items.find((u) => u.id === id) ?? (last?.id === id ? last : null);
  const choose = async (u: User) => {
    if (dirty && u.id !== id && (await ask({ title: "Discard unsaved changes?", text: `The access of ${user?.full_name} was changed but not saved.`, action: "Discard", danger: true })) === null) return;
    setDirty(false); setId(u.id); setLast(u);
  };
  return (
    <div className="iam">
      <aside className="card flush iam-list"><div className="iam-search"><input type="search" aria-label="Search people" placeholder="Search name or email" value={text} onChange={(e) => setText(e.target.value)} />{can("user.manage") && <button className="btn btn-sm" onClick={() => setEditing("new")}>Add person</button>}</div>
        <Load from={users}>{(d) => <>{d.items.length === 0 && <Empty title="Nobody found" />}<ul>{d.items.map((u) => (
          <li key={u.id}><button className="user-card" aria-current={u.id === id} onClick={() => void choose(u)}><span className="avatar" aria-hidden>{u.full_name.charAt(0).toUpperCase()}</span><span className="grow"><strong>{u.full_name}</strong><span className="muted small">{u.department ?? u.email}</span><span className="small">{u.roles.slice(0, 2).map((r) => <span key={r.id} className="badge">{r.name}</span>)}{u.roles.length > 2 && <span className="badge">+{u.roles.length - 2}</span>}{u.status !== "active" && <Status value={u.status} />}{u.kind !== "person" && <span className="badge warn">{words(u.kind)}</span>}</span></span></button></li>))}</ul>{d.total > d.items.length && <p className="muted small pad-s">{d.total - d.items.length} more. Search to find them.</p>}</>}</Load></aside>
      {user ? <UserPane key={user.id} user={user} onDirty={setDirty} onEdit={() => setEditing(user)} /> : <div className="card"><Empty title="Choose a person">You can then change their roles and permissions.</Empty></div>}
      {editing && <UserForm user={editing === "new" ? null : editing} onClose={() => setEditing(null)} onSaved={(u) => { setId(u.id); setLast(u); setEditing(null); }} />}
    </div>
  );
}

function UserPane({ user, onDirty, onEdit }: { user: User; onDirty: (d: boolean) => void; onEdit: () => void }) {
  const { can } = useSession();
  const me = useMe();
  const client = useQueryClient();
  const { ask } = useFeedback();
  const [busy, run] = useAction();
  const [reset, setReset] = useState(false);
  const access = useQuery({ queryKey: ["user-access", user.id], queryFn: () => api.get<AccessData>(`/admin/users/${user.id}/access`), staleTime: 0, refetchOnWindowFocus: false, refetchOnReconnect: false });
  const status = async (to: string) => { if (to === "disabled" && (await ask({ title: `Disable ${user.full_name}?`, text: "They are signed out at once and cannot sign in. Their documents and history stay.", action: "Disable", danger: true })) === null) return; await run(async () => { await api.put(`/admin/users/${user.id}/status`, { status: to }); await client.invalidateQueries({ queryKey: ["users"] }); }, "Saved."); };
  return (
    <section aria-label={`Access of ${user.full_name}`}>
      <div className="card iam-head"><span className="avatar" aria-hidden>{user.full_name.charAt(0).toUpperCase()}</span><div className="grow"><h2>{user.full_name}</h2><p className="muted small">{[user.job_title, user.department, user.email].filter(Boolean).join(" · ")}</p><p className="muted small">{user.last_login_at ? `Last signed in ${dateTime(user.last_login_at)}` : "Never signed in"}{user.sso && " · Single sign-on"}{user.mfa && " · Two-step sign-in"}{user.provisioned && " · From your directory"}</p></div>
        {can("user.manage") && <div className="row"><button className="btn btn-sm" onClick={onEdit}>Edit</button>{!user.sso && user.kind !== "service" && <button className="btn btn-sm" onClick={() => setReset(true)}>Reset password</button>}{user.mfa && user.id !== me.id && <button className="btn btn-sm" disabled={busy} onClick={async () => { if ((await ask({ title: `Reset the two-step sign-in of ${user.full_name}?`, text: "Do this only when you are sure who is asking. Until they set it up again, their password is enough to sign in.", action: "Reset", danger: true })) !== null) void run(async () => { await api.del(`/admin/users/${user.id}/mfa`); await client.invalidateQueries({ queryKey: ["users"] }); }, "Two-step sign-in was reset."); }}>Reset two-step</button>}{can("security.sessions") && <button className="btn btn-sm" disabled={busy} onClick={() => void run(() => api.del(`/admin/users/${user.id}/sessions`), "Signed out everywhere.")}>Sign out</button>}{user.id !== me.id && <button className="btn btn-sm" disabled={busy} onClick={() => void status(user.status === "disabled" ? "active" : "disabled")}>{user.status === "disabled" ? "Enable" : "Disable"}</button>}</div>}</div>
      <Load from={access}>{(a) => <Permissions key={access.dataUpdatedAt} user={user} access={a} onDirty={onDirty} />}</Load>
      {reset && <Modal title={`Reset password of ${user.full_name}`} small onClose={() => setReset(false)}>
        <p>Signet emails a link to {user.email}. It works once, within 24 hours. Nobody else learns the new password.</p>
        <Actions><button className="btn primary" disabled={busy} onClick={() => void run(async () => { await api.post(`/admin/users/${user.id}/password-link`); setReset(false); }, "Link sent.")}>Email a link</button></Actions>
        <details><summary>Set a temporary password instead</summary><p className="hint">For people who cannot read their email. You can do this only if you have every permission they have.</p><form onSubmit={(e) => { const v = formValues(e); void run(async () => { await api.post(`/admin/users/${user.id}/password`, { temporary_password: v.password }); setReset(false); }, "Password set."); }}><Labelled label="Temporary password" hint="At least 14 characters. They have to change it when they sign in."><input name="password" type="text" autoComplete="off" required minLength={14} maxLength={256} /></Labelled><Actions><button className="btn" disabled={busy}>Set password</button></Actions></form></details></Modal>}
    </section>
  );
}

function Permissions({ user, access, onDirty }: { user: User; access: AccessData; onDirty: (d: boolean) => void }) {
  const { can } = useSession();
  const me = useMe();
  const catalog = useCatalog();
  const client = useQueryClient();
  const roles = useQuery({ queryKey: ["roles"], queryFn: () => api.get<RoleRow[]>("/admin/roles"), staleTime: 60_000 });
  const [busy, run] = useAction();
  const [mine, setMine] = useState(new Set(access.role_ids));
  const [allow, setAllow] = useState(new Set(access.allow)), [deny, setDeny] = useState(new Set(access.deny));
  const [open, setOpen] = useState<Set<string> | null>(null);
  const editable = can("user.roles") && user.id !== me.id;
  // Defaults follow the roles that are ticked now. Roles through groups stay in the server's list.
  const defaults = useMemo(() => {
    if (!roles.data) return new Set(access.defaults);
    const of = (ids: Set<string>) => new Set(roles.data.filter((r) => ids.has(r.id)).flatMap((r) => r.permissions));
    const before = of(new Set(access.role_ids));
    return new Set([...access.defaults.filter((p) => !before.has(p)), ...of(mine)]);
  }, [roles.data, mine, access]);
  const same = (a: Set<string>, b: string[]) => a.size === b.length && b.every((x) => a.has(x));
  const dirty = !same(mine, access.role_ids) || !same(allow, access.allow) || !same(deny, access.deny);
  useEffect(() => { onDirty(dirty); }, [dirty, onDirty]);
  useUnsaved(dirty, `The access of ${user.full_name} was changed but not saved.`);
  const has = (p: string) => !deny.has(p) && (defaults.has(p) || allow.has(p));
  const set = (list: string[], on: boolean) => {
    const a = new Set(allow), d = new Set(deny);
    for (const p of list) { a.delete(p); d.delete(p); if (on && !defaults.has(p)) a.add(p); if (!on && defaults.has(p)) d.add(p); }
    setAllow(a); setDeny(d);
  };
  const modules = Object.entries(catalog.data?.modules ?? {});
  const all = modules.flatMap(([m, x]) => Object.keys(x.actions).map((a) => `${m}.${a}`));
  const shown = open ?? new Set(modules.slice(0, 3).map(([m]) => m));
  return (
    <>
      {user.id === me.id && <p className="notice">You cannot change your own access. Ask another administrator.</p>}
      <fieldset disabled={!editable} className="card"><legend className="sr-only">Roles</legend><h2>Roles</h2><div className="role-grid">{roles.data?.filter((r) => r.key !== "external_recipient").map((r) => <Check key={r.id} label={r.name} hint={r.description ?? undefined} checked={mine.has(r.id)} onChange={(on) => { const n = new Set(mine); if (on) n.add(r.id); else n.delete(r.id); setMine(n); }} />)}</div></fieldset>
      <div className="card">
        <header><h2>Permissions</h2><span className="badge info">{all.filter(has).length} of {all.length}</span><div className="row"><button className="btn btn-sm" onClick={() => setOpen(new Set(modules.map(([m]) => m)))}>Expand all</button><button className="btn btn-sm" onClick={() => setOpen(new Set())}>Collapse all</button></div></header>
        <p className="legend small muted"><span><i className="pdot default" />From a role</span><span><i className="pdot extra" />Granted to this person</span><span><i className="pdot off" />Not allowed</span></p>
        {modules.map(([m, x]) => { const list = Object.keys(x.actions).map((a) => `${m}.${a}`); return (
          <details key={m} className={`module m-${m}`} open={shown.has(m)} onToggle={(e) => { const on = e.currentTarget.open; if (on !== shown.has(m)) { const n = new Set(shown); if (on) n.add(m); else n.delete(m); setOpen(n); } }}>
            <summary><span className="module-icon" aria-hidden>{ICONS[x.icon]}</span><strong>{x.label}</strong><span className="badge">{list.filter(has).length}/{list.length}</span></summary>
            <fieldset disabled={!editable} className="plain"><div className="row batch"><button type="button" className="btn btn-sm" onClick={() => set(list, true)}>Grant all</button><button type="button" className="btn btn-sm" onClick={() => set(list, false)}>Clear all</button></div>
              {Object.entries(x.actions).map(([a, about]) => { const p = `${m}.${a}`, on = has(p), kind = !on ? "off" : defaults.has(p) ? "default" : "extra"; return (
                <label key={p} className="permission"><input type="checkbox" checked={on} onChange={(e) => set([p], e.target.checked)} /><i className={`pdot ${kind}`} aria-hidden /><span className="grow">{about}<code>{p}</code></span><span className="muted small">{kind === "default" ? "From a role" : kind === "extra" ? "Granted" : deny.has(p) ? "Taken away" : ""}</span></label>); })}</fieldset>
          </details>); })}
        {editable && <div className="actions sticky-actions"><span className="unsaved" role="status">{dirty && "Unsaved changes"}</span><button className="btn" disabled={!dirty || busy} onClick={() => { setMine(new Set(access.role_ids)); setAllow(new Set(access.allow)); setDeny(new Set(access.deny)); }}>Undo</button>
          <button className="btn primary" disabled={!dirty || busy} onClick={() => void run(async () => { await api.put(`/admin/users/${user.id}/access`, { role_ids: [...mine], allow: [...allow].filter((p) => !defaults.has(p)), deny: [...deny] }); onDirty(false); await client.invalidateQueries({ queryKey: ["users"] }); await client.invalidateQueries({ queryKey: ["user-access", user.id] }); }, "Access saved.")}>{busy ? "Saving…" : "Save access"}</button></div>}
      </div>
    </>
  );
}

function UserForm({ user, onClose, onSaved }: { user: User | null; onClose: () => void; onSaved: (u: User) => void }) {
  const structure = useStructure();
  const client = useQueryClient();
  const [busy, run] = useAction();
  const [manager, setManager] = useState<{ id: string; name: string } | null>(user?.manager_id ? { id: user.manager_id, name: "Manager set" } : null);
  return (
    <Modal title={user ? `Edit ${user.full_name}` : "Add person"} onClose={onClose}><form onSubmit={(e) => { const v = formValues(e); void run(async () => {
      const { send_link, ...rest } = v;
      const body = { ...rest, manager_id: manager?.id ?? null, allow_sso_link: v.allow_sso_link === "on", kind: v.kind ?? user?.kind ?? "person" };
      const got = await (user ? api.put<User>(`/admin/users/${user.id}`, body) : api.post<User>("/admin/users", body));
      if (send_link && v.kind !== "service") await api.post(`/admin/users/${got.id}/password-link`);
      await client.invalidateQueries({ queryKey: ["users"] });
      onSaved(got);
    }, "Saved."); }}>
      <div className="form-grid"><Labelled label="Full name"><input name="full_name" required maxLength={200} defaultValue={user?.full_name} /></Labelled><Labelled label="Email"><input name="email" type="email" required defaultValue={user?.email} /></Labelled>
        <Labelled label="First name"><input name="first_name" maxLength={100} defaultValue={user?.first_name ?? ""} /></Labelled><Labelled label="Last name"><input name="last_name" maxLength={100} defaultValue={user?.last_name ?? ""} /></Labelled>
        <Labelled label="Job title"><input name="job_title" maxLength={200} defaultValue={user?.job_title ?? ""} /></Labelled><Labelled label="Employee number"><input name="employee_number" maxLength={60} defaultValue={user?.employee_number ?? ""} /></Labelled>
        <Labelled label="Department"><select name="department_id" key={structure.data ? 1 : 0} defaultValue={user?.department_id ?? ""}><option value="">None</option>{structure.data?.departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></Labelled>
        <div className="field"><span className="label">Manager</span>{manager ? <div className="row"><span className="grow">{manager.name}</span><button type="button" className="btn btn-sm quiet" onClick={() => setManager(null)}>Change</button></div> : <PersonPicker label="Manager" onPick={setManager} />}</div>
        {!user && <><Labelled label="Kind of account"><select name="kind"><option value="person">Person</option><option value="service">Service account, for API credentials</option><option value="emergency">Emergency access</option></select></Labelled>
          <Labelled label="Temporary password" hint="Usually empty. At least 14 characters."><input name="temporary_password" autoComplete="off" minLength={14} maxLength={256} /></Labelled></>}</div>
      {!user && <label className="check"><input type="checkbox" name="send_link" defaultChecked /><span>Email a link to choose a password<span className="hint">Turn this off for people who use single sign-on. Service accounts get no link.</span></span></label>}
      {!user?.sso && <label className="check"><input type="checkbox" name="allow_sso_link" defaultChecked={user?.sso_link_allowed} /><span>Connect to single sign-on at the next sign-in<span className="hint">The identity provider must confirm the same email address.</span></span></label>}
      <Actions><button type="button" className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy}>Save</button></Actions>
    </form></Modal>
  );
}
