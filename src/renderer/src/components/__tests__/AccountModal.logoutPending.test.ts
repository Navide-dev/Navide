// @vitest-environment happy-dom
// Signing out when the server did not hear it (Q7), the "Use token" hint
// (Q9 b), and removing a computer with the account password.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'

import { i18n } from '@navide/plugin-ui/foundation'

import AccountModal from '../AccountModal.vue'
import AccountComputers from '../cloud/account/AccountComputers.vue'
import RemoveComputerDialog from '../cloud/account/RemoveComputerDialog.vue'
import { createMockBackend } from '../../composables/__tests__/mockBackend'
import { _resetForTest } from '../../composables/usePairingState'

let wrapper: VueWrapper | undefined

afterEach(() => {
  _resetForTest()
  wrapper?.unmount()
  wrapper = undefined
  delete (window as unknown as Record<string, unknown>).agentTeam
})

const t = (key: string, args: Record<string, unknown> = {}) => i18n.global.t(key, args)

function bridge() {
  const api = {
    trustConfirm: vi.fn().mockResolvedValue({ token: 't' }),
    notify: vi.fn().mockResolvedValue({ ok: true }),
    openExternal: vi.fn().mockResolvedValue({ ok: true }),
  }
  ;(window as unknown as Record<string, unknown>).agentTeam = api
  return api
}

async function mountWith(status: Record<string, unknown>) {
  const mock = createMockBackend('connected')
  mock.setResponse('p2p.link.status', { status })
  wrapper = mount(AccountModal, {
    props: { open: true, backend: mock.backend as never },
    global: { plugins: [i18n] },
  })
  await flushPromises()
  return mock
}

const SIGNED_OUT = { state: 'unconfigured', serverUrl: 'wss://x', hasToken: false }

describe('a sign-out the server did not hear', () => {
  it('shows which computer to remove on the sign-in form', async () => {
    bridge()
    await mountWith({ ...SIGNED_OUT, logoutPending: { deviceName: 'MacBook-Pro', at: '2026-12-21T00:00:00Z' } })
    const row = wrapper!.find('[data-logout-pending]')
    expect(row.text()).toContain(t('account.logout-pending.title'))
    expect(row.text()).toContain(t('account.logout-pending.body', { device: 'MacBook-Pro' }))
  })

  it('shows nothing when every sign-out went through', async () => {
    bridge()
    await mountWith({ ...SIGNED_OUT, logoutPending: null })
    expect(wrapper!.find('[data-logout-pending]').exists()).toBe(false)
  })

  it('raises a system notification when signing out could not reach the server', async () => {
    const api = bridge()
    const mock = await mountWith({ state: 'connected', serverUrl: 'wss://x', hasToken: true, accountEmail: 'a@b.c', emailVerified: true })
    const pending = { deviceName: 'MacBook-Pro', at: 'now' }
    mock.setResponse('p2p.account.logout', { status: { ...SIGNED_OUT, logoutPending: pending }, revoked: false })
    await wrapper!.find('.acct-main-foot .btn').trigger('click')
    await flushPromises()
    expect(api.notify).toHaveBeenCalledWith({
      title: t('account.logout-pending.title'),
      body: t('account.logout-pending.notify', { device: 'MacBook-Pro' }),
    })
    expect(wrapper!.find('[data-logout-pending]').exists()).toBe(true)
  })

  it('stays quiet when the server confirmed the sign-out', async () => {
    const api = bridge()
    const mock = await mountWith({ state: 'connected', serverUrl: 'wss://x', hasToken: true, accountEmail: 'a@b.c', emailVerified: true })
    mock.setResponse('p2p.account.logout', { status: { ...SIGNED_OUT, logoutPending: null }, revoked: true })
    await wrapper!.find('.acct-main-foot .btn').trigger('click')
    await flushPromises()
    expect(api.notify).not.toHaveBeenCalled()
  })
})

describe('the Use token tab', () => {
  it('says not to paste another computer\'s token', async () => {
    bridge()
    await mountWith(SIGNED_OUT)
    const tab = wrapper!.findAll('[role="tab"]').find((b) => b.text() === t('settings.p2p.account.tab-token'))
    await tab!.trigger('click')
    expect(wrapper!.find('[data-token-own-device]').text()).toBe(t('settings.p2p.token-own-device'))
  })
})

describe('removing a computer', () => {
  const OTHER = { deviceId: 'dev-2', deviceName: 'Mac mini', isLocal: false, online: false, paneCount: 0, panes: [], trustState: 'pending' }

  async function openDialog() {
    const api = bridge()
    const mock = await mountWith({ state: 'connected', serverUrl: 'wss://x', hasToken: true, accountEmail: 'a@b.c', emailVerified: true })
    await wrapper!.find('[data-nav="computers"]').trigger('click')
    await flushPromises()
    // The row button stays hidden for now; the page's event is what it sends.
    expect(wrapper!.find('.dev-remove').exists()).toBe(false)
    wrapper!.findComponent(AccountComputers).vm.$emit('remove-computer', OTHER)
    await flushPromises()
    return { api, mock }
  }

  it('sends the password with a window confirmation', async () => {
    const { api, mock } = await openDialog()
    mock.setResponse('p2p.account.device.remove', { deviceId: 'dev-2', removed: true })
    const pw = 'pw-' + Math.random().toString(36).slice(2)
    wrapper!.findComponent(RemoveComputerDialog).vm.$emit('confirm', pw)
    await flushPromises()
    expect(api.trustConfirm).toHaveBeenCalledWith('p2p.account.device.remove', 'dev-2', '')
    const sent = mock.sent.find((s) => s.type === 'p2p.account.device.remove')
    expect(sent?.payload).toMatchObject({ deviceId: 'dev-2', password: pw })
    expect(wrapper!.findComponent(RemoveComputerDialog).exists()).toBe(false)
  })

  it.each([
    [{ code: 'AUTH_REJECTED', message: 'x' }, 'wrong-password'],
    [{ code: 'AUTH_REJECTED', message: 'x', details: { reason: 'no_password' } }, 'no-password'],
    [{ code: 'RATE_LIMITED', message: 'x', details: { retryAfterMs: 1000 } }, 'rate-limited'],
  ])('keeps the dialog open on %o', async (error, shown) => {
    const { mock } = await openDialog()
    mock.setResponse('p2p.account.device.remove', null, { ok: false, error })
    wrapper!.findComponent(RemoveComputerDialog).vm.$emit('confirm', 'pw')
    await flushPromises()
    expect(wrapper!.findComponent(RemoveComputerDialog).props('error')).toBe(shown)
  })

  it('opens the password page for an account without one', async () => {
    const { api } = await openDialog()
    wrapper!.findComponent(RemoveComputerDialog).vm.$emit('set-password')
    expect(api.openExternal).toHaveBeenCalledWith('https://cloud.navide.dev/account/reset')
  })
})
