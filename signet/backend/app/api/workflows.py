"""Workflow designer: drafts, validation, simulation, publication and versions."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.core.context import Actor
from app.core.errors import conflict, invalid, not_found
from app.models import WorkflowDefinition, WorkflowInstance, WorkflowVersion
from app.services import audit
from app.workflow.expressions import evaluate
from app.workflow.graph import HUMAN, Graph, Node, validate

from .deps import Db, requires, scoped

router = APIRouter(
    prefix="/api/v1/workflows", tags=["workflows"], dependencies=[Depends(scoped("workflows"))]
)


def can(permission: str) -> Any:
    return Annotated[Actor, Depends(requires(permission))]


def _load(db: Db, actor: Actor, item_id: uuid.UUID, *, lock: bool = False) -> WorkflowDefinition:
    row = db.get(WorkflowDefinition, item_id, with_for_update=lock)
    if row is None or row.org_id != actor.org_id:
        raise not_found("Workflow")
    return row


def _out(d: WorkflowDefinition, *, graphs: bool = False) -> dict[str, Any]:
    live = next((v for v in reversed(d.versions) if v.status == "published"), None)
    draft = next((v for v in d.versions if v.status == "draft"), None)
    out = {
        "id": d.id, "name": d.name, "description": d.description, "category": d.category,
        "active": d.active, "updated_at": d.updated_at,
        "published": {"id": live.id, "number": live.number, "at": live.published_at}
        if live else None,
        "asks": [{"key": p["key"], "label": p["label"]} for p in live.graph["participants"]
                 if p["resolve"] == "ask"] if live else [],
        "has_draft": draft is not None,
    }  # fmt: skip
    if graphs:
        out["graph"] = (draft or live or d.versions[-1]).graph
        out["published_graph"] = live.graph if live else None
        out["versions"] = [{"id": v.id, "number": v.number, "status": v.status,
                            "published_at": v.published_at} for v in d.versions]  # fmt: skip
    return out


@router.get("")
def list_workflows(actor: can("workflow.view"), db: Db) -> list[dict[str, Any]]:
    rows = db.scalars(select(WorkflowDefinition).where(WorkflowDefinition.org_id == actor.org_id)
                      .order_by(WorkflowDefinition.name))  # fmt: skip
    items = [_out(d) for d in rows]
    if not actor.can("workflow.manage"):
        items = [i for i in items if i["active"] and i["published"]]
    return items


class DefinitionBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(None, max_length=1000)
    category: str | None = Field(None, max_length=80)


class NewBody(DefinitionBody):
    copy_of: uuid.UUID | None = None


BLANK = Graph(
    nodes=[Node(id="start", type="start", label="Start", x=0, y=120),
           Node(id="end", type="end", label="End", x=520, y=120)], edges=[],
).model_dump(mode="json")  # fmt: skip


@router.post("", status_code=201)
def create(body: NewBody, actor: can("workflow.manage"), db: Db) -> dict[str, Any]:
    graph = _out(_load(db, actor, body.copy_of), graphs=True)["graph"] if body.copy_of else BLANK
    row = WorkflowDefinition(org_id=actor.org_id, created_by=actor.user_id,
                             **body.model_dump(exclude={"copy_of"}))  # fmt: skip
    db.add(row)
    db.flush()
    db.add(WorkflowVersion(org_id=actor.org_id, definition_id=row.id, number=1, graph=graph))
    db.flush()
    db.refresh(row)
    audit.record(db, actor, "workflow.created", "workflow", row.id, name=row.name,
                 copy_of=body.copy_of)  # fmt: skip
    return _out(row, graphs=True)


@router.get("/{item_id}")
def get(item_id: uuid.UUID, actor: can("workflow.view"), db: Db) -> dict[str, Any]:
    out = _out(_load(db, actor, item_id), graphs=True)
    if not actor.can("workflow.manage"):
        if not out["published"]:
            raise not_found("Workflow")
        out["graph"] = out["published_graph"]
    return out


@router.patch("/{item_id}")
def rename(
    item_id: uuid.UUID, body: DefinitionBody, actor: can("workflow.manage"), db: Db
) -> dict[str, Any]:
    row = _load(db, actor, item_id)
    for key, value in body.model_dump().items():
        setattr(row, key, value)
    audit.record(db, actor, "workflow.updated", "workflow", row.id, **body.model_dump())
    return _out(row, graphs=True)


@router.put("/{item_id}/draft")
def save_draft(
    item_id: uuid.UUID, body: Graph, actor: can("workflow.manage"), db: Db
) -> dict[str, Any]:
    """Save the drawing. Published versions never change; documents in progress keep theirs."""
    row = _load(db, actor, item_id, lock=True)
    draft = next((v for v in row.versions if v.status == "draft"), None)
    if draft is None:
        number = max(v.number for v in row.versions) + 1
        draft = WorkflowVersion(org_id=row.org_id, definition_id=row.id, number=number)
        db.add(draft)
    draft.graph = body.model_dump(mode="json")
    db.flush()
    db.refresh(row)
    audit.record(db, actor, "workflow.draft_saved", "workflow", row.id, version=draft.number)
    return {"problems": validate(body), "number": draft.number}


@router.post("/{item_id}/publish")
def publish(item_id: uuid.UUID, actor: can("workflow.publish"), db: Db) -> dict[str, Any]:
    row = _load(db, actor, item_id, lock=True)
    draft = next((v for v in row.versions if v.status == "draft"), None)
    if draft is None:
        raise conflict("no_draft", "There are no changes to publish.")
    if problems := validate(Graph.model_validate(draft.graph)):
        raise invalid("workflow_invalid", problems[0]["message"], problems)
    for v in row.versions:
        if v.status == "published":
            v.status = "retired"
    draft.status, draft.published_at = "published", datetime.now(UTC)
    draft.published_by, row.active = actor.user_id, True
    db.flush()
    audit.record(db, actor, "workflow.published", "workflow", row.id, version=draft.number)
    return _out(row, graphs=True)


class ActiveBody(BaseModel):
    active: bool


@router.put("/{item_id}/active")
def activate(
    item_id: uuid.UUID, body: ActiveBody, actor: can("workflow.publish"), db: Db
) -> dict[str, Any]:
    row = _load(db, actor, item_id)
    row.active = body.active
    audit.record(db, actor, "workflow.activated" if body.active else "workflow.deactivated",
                 "workflow", row.id)  # fmt: skip
    return _out(row)


@router.get("/{item_id}/runs")
def runs(item_id: uuid.UUID, actor: can("workflow.administer"), db: Db) -> dict[str, Any]:
    row = _load(db, actor, item_id)
    versions = [v.id for v in row.versions]
    counts = db.execute(
        select(WorkflowInstance.status, func.count())
        .where(WorkflowInstance.version_id.in_(versions)).group_by(WorkflowInstance.status)
    ).all()  # fmt: skip
    recent = db.scalars(
        select(WorkflowInstance).where(WorkflowInstance.version_id.in_(versions))
        .order_by(WorkflowInstance.created_at.desc()).limit(50)
    )  # fmt: skip
    return {
        "counts": dict(counts),  # type: ignore[arg-type]
        "items": [{"id": i.id, "document_id": i.document_id, "status": i.status,
                   "started_at": i.created_at, "ended_at": i.ended_at} for i in recent],
    }  # fmt: skip


class SimulateBody(BaseModel):
    graph: Graph
    context: dict[str, Any] = Field(default_factory=dict, max_length=20)
    decisions: dict[str, str] = Field(default_factory=dict, max_length=200)


@router.post("/simulate")
def simulate(body: SimulateBody, _: can("workflow.manage")) -> dict[str, Any]:
    """Walk through the drawing with sample data. Nothing is stored and nobody is notified."""
    g = body.graph
    if problems := validate(g):
        return {"problems": problems, "steps": []}
    outcome: dict[str, str] = {}
    steps: list[dict[str, Any]] = []
    waiting: set[str] = set()
    todo = [next(n.id for n in g.nodes if n.type == "start")]
    stopped = False
    while (todo or waiting) and not stopped:
        if not todo:
            # Only merges are left: release one that no other merge can still reach.
            ready = [m for m in waiting if not any(m in g.reachable(o) for o in waiting - {m})]
            waiting.discard(ready[0])
            todo.append(ready[0])
            node = g.node(ready[0])
        else:
            node = g.node(todo[0])
            if node.type == "merge":
                todo.pop(0)
                waiting.add(node.id)
                continue
        todo.pop(0)
        result, branch = "done", None
        if node.type == "condition":
            context = {**body.context, "outcome": outcome}
            branch = next(
                (b.id for b in node.config.branches if evaluate(b.logic, context)), "else"
            )
            result = branch
        elif node.type in HUMAN:
            result = body.decisions.get(node.id, "approved")
            outcome[node.id] = outcome[node.label] = result
            if result == "rejected":
                branch = "rejected" if node.config.on_reject == "branch" else None
                stopped = branch is None
        steps.append({"node": node.id, "type": node.type, "label": node.label, "result": result})
        if not stopped:
            todo += [e.target for e in g.out(node.id) if e.branch == branch]
    return {"problems": [], "steps": steps, "stopped": stopped}
