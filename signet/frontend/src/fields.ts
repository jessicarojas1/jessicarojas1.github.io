/** What the field editor and the signing page know about each field type. Sizes are in points. */
import type { Field, PageSize } from "./types";

export interface FieldType { label: string; group: string; w: number; h: number; auto?: boolean; input?: boolean }
export const TYPES: Record<string, FieldType> = {
  signature: { label: "Signature", group: "Signing", w: 180, h: 44 },
  initials: { label: "Initials", group: "Signing", w: 70, h: 34 },
  digital_signature: { label: "Certificate signature", group: "Signing", w: 220, h: 60 },
  date_signed: { label: "Date signed", group: "Signing", w: 110, h: 20, auto: true },
  approval: { label: "Approval", group: "Signing", w: 240, h: 20, auto: true },
  rejection: { label: "Rejection", group: "Signing", w: 240, h: 20, auto: true },
  stamp: { label: "Company stamp", group: "Signing", w: 160, h: 40, auto: true },
  text: { label: "Text", group: "Input", w: 170, h: 20, input: true },
  multiline: { label: "Long text", group: "Input", w: 260, h: 64, input: true },
  number: { label: "Number", group: "Input", w: 90, h: 20, input: true },
  currency: { label: "Currency", group: "Input", w: 110, h: 20, input: true },
  date: { label: "Date picker", group: "Input", w: 110, h: 20, input: true },
  custom_date: { label: "Custom date", group: "Input", w: 110, h: 20, input: true },
  checkbox: { label: "Checkbox", group: "Input", w: 16, h: 16, input: true },
  radio: { label: "Radio button", group: "Input", w: 16, h: 16, input: true },
  dropdown: { label: "Dropdown", group: "Input", w: 150, h: 20, input: true },
  comments: { label: "Comments", group: "Input", w: 260, h: 64, input: true },
  attachment: { label: "Attachment", group: "Input", w: 170, h: 22, input: true },
  custom: { label: "Custom field", group: "Input", w: 170, h: 20, input: true },
  full_name: { label: "Full name", group: "Filled automatically", w: 160, h: 20, auto: true },
  first_name: { label: "First name", group: "Filled automatically", w: 110, h: 20, auto: true },
  last_name: { label: "Last name", group: "Filled automatically", w: 110, h: 20, auto: true },
  email: { label: "Email", group: "Filled automatically", w: 180, h: 20, auto: true },
  job_title: { label: "Job title", group: "Filled automatically", w: 150, h: 20, auto: true },
  department: { label: "Department", group: "Filled automatically", w: 150, h: 20, auto: true },
  company: { label: "Company", group: "Filled automatically", w: 160, h: 20, auto: true },
  employee_number: { label: "Employee number", group: "Filled automatically", w: 110, h: 20, auto: true },
  current_date: { label: "Current date", group: "Filled automatically", w: 110, h: 20, auto: true },
  time: { label: "Time", group: "Filled automatically", w: 110, h: 20, auto: true },
  calculated: { label: "Calculated", group: "Fixed", w: 110, h: 20 },
  readonly: { label: "Fixed text", group: "Fixed", w: 170, h: 20 },
};

export interface Draft extends Field { uid: string }
let n = 0;
export const uid = () => `f${Date.now().toString(36)}${n++}`;

export function freeKey(type: string, taken: Set<string>): string {
  const name = TYPES[type]?.label ?? type;
  for (let i = 1; ; i++) if (!taken.has(`${name} ${i}`)) return `${name} ${i}`;
}

const clamp = (v: number, size: number) => Math.min(Math.max(0, v), Math.max(0, 1 - size));
export const place = <T extends Pick<Field, "x" | "y" | "w" | "h">>(f: T): T => {
  const w = Math.min(1, f.w), h = Math.min(1, f.h);
  return { ...f, w, h, x: clamp(f.x, w), y: clamp(f.y, h) };
};

export function newField(type: string, page: number, size: PageSize, at: { x: number; y: number }, recipient: string | null, taken: Set<string>): Draft {
  const t = TYPES[type]!;
  const w = t.w / size.width, h = t.h / size.height;
  const needsPerson = type !== "readonly" && type !== "calculated";
  return place({
    uid: uid(), id: null, key: freeKey(type, taken), label: null, type, page, w, h, x: at.x - w / 2, y: at.y - h / 2,
    required: !["checkbox", "rejection", "comments", "calculated", "readonly"].includes(type),
    config: type === "dropdown" ? { options: ["Option 1", "Option 2"] } : type === "radio" ? { group: "Choice" } : {},
    recipient_id: needsPerson ? recipient : null, source_name: null,
  });
}

/** Snap a moving box to the edges and centres of others. Returns the shift and the guides to draw. */
export function snap(box: { x: number; y: number; w: number; h: number }, others: { x: number; y: number; w: number; h: number }[], reachX: number, reachY: number) {
  const best = { dx: 0, dy: 0, gx: null as number | null, gy: null as number | null };
  let nearX = reachX, nearY = reachY;
  for (const o of others) {
    for (const [a, b] of [[box.x, o.x], [box.x + box.w, o.x + o.w], [box.x + box.w / 2, o.x + o.w / 2]] as const)
      if (Math.abs(b - a) < nearX) { nearX = Math.abs(b - a); best.dx = b - a; best.gx = b; }
    for (const [a, b] of [[box.y, o.y], [box.y + box.h, o.y + o.h], [box.y + box.h / 2, o.y + o.h / 2]] as const)
      if (Math.abs(b - a) < nearY) { nearY = Math.abs(b - a); best.dy = b - a; best.gy = b; }
  }
  return best;
}
