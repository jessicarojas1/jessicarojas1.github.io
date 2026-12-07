import { describe, expect, it } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { Quasar } from 'quasar'
import RecoveryCodes from '@/components/RecoveryCodes.vue'

describe('RecoveryCodes', () => {
  it('lists the codes and continues only once the user confirms they saved them, saying why', async () => {
    const codes = ['abcd-efgh-jkmn', 'pqrs-tuvw-xyz2']
    const wrapper = mount(RecoveryCodes, { props: { codes, account: 'ada' }, global: { plugins: [[Quasar, {}]] }, attachTo: document.body })
    expect(wrapper.findAll('ol[aria-label="Recovery codes"] code').map((c) => c.text())).toEqual(codes)

    const continueButton = () => wrapper.findAll('button').find((b) => b.text().includes('Continue'))
    // Not disabled (keyboard and screen-reader users can reach it), but it explains itself.
    expect(continueButton()?.attributes('disabled')).toBeUndefined()
    await continueButton()?.trigger('click')
    await flushPromises()
    expect(wrapper.emitted('done')).toBeUndefined()
    expect(wrapper.find('[role="alert"]').text()).toContain('tick the box')
    expect(document.activeElement?.getAttribute('role')).toBe('checkbox')

    await wrapper.find('[role="checkbox"]').trigger('click')
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    await continueButton()?.trigger('click')
    expect(wrapper.emitted('done')).toHaveLength(1)
    wrapper.unmount()
  })
})
