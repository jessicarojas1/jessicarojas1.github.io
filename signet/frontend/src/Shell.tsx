import { useQuery } from "@tanstack/react-query";
import { BarChart3, Bell, CheckSquare, FileCheck2, FileText, Files, GitBranch, Home, LayoutTemplate, LogOut, Menu, PenLine, Plus, Send, Settings, ShieldCheck, UserRound } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { Link, NavLink, useLocation, useNavigate } from "react-router-dom";
import { api } from "./api";
import { dateTime } from "./format";
import { Logo, useMe, useSession } from "./session";
import type { Note } from "./types";
import { UploadDialog } from "./pages/Upload";
import { Empty, useAction } from "./ui";

export function Popover({ label, button, children, className = "icon-btn" }: { label?: string; button: ReactNode; className?: string; children: (close: () => void) => ReactNode }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: PointerEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") { setOpen(false); trigger.current?.focus(); } };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", key);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", key); };
  }, [open]);
  return (
    <div className="popover" ref={ref}>
      <button ref={trigger} type="button" className={className} aria-label={label} aria-expanded={open} onClick={() => setOpen(!open)}>{button}</button>
      {open && <div className="popover-body">{children(() => setOpen(false))}</div>}
    </div>
  );
}

export const useNotes = () =>
  useQuery({ queryKey: ["notifications"], queryFn: () => api.get<{ items: Note[]; unread: number }>("/notifications"), refetchInterval: 30_000 });

/** Links in notifications are paths inside the app. Anything else is ignored. */
export const inside = (link: string | null) => (link && /^\/(?!\/)/.test(link) ? link : "/inbox");

export function Shell({ children }: { children: ReactNode }) {
  const me = useMe();
  const { can, signOut } = useSession();
  const [open, setOpen] = useState(false);
  const [upload, setUpload] = useState(false);
  const go = useNavigate();
  const at = useLocation();
  const [, run] = useAction();
  const notes = useNotes();
  const tasks = useQuery({ queryKey: ["tasks", "count"], queryFn: () => api.get<{ total: number }>("/tasks?size=1"), refetchInterval: 30_000 });
  useEffect(() => { setOpen(false); }, [at.pathname, at.search]);
  // A new page starts at its top, also for the keyboard and for screen readers.
  const page = useRef(at.pathname);
  useEffect(() => {
    if (page.current === at.pathname) return;
    page.current = at.pathname;
    window.scrollTo(0, 0);
    document.getElementById("main")?.focus({ preventScroll: true });
  }, [at.pathname]);

  const find = (e: FormEvent<HTMLFormElement>) => { e.preventDefault(); const q = String(new FormData(e.currentTarget).get("q")).trim(); go(`/documents?view=all&q=${encodeURIComponent(q)}`); };
  const main: [string, string, ReactNode, number?][] = [
    ["/", "Home", <Home size={18} />], ["/tasks", "My tasks", <CheckSquare size={18} />, tasks.data?.total],
    ["/inbox", "Inbox", <Bell size={18} />, notes.data?.unread],
  ];
  const docs: [string, string, ReactNode][] = [
    ["mine", "My documents", <FileText size={18} />], ["sent", "Sent", <Send size={18} />], ["drafts", "Drafts", <PenLine size={18} />],
    ["completed", "Completed", <FileCheck2 size={18} />], ["all", "All I can see", <Files size={18} />],
  ];
  const admin = ["user.manage", "user.structure", "user.roles", "security.settings", "security.api", "security.certificates", "compliance.audit_view", "compliance.retention", "system.settings", "system.health", "system.integrations"].some(can);
  const tools: [string, string, ReactNode, boolean][] = [
    ["/templates", "Templates", <LayoutTemplate size={18} />, can("template.view")],
    ["/workflows", "Workflows", <GitBranch size={18} />, can("workflow.view")],
    ["/reports", "Reports", <BarChart3 size={18} />, can("report.view")],
    ["/verify", "Verify a file", <ShieldCheck size={18} />, true],
    ["/admin", "Administration", <Settings size={18} />, admin],
  ];
  const view = new URLSearchParams(at.search).get("view") ?? "all";
  return (
    <div className="app">
      <a className="skip" href="#main">Skip to content</a>
      <header className="topbar">
        <button type="button" className="icon-btn menu-btn" aria-label="Menu" aria-expanded={open} onClick={() => setOpen(!open)}><Menu size={20} /></button>
        <Link to="/" className="home"><Logo brand={me.organization.branding} name={me.organization.name} /><span className="sr-only"> home page</span></Link>
        <form role="search" aria-label="All documents" onSubmit={find}>
          <input name="q" type="search" aria-label="Search documents" placeholder="Search titles and contents" />
        </form>
        <div className="row right">
          {can("document.create") && <button type="button" className="btn primary" aria-label="New document" onClick={() => setUpload(true)}><Plus size={18} aria-hidden /><span className="new-label">New document</span></button>}
          <Popover label={`Notifications, ${notes.data?.unread ?? 0} unread`} button={<><Bell size={20} />{!!notes.data?.unread && <span className="dot" />}</>}>
            {(close) => (
              <>
                {notes.data?.items.slice(0, 6).map((n) => (
                  <Link key={n.id} className="item" to={inside(n.link)} onClick={() => { close(); if (!n.read) void run(async () => { await api.post("/notifications/read", { ids: [n.id] }); await notes.refetch(); }); }}>
                    <span><strong>{n.title}</strong><span className="hint">{dateTime(n.at)}{!n.read && " · New"}</span></span>
                  </Link>
                ))}
                {notes.data?.items.length === 0 && <Empty title="No notifications" />}
                <Link className="item" to="/inbox" onClick={close}>Open inbox</Link>
              </>
            )}
          </Popover>
          <Popover label="Your account" button={<span className="avatar">{me.full_name.charAt(0).toUpperCase()}</span>}>
            {(close) => (
              <>
                <div className="item"><span><strong>{me.full_name}</strong><span className="hint">{me.email}</span></span></div>
                <Link className="item" to="/profile" onClick={close}><UserRound size={18} />Profile and signatures</Link>
                <button className="item" onClick={() => void run(signOut)}><LogOut size={18} />Sign out</button>
              </>
            )}
          </Popover>
        </div>
      </header>
      <nav className={`sidebar ${open ? "open" : ""}`} aria-label="Main">
        <form className="menu-search" role="search" aria-label="All documents, menu" onSubmit={find}><input name="q" type="search" aria-label="Search documents" placeholder="Search documents" /></form>
        {main.map(([to, name, icon, n]) => <NavLink key={to} to={to} end>{icon}{name}{!!n && <span className="count">{n}</span>}</NavLink>)}
        <div className="group">Documents</div>
        {docs.map(([key, name, icon]) => {
          const on = at.pathname === "/documents" && view === key;
          return <Link key={key} to={`/documents?view=${key}`} className={on ? "active" : ""} aria-current={on ? "page" : undefined}>{icon}{name}</Link>;
        })}
        <div className="group">Tools</div>
        {tools.filter((t) => t[3]).map(([to, name, icon]) => <NavLink key={to} to={to}>{icon}{name}</NavLink>)}
      </nav>
      <main className="main" id="main" tabIndex={-1}>{children}</main>
      {upload && <UploadDialog onClose={() => setUpload(false)} />}
    </div>
  );
}
