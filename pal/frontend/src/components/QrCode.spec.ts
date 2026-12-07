import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import QrCode from '@/components/QrCode.vue'

describe('QrCode', () => {
  it('draws the code as one labelled SVG path with a quiet zone, without injected markup', () => {
    const wrapper = mount(QrCode, { props: { value: 'otpauth://totp/PAL:ada?issuer=PAL&algorithm=SHA1&digits=6&period=30&label=test-only', label: 'QR code for ada' } })
    const svg = wrapper.find('svg')
    expect(svg.attributes('role')).toBe('img')
    expect(svg.attributes('aria-label')).toBe('QR code for ada')
    const extent = Number((svg.attributes('viewBox') ?? '').split(' ')[2])
    // Version 4+ for this length (33+ modules) plus 4 modules of quiet zone on each side.
    expect(extent).toBeGreaterThanOrEqual(33 + 8)
    const d = wrapper.find('path').attributes('d') ?? ''
    expect(d).toMatch(/^M\d+ \d+h1v1h-1z/)
    // The finder pattern's top-left corner is dark and sits just inside the quiet zone.
    expect(d.startsWith('M4 4h1v1h-1z')).toBe(true)
    expect(wrapper.html()).not.toContain('<script')
  })
})
