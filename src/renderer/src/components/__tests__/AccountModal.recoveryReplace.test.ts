// @vitest-environment happy-dom
// Making a new recovery code from the account and security page: the new code
// shows to be saved, a code another computer replaced first lights the bar,
// and a refusal says why in one line.
import { afterEach, describe, expect, it } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'

import { i18n } from '@navide/plugin-ui/foundation'

import AccountModal from '../AccountModal.vue'
import AccountSecurity from '../cloud/account/AccountSecurity.vue'
import { createMockBackend } from '../../composables/__tests__/mockBackend'
import { _resetForTest } from '../../composables/usePairingState'

let wrapper: VueWrapper | undefined

afterEach(() => {
  _resetForTest()
  wrapper?.unmount()
  wrapper = undefined
})

const t = (key: string) => i18n.global.t(key)

const SIGNED_IN = { state: 'connected', serverUrl: 'wss://x', hasToken: true, accountEmail: 'a@b.c', emailVerified: true }

/** 24 letters from the code alphabet, built here so no real code is checked in. */
function fakeCode(): string {
  let out = ''
  for (let i = 0; i < 24; i++) out += 'CDEFGHJKMNPQRSTUVWXYZ'[(i * 7) % 21]
  return out
}

async function mountSecurity() {
  const mock = createMockBackend('connected')
  mock.setResponse('p2p.link.status', { status: SIGNED_IN })
  mock.setResponse('agent_widgets.recovery.pending', { code: null, elsewhere: null })
  wrapper = mount(AccountModal, {
    props: { open: true, backend: mock.backend as never, initialSection: 'security' },
    global: { plugins: [i18n] },
  })
  await flushPromises()
  return mock
}

async function makeNewCode(): Promise<void> {
  await wrapper!.find('[data-act="replace-recovery"]').trigger('click')
  await wrapper!.find('[data-act="replace-go"]').trigger('click')
  await flushPromises()
}

describe('making a new recovery code', () => {
  it('shows the new code to be saved', async () => {
    const mock = await mountSecurity()
    mock.setResponse('agent_widgets.recovery.replace', { code: fakeCode() })
    await makeNewCode()
    expect(wrapper!.findComponent(AccountSecurity).props('recovery')).toEqual({ code: fakeCode() })
    expect(wrapper!.find('[data-recovery-replace]').exists()).toBe(false)
  })

  it('lights the bar when another computer replaced the code first', async () => {
    const mock = await mountSecurity()
    mock.setResponse('agent_widgets.recovery.replace', null, {
      ok: false, error: { code: 'recovery_changed', message: 'another computer just replaced the recovery code' },
    })
    await makeNewCode()
    expect(wrapper!.findComponent(AccountSecurity).props('recoveryRaced')).toBe(true)
  })

  it('asks for the saved code first when this computer has not joined with it', async () => {
    const mock = await mountSecurity()
    mock.setResponse('agent_widgets.recovery.replace', null, {
      ok: false, error: { code: 'needs_recovery_code', message: 'join with the recovery code first' },
    })
    await makeNewCode()
    expect(wrapper!.find('[data-replace-error]').text()).toBe(t('account.recovery.replace-needs-code'))
  })

  it('says it failed for any other refusal', async () => {
    const mock = await mountSecurity()
    mock.setResponse('agent_widgets.recovery.replace', null, {
      ok: false, error: { code: 'relay_error', message: 'replacing failed' },
    })
    await makeNewCode()
    expect(wrapper!.find('[data-replace-error]').text()).toBe(t('account.recovery.replace-failed'))
  })
})
