"""Workflow execution.

Every entry point runs in the caller's transaction with the document row locked, so a decision,
its evidence and the next steps commit together or not at all. State lives only in the database:
after a restart the next decision or scheduler tick continues from there.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.context import Actor, system_actor
from app.core.errors import conflict, invalid
from app.models import (
    GONE,
    BusinessUnit,
    Document,
    DocumentField,
    Group,
    GroupMember,
    NodeExecution,
    Organization,
    Recipient,
    Role,
    User,
    UserRole,
    WorkflowInstance,
    WorkflowTask,
)
from app.services import audit, jobs, notify

from .calendar import due as due_date
from .expressions import evaluate, lookup
from .graph import HUMAN, KINDS, Graph, Node
from .lifecycle import IN_PROGRESS, move

ACTION = {node: action for action, node in KINDS.items()}
OUTCOMES = {"done", "rejected", "declined", "changes_requested"}


def build_context(db: Session, doc: Document) -> dict[str, Any]:
    """Everything a rule can refer to."""
    owner, dept = doc.owner, doc.department
    unit = db.get(BusinessUnit, dept.business_unit_id) if dept and dept.business_unit_id else None
    fields = db.execute(
        select(DocumentField.key, DocumentField.value).where(DocumentField.document_id == doc.id)
    ).all()
    now = datetime.now(UTC)
    return {
        "document": {
            "type": doc.doc_type, "title": doc.title, "amount": doc.amount,
            "currency": doc.currency, "department": dept.name if dept else None,
            "business_unit": unit.name if unit else None,
            "classification": doc.classification.key, "effective_date": doc.effective_date,
        },
        "metadata": doc.doc_metadata,
        "field": {f.key: f.value for f in fields},
        "requestor": {
            "email": owner.email, "name": owner.full_name, "job_title": owner.job_title,
            "department": owner.department.name if owner.department else None,
        },
        "now": {"date": now.date().isoformat(), "weekday": now.strftime("%A"), "hour": now.hour},
    }  # fmt: skip


def resolve_participants(db: Session, doc: Document, graph: Graph) -> None:
    """Turn dynamic participants (manager, department head, group) into recipients.

    The sender chooses people only for "ask". Everybody else is decided here, on every round, so
    nobody can put a friend in the place of the approver that the workflow demands.
    """
    have: dict[str, list[Recipient]] = {}
    for r in doc.recipients:
        if r.status not in GONE:
            have.setdefault(r.role_key, []).append(r)
    actions = {
        key: ACTION[n.type] for n in graph.nodes if n.type in HUMAN for key in n.config.participants
    }
    for position, p in enumerate(graph.participants, 1):
        present = have.get(p.key, [])
        if p.resolve == "ask" and present:
            continue
        users: list[User | None] = []
        if p.resolve == "requestor":
            users = [doc.owner]
        elif p.resolve == "requestor_manager" and doc.owner.manager_id:
            users = [db.get(User, doc.owner.manager_id)]
        elif p.resolve == "department_head" and doc.department and doc.department.head_user_id:
            users = [db.get(User, doc.department.head_user_id)]
        elif p.resolve == "user" and p.target_id:
            users = [db.get(User, uuid.UUID(p.target_id))]
        elif p.resolve == "group" and p.target_id:
            members = (
                select(GroupMember.user_id)
                .join(Group)
                .where(Group.id == uuid.UUID(p.target_id), Group.org_id == doc.org_id)
            )
            users = list(db.scalars(select(User).where(User.id.in_(members)).order_by(User.email)))
        found = [u for u in users if u and u.org_id == doc.org_id and u.status == "active"]
        if not found:
            raise invalid("participant_missing", f"Choose a person for “{p.label}”.")
        demanded = {u.id for u in found}
        if wrong := [r.name for r in present if r.user_id not in demanded]:
            raise invalid(
                "participant_fixed",
                f"The workflow decides who acts as “{p.label}”. Remove {', '.join(wrong)}.",
            )
        already = {r.user_id for r in present}
        for u in found:
            if u.id in already:
                continue
            db.add(
                Recipient(
                    org_id=doc.org_id, document_id=doc.id, role_key=p.key, name=u.full_name,
                    email=u.email, user_id=u.id, position=position, auth_method="account",
                    action=actions.get(p.key, "cc"),
                )
            )  # fmt: skip
    db.flush()
    db.expire(doc, ["recipients"])


class Engine:
    def __init__(self, db: Session, doc: Document, instance: WorkflowInstance, actor: Actor):
        self.db, self.doc, self.instance, self.actor = db, doc, instance, actor
        self.graph = Graph.model_validate(instance.graph)
        self.system = system_actor(doc.org_id)
        self._depth = 0

    @classmethod
    def load(cls, db: Session, doc: Document, actor: Actor) -> Engine:
        query = select(WorkflowInstance).where(
            WorkflowInstance.document_id == doc.id, WorkflowInstance.round == doc.round
        )
        instance = db.scalars(query).first()
        if instance is None or instance.status != "running":
            raise conflict("not_running", "This document is not in progress.")
        return cls(db, doc, instance, actor)

    # ------------------------------------------------------------ reading state

    def active(self) -> list[NodeExecution]:
        query = select(NodeExecution).where(
            NodeExecution.instance_id == self.instance.id, NodeExecution.status == "active"
        )
        return list(self.db.scalars(query))

    def tasks(self, run: NodeExecution) -> list[WorkflowTask]:
        query = select(WorkflowTask).where(WorkflowTask.execution_id == run.id)
        return list(self.db.scalars(query.order_by(WorkflowTask.position)))

    def open_tasks(self) -> list[WorkflowTask]:
        query = select(WorkflowTask).where(
            WorkflowTask.document_id == self.doc.id, WorkflowTask.status == "open"
        )
        return list(self.db.scalars(query))

    def _people(self, node: Node) -> list[Recipient]:
        chosen = [r for r in self.doc.recipients
                  if r.role_key in node.config.participants and r.status not in GONE]  # fmt: skip
        return sorted(chosen, key=lambda r: (r.position, r.created_at))

    def _log(self, action: str, node: Node, **data: Any) -> None:
        audit.record(self.db, self.system, action, "document", self.doc.id,
                     workflow=self.instance.id, node=node.id, type=node.type, label=node.label,
                     **data)  # fmt: skip

    # ------------------------------------------------------------ moving forward

    def begin(self) -> None:
        self.enter(next(n for n in self.graph.nodes if n.type == "start"))
        self.refresh_status()

    def enter(self, node: Node) -> None:
        if node.type == "merge" and any(e.node_id == node.id for e in self.active()):
            return  # another branch already arrived
        run = NodeExecution(
            org_id=self.doc.org_id, instance_id=self.instance.id, node_id=node.id,
            node_type=node.type, label=node.label or None,
        )  # fmt: skip
        self.db.add(run)
        self.db.flush()
        self._log("workflow.step_started", node)
        if node.type in HUMAN:
            self._open_tasks(run, node)
        elif node.type != "merge":  # a merge stays active until ``_settle`` releases it
            handler = getattr(self, f"_on_{node.type}", self.leave)
            handler(run, node)

    def leave(
        self, run: NodeExecution, node: Node, outcome: str = "done", branch: str | None = None
    ) -> None:
        run.status, run.outcome, run.ended_at = "completed", outcome, datetime.now(UTC)
        self.db.flush()
        self._log("workflow.step_finished", node, outcome=outcome)
        # Start every branch before settling. Otherwise a quick branch could reach a merge or the
        # end while its siblings have not started yet.
        self._depth += 1
        for edge in self.graph.out(node.id):
            if edge.branch == branch:
                self.enter(self.graph.node(edge.target))
        self._depth -= 1
        if self._depth == 0:
            self._settle()

    def _settle(self) -> None:
        """Release a merge that no active step can still reach, or finish the workflow."""
        active = self.active()
        for run in active:
            if run.node_type == "merge" and not any(
                run.node_id in self.graph.reachable(o.node_id) for o in active if o.id != run.id
            ):
                self.leave(run, self.graph.node(run.node_id))  # settles again
                return
        if not active and self.instance.status == "running":
            self.instance.status, self.instance.ended_at = "completed", datetime.now(UTC)
            self.doc.finalizing = True
            jobs.enqueue(self.db, "finalize", self.doc.org_id, max_attempts=10,
                         dedupe=f"finalize:{self.instance.id}", document_id=str(self.doc.id))  # fmt: skip

    def _on_condition(self, run: NodeExecution, node: Node) -> None:
        context = {**build_context(self.db, self.doc), **self.instance.context}
        chosen = next((b.id for b in node.config.branches if evaluate(b.logic, context)), "else")
        self.leave(run, node, chosen, chosen)

    def _on_wait(self, run: NodeExecution, node: Node) -> None:
        c, now = node.config, datetime.now(UTC)
        if c.wait_until_field:
            raw = str(lookup(build_context(self.db, self.doc), c.wait_until_field))
            try:
                until = datetime.fromisoformat(raw)
                until = until if until.tzinfo else until.replace(tzinfo=UTC)
            except ValueError:
                until = now
                text = f"“{node.label}” found no date in {c.wait_until_field} and did not wait."
                notify.to_user(self.db, self.doc.owner, "attention", self.doc, comment=text,
                               dedupe=f"wait:{run.id}")  # fmt: skip
        else:
            until = due_date(self.db, self.doc.org_id, now, c.wait_days or 0, c.business_days)
        if until <= now:
            self.leave(run, node)
        else:
            run.due_at = until

    def _on_deadline(self, run: NodeExecution, node: Node) -> None:
        c = node.config
        now = datetime.now(UTC)
        self.doc.due_at = due_date(self.db, self.doc.org_id, now, c.due_days or 0, c.business_days)
        self.leave(run, node)

    def _on_notification(self, run: NodeExecution, node: Node) -> None:
        text = node.config.message or f"“{self.doc.title}” reached “{node.label}”."
        org = self.db.get_one(Organization, self.doc.org_id)
        for r in self._people(node):
            subject, body = notify.render(
                org, "message", {"title": self.doc.title, "comment": text}
            )  # a message only: no link, because it must not open the document early
            notify.email(self.db, org, r.email, subject, body, dedupe=f"{r.id}:node:{run.id}")
        self.leave(run, node)

    def _on_reminder(self, run: NodeExecution, node: Node) -> None:
        for task in self.open_tasks():
            notify.to_recipient(self.db, task.recipient, "reminder", self.doc,
                                dedupe=f"node:{run.id}:{task.id}", due=day(task.due_at))  # fmt: skip
        self.leave(run, node)

    def _on_escalation(self, run: NodeExecution, node: Node) -> None:
        for task in self.open_tasks():
            escalate(self.db, self.doc, task, node.config.escalate_to, f"node:{run.id}:{task.id}")
        self.leave(run, node)

    def _on_webhook(self, run: NodeExecution, node: Node) -> None:
        notify.emit(self.db, self.doc.org_id, "workflow.webhook", self.doc, node=node.id,
                    label=node.label)  # fmt: skip
        self.leave(run, node)

    def _on_archive(self, run: NodeExecution, node: Node) -> None:
        self.instance.context = {**self.instance.context, "archive_on_completion": True}
        self.leave(run, node)

    # ------------------------------------------------------------ people

    def _open_tasks(self, run: NodeExecution, node: Node) -> None:
        people, c = self._people(node), node.config
        if not people:
            raise invalid("participant_missing", f"Nobody is assigned to “{node.label}”.")
        if c.mode == "quorum" and (c.quorum or 0) > len(people):
            raise invalid(
                "quorum_unreachable",
                f"“{node.label}” needs {c.quorum} approvals but has {len(people)} people.",
            )
        for i, r in enumerate(people):
            self.db.add(
                WorkflowTask(
                    org_id=self.doc.org_id, document_id=self.doc.id, execution_id=run.id,
                    recipient_id=r.id, kind=node.type, position=i,
                )
            )  # fmt: skip
        self.db.flush()
        queued = self.tasks(run)
        for task in queued if c.order == "parallel" else queued[:1]:
            self.open(task, node)

    def open(self, task: WorkflowTask, node: Node) -> None:
        c, now, r = node.config, datetime.now(UTC), task.recipient
        task.status, task.opened_at, task.due_at = "open", now, self.doc.due_at
        days = r.due_days if r.due_days is not None else c.due_days
        if days is not None:
            task.due_at = due_date(self.db, self.doc.org_id, now, days, c.business_days)
        if r.status != "viewed":
            r.status = "active"
        self.db.flush()
        action = ACTION[task.kind]
        notify.to_recipient(self.db, r, f"{action}_request", self.doc, dedupe=f"task:{task.id}")
        self._log(f"{action}.requested", node, recipient=r.email, task=task.id, due=task.due_at)

    def decide(self, task: WorkflowTask, outcome: str, comment: str | None = None) -> None:
        """Record a decision and continue. The caller holds the document lock."""
        if outcome not in OUTCOMES:
            raise ValueError(outcome)
        if task.status != "open":
            raise conflict("already_done", "This task has already been completed.")
        run, r = task.execution, task.recipient
        node = self.graph.node(run.node_id)
        task.status, task.outcome, task.decided_at = "done", outcome, datetime.now(UTC)
        r.status = "completed" if outcome == "done" else "declined"
        r.completed_at = task.decided_at
        self.db.flush()
        if outcome in ("changes_requested", "declined"):
            self.stop(outcome, comment, kind=outcome, name=r.name)
            return
        tasks = self.tasks(run)
        good = sum(t.outcome == "done" for t in tasks)
        left = [t for t in tasks if t.status in ("open", "queued")]
        need = {"all": len(tasks), "any": 1, "quorum": node.config.quorum or 1}[node.config.mode]
        if good >= need:
            self._skip(left)
            self._remember(node, "approved")
            self.leave(run, node, "approved")
        elif good + len(left) < need:
            self._skip(left)
            self._remember(node, "rejected")
            if node.config.on_reject == "branch":
                self.leave(run, node, "rejected", "rejected")
            elif node.config.on_reject == "return_to_sender":
                self.stop("returned", comment, kind="changes_requested", name=r.name)
            else:
                self.stop("rejected", comment, kind="rejected", name=r.name)
        elif node.config.order == "sequential" and not any(t.status == "open" for t in left):
            self.open(left[0], node)
        self.refresh_status()

    def _skip(self, tasks: list[WorkflowTask]) -> None:
        for t in tasks:
            if t.status == "open":
                t.recipient.status = "skipped"
            t.status = "skipped"
        self.db.flush()

    def _remember(self, node: Node, outcome: str) -> None:
        """Make the result available to later rules as ``outcome.<step>``."""
        known = {**self.instance.context.get("outcome", {}), node.id: outcome}
        if node.label:
            known[node.label] = outcome
        self.instance.context = {**self.instance.context, "outcome": known}
        self.db.flush()

    def return_to_previous(self, task: WorkflowTask, comment: str | None) -> None:
        """Reopen the last finished approval or review before this step."""
        if task.status != "open":
            raise conflict("already_done", "This task has already been completed.")
        run = task.execution
        finished = select(NodeExecution).where(
            NodeExecution.instance_id == self.instance.id, NodeExecution.status == "completed",
            NodeExecution.node_type.in_(HUMAN),
        )  # fmt: skip
        earlier = [e for e in self.db.scalars(finished.order_by(NodeExecution.ended_at.desc()))
                   if run.node_id in self.graph.reachable(e.node_id)]  # fmt: skip
        if not earlier or earlier[0].node_type == "signature":
            raise conflict("no_previous", "There is no earlier approval or review to return to.")
        if len(self.active()) > 1:
            raise conflict(
                "parallel_active", "Other branches are running. Request changes instead."
            )
        for t in self.tasks(run):
            if t.status in ("open", "queued"):
                t.status, t.outcome = "stopped", "returned"
            t.recipient.status = "waiting"
        run.status, run.outcome, run.ended_at = "stopped", "returned", datetime.now(UTC)
        self.db.flush()
        self.enter(self.graph.node(earlier[0].node_id))
        text = f"{task.recipient.name} returned this step. {comment or ''}"
        for t in self.open_tasks():
            notify.to_recipient(self.db, t.recipient, "message", self.doc,
                                dedupe=f"returned:{t.id}", comment=text)  # fmt: skip
        self.refresh_status()

    def stop(self, status: str, reason: str | None, *, kind: str | None = None, name: str = ""
             ) -> None:  # fmt: skip
        """End this round early, close every signing link and tell the people involved."""
        now = datetime.now(UTC)
        for run in self.active():
            run.status, run.outcome, run.ended_at = "stopped", status, now
        unfinished = select(WorkflowTask).where(
            WorkflowTask.document_id == self.doc.id, WorkflowTask.status.in_(["open", "queued"])
        )
        waiting = []
        for t in self.db.scalars(unfinished):
            if t.status == "open":
                waiting.append(t.recipient)
            t.status = "stopped"
        self.instance.status, self.instance.ended_at = "stopped", now
        for r in self.doc.recipients:
            r.token_hash, r.session_epoch = None, r.session_epoch + 1
        move(self.db, self.doc, status, self.actor, reason)
        for r in waiting:
            notify.to_recipient(
                self.db, r, "cancelled", self.doc, dedupe=f"stop:{self.instance.id}"
            )
        if kind and self.actor.user_id != self.doc.owner_id:
            notify.to_user(self.db, self.doc.owner, kind, self.doc, name=name, comment=reason,
                           dedupe=f"stop-owner:{self.instance.id}")  # fmt: skip
        notify.emit(self.db, self.doc.org_id, f"document.{status}", self.doc)

    def refresh_status(self) -> None:
        """Derive the visible status from the open and finished tasks."""
        if self.instance.status != "running" or self.doc.status not in IN_PROGRESS:
            return
        rows = self.db.execute(
            select(WorkflowTask.kind, WorkflowTask.status, WorkflowTask.outcome)
            .join(NodeExecution)
            .where(NodeExecution.instance_id == self.instance.id)
        ).all()
        waiting = {kind for kind, status, _ in rows if status == "open"}
        done = {kind for kind, _, outcome in rows if outcome == "done"}
        if "signature" in waiting:
            status = "partially_signed" if "signature" in done else "pending_signature"
        elif "approval" in waiting:
            status = "partially_approved" if "approval" in done else "pending_approval"
        elif waiting:
            status = "pending_review"
        else:
            return  # waiting on a timer
        move(self.db, self.doc, status, self.system)


def day(value: datetime | None) -> str:
    return value.strftime("%d %b %Y") if value else "soon"


def escalate(db: Session, doc: Document, task: WorkflowTask, to: str, dedupe: str) -> None:
    targets: list[User] = []
    person = db.get(User, task.recipient.user_id) if task.recipient.user_id else None
    if to == "manager" and person and person.manager_id:
        targets = [db.get_one(User, person.manager_id)]
    elif to == "administrators":
        admins = (
            select(UserRole.user_id)
            .join(Role)
            .where(Role.org_id == doc.org_id, Role.key == "workflow_administrator")
        )
        targets = list(db.scalars(select(User).where(User.id.in_(admins))))
    for user in targets or [doc.owner]:  # nobody to escalate to: the owner has to know
        notify.to_user(db, user, "escalation", doc, name=task.recipient.name,
                       due=day(task.due_at), dedupe=dedupe)  # fmt: skip
    audit.record(db, system_actor(doc.org_id), "workflow.escalated", "document", doc.id,
                 recipient=task.recipient.email, to=to)  # fmt: skip


def start(db: Session, doc: Document, graph: Graph, actor: Actor) -> WorkflowInstance:
    instance = WorkflowInstance(
        org_id=doc.org_id, document_id=doc.id, version_id=doc.workflow_version_id, context={},
        round=doc.round, graph=graph.model_dump(mode="json"), status="running",
    )  # fmt: skip
    db.add(instance)
    db.flush()
    Engine(db, doc, instance, actor).begin()
    return instance


def finish_wait(db: Session, run_id: uuid.UUID, now: datetime) -> None:
    """Continue one wait step whose time has come."""
    run = db.get_one(NodeExecution, run_id)
    doc_id = db.get_one(WorkflowInstance, run.instance_id).document_id
    doc = db.get_one(Document, doc_id, with_for_update=True, populate_existing=True)
    db.refresh(run)
    if run.status != "active" or run.due_at is None or run.due_at > now:
        return
    engine = Engine.load(db, doc, system_actor(doc.org_id))
    engine.leave(run, engine.graph.node(run.node_id))
    engine.refresh_status()


def check_deadline(db: Session, task: WorkflowTask, now: datetime) -> None:
    """Send what is due for one open task. Dedupe keys make this safe to repeat."""
    doc = db.get_one(Document, task.document_id)
    if doc.status not in IN_PROGRESS or task.opened_at is None:
        return
    defaults = db.get_one(Organization, doc.org_id).settings.get("reminders") or {}
    instance = db.get_one(WorkflowInstance, task.execution.instance_id)
    c = Graph.model_validate(instance.graph).node(task.execution.node_id).config

    def pick(value: int | None, name: str) -> int | None:
        return value if value is not None else defaults.get(name)

    every = pick(c.reminder_every_days, "every_days")
    before = pick(c.remind_before_days, "before_days")
    after = pick(c.escalate_after_days, "escalate_after_days")
    r, due = task.recipient, task.due_at
    if due is not None and now > due + timedelta(days=c.grace_days):
        late = (now - due).days
        notify.to_recipient(db, r, "overdue", doc, due=day(due),
                            dedupe=f"overdue:{task.id}:{late // every if every else 0}")  # fmt: skip
        if after is not None and late >= after and task.escalated_at is None:
            task.escalated_at = now
            escalate(db, doc, task, c.escalate_to, f"escalate:{task.id}")
    elif due is not None and before is not None and now >= due - timedelta(days=before):
        notify.to_recipient(db, r, "reminder", doc, dedupe=f"before:{task.id}", due=day(due))
    elif every and (n := (now - task.opened_at).days // every):
        notify.to_recipient(db, r, "reminder", doc, dedupe=f"every:{task.id}:{n}", due=day(due))
