// @vitest-environment happy-dom
// Entering the saved recovery code: confirm only with all 24 characters, the
// code sent in its plain form, and a wrong code kept in the field to fix.
import { afterEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'

import { i18n } from '@navide/plugin-ui/foundation'
import RecoveryCodeDialog from '../RecoveryCodeDialog.vue'

const t = i18n.global.t
let wrapper: VueWrapper | undefined
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
})

// Built at run time; not a real code.
const groups = (n: number): string[] => Array.from({ length: n }, (_, i) => 'ABCD'.slice(0, 2) + String(10 + i))

function mountDialog(props: Record<string, unknown> = {}) {
  wrapper = mount(RecoveryCodeDialog, { props: { error: '', busy: false, ...props }, global: { plugins: [i18n] } })
  return wrapper
}

describe('the recovery code dialog', () => {
  it('cannot be confirmed until all 24 characters are in', async () => {
    mountDialog()
    const input = wrapper!.find('[data-recovery-input]')
    await input.setValue(groups(5).join(' '))
    expect(wrapper!.find('[data-act="submit"]').attributes('disabled')).toBeDefined()
    await input.setValue(groups(6).join(' '))
    expect(wrapper!.find('[data-act="submit"]').attributes('disabled')).toBeUndefined()
  })

  it('sends the code without the spaces, in capitals', async () => {
    mountDialog()
    await wrapper!.find('[data-recovery-input]').setValue(groups(6).join(' ').toLowerCase())
    await wrapper!.find('[data-act="submit"]').trigger('click')
    expect(wrapper!.emitted('submit')).toEqual([[groups(6).join('').toUpperCase()]])
  })

  it('shows the error and keeps what was typed', async () => {
    mountDialog()
    const input = wrapper!.find('[data-recovery-input]')
    await input.setValue(groups(6).join(' '))
    await wrapper!.setProps({ error: 'account.recovery.dialog-wrong' })
    expect(wrapper!.find('[data-recovery-error]').text()).toBe(t('account.recovery.dialog-wrong'))
    expect((input.element as HTMLInputElement).value).toBe(groups(6).join(' '))
  })

  it('does not send twice while the answer is on its way', async () => {
    mountDialog({ busy: true })
    await wrapper!.find('[data-recovery-input]').setValue(groups(6).join(' '))
    await wrapper!.find('[data-act="submit"]').trigger('click')
    expect(wrapper!.emitted('submit')).toBeUndefined()
  })
})
