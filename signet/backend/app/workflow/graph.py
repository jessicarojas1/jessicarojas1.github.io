"""Workflow definition format and the checks a workflow has to pass before publication."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .expressions import Logic

HUMAN = {"approval", "signature", "review", "acknowledge"}
NodeType = Literal[
    "start", "approval", "signature", "review", "acknowledge", "condition", "parallel", "merge",
    "wait", "deadline", "reminder", "escalation", "notification", "webhook", "archive", "end",
]  # fmt: skip


class Branch(BaseModel):
    id: str = Field(max_length=60)
    label: str = Field(max_length=80)
    logic: Logic


class NodeConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    participants: list[str] = Field(default_factory=list, max_length=50)
    order: Literal["parallel", "sequential"] = "parallel"
    mode: Literal["all", "any", "quorum"] = "all"
    quorum: int | None = Field(None, ge=1, le=100)
    on_reject: Literal["stop", "return_to_sender", "branch"] = "stop"
    due_days: int | None = Field(None, ge=0, le=3650)
    business_days: bool = True
    grace_days: int = Field(0, ge=0, le=365)
    reminder_every_days: int | None = Field(None, ge=1, le=365)
    remind_before_days: int | None = Field(None, ge=0, le=365)
    escalate_after_days: int | None = Field(None, ge=0, le=365)
    escalate_to: Literal["manager", "owner", "administrators"] = "manager"
    branches: list[Branch] = Field(default_factory=list, max_length=20)
    wait_days: int | None = Field(None, ge=0, le=3650)
    wait_until_field: str | None = Field(None, max_length=120)
    message: str | None = Field(None, max_length=2000)


class Node(BaseModel):
    id: str = Field(min_length=1, max_length=60)
    type: NodeType
    label: str = Field("", max_length=120)
    x: float = 0
    y: float = 0
    config: NodeConfig = Field(default_factory=NodeConfig)


class Edge(BaseModel):
    id: str = Field(max_length=120)
    source: str
    target: str
    branch: str | None = Field(None, max_length=60)


class Participant(BaseModel):
    key: str = Field(min_length=1, max_length=60, pattern=r"^[a-z0-9_]+$")
    label: str = Field(max_length=80)
    resolve: Literal["ask", "requestor", "requestor_manager", "department_head", "user", "group"]
    target_id: str | None = None


class Graph(BaseModel):
    participants: list[Participant] = Field(default_factory=list, max_length=50)
    nodes: list[Node] = Field(max_length=200)
    edges: list[Edge] = Field(max_length=500)

    def node(self, node_id: str) -> Node:
        return next(n for n in self.nodes if n.id == node_id)

    def out(self, node_id: str) -> list[Edge]:
        return [e for e in self.edges if e.source == node_id]

    def reachable(self, start: str) -> set[str]:
        """Nodes strictly after ``start``."""
        seen: set[str] = set()
        todo = [e.target for e in self.out(start)]
        while todo:
            current = todo.pop()
            if current not in seen:
                seen.add(current)
                todo += [e.target for e in self.out(current)]
        return seen


Report = Callable[..., None]


def validate(g: Graph) -> list[dict[str, Any]]:
    """Return problems as {node, message}. An empty list means the workflow can be published."""
    problems: list[dict[str, Any]] = []

    def bad(message: str, node: str | None = None) -> None:
        problems.append({"node": node, "message": message})

    ids = {n.id for n in g.nodes}
    if len(ids) != len(g.nodes):
        bad("Two steps share the same id.")
        return problems
    if any(e.source not in ids or e.target not in ids for e in g.edges):
        bad("A connection points to a step that does not exist.")
        return problems
    starts = [n for n in g.nodes if n.type == "start"]
    ends = {n.id for n in g.nodes if n.type == "end"}
    if len(starts) != 1:
        bad("A workflow needs exactly one Start step.")
    if not ends:
        bad("A workflow needs an End step.")
    if problems:
        return problems
    keys = {p.key for p in g.participants}
    if len(keys) != len(g.participants):
        bad("Two participants share the same key.")
    for p in g.participants:
        if p.resolve in ("user", "group") and not p.target_id:
            bad(f"Choose who “{p.label}” is.")
    from_start = g.reachable(starts[0].id) | {starts[0].id}
    for n in g.nodes:
        name = n.label or n.type.title()
        if n.id in g.reachable(n.id):
            bad(f"“{name}” is part of a loop. Use “return to sender” instead of looping.", n.id)
        elif n.id not in from_start:
            bad(f"“{name}” is not connected to Start.", n.id)
        else:
            _check_node(g, n, name, keys, ends, bad)
    if not any(n.type in HUMAN for n in g.nodes):
        bad("A workflow needs at least one approval, signature, review or acknowledgement.")
    return problems


def _check_node(g: Graph, n: Node, name: str, keys: set[str], ends: set[str], bad: Report) -> None:
    c, outgoing = n.config, g.out(n.id)
    incoming = [e for e in g.edges if e.target == n.id]
    if n.type == "end":
        if outgoing:
            bad("Nothing can follow End.", n.id)
        return
    if n.type in HUMAN:
        _check_human(n, name, keys, outgoing, bad)
    elif n.type == "condition":
        wanted = sorted([*(b.id for b in c.branches), "else"])
        if not c.branches:
            bad(f"“{name}” needs at least one rule.", n.id)
        if sorted(e.branch or "" for e in outgoing) != wanted:
            bad(f"Connect every outcome of “{name}”, including “otherwise”, once.", n.id)
    elif n.type == "parallel":
        if len(outgoing) < 2:
            bad(f"“{name}” needs at least two branches.", n.id)
    elif len(outgoing) != 1:
        bad(f"“{name}” needs exactly one next step.", n.id)
    if n.type == "merge" and len(incoming) < 2:
        bad(f"“{name}” needs at least two incoming branches.", n.id)
    if n.type != "merge" and len(incoming) > 1 and _concurrent(g, incoming):
        bad(f"Parallel branches meet at “{name}”. Add a Merge step before it.", n.id)
    if n.type == "wait" and c.wait_days is None and not c.wait_until_field:
        bad(f"Set how long “{name}” waits.", n.id)
    if n.type == "deadline" and c.due_days is None:
        bad(f"Set the number of days for “{name}”.", n.id)
    if n.type == "notification" and not c.participants:
        bad(f"Choose who “{name}” notifies.", n.id)
    if set(c.participants) - keys:
        bad(f"“{name}” refers to an unknown participant.", n.id)


def _check_human(n: Node, name: str, keys: set[str], outgoing: list[Edge], bad: Report) -> None:
    c = n.config
    if not c.participants:
        bad(f"Choose who acts on “{name}”.", n.id)
    if c.mode == "quorum" and not c.quorum:
        bad(f"Set how many approvals “{name}” needs.", n.id)
    if n.type == "signature" and c.mode != "all":
        bad(f"“{name}” collects signatures, so everyone has to sign.", n.id)
    branches = sorted(e.branch or "" for e in outgoing)
    if c.on_reject == "branch":
        if n.type != "approval":
            bad(f"Only approvals can have a rejected path, not “{name}”.", n.id)
        if branches != ["", "rejected"]:
            bad(f"Connect both the approved and rejected paths of “{name}”.", n.id)
    elif branches != [""]:
        bad(f"“{name}” needs exactly one next step.", n.id)


def _concurrent(g: Graph, incoming: list[Edge]) -> bool:
    """True when two incoming paths can be active together: they split at a Parallel step."""
    merges = [n.id for n in g.nodes if n.type == "merge"]
    for p in (n for n in g.nodes if n.type == "parallel"):
        branches = [g.reachable(e.target) | {e.target} for e in g.out(p.id)]
        merged: set[str] = set()
        for m in merges:
            if sum(m in b for b in branches) > 1:
                merged |= g.reachable(m) | {m}
        hit = set()
        for e in incoming:
            if e.source in merged:
                continue
            for i, (edge, b) in enumerate(zip(g.out(p.id), branches, strict=True)):
                if e.source in b or e.id == edge.id:
                    hit.add(i)
        if len(hit) > 1:
            return True
    return False


KINDS = {"sign": "signature", "approve": "approval", "review": "review",
         "acknowledge": "acknowledge"}  # fmt: skip


def simple(recipients: list[dict[str, Any]], routing: str) -> Graph:
    """Graph for a document sent without a designed workflow.

    Items have role_key, label, action, position and due_days. People with the same position act
    at the same time.
    """
    nodes = [Node(id="start", type="start", label="Start")]
    edges: list[Edge] = []
    groups: dict[int, list[dict[str, Any]]] = {}
    for r in recipients:
        if r["action"] in KINDS:
            groups.setdefault(r["position"] if routing == "sequential" else 1, []).append(r)

    def link(a: str, b: str) -> None:
        edges.append(Edge(id=f"{a}-{b}", source=a, target=b))

    tail = "start"
    for step, position in enumerate(sorted(groups), 1):
        members = [
            Node(
                id=f"s{step}_{i}", type=KINDS[r["action"]], label=r["label"],  # type: ignore[arg-type]
                x=step * 260, y=i * 110,
                config=NodeConfig(participants=[r["role_key"]], due_days=r.get("due_days"),
                                  business_days=False),
            )
            for i, r in enumerate(groups[position], 1)
        ]  # fmt: skip
        nodes += members
        if len(members) == 1:
            link(tail, members[0].id)
            tail = members[0].id
            continue
        split, join = f"p{step}", f"m{step}"
        nodes += [Node(id=split, type="parallel", label="At the same time"),
                  Node(id=join, type="merge", label="Everyone done")]  # fmt: skip
        link(tail, split)
        for m in members:
            link(split, m.id)
            link(m.id, join)
        tail = join
    nodes.append(Node(id="end", type="end", label="Complete"))
    link(tail, "end")
    people = {r["role_key"]: r["label"] for r in recipients}
    return Graph(
        participants=[Participant(key=k, label=v, resolve="ask") for k, v in people.items()],
        nodes=nodes, edges=edges,
    )  # fmt: skip
