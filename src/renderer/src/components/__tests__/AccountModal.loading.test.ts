// @vitest-environment happy-dom
// Before the first status answer the account window says it is reading: no
// sign-in form for somebody who may well be signed in. And the timer never
// stacks reads on a backend that has not answered the last one.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'

import AccountModal from '../AccountModal.vue'
import { createMockBackend } from '../../composables/__tests__/mockBackend'
import { _resetForTest } from '../../composables/usePairingState'

const POLLED = ['p2p.link.status', 'p2p.network.snapshot']
const SIGNED_IN = { state: 'connected', accountEmail: 'a@b.c', serverUrl: 'wss://x', emailVerified: true }
const SIGNED_OUT = { state: 'unconfigured', serverUrl: '', hasToken: false }

/** The polled reads answer after `delay.ms`, or reject after the transport's
 *  10 s when that comes first. Counts how many are outstanding per type. */
function slowBackend(delay: { ms: number }, status: Record<string, unknown>) {
  const mock = createMockBackend('connected')
  const waiting: Record<string, number> = {}
  const most: Record<string, number> = {}
  const sent: Record<string, number> = {}
  const answer = mock.backend.send
  mock.backend.send = (async (type: string, payload?: Record<string, unknown>) => {
    if (!POLLED.includes(type)) return answer(type, payload)
    sent[type] = (sent[type] ?? 0) + 1
    waiting[type] = (waiting[type] ?? 0) + 1
    most[type] = Math.max(most[type] ?? 0, waiting[type])
    const { ms } = delay
    await new Promise((resolve) => setTimeout(resolve, Math.min(ms, 10_000)))
    waiting[type] -= 1
    if (ms > 10_000) throw new Error('timeout')
    return { ok: true, payload: type === 'p2p.link.status' ? { status } : { devices: [] } }
  }) as never
  return { backend: mock.backend, most, sent }
}

describe('the account window before its first answer', () => {
  let wrapper: VueWrapper | undefined
  beforeEach(() => { vi.useFakeTimers() })
  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    _resetForTest()
    vi.useRealTimers()
  })

  function open(backend: unknown): VueWrapper {
    wrapper = mount(AccountModal, { props: { open: true, backend: backend as never }, global: { plugins: [i18n] } })
    return wrapper
  }
  const formParts = 'input, [role="tab"], .acct-layout'

  it('shows only the reading screen, then the account', async () => {
    const modal = open(slowBackend({ ms: 8_000 }, SIGNED_IN).backend)
    await vi.advanceTimersByTimeAsync(7_000)
    expect(modal.findAll(formParts)).toHaveLength(0)
    expect(modal.find('[data-account-loading]').text()).toBe(i18n.global.t('settings.p2p.loading'))
    const size = modal.find('.acct-modal').classes()
    await vi.advanceTimersByTimeAsync(2_000)
    expect(modal.find('[data-account-loading]').exists()).toBe(false)
    expect(modal.find('.acct-layout').exists()).toBe(true)
    // Same window, so nothing jumps when the account arrives.
    expect(modal.find('.acct-modal').classes()).toEqual(size)
  })

  it('shows the sign-in form once the answer says signed out', async () => {
    const modal = open(slowBackend({ ms: 1_000 }, SIGNED_OUT).backend)
    expect(modal.find('input[type="password"]').exists()).toBe(false)
    await vi.advanceTimersByTimeAsync(1_000)
    expect(modal.find('input[type="password"]').exists()).toBe(true)
  })

  it('after 15 s without an answer says so, and a retry recovers', async () => {
    const delay = { ms: 60_000 }
    const modal = open(slowBackend(delay, SIGNED_IN).backend)
    await vi.advanceTimersByTimeAsync(14_000)
    expect(modal.find('[data-account-slow]').exists()).toBe(false)
    await vi.advanceTimersByTimeAsync(2_000)
    expect(modal.find('[data-account-slow]').text()).toBe(i18n.global.t('voice.error.backend'))
    expect(modal.findAll(formParts)).toHaveLength(0)
    delay.ms = 10
    await modal.find('[data-account-retry]').trigger('click')
    expect(modal.find('[data-account-slow]').exists()).toBe(false)
    // The request already out times out, and the next tick is free to ask.
    await vi.advanceTimersByTimeAsync(12_000)
    expect(modal.find('.acct-layout').exists()).toBe(true)
  })

  it('keeps at most one read of each kind waiting over two minutes', async () => {
    const slow = slowBackend({ ms: 10_000 }, SIGNED_IN)
    open(slow.backend)
    await vi.advanceTimersByTimeAsync(120_000)
    expect(slow.most).toEqual({ 'p2p.link.status': 1, 'p2p.network.snapshot': 1 })
    // And it did keep asking.
    expect(slow.sent['p2p.link.status']).toBeGreaterThan(5)
  })

  it('stops asking when closed, and does not stack by reopening', async () => {
    const slow = slowBackend({ ms: 10_000 }, SIGNED_IN)
    const modal = open(slow.backend)
    await flushPromises()
    await modal.setProps({ open: false })
    await vi.advanceTimersByTimeAsync(5_000)
    expect(slow.sent['p2p.link.status']).toBe(1)
    await modal.setProps({ open: true })
    await flushPromises()
    expect(slow.sent['p2p.link.status']).toBe(1)
    await modal.setProps({ open: false })
    await vi.advanceTimersByTimeAsync(60_000)
    expect(slow.sent['p2p.link.status']).toBe(1)
  })
})
