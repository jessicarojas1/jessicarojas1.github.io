import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api } from "../api";
import { dateTime, due, words } from "../format";
import { useMe } from "../session";
import { inside } from "../Shell";
import type { DocSummary, Note, Task } from "../types";
import { Empty, Load, Page, Status } from "../ui";

interface Data {
  awaiting: { signature: number; approval: number; review: number }; sent: number; in_progress: number; completed: number;
  drafts: number; overdue: number; expiring: number; tasks: Task[]; recent: DocSummary[]; activity: Note[];
}
const VERB: Record<string, string> = { signature: "Sign", approval: "Approve", review: "Review", acknowledge: "Acknowledge" };

export function TaskRow({ task }: { task: Task }) {
  return (
    <li>
      <div className="grow"><Link className="title-link" to={`/sign/${task.recipient_id}`}>{task.document.title}</Link>
        <span className="muted small">From {task.document.owner} · <span className={task.overdue ? "late" : ""}>{due(task.due_at)}</span></span></div>
      <Link className="btn btn-sm" to={`/sign/${task.recipient_id}`} aria-label={`${VERB[task.kind]} ${task.document.title}`}>{VERB[task.kind] ?? words(task.kind)}</Link>
    </li>
  );
}

export function Dashboard() {
  const me = useMe();
  const data = useQuery({ queryKey: ["dashboard"], queryFn: () => api.get<Data>("/dashboard"), refetchInterval: 30_000 });
  return (
    <Page title="Home" intro={`Signed in as ${me.full_name}`}>
      <Load from={data} rows={8}>
        {(d) => (
          <>
            <section className="stats" aria-label="Waiting for you">
              <Link to="/tasks"><strong>{d.awaiting.signature}</strong><span>To sign</span></Link>
              <Link to="/tasks"><strong>{d.awaiting.approval}</strong><span>To approve</span></Link>
              <Link to="/tasks"><strong>{d.awaiting.review}</strong><span>To review</span></Link>
              <Link to="/documents?view=sent&state=running"><strong>{d.in_progress}</strong><span>Sent, in progress</span></Link>
              <div className={d.overdue ? "late" : ""}><strong>{d.overdue}</strong><span>Sent, overdue</span></div>
              <div><strong>{d.expiring}</strong><span>Expire within 7 days</span></div>
              <Link to="/documents?view=drafts"><strong>{d.drafts}</strong><span>Drafts</span></Link>
              <Link to="/documents?view=completed"><strong>{d.completed}</strong><span>Completed</span></Link>
            </section>
            <div className="halves">
              <section className="card">
                <header><h2>Your next tasks</h2><Link to="/tasks">All tasks</Link></header>
                {d.tasks.length ? <ul className="list">{d.tasks.map((t) => <TaskRow key={t.id} task={t} />)}</ul> : <Empty title="Nothing is waiting for you" />}
              </section>
              <section className="card">
                <header><h2>Recent documents</h2><Link to="/documents">All documents</Link></header>
                {d.recent.length ? (
                  <ul className="list">{d.recent.map((r) => (
                    <li key={r.id}><div className="grow"><Link className="title-link" to={`/documents/${r.id}`}>{r.title}</Link><span className="muted small">{r.owner.name} · {dateTime(r.updated_at)}</span></div><Status value={r.status} /></li>
                  ))}</ul>
                ) : <Empty title="No documents yet">Upload a PDF with “New document”.</Empty>}
              </section>
              <section className="card">
                <header><h2>Recent activity</h2><Link to="/inbox">Inbox</Link></header>
                {d.activity.length ? <ul className="list">{d.activity.map((n) => <li key={n.id}><div className="grow"><Link className="title-link" to={inside(n.link)}>{n.title}</Link><span className="muted small">{dateTime(n.at)}</span></div></li>)}</ul> : <Empty title="No activity yet" />}
              </section>
            </div>
          </>
        )}
      </Load>
    </Page>
  );
}
