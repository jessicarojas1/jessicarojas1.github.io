import { describe, expect, it } from "vitest";
import { clean, connect, freeId, outcomes, tidy } from "../src/graph";
import type { Graph, GraphNode } from "../src/types";

const node = (id: string, type: string, config = {}): GraphNode => ({ id, type, label: id, x: 0, y: 0, config });
const base = (): Graph => ({ participants: [], nodes: [node("start", "start"), node("a", "approval"), node("p", "parallel"), node("end", "end")], edges: [] });

describe("workflow drawing", () => {
  it("keeps one target for each outcome, and many for a parallel step", () => {
    let g = connect(connect(base(), "a", null, "end"), "a", null, "p");
    expect(g.edges.map((e) => e.target)).toEqual(["p"]);
    g = connect(connect(connect(g, "p", null, "a"), "p", null, "end"), "p", null, "end");
    expect(g.edges.filter((e) => e.source === "p").map((e) => e.target)).toEqual(["a", "end"]);
  });
  it("does not connect a step with itself, and can disconnect", () => {
    expect(connect(base(), "a", null, "a").edges).toEqual([]);
    expect(connect(connect(base(), "a", null, "end"), "a", null, null).edges).toEqual([]);
  });
  it("drops connections of outcomes and steps that are gone", () => {
    const g = base();
    g.nodes[1] = node("a", "approval", { on_reject: "branch" });
    const two = connect(connect(g, "a", null, "end"), "a", "rejected", "p");
    expect(clean(two).edges).toHaveLength(2);
    expect(clean({ ...two, nodes: [node("a", "approval"), node("end", "end")] }).edges.map((e) => e.branch)).toEqual([null]);
  });
  it("offers every path of a condition and the rest", () => {
    const c = node("c", "condition", { branches: [{ id: "x", label: "Big", logic: { match: "all", rules: [] } }] });
    expect(outcomes(c).map((o) => o.branch)).toEqual(["x", "else"]);
    expect(outcomes(node("end", "end"))).toEqual([]);
  });
  it("arranges steps in order, also when a loop was drawn", () => {
    const g = connect(connect(base(), "start", null, "a"), "a", null, "end");
    const x = Object.fromEntries(tidy(g).nodes.map((n) => [n.id, n.x]));
    expect(x.start).toBeLessThan(x.a!); expect(x.a).toBeLessThan(x.end!);
    expect(tidy(connect(g, "end", null, "a")).nodes).toHaveLength(4);
  });
  it("finds a free id", () => expect(freeId("approval", { ...base(), nodes: [node("approval_1", "approval")] })).toBe("approval_2"));
});
