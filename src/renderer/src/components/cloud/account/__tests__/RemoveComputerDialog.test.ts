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
    await wrapper.find('[data-remove-password]').setValue('typed-at-runtime')
    await wrapper.find('[data-act="confirm"]').trigger('click')
    expect(wrapper.emitted('cancel')).toHaveLength(1)
    expect(wrapper.emitted('confirm')).toEqual([['typed-at-runtime']])
    expect(wrapper.emitted('done')).toBeUndefined()
  })

  it('asks for the account password under the text and above the buttons', async () => {
    wrapper = mount(RemoveComputerDialog, {
      props: { deviceName: 'Office iMac', phase: 'confirm' },
      global: { plugins: [i18n] },
    })
    const html = wrapper.html()
    expect(html.indexOf('rm-note')).toBeLessThan(html.indexOf('data-remove-password'))
    expect(html.indexOf('data-remove-password')).toBeLessThan(html.indexOf('rm-foot'))
    expect(wrapper.find('label[for="rm-password"]').text()).toBe(t('account.remove.password'))
    expect(wrapper.find('[data-remove-password]').attributes('placeholder')).toBe(t('account.remove.password-placeholder'))
    // Nothing typed: the remove button cannot be pressed.
    expect(wrapper.find('[data-act="confirm"]').attributes('disabled')).toBeDefined()
    await wrapper.find('[data-act="confirm"]').trigger('click')
    expect(wrapper.emitted('confirm')).toBeUndefined()
  })

  it.each([
    ['wrong-password', 'account.remove.err-password'],
    ['rate-limited', 'account.remove.err-rate-limited'],
  ] as const)('shows %s under the field and keeps what was typed', async (error, key) => {
    wrapper = mount(RemoveComputerDialog, {
      props: { deviceName: 'Office iMac', phase: 'confirm' },
      global: { plugins: [i18n] },
    })
    await wrapper.find('[data-remove-password]').setValue('typed-at-runtime')
    await wrapper.setProps({ error })
    expect(wrapper.find('[data-remove-error]').text()).toBe(t(key))
    expect((wrapper.find('[data-remove-password]').element as HTMLInputElement).value).toBe('typed-at-runtime')
    expect(wrapper.find('[data-remove-password]').classes()).toContain('bad')
  })

  it('without a password on the account, offers to set one instead of the field', async () => {
    wrapper = mount(RemoveComputerDialog, {
      props: { deviceName: 'Office iMac', phase: 'confirm', error: 'no-password' },
      global: { plugins: [i18n] },
    })
    expect(wrapper.find('[data-remove-password]').exists()).toBe(false)
    const box = wrapper.find('[data-remove-no-password]').text()
    expect(box).toContain(t('account.remove.no-password'))
    expect(box).toContain(t('account.remove.no-password-effect'))
    expect(wrapper.find('[data-act="confirm"]').attributes('disabled')).toBeDefined()
    await wrapper.find('[data-act="set-password"]').trigger('click')
    expect(wrapper.emitted('set-password')).toHaveLength(1)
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
