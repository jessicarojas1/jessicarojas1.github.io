"""Workflow engine: routing, rules, timers, escalation, publication and simulation."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from app.core.db import system_session
from app.models import Document, Job, NodeExecution, Notification, User, WorkflowTask
from app.services import scheduler
from app.workflow.calendar import add_days
from app.workflow.expressions import CalcError, Logic, calculate, evaluate
from app.workflow.graph import Graph, validate
from sqlalchemy import func, select, update
from tests.flow import Draft, Signer, code, mails, ok, person, text, work


def node(id_, type_, *people, **config):
    if people:
        config["participants"] = list(people)
    return {"id": id_, "type": type_, "label": id_.title(), "config": config}


def graph(nodes, edges, people=()):
    links = []
    for e in edges:
        a, b, *branch = e.split(">")
        links.append({"id": e, "source": a, "target": b, "branch": branch[0] if branch else None})
    return {
        "nodes": [node("start", "start"), *nodes, node("end", "end")], "edges": links,
        "participants": [{"key": k, "label": k, "resolve": "ask"} if isinstance(k, str) else k
                         for k in people],
    }  # fmt: skip


def publish(org, drawing):
    name = f"Flow {uuid.uuid4().hex[:6]}"
    item = ok(org.admin.post("/workflows", json={"name": name}), 201)
    saved = ok(org.admin.put(f"/workflows/{item['id']}/draft", json=drawing))
    assert saved["problems"] == []
    out = ok(org.admin.post(f"/workflows/{item['id']}/publish"))
    return item["id"], out["published"]["id"]


def start(owner, pdf, version, people, **patch):
    draft = Draft(owner, pdf, people, **patch)
    draft.send(workflow_version_id=version)
    return draft


def role(client, key, action="approve"):
    return person(client, action=action, role_key=key)


def later(days):
    """Pretend that time passed for every open task and timer."""
    gap = timedelta(days=days)
    with system_session() as db:
        db.execute(update(WorkflowTask).where(WorkflowTask.status == "open").values(
            opened_at=WorkflowTask.opened_at - gap, due_at=WorkflowTask.due_at - gap))  # fmt: skip
        db.execute(update(NodeExecution).where(NodeExecution.status == "active")
                   .values(due_at=NodeExecution.due_at - gap))  # fmt: skip
        db.execute(update(Job).where(Job.kind == "task_deadline", Job.dedupe_key.is_not(None))
                   .values(dedupe_key=None))  # fmt: skip
    scheduler.tick()
    work()


AMOUNT = {"id": "big", "label": "Over 10,000",
          "logic": {"rules": [{"field": "document.amount", "op": "gt", "value": 10000}]}}  # fmt: skip


def approval_flow():
    return graph(
        [node("manager", "approval", "manager"), node("value", "condition", branches=[AMOUNT]),
         node("executive", "approval", "executive"), node("sign", "signature", "employee"),
         node("store", "archive")],
        ["start>manager", "manager>value", "value>executive>big", "value>sign>else",
         "executive>sign", "sign>store", "store>end"],
        ("manager", "executive", "employee"),
    )  # fmt: skip


@pytest.mark.parametrize(("amount", "executive"), [("25000", True), ("500", False)])
def test_condition_routes_by_amount_and_archives(org, pdf, amount, executive):
    _, version = publish(org, approval_flow())
    owner, m, x, e = org.user(), org.user(), org.user(), org.user()
    people = [role(m, "manager"), role(x, "executive"), role(e, "employee", "sign")]
    draft = start(owner, pdf, version, people, amount=amount)
    Signer.internal(m, draft).done()
    status = draft.get()["status"]
    if executive:
        assert status == "partially_approved"
        assert code(Signer.internal(e, draft).call("GET")) == "not_your_turn"
        Signer.internal(x, draft).done()
    Signer.internal(e, draft).done()
    work()
    doc = draft.get()
    assert doc["status"] == "archived" and doc["completed_at"]
    states = {r["role_key"]: r["status"] for r in doc["recipients"]}
    assert states["executive"] == ("completed" if executive else "skipped")


def test_manager_is_resolved_from_the_directory(org, pdf):
    people = ({"key": "boss", "label": "Manager", "resolve": "requestor_manager"},)
    _, version = publish(
        org, graph([node("ok", "approval", "boss")], ["start>ok", "ok>end"], people)
    )
    boss = org.user(name="Mia Manager")
    owner, lone = org.user(manager_id=boss.user.id), org.user()
    draft = start(owner, pdf, version, [])
    assert [r["name"] for r in draft.get()["recipients"]] == ["Mia Manager"]
    orphan = Draft(lone, pdf, [])
    got = lone.post(f"/documents/{orphan.id}/send", json={"workflow_version_id": version})
    assert code(got) == "participant_missing"
    assert orphan.get()["status"] == "draft", "a failed send must leave the draft unchanged"


def test_any_and_quorum(org, pdf):
    owner, people = org.user(), [org.user() for _ in range(3)]
    listed = [{"key": "team", "label": "Team", "resolve": "group", "target_id": None}]
    members = [str(p.user.id) for p in people]
    group = ok(org.admin.post("/admin/groups", json={"name": "Board", "member_ids": members}), 201)
    listed[0]["target_id"] = group["id"]
    for config, needed in (({"mode": "any"}, 1), ({"mode": "quorum", "quorum": 2}, 2)):
        drawing = graph(
            [node("vote", "approval", "team", **config)], ["start>vote", "vote>end"], listed
        )
        _, version = publish(org, drawing)
        draft = start(owner, pdf, version, [])
        ids = {r["email"]: r["id"] for r in draft.get()["recipients"]}
        for p in people[:needed]:
            assert not draft.get()["finalizing"]
            Signer(ids[p.user.email], p.http).done()
        assert draft.get()["finalizing"]
        last = Signer(ids[people[2].user.email], people[2].http)
        assert last.finish().status_code == 409, "the vote is closed"
        # Two refusals make a quorum of two out of three impossible.
        draft = start(owner, pdf, version, [])
        ids = {r["email"]: r["id"] for r in draft.get()["recipients"]}
        for p in people[: 4 - needed]:
            assert draft.get()["status"] != "rejected"
            ok(Signer(ids[p.user.email], p.http).refuse("reject"), 204)
        assert draft.get()["status"] == "rejected"


def test_parallel_branches_wait_for_the_slow_one(org, pdf):
    drawing = graph(
        [node("split", "parallel"), node("note", "notification", "legal"),
         node("legal", "approval", "legal"), node("join", "merge"),
         node("sign", "signature", "signer")],
        ["start>split", "split>note", "split>legal", "note>join", "legal>join", "join>sign",
         "sign>end"],
        ("legal", "signer"),
    )  # fmt: skip
    _, version = publish(org, drawing)
    owner, legal, signer = org.user(), org.user(), org.user()
    draft = start(owner, pdf, version, [role(legal, "legal"), role(signer, "signer", "sign")])
    # The notification branch finished at once; the merge has to wait for the approval.
    assert draft.get()["status"] == "pending_approval"
    active = [s["node_id"] for s in draft.progress()["steps"] if s["status"] == "active"]
    assert sorted(active) == ["join", "legal"]
    Signer.internal(legal, draft).done()
    assert draft.get()["status"] == "pending_signature"


def test_rejected_path_and_previous_outcome_rule(org, pdf):
    rule = {"id": "no", "label": "Rejected",
            "logic": {"rules": [{"field": "outcome.first", "op": "eq", "value": "rejected"}]}}  # fmt: skip
    drawing = graph(
        [node("first", "approval", "a", on_reject="branch"),
         node("second", "review", "b"), node("check", "condition", branches=[rule]),
         node("third", "acknowledge", "c")],
        ["start>first", "first>end", "first>second>rejected", "second>check", "check>third>no",
         "check>end>else", "third>end"],
        ("a", "b", "c"),
    )  # fmt: skip
    _, version = publish(org, drawing)
    owner, a, b, c = (org.user() for _ in range(4))
    people = [role(a, "a"), role(b, "b", "review"), role(c, "c", "acknowledge")]
    draft = start(owner, pdf, version, people)
    ok(Signer.internal(a, draft).refuse("reject"), 204)
    Signer.internal(b, draft).done()
    Signer.internal(c, draft).done()
    work()
    assert draft.get()["status"] == "completed"


def test_return_to_previous_and_changes_requested(org, pdf):
    owner, a, b = org.user(), org.user(), org.user()
    draft = Draft(owner, pdf, [person(a, 1, "approve"), person(b, 2, "approve")])
    draft.send()
    one, two = Signer.internal(a, draft), Signer.internal(b, draft)
    assert code(one.refuse("return")) == "no_previous"
    one.done()
    ok(two.refuse("return", "Look at page 2"), 204)
    assert code(two.call("GET")) == "not_your_turn"
    one.done()
    ok(two.refuse("request_changes", "Wrong price"), 204)
    doc = draft.get()
    assert doc["status"] == "changes_requested"
    note = ok(owner.get("/notifications"))["items"][0]
    assert note["kind"] == "changes_requested" and "Wrong price" in note["body"]
    draft.send()  # a second round starts from the first step
    one.done()
    two.done()
    work()
    assert draft.get()["status"] == "completed"


def test_wait_reminder_overdue_and_escalation(org, pdf):
    drawing = graph(
        [node("pause", "wait", wait_days=3, business_days=False),
         node("ok", "approval", "a", due_days=5, business_days=False, remind_before_days=2,
              reminder_every_days=1, escalate_after_days=2)],
        ["start>pause", "pause>ok", "ok>end"], ("a",),
    )  # fmt: skip
    _, version = publish(org, drawing)
    boss = org.user()
    owner, a = org.user(), org.user(manager_id=boss.user.id)
    draft = start(owner, pdf, version, [role(a, "a")])
    scheduler.tick()
    work()
    assert draft.get()["status"] == "sent" and ok(a.get("/tasks"))["total"] == 0
    later(4)
    assert draft.get()["status"] == "pending_approval"

    def kinds(client):
        with system_session() as db:
            rows = db.scalars(select(Notification.kind).where(
                Notification.user_id == client.user.id).order_by(Notification.created_at))  # fmt: skip
            return list(rows)

    assert kinds(a) == ["approve_request"]
    later(4)
    assert kinds(a) == ["approve_request", "reminder"]
    scheduler.tick()
    scheduler.tick()
    work()
    assert kinds(a) == ["approve_request", "reminder"], "ticks must not repeat messages"
    later(4)
    assert kinds(a)[-1] == "overdue" and kinds(boss) == ["escalation"]
    later(1)
    assert kinds(boss) == ["escalation"], "one escalation per task"
    assert ok(owner.get("/dashboard"))["overdue"] == 1


def test_expiration_closes_the_document(org, pdf):
    owner, address = org.user(), f"{org.tag}-x@partner.example"
    draft = Draft(owner, pdf, [person(address)], expiration_date=str(datetime.now(UTC).date()))
    draft.send()
    signer = Signer.external(address)
    scheduler.tick()
    work()
    assert draft.get()["status"] == "pending_signature", "the last day still counts"
    with system_session() as db:
        db.execute(update(Document).where(Document.id == draft.id)
                   .values(expiration_date=datetime.now(UTC).date() - timedelta(days=2)))  # fmt: skip
        db.execute(update(Job).where(Job.kind == "expire").values(dedupe_key=None))
    scheduler.tick()
    work()
    assert draft.get()["status"] == "expired"
    assert signer.call("GET").status_code == 401


def test_published_changes_do_not_touch_running_documents(org, pdf):
    flow, version = publish(org, approval_flow())
    owner, m, x, e = (org.user() for _ in range(4))
    people = [role(m, "manager"), role(x, "executive"), role(e, "employee", "sign")]
    draft = start(owner, pdf, version, people, amount="50000")
    shorter = graph([node("sign", "signature", "employee")], ["start>sign", "sign>end"],
                    ("employee",))  # fmt: skip
    ok(org.admin.put(f"/workflows/{flow}/draft", json=shorter))
    new = ok(org.admin.post(f"/workflows/{flow}/publish"))
    assert [v["status"] for v in new["versions"]] == ["retired", "published"]
    Signer.internal(m, draft).done()
    assert draft.get()["status"] == "partially_approved", "the old version still applies"
    late = Draft(owner, pdf, people)
    got = owner.post(f"/documents/{late.id}/send", json={"workflow_version_id": version})
    assert code(got) == "workflow_inactive"


def test_workflow_permissions_and_tenants(org, other, pdf):
    flow, _ = publish(org, approval_flow())
    user = org.user()
    assert user.post("/workflows", json={"name": "x"}).status_code == 403
    assert user.post(f"/workflows/{flow}/publish").status_code == 403
    assert ok(user.get("/workflows"))[0]["id"] == flow
    assert other.admin.get(f"/workflows/{flow}").status_code == 404
    draft = Draft(user, pdf, [person(user)])
    draft.send()
    assert org.user().post(f"/documents/{draft.id}/stop",
                           json={"action": "cancel", "reason": "x"}).status_code == 404  # fmt: skip
    manager = org.user("workflow_administrator")
    got = manager.post(f"/documents/{draft.id}/stop", json={"action": "cancel", "reason": "Leaver"})
    assert ok(got)["status"] == "cancelled" and "fields" not in got.json()


def test_simulation(org):
    body = {"graph": approval_flow(), "context": {"document": {"amount": 20000}}}
    steps = ok(org.admin.post("/workflows/simulate", json=body))["steps"]
    assert [s["node"] for s in steps] == [
        "start", "manager", "value", "executive", "sign", "store", "end"
    ]  # fmt: skip
    body["decisions"] = {"manager": "rejected"}
    got = ok(org.admin.post("/workflows/simulate", json=body))
    assert got["stopped"] and len(got["steps"]) == 2


def broken(change):
    g = approval_flow()
    change(g)
    return " ".join(p["message"] for p in validate(Graph.model_validate(g)))


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda g: g["edges"].pop(), "exactly one next step"),
        (lambda g: g["edges"].append({"id": "l", "source": "sign", "target": "manager"}), "loop"),
        (lambda g: g["nodes"].append(node("lost", "webhook")), "not connected"),
        (lambda g: g["edges"].pop(3), "including “otherwise”"),
        (lambda g: g["nodes"][1]["config"].update(participants=["ghost"]), "unknown participant"),
        (lambda g: g["nodes"][1]["config"].update(mode="quorum"), "how many approvals"),
        (lambda g: (g["nodes"].pop(0), g["edges"].pop(0)), "exactly one Start"),
    ],
)
def test_invalid_workflows_are_explained(change, message):
    assert message in broken(change)


def test_unmerged_parallel_branches_are_refused():
    g = graph([node("p", "parallel"), node("a", "approval", "x"), node("b", "approval", "x"),
               node("c", "signature", "x")],
              ["start>p", "p>a", "p>b", "a>c", "b>c", "c>end"], ("x",))  # fmt: skip
    assert "Merge" in " ".join(p["message"] for p in validate(Graph.model_validate(g)))


def test_business_days_skip_weekends_and_holidays():
    friday = date(2026, 12, 18)
    off = {date(2026, 12, 25)}
    assert add_days(friday, 1, business=True, holidays=off) == date(2026, 12, 21)
    assert add_days(friday, 5, business=True, holidays=off) == date(2026, 12, 28)
    assert add_days(friday, 5, business=False, holidays=off) == date(2026, 12, 23)


def test_rules_and_formulas():
    context = {"document": {"amount": "12,500.00", "department": "Legal"}, "field": {"a.b": "3"}}

    def rule(field, op, value=None):
        return evaluate(Logic(rules=[{"field": field, "op": op, "value": value}]), context)

    assert rule("document.amount", "gte", 12500) and not rule("document.amount", "gt", "12500")
    assert rule("document.department", "in", ["finance", "legal"])
    assert not rule("document.missing", "lt", 5), "a missing amount never passes"
    assert rule("document.missing", "is_empty") and rule("field.a.b", "eq", 3)
    assert calculate("({a} + 2) * -{b}", {"a": "1", "b": "0.5"}) == -1.5
    assert calculate("{a} + 1", {}) is None
    for bad in ("__import__('os')", "{a}.real", "9**9", "a + 1", "[1]"):
        with pytest.raises(CalcError):
            calculate(bad, {"a": 1})
    with pytest.raises(CalcError):
        calculate("1/{a}", {"a": 0})


def test_message_for_each_person_once(org, pdf):
    owner, a = org.user(), org.user()
    draft = Draft(owner, pdf, [person(a)], message="Please sign")
    draft.send()
    for _ in range(3):
        ok(owner.post(f"/documents/{draft.id}/remind"))
    work()
    got = [m["Subject"] for m in mails(a.user.email)]
    assert len(got) == 2, got  # the request and one reminder within the hour
    assert f"/sign/{draft.by_email[a.user.email]}" in text(mails(a.user.email)[0])
    with system_session() as db:
        dead = db.scalar(select(func.count()).select_from(Job).where(
            Job.org_id == org.id, Job.status == "dead"))  # fmt: skip
        assert dead == 0 and db.get(User, a.user.id).status == "active"


def test_a_workflow_cannot_leave_a_signer_out(org, pdf):
    owner, boss, signer = org.user(), org.user("approver"), org.user("signer")
    _, version = publish(org, graph(
        [node("ok", "approval", "boss"), node("sign", "signature", "signer")],
        ["start>ok", "ok>sign", "sign>end"], ["boss", "signer"]))  # fmt: skip
    wrong = [role(boss, "signer", "sign"), role(signer, "boss", "sign")]
    swapped = Draft(owner, pdf, [role(boss, "boss"), role(signer, "signer", "sign")])
    url = f"/documents/{swapped.id}/send"
    extra = Draft(owner, pdf, [role(boss, "boss"), role(signer, "signer", "sign"),
                               role(org.user("signer"), "nowhere", "sign")])  # fmt: skip
    body = {"workflow_version_id": version}
    assert code(owner.post(f"/documents/{extra.id}/send", json=body)) == "participant_unused"
    both = Draft(owner, pdf, wrong)
    assert code(owner.post(f"/documents/{both.id}/send", json=body)) == "participant_signature"
    ok(owner.post(url, json=body))
