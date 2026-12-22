// @vitest-environment happy-dom
// Making a new recovery code from the account and security page: the new code
// shows to be saved, a code another computer replaced first lights the bar,
// and a refusal says why in one line.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'

import { i18n } from '@navide/plugin-ui/foundation'

import AccountModal from '../AccountModal.vue'
import AccountSecurity from '../cloud/account/AccountSecurity.vue'
import { createMockBackend } from '../../composables/__tests__/mockBackend'
import { _resetForTest } from '../../composables/usePairingState'

let wrapper: VueWrapper | undefined

afterEach(() => {
  vi.useRealTimers()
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

async function mountSecurity(available: boolean | null = true) {
  const mock = createMockBackend('connected')
  mock.setResponse('p2p.link.status', { status: SIGNED_IN })
  mock.setResponse('agent_widgets.recovery.pending', { code: null, elsewhere: null, available })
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

describe('the recovery code rows', () => {
  it('are hidden while the account has no widget keys', async () => {
    await mountSecurity(false)
    expect(wrapper!.find('[data-recovery-entry]').exists()).toBe(false)
    expect(wrapper!.find('[data-recovery-replace]').exists()).toBe(false)
  })

  it('show once it has', async () => {
    await mountSecurity()
    expect(wrapper!.find('[data-recovery-entry]').exists()).toBe(true)
    expect(wrapper!.find('[data-recovery-replace]').exists()).toBe(true)
  })

  /** The open window reads again every 3 s. */
  async function nextRead(mock: Awaited<ReturnType<typeof mountSecurity>>, available: boolean | null) {
    mock.setResponse('agent_widgets.recovery.pending', { code: null, elsewhere: null, available })
    await vi.advanceTimersByTimeAsync(3000)
    await flushPromises()
  }
  const shown = () => wrapper!.find('[data-recovery-entry]').exists()

  it('stay while the link is down, and appear without reopening once the first keys are made', async () => {
    vi.useFakeTimers()
    const mock = await mountSecurity(false)
    expect(shown()).toBe(false)
    await nextRead(mock, true)
    expect(shown()).toBe(true)
    await nextRead(mock, null)
    expect(shown()).toBe(true)
    await nextRead(mock, false)
    expect(shown()).toBe(false)
  })

  it('stay hidden when it was never known, and a reopened window starts over', async () => {
    vi.useFakeTimers()
    const mock = await mountSecurity(null)
    expect(shown()).toBe(false)
    await nextRead(mock, true)
    expect(shown()).toBe(true)
    await wrapper!.setProps({ open: false })
    mock.setResponse('agent_widgets.recovery.pending', { code: null, elsewhere: null, available: null })
    await wrapper!.setProps({ open: true })
    await flushPromises()
    expect(shown()).toBe(false)
  })
})

describe('entering the code over a dropped connection', () => {
  async function submitAndHold(): Promise<(err: Error) => void> {
    const mock = await mountSecurity()
    const send = mock.backend.send
    let fail: (err: Error) => void = () => {}
    mock.backend.send = ((type: string, payload?: Record<string, unknown>) =>
      type === 'agent_widgets.recovery.join'
        ? new Promise((_, reject) => { fail = reject })
        : send(type, payload)) as typeof send
    await wrapper!.find('[data-act="enter-recovery"]').trigger('click')
    await wrapper!.find('[data-recovery-input]').setValue(fakeCode())
    await wrapper!.find('[data-recovery-dialog] [data-act="submit"]').trigger('click')
    expect(wrapper!.find('[data-recovery-dialog] [data-act="submit"]').attributes('disabled')).toBeDefined()
    return (err) => fail(err)
  }

  it('ends busy, says so, and can be sent again', async () => {
    const fail = await submitAndHold()
    fail(new Error('WebSocket closed'))
    await flushPromises()
    expect(wrapper!.find('[data-recovery-error]').text()).toBe(t('account.recovery.dialog-failed'))
    expect(wrapper!.find('[data-recovery-dialog] [data-act="submit"]').attributes('disabled')).toBeUndefined()
  })

  it('stays closed when it was cancelled first', async () => {
    const fail = await submitAndHold()
    await wrapper!.find('[data-recovery-dialog] [data-act="cancel"]').trigger('click')
    fail(new Error('request timeout'))
    await flushPromises()
    expect(wrapper!.find('[data-recovery-dialog]').exists()).toBe(false)
  })
})
