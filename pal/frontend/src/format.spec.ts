import { describe, expect, it } from 'vitest'
import { formatDateTime, roleLabel } from './format'

describe('formatDateTime', () => {
  it('formats in the requested PAL timezone, not the browser timezone, and labels it', () => {
    // 2026-11-05T07:00Z is midnight in Denver (MST, after the 1 Nov DST change).
    const denver = formatDateTime('2026-11-05T07:00:00Z', 'America/Denver')
    const berlin = formatDateTime('2026-11-05T07:00:00Z', 'Europe/Berlin')

    expect(denver).toMatch(/12:00\s?AM|00:00/)
    expect(denver).toMatch(/MST|GMT-7/)
    expect(berlin).toMatch(/8:00|08:00/)
    expect(denver).not.toBe(berlin)
  })
})

describe('formatDateTime with missing values', () => {
  it('renders a dash instead of throwing for null, empty or invalid input', () => {
    expect(formatDateTime(null, 'America/Denver')).toBe('—')
    expect(formatDateTime('', 'America/Denver')).toBe('—')
    expect(formatDateTime('not-a-date', 'America/Denver')).toBe('—')
  })
})

describe('roleLabel', () => {
  it('maps known roles and passes unknown ones through', () => {
    expect(roleLabel('PAL_ADMINISTRATOR')).toBe('PAL Administrator')
    expect(roleLabel('SOMETHING_NEW')).toBe('SOMETHING_NEW')
  })
})

describe('time-zone wall clock conversion', () => {
  it('reads a typed date and time in the PAL time zone', async () => {
    const { zonedLocalToUtcIso, utcIsoToZonedLocal } = await import('./format')
    expect(zonedLocalToUtcIso('2026-03-01T09:00', 'America/Denver')).toBe('2026-03-01T16:00:00.000Z')
    expect(zonedLocalToUtcIso('2026-07-01T09:00', 'America/Denver')).toBe('2026-07-01T15:00:00.000Z')
    expect(zonedLocalToUtcIso('2026-07-01T09:00', 'UTC')).toBe('2026-07-01T09:00:00.000Z')
    expect(zonedLocalToUtcIso('not a date', 'UTC')).toBeNull()
    expect(utcIsoToZonedLocal('2026-03-01T16:00:00.000Z', 'America/Denver')).toBe('2026-03-01T09:00')
    expect(utcIsoToZonedLocal('2026-07-01T15:00:00Z', 'Europe/Berlin')).toBe('2026-07-01T17:00')
  })
})

describe('plural', () => {
  it('uses the singular only for one', async () => {
    const { plural } = await import('@/format')
    expect(plural(1, 'month')).toBe('1 month')
    expect(plural(24, 'month')).toBe('24 months')
    expect(plural(0, 'day')).toBe('0 days')
  })
})
