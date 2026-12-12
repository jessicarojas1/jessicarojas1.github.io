import { afterEach, describe, expect, it } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { Quasar, Dialog } from 'quasar'
import { defineComponent, h } from 'vue'
import { useQuasar } from 'quasar'
import { palDialog, type PalDialogOptions } from '@/dialogs'

// Opens palDialog from inside a component, as the pages do, and records the outcome.
function open(options: PalDialogOptions) {
  const outcome: { ok?: unknown; cancelled?: boolean; okCount: number } = { okCount: 0 }
  const Host = defineComponent({
    setup() {
      const $q = useQuasar()
      palDialog($q, options).onOk((v: unknown) => { outcome.ok = v ?? true; outcome.okCount++ }).onCancel(() => { outcome.cancelled = true })
      return () => h('div')
    },
  })
  const wrapper = mount(Host, { global: { plugins: [[Quasar, { plugins: { Dialog } }]] }, attachTo: document.body })
  return { wrapper, outcome }
}

const dialog = () => document.querySelector('[role="dialog"]')
const button = (text: string) => [...document.querySelectorAll('button')].find((b) => b.textContent?.includes(text))

describe('palDialog', () => {
  afterEach(() => document.body.replaceChildren())

  it('has an accessible name and description, and focuses Cancel when asked', async () => {
    const { outcome } = open({ title: 'Release revision 2.0?', message: 'It becomes current now.', ok: { label: 'Release now' }, cancel: { label: 'Cancel' }, focus: 'cancel', persistent: true })
    await flushPromises()
    const d = dialog()
    expect(document.getElementById(d?.getAttribute('aria-labelledby') ?? '')?.textContent?.trim()).toBe('Release revision 2.0?')
    expect(document.getElementById(d?.getAttribute('aria-describedby') ?? '')?.textContent?.trim()).toBe('It becomes current now.')
    expect(d?.querySelector('h2')?.textContent?.trim()).toBe('Release revision 2.0?')
    // Quasar focuses [autofocus] once the opening transition has finished.
    await new Promise((resolve) => setTimeout(resolve, 600))
    expect(document.activeElement?.textContent?.trim()).toBe('Cancel')
    button('Release now')?.click()
    await flushPromises()
    expect(outcome.ok).toBe(true)
  })

  it('validates a prompt, explains why, and passes the value on', async () => {
    const { outcome } = open({ title: 'Withdraw?', prompt: { model: '', label: 'Reason (required)', isValid: (v) => v.trim() !== '', invalidMessage: 'Give a reason.' }, ok: { label: 'Withdraw' } })
    await flushPromises()
    button('Withdraw')?.click()
    await flushPromises()
    expect(outcome.ok).toBeUndefined()
    expect(document.body.textContent).toContain('Give a reason.')
    const input = dialog()?.querySelector('input') as HTMLInputElement
    input.value = 'Superseded by the new SOP'
    input.dispatchEvent(new Event('input'))
    await flushPromises()
    button('Withdraw')?.click()
    await flushPromises()
    expect(outcome.ok).toBe('Superseded by the new SOP')
  })

  it('answers only once, even if submitted repeatedly (held Enter, double click)', async () => {
    const { outcome } = open({ title: 'Reject?', prompt: { model: 'why', label: 'Reason' }, ok: { label: 'Reject' } })
    await flushPromises()
    const form = dialog()?.querySelector('form')
    form?.dispatchEvent(new Event('submit', { cancelable: true }))
    form?.dispatchEvent(new Event('submit', { cancelable: true }))
    button('Reject')?.click()
    await flushPromises()
    expect(outcome.okCount).toBe(1)
  })

  it('submits a text prompt with Enter, and cancels with Escape even when persistent', async () => {
    const first = open({ title: 'Reason?', prompt: { model: 'because', label: 'Reason' }, ok: { label: 'Save' }, persistent: true })
    await flushPromises()
    await new Promise((resolve) => setTimeout(resolve, 600))
    const input = dialog()?.querySelector('input') as HTMLInputElement
    expect(document.activeElement).toBe(input)
    dialog()?.querySelector('form')?.requestSubmit()
    await flushPromises()
    expect(first.outcome.ok).toBe('because')
    document.body.replaceChildren()

    const second = open({ title: 'Discard?', ok: { label: 'Discard' }, persistent: true })
    await new Promise((resolve) => setTimeout(resolve, 600))
    document.activeElement?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', keyCode: 27, bubbles: true }))
    document.activeElement?.dispatchEvent(new KeyboardEvent('keyup', { key: 'Escape', keyCode: 27, bubbles: true }))
    await new Promise((resolve) => setTimeout(resolve, 600))
    expect(second.outcome.cancelled).toBe(true)
  })

  it('reports cancel', async () => {
    const { outcome } = open({ title: 'Discard your changes?', cancel: { label: 'Keep editing' }, ok: { label: 'Discard' } })
    await flushPromises()
    button('Keep editing')?.click()
    // Quasar reports cancel when the dialog has finished hiding (after its transition).
    await new Promise((resolve) => setTimeout(resolve, 600))
    expect(outcome.cancelled).toBe(true)
  })
})
