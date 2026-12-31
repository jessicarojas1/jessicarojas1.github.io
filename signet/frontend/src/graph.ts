/** The workflow drawing: step types, outcomes and layout. The server validates and runs it. */
import type { Graph, GraphNode, Logic } from "./types";

export const HUMAN = ["approval", "signature", "review", "acknowledge"];
export const STEPS: Record<string, { label: string; group: string; about: string }> = {
  start: { label: "Start", group: "", about: "The document is sent." },
  approval: { label: "Approval", group: "People", about: "One or more people approve or reject." },
  signature: { label: "Signature", group: "People", about: "People sign the document." },
  review: { label: "Review", group: "People", about: "People review without approving." },
  acknowledge: { label: "Acknowledgement", group: "People", about: "People confirm that they read it." },
  condition: { label: "Condition", group: "Route", about: "Rules choose the next step. The first rule that matches wins." },
  parallel: { label: "Parallel", group: "Route", about: "Every branch runs at the same time." },
  merge: { label: "Merge", group: "Route", about: "Waits until every branch has arrived." },
  wait: { label: "Wait", group: "Time", about: "Pauses for some days or until a date." },
  deadline: { label: "Deadline", group: "Time", about: "Sets the deadline of the whole document." },
  reminder: { label: "Reminder", group: "Time", about: "Reminds everybody who still has to act." },
  escalation: { label: "Escalation", group: "Time", about: "Tells somebody that the document is waiting." },
  notification: { label: "Notification", group: "System", about: "Sends a message to participants." },
  webhook: { label: "Webhook", group: "System", about: "Tells the webhooks of your organization." },
  archive: { label: "Archive", group: "System", about: "Archives the document after completion." },
  end: { label: "End", group: "System", about: "The workflow is complete." },
};
export interface Branch { id: string; label: string; logic: Logic }

/** The ways out of a step. `null` is the normal one. */
export function outcomes(n: GraphNode): { branch: string | null; label: string }[] {
  if (n.type === "end") return [];
  if (n.type === "condition") return [...((n.config.branches as Branch[] | undefined) ?? []).map((b) => ({ branch: b.id, label: b.label })), { branch: "else", label: "Otherwise" }];
  if (n.type === "approval" && n.config.on_reject === "branch") return [{ branch: null, label: "Approved" }, { branch: "rejected", label: "Rejected" }];
  return [{ branch: null, label: "Next" }];
}

export function freeId(type: string, g: Graph): string {
  const taken = new Set(g.nodes.map((n) => n.id));
  for (let i = 1; ; i++) if (!taken.has(`${type}_${i}`)) return `${type}_${i}`;
}

/** Connect an outcome to a step. Except for Parallel, an outcome has one target. */
export function connect(g: Graph, source: string, branch: string | null, target: string | null): Graph {
  const many = g.nodes.find((n) => n.id === source)?.type === "parallel";
  const edges = g.edges.filter((e) => !(e.source === source && e.branch === branch && (!many || e.target === target)));
  if (target && target !== source) edges.push({ id: `${source}:${branch ?? ""}:${target}`, source, target, branch });
  return { ...g, edges };
}

/** Drop connections whose step or outcome no longer exists. */
export function clean(g: Graph): Graph {
  const known = new Map(g.nodes.map((n) => [n.id, new Set(outcomes(n).map((o) => o.branch))]));
  return { ...g, edges: g.edges.filter((e) => known.has(e.target) && known.get(e.source)?.has(e.branch)) };
}

/** Arrange steps from left to right by their longest distance from Start. */
export function tidy(g: Graph): Graph {
  const level = new Map(g.nodes.map((n) => [n.id, 0]));
  for (let i = 0; i < g.nodes.length; i++)
    for (const e of g.edges) level.set(e.target, Math.min(g.nodes.length, Math.max(level.get(e.target) ?? 0, (level.get(e.source) ?? 0) + 1)));
  const rows = new Map<number, number>();
  return { ...g, nodes: g.nodes.map((n) => { const l = level.get(n.id)!, row = rows.get(l) ?? 0; rows.set(l, row + 1); return { ...n, x: l * 250, y: row * 130 }; }) };
}
