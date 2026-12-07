import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { Quasar } from 'quasar'
import { createPinia, setActivePinia } from 'pinia'
import SessionTimeoutWarning from '@/components/SessionTimeoutWarning.vue'
import { useSessionStore } from '@/stores/session'

let activity: (() => void) | null = null
const apiMock = vi.fn<(...args: unknown[]) => Promise<unknown>>(() => Promise.resolve({}))
vi.mock('@/api/client', () => ({
  api: (...args: unknown[]) => apiMock(...args),
  ApiError: class extends Error { status = 0 },
  setCsrfToken: vi.fn(),
  setUnauthorizedHandler: vi.fn(),
  setActivityHandler: (h: (() => void) | null) => { activity = h },
}))

function signIn(idle: number, absoluteInSeconds: number | null): ReturnType<typeof useSessionStore> {
  const store = useSessionStore()
  store.status = 'authenticated'
  store.me = {
    user: { id: 'u', displayName: 'A', email: null, timezone: 'UTC' },
    roles: [], permissions: [], csrfToken: 't', defaultTimezone: 'UTC',
    session: { idleTimeoutSeconds: idle, absoluteExpiresAt: absoluteInSeconds === null ? null : new Date(Date.now() + absoluteInSeconds * 1000).toISOString() },
  }
  return store
}

const body = () => document.body.textContent ?? ''
const opts = { global: { plugins: [[Quasar, {}]] as never }, attachTo: document.body }

describe('SessionTimeoutWarning', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    setActivePinia(createPinia())
    apiMock.mockClear()
  })
  afterEach(() => {
    vi.useRealTimers()
    document.body.replaceChildren()
  })

  it('warns two minutes before the idle limit, and activity cancels the warning', async () => {
    signIn(600, null)
    const w = mount(SessionTimeoutWarning, opts)
    await vi.advanceTimersByTimeAsync(470_000)
    expect(body()).not.toContain('Are you still there?')
    await vi.advanceTimersByTimeAsync(15_000)
    expect(body()).toContain('Are you still there?')
    expect(document.querySelector('[role="dialog"]')?.getAttribute('aria-describedby')).toBe('session-timeout-desc')

    activity?.()
    await vi.advanceTimersByTimeAsync(1_000)
    expect(body()).not.toContain('Are you still there?')
    w.unmount()
    expect(activity).toBeNull()
  })

  it('ends the session itself when the countdown runs out, without a renewing request', async () => {
    const store = signIn(300, null)
    const ended = vi.spyOn(store, 'handleSessionEnded').mockImplementation(() => undefined)
    const w = mount(SessionTimeoutWarning, opts)
    await vi.advanceTimersByTimeAsync(301_000)
    expect(body()).toContain('Your session has ended')
    expect(apiMock).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(10_000)
    await flushPromises()
    expect(apiMock.mock.calls).toEqual([['/api/session/logout', { method: 'POST' }]])
    expect(ended).toHaveBeenCalledTimes(1)
    w.unmount()
  })

  it('says when "Stay signed in" could not reach PAL', async () => {
    signIn(130, null)
    apiMock.mockRejectedValueOnce(new Error('offline'))
    const w = mount(SessionTimeoutWarning, opts)
    await vi.advanceTimersByTimeAsync(20_000)
    const stay = [...document.querySelectorAll('button')].find((b) => b.textContent?.includes('Stay signed in'))
    stay?.click()
    await flushPromises()
    expect(apiMock).toHaveBeenCalledWith('/api/me')
    expect(document.querySelector('[role="alert"]')?.textContent).toContain('could not be reached')
    w.unmount()
  })

  it('warns about the absolute limit, which cannot be extended', async () => {
    signIn(3600, 100)
    const w = mount(SessionTimeoutWarning, opts)
    await vi.advanceTimersByTimeAsync(1_000)
    expect(body()).toContain('Your session is about to end')
    expect(body()).toContain('cannot be extended')
    expect(body()).not.toContain('Stay signed in')
    w.unmount()
  })

  it('stays quiet when signed out', async () => {
    signIn(300, null)
    useSessionStore().status = 'anonymous'
    const w = mount(SessionTimeoutWarning, opts)
    await vi.advanceTimersByTimeAsync(400_000)
    expect(body()).not.toContain('Are you still there?')
    expect(apiMock).not.toHaveBeenCalled()
    w.unmount()
  })
})
