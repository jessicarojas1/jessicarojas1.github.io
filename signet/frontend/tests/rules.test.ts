import { describe, expect, it } from "vitest";
import { TYPES, newField, place, snap } from "../src/fields";
import { isRequired, isVisible } from "../src/rules";
import type { Field } from "../src/types";

const field = (config: Field["config"], required = false) => ({ id: "f", key: "f", label: null, type: "text", page: 0, x: 0, y: 0, w: 0.1, h: 0.1, required, recipient_id: null, source_name: null, config }) as Field;
const rule = (f: string, op: string, value?: unknown) => ({ match: "all" as const, rules: [{ field: `field.${f}`, op, value }] });

describe("conditions", () => {
  it("shows a field only when its rule matches", () => {
    const f = field({ visible_if: rule("Box", "eq", "true") } as Field["config"]);
    expect(isVisible(f, { Box: true })).toBe(true);
    expect(isVisible(f, { Box: false })).toBe(false);
    expect(isVisible(f, {})).toBe(false);
  });
  it("never requires a hidden field", () => {
    expect(isRequired(field({ visible_if: rule("Box", "eq", "true") } as Field["config"], true), { Box: false })).toBe(false);
  });
  it("compares numbers as numbers", () => {
    const f = field({ required_if: rule("Fee", "gt", "1000") } as Field["config"]);
    expect(isRequired(f, { Fee: "9" })).toBe(false);
    expect(isRequired(f, { Fee: "1250.50" })).toBe(true);
  });
});

describe("placing fields", () => {
  it.each(Object.keys(TYPES))("keeps a new %s field on the page", (type) => {
    for (const at of [{ x: 0, y: 0 }, { x: 1, y: 1 }]) {
      const f = newField(type, 0, { width: 200, height: 200, rotate: 0 }, at, null, new Set());
      expect(f.x).toBeGreaterThanOrEqual(0); expect(f.y).toBeGreaterThanOrEqual(0);
      expect(f.x + f.w).toBeLessThanOrEqual(1.000001); expect(f.y + f.h).toBeLessThanOrEqual(1.000001);
    }
  });
  it("moves a field back inside", () => { const f = place({ ...field({}), uid: "u", x: 2, y: -1 }); expect(f.x + f.w).toBeCloseTo(1); expect(f.y).toBe(0); });
  it("snaps to a neighbour's edge only when it is close", () => {
    const a = { ...field({}), uid: "a", x: 0.302, y: 0.6 }, b = { ...field({}), uid: "b", x: 0.3, y: 0.1 };
    expect(snap(a, [b], 0.01, 0.01).dx).toBeCloseTo(-0.002);
    expect(snap({ ...a, x: 0.35, w: 0.2 }, [b], 0.01, 0.01).dx).toBeCloseTo(0);
  });
});
