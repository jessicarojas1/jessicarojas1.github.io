/**
 * Field conditions, as the server evaluates them in app/workflow/expressions.py. This copy only
 * shows and hides fields while somebody types. The server decides again when they finish.
 */
import type { Field, Logic, Rule } from "./types";

type Values = Record<string, string | boolean | null | undefined>;

export function toNumber(value: unknown): number | null {
  if (typeof value === "boolean" || value === null || value === undefined) return null;
  const text = String(value).replace(/[,\s$€£]/g, "");
  if (!/^[+-]?(\d+\.?\d*|\.\d+)(e[+-]?\d+)?$/i.test(text)) return null;
  return Number(text);
}

function compare(a: unknown, b: unknown): number | null {
  const x = toNumber(a), y = toNumber(b);
  if (x !== null && y !== null) return Math.sign(x - y);
  const day = /^\d{4}-\d\d-\d\d/;
  if (!day.test(String(a)) || !day.test(String(b))) return null;
  const n = Math.min(String(a).length, String(b).length);
  const s = String(a).slice(0, n), t = String(b).slice(0, n);
  return s < t ? -1 : s > t ? 1 : 0;
}
const text = (v: unknown) => (v === true ? "true" : v === false ? "false" : String(v ?? "")).trim().toLowerCase();
const empty = (v: unknown) => v === null || v === undefined || v === "" || v === false;
const same = (a: unknown, b: unknown) => {
  const c = compare(a, b);
  return c === null ? text(a) === text(b) : c === 0;
};

function check(rule: Rule, values: Values): boolean {
  const left = values[rule.field.replace(/^field\./, "")];
  const list = Array.isArray(rule.value) ? rule.value : String(rule.value ?? "").split(",");
  const order = compare(left, rule.value);
  switch (rule.op) {
    case "is_empty": return empty(left);
    case "is_not_empty": return !empty(left);
    case "eq": return same(left, rule.value);
    case "ne": return !same(left, rule.value);
    case "in": return list.some((v) => same(left, v));
    case "not_in": return !list.some((v) => same(left, v));
    case "contains": return text(left).includes(text(rule.value));
    case "gt": return order !== null && order > 0;
    case "gte": return order !== null && order >= 0;
    case "lt": return order !== null && order < 0;
    case "lte": return order !== null && order <= 0;
    default: return false;
  }
}
export function evaluate(logic: Logic, values: Values): boolean {
  const run = (r: Rule) => check(r, values);
  return logic.match === "any" ? logic.rules.some(run) : logic.rules.every(run);
}
export const isVisible = (f: Field, values: Values) => !f.config.visible_if || evaluate(f.config.visible_if, values);
export const isRequired = (f: Field, values: Values) =>
  isVisible(f, values) && (f.config.required_if ? evaluate(f.config.required_if, values) : f.required);
