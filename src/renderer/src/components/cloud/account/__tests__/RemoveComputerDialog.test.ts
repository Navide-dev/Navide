// @vitest-environment happy-dom
// Removing a computer: a confirmation that says what it costs, then three
// steps whose states the parent reports.
import { afterEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'

import { i18n } from '@navide/plugin-ui/foundation'
import RemoveComputerDialog from '../RemoveComputerDialog.vue'

const t = i18n.global.t
let wrapper: VueWrapper | undefined
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
})

describe('the remove computer dialog', () => {
  it('asks first, naming the machine and what removing it does', async () => {
    wrapper = mount(RemoveComputerDialog, {
      props: { deviceName: 'Office iMac', phase: 'confirm' },
      global: { plugins: [i18n] },
    })
    const text = wrapper.find('[data-remove-confirm]').text()
    expect(text).toContain(t('account.remove.title', { device: 'Office iMac' }))
    expect(text).toContain(t('account.remove.effect-signout'))
    expect(text).toContain(t('account.remove.effect-widgets'))
    expect(text).toContain(t('account.remove.effect-new-code'))
    expect(text).toContain(t('account.remove.lost-note'))

    await wrapper.find('[data-act="cancel"]').trigger('click')
    await wrapper.find('[data-act="confirm"]').trigger('click')
    expect(wrapper.emitted('cancel')).toHaveLength(1)
    expect(wrapper.emitted('confirm')).toHaveLength(1)
    expect(wrapper.emitted('done')).toBeUndefined()
  })

  it('draws the three steps in the states it is given', () => {
    wrapper = mount(RemoveComputerDialog, {
      props: { deviceName: 'Office iMac', phase: 'progress', steps: ['done', 'now', 'todo'] },
      global: { plugins: [i18n] },
    })
    const steps = wrapper.findAll('[data-step]')
    expect(steps.map((s) => s.attributes('data-step'))).toEqual(['done', 'now', 'todo'])
    expect(steps[0].text()).toContain(t('account.remove.step-signout', { device: 'Office iMac' }))
    expect(wrapper.text()).toContain(t('account.remove.keep-open'))
    expect(wrapper.emitted('done')).toBeUndefined()
  })

  it('says it is done once every step is', async () => {
    wrapper = mount(RemoveComputerDialog, {
      props: { deviceName: 'Office iMac', phase: 'progress', steps: ['done', 'done', 'now'] },
      global: { plugins: [i18n] },
    })
    expect(wrapper.emitted('done')).toBeUndefined()
    await wrapper.setProps({ steps: ['done', 'done', 'done'] })
    expect(wrapper.emitted('done')).toHaveLength(1)
  })
})
