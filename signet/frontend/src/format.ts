import type { Me } from "./types";

let zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
let style = "medium";
export function useDates(me: Me | null) {
  zone = me?.timezone ?? me?.organization.timezone ?? Intl.DateTimeFormat().resolvedOptions().timeZone;
  style = me?.prefs.date_format ?? "medium";
}
export const localZone = () => Intl.DateTimeFormat().resolvedOptions().timeZone;

function day(d: Date, tz: string): string {
  if (style === "medium")
    return new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: tz }).format(d);
  const p = Object.fromEntries(
    new Intl.DateTimeFormat("en-CA", { year: "numeric", month: "2-digit", day: "2-digit", timeZone: tz })
      .formatToParts(d).map((x) => [x.type, x.value]),
  );
  return style === "us" ? `${p.month}/${p.day}/${p.year}` : style === "eu" ? `${p.day}/${p.month}/${p.year}` : `${p.year}-${p.month}-${p.day}`;
}

/** Accepts timestamps (shown in the person's time zone) and plain dates (never shifted). */
export function date(value: string | null | undefined): string {
  if (!value) return "";
  return value.length === 10 ? day(new Date(`${value}T00:00:00Z`), "UTC") : day(new Date(value), zone);
}
export function dateTime(value: string | null | undefined): string {
  if (!value) return "";
  const d = new Date(value);
  const time = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: zone, timeZoneName: "short" });
  return `${day(d, zone)}, ${time.format(d)}`;
}
export function due(value: string | null | undefined, now = Date.now()): string {
  if (!value) return "No deadline";
  // Count calendar days where the person is, not blocks of 24 hours.
  const at = (ms: number) => Date.parse(new Intl.DateTimeFormat("en-CA", { timeZone: zone }).format(ms)) / 86_400_000;
  const end = new Date(value).getTime(), days = at(end) - at(now);
  if (end < now) return days > -1 ? "Overdue" : `${-days} ${days === -1 ? "day" : "days"} overdue`;
  return days < 1 ? "Due today" : days === 1 ? "Due tomorrow" : `Due in ${days} days`;
}
export const size = (n: number) =>
  n < 1024 ? `${n} B` : n < 1_048_576 ? `${Math.round(n / 1024)} KB` : `${(n / 1_048_576).toFixed(1)} MB`;
export const words = (key: string) => {
  const text = key.replaceAll("_", " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
};
