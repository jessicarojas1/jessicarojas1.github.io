import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { dateTime, words } from "../format";
import { inside } from "../Shell";
import type { Note, Paged, Task } from "../types";
import { Empty, Load, Page, Pager, Tabs, useAction } from "../ui";
import { TaskRow } from "./Dashboard";

export function Tasks() {
  const [status, setStatus] = useState("open");
  const [page, setPage] = useState(1);
  const tasks = useQuery({ queryKey: ["tasks", status, page], queryFn: () => api.get<Paged<Task>>(`/tasks?status=${status}&page=${page}&size=25`) });
  return (
    <Page title="My tasks">
      <Tabs label="Task status" value={status} onChange={(s) => { setStatus(s); setPage(1); }} items={[["open", "Waiting for you"], ["done", "Done"]]} />
      <div className="card">
        <Load from={tasks}>
          {(d) => d.items.length === 0 ? <Empty title={status === "open" ? "Nothing is waiting for you" : "You have not finished a task yet"} /> : (
            <>
              <ul className="list">
                {d.items.map((t) => status === "open" ? <TaskRow key={t.id} task={t} /> : (
                  <li key={t.id}><div className="grow"><Link className="title-link" to={`/documents/${t.document.id}`}>{t.document.title}</Link><span className="muted small">{words(t.kind)} · {words(t.outcome ?? "done")} · {dateTime(t.decided_at)}</span></div></li>
                ))}
              </ul>
              <Pager page={d.page} size={d.size} total={d.total} onPage={setPage} />
            </>
          )}
        </Load>
      </div>
    </Page>
  );
}

export function Notifications() {
  const [filter, setFilter] = useState("all");
  const [count, setCount] = useState(30);
  const client = useQueryClient();
  const [busy, run] = useAction();
  const notes = useQuery({ queryKey: ["notifications", filter, count], queryFn: () => api.get<{ items: Note[]; unread: number }>(`/notifications?unread=${filter === "unread"}&size=${count}`) });
  const read = (ids?: string[]) => run(async () => { await api.post("/notifications/read", { ids: ids ?? null }); await client.invalidateQueries({ queryKey: ["notifications"] }); });
  return (
    <Page title="Inbox" actions={<button className="btn" disabled={busy || !notes.data?.unread} onClick={() => void read()}>Mark all as read</button>}>
      <Tabs label="Filter" value={filter} onChange={setFilter} items={[["all", "All"], ["unread", "Unread"]]} />
      <div className="card">
        <Load from={notes}>
          {(d) => d.items.length === 0 ? <Empty title="No notifications" /> : (
            <>
              <ul className="list">
                {d.items.map((n) => (
                  <li key={n.id}>
                    <div className="grow"><Link className="title-link" to={inside(n.link)} onClick={() => !n.read && void read([n.id])}>{n.title}</Link>{n.body && <span className="prose small">{n.body}</span>}<span className="muted small">{dateTime(n.at)}</span></div>
                    {!n.read && <button className="btn btn-sm quiet" onClick={() => void read([n.id])}>Mark as read</button>}
                  </li>
                ))}
              </ul>
              {d.items.length === count && count < 100 && <button className="btn" onClick={() => setCount(100)}>Show more</button>}
            </>
          )}
        </Load>
      </div>
    </Page>
  );
}
