// Shared display helpers so the same data reads the same way on every page.

export const ROLE_LABELS: Record<string, string> = {
  READER: 'Reader',
  AUTHOR: 'Author',
  PUBLISHER: 'Publisher',
  PAL_ADMINISTRATOR: 'PAL Administrator',
  SYSTEM_ADMINISTRATOR: 'System Administrator',
  OWNER: 'Owner',
}

export function roleLabel(role: string): string {
  return ROLE_LABELS[role] ?? role
}

/** Formats an ISO timestamp in the user's PAL timezone (not the browser's), labelled. */
export function formatDateTime(iso: string | null | undefined, timeZone: string): string {
  const date = new Date(iso ?? '')
  // Intl throws a RangeError on an invalid date, which would break the whole page render.
  if (Number.isNaN(date.getTime())) return '—'
  // dateStyle/timeStyle cannot be combined with timeZoneName, so list the fields explicitly.
  return new Intl.DateTimeFormat(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
    timeZone,
    timeZoneName: 'short',
  }).format(date)
}

/** The UTC offset of a time zone at an instant, in minutes (e.g. -360 for MDT). */
function offsetMinutes(instant: number, timeZone: string): number {
  const parts = Object.fromEntries(new Intl.DateTimeFormat('en-US', {
    timeZone, hourCycle: 'h23', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit',
  }).formatToParts(new Date(instant)).map((p) => [p.type, p.value]))
  const asUtc = Date.UTC(Number(parts.year), Number(parts.month) - 1, Number(parts.day), Number(parts.hour), Number(parts.minute), Number(parts.second))
  return Math.round((asUtc - instant) / 60000)
}

/**
 * A wall-clock date and time typed by the user ("2026-03-01T09:00", as from a datetime-local
 * input) read in their PAL time zone, as a UTC ISO string. Null when the input is not valid.
 */
export function zonedLocalToUtcIso(local: string, timeZone: string): string | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(local)
  if (m === null) return null
  const wall = Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]), Number(m[4]), Number(m[5]))
  // Two passes settle the offset across a daylight-saving change.
  let instant = wall - offsetMinutes(wall, timeZone) * 60000
  instant = wall - offsetMinutes(instant, timeZone) * 60000
  return Number.isNaN(instant) ? null : new Date(instant).toISOString()
}

/** The reverse: a UTC ISO instant as "YYYY-MM-DDTHH:mm" wall-clock time in a time zone. */
export function utcIsoToZonedLocal(iso: string, timeZone: string): string {
  const instant = new Date(iso).getTime()
  if (Number.isNaN(instant)) return ''
  const local = new Date(instant + offsetMinutes(instant, timeZone) * 60000)
  return local.toISOString().slice(0, 16)
}

/** "1 month", "24 months": English count + noun (regular plurals only). */
export function plural(count: number, noun: string): string {
  return `${count} ${noun}${count === 1 ? '' : 's'}`
}
