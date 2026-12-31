/** Edit a list of rules, as used by workflow conditions. */
import { Plus, Trash2 } from "lucide-react";
import type { Logic, Rule } from "./types";

export const FACTS: [string, string][] = [
  ["document.amount", "Amount"], ["document.type", "Document type"], ["document.department", "Department"], ["document.business_unit", "Business unit"],
  ["document.classification", "Classification"], ["document.currency", "Currency"], ["document.title", "Title"], ["document.effective_date", "Effective date"],
  ["requestor.email", "Requestor email"], ["requestor.department", "Requestor department"], ["requestor.job_title", "Requestor job title"],
  ["now.date", "Today's date"], ["now.weekday", "Weekday"], ["now.hour", "Hour (UTC)"],
];
const OPS: [string, string][] = [["eq", "is"], ["ne", "is not"], ["gt", "is more than"], ["gte", "is at least"], ["lt", "is less than"], ["lte", "is at most"], ["contains", "contains"], ["in", "is one of"], ["not_in", "is none of"], ["is_empty", "is empty"], ["is_not_empty", "is filled"]];
const PREFIX: [string, string][] = [["field.", "Field on the document…"], ["metadata.", "Additional information…"]];

export function RulesEditor({ value, steps, onChange }: { value: Logic; steps: { id: string; label: string }[]; onChange: (l: Logic) => void }) {
  const set = (i: number, p: Partial<Rule>) => onChange({ ...value, rules: value.rules.map((r, j) => (j === i ? { ...r, ...p } : r)) });
  return (
    <div className="rules">
      {value.rules.length > 1 && <select aria-label="How rules combine" value={value.match} onChange={(e) => onChange({ ...value, match: e.target.value as "all" })}><option value="all">All rules match</option><option value="any">Any rule matches</option></select>}
      {value.rules.map((r, i) => {
        if (!("field" in r)) return <p key={i} className="notice">This rule group was made through the API. It is kept as it is.</p>;
        const prefix = PREFIX.find(([p]) => r.field.startsWith(p))?.[0];
        const list = r.op === "in" || r.op === "not_in";
        return (
          <div key={i} className="rule">
            <select aria-label="Value to check" value={prefix ?? r.field} onChange={(e) => set(i, { field: e.target.value })}>
              {FACTS.map(([k, n]) => <option key={k} value={k}>{n}</option>)}{PREFIX.map(([k, n]) => <option key={k} value={k}>{n}</option>)}{steps.map((s) => <option key={s.id} value={`outcome.${s.id}`}>Result of “{s.label}”</option>)}
            </select>
            {prefix && <input aria-label="Name" placeholder="Name" value={r.field.slice(prefix.length)} maxLength={100} onChange={(e) => set(i, { field: prefix + e.target.value.replace(/[^A-Za-z0-9_.\- ]/g, "") })} />}
            <select aria-label="Comparison" value={r.op} onChange={(e) => set(i, { op: e.target.value })}>{OPS.map(([k, n]) => <option key={k} value={k}>{n}</option>)}</select>
            {!r.op.endsWith("empty") && <input aria-label="Compare with" placeholder={list ? "Values, separated by commas" : r.field.startsWith("outcome.") ? "approved or rejected" : "Value"} value={Array.isArray(r.value) ? r.value.join(",") : String(r.value ?? "")} onChange={(e) => set(i, { value: list ? e.target.value.split(",").map((x) => x.trimStart()) : e.target.value })} />}
            {value.rules.length > 1 && <button type="button" className="icon-btn" aria-label="Remove rule" onClick={() => onChange({ ...value, rules: value.rules.filter((_, j) => j !== i) })}><Trash2 size={16} /></button>}
          </div>);
      })}
      <button type="button" className="btn btn-sm quiet" onClick={() => onChange({ ...value, rules: [...value.rules, { field: "document.amount", op: "gt", value: "" }] })}><Plus size={14} aria-hidden />Add rule</button>
    </div>
  );
}
