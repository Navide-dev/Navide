// @vitest-environment happy-dom
// The account window's shape: one column to sign in, two columns with four
// pages once there is an account or a token, opened on the overview unless
// the caller names a page, and remembering the page only while it stays open.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'

import { i18n } from '@navide/plugin-ui/foundation'

import AccountModal from '../AccountModal.vue'
import { createMockBackend } from '../../composables/__tests__/mockBackend'
import { _resetForTest } from '../../composables/usePairingState'

let wrapper: VueWrapper | undefined

afterEach(() => {
  _resetForTest()
  wrapper?.unmount()
  wrapper = undefined
  delete (window as unknown as Record<string, unknown>).agentTeam
})

async function mountModal(status: Record<string, unknown>, props: Record<string, unknown> = {}) {
  ;(window as unknown as Record<string, unknown>).agentTeam = {
    trustConfirm: vi.fn().mockResolvedValue({ token: 't' }),
  }
  const mock = createMockBackend('connected')
  mock.setResponse('p2p.link.status', { status })
  mock.setResponse('p2p.network.snapshot', {
    state: 'connected',
    deviceId: 'me',
    devices: [
      { deviceId: 'me', deviceName: 'This one', isLocal: true, online: true, paneCount: 0, panes: [] },
      { deviceId: 'b', deviceName: 'M4', isLocal: false, online: true, paneCount: 0, panes: [], trustState: 'pending' },
    ],
    trustPending: [{ deviceId: 'b', deviceName: 'M4', online: true }],
  })
  wrapper = mount(AccountModal, {
    props: { open: true, backend: mock.backend as never, ...props },
    global: { plugins: [i18n] },
  })
  await flushPromises()
  return mock
}

const SIGNED_IN = { state: 'connected', accountEmail: 'a@b.c', serverUrl: 'wss://x', emailVerified: true }
const current = () => wrapper!.find('[aria-current="page"]').attributes('data-nav')

describe('the account window layout', () => {
  it('keeps the single sign-in column when signed out', async () => {
    await mountModal({ state: 'unconfigured', serverUrl: '', hasToken: false })
    expect(wrapper!.find('.acct-modal').classes()).not.toContain('acct-wide')
    expect(wrapper!.find('.acct-layout').exists()).toBe(false)
    expect(wrapper!.find('[data-nav]').exists()).toBe(false)
  })

  it('opens two columns on the overview when signed in', async () => {
    await mountModal(SIGNED_IN)
    expect(wrapper!.find('.acct-modal').classes()).toContain('acct-wide')
    expect(wrapper!.find('.acct-layout').exists()).toBe(true)
    expect(current()).toBe('overview')
  })

  it('opens two columns for a pasted token too', async () => {
    await mountModal({ state: 'connected', serverUrl: 'wss://x', hasToken: true })
    expect(wrapper!.find('.acct-modal').classes()).toContain('acct-wide')
  })

  it('opens on the page the caller names, and ignores a name that is not a page', async () => {
    await mountModal(SIGNED_IN, { initialSection: 'phones' })
    expect(current()).toBe('phones')
    wrapper!.unmount()
    await mountModal(SIGNED_IN, { initialSection: 'nowhere' })
    expect(current()).toBe('overview')
  })

  it('remembers the page while open, and starts over on reopen', async () => {
    await mountModal(SIGNED_IN)
    await wrapper!.find('[data-nav="security"]').trigger('click')
    expect(current()).toBe('security')
    await wrapper!.setProps({ open: false })
    await wrapper!.setProps({ open: true })
    await flushPromises()
    expect(current()).toBe('overview')
  })

  it('reopens on a named page when the caller names one', async () => {
    await mountModal(SIGNED_IN)
    await wrapper!.setProps({ open: false })
    await wrapper!.setProps({ open: true, initialSection: 'computers' })
    await flushPromises()
    expect(current()).toBe('computers')
  })

  it('takes "review" on the computers page to the waiting card on the overview', async () => {
    await mountModal(SIGNED_IN)
    await wrapper!.find('[data-nav="computers"]').trigger('click')
    await flushPromises()
    const review = wrapper!.findAll('button.dev-review')
      .find((b) => b.text() === i18n.global.t('settings.p2p.trust.review'))
    expect(review).toBeTruthy()
    await review!.trigger('click')
    await flushPromises()
    expect(current()).toBe('overview')
    // Opened, not left folded in the banner.
    expect(wrapper!.find('[data-needs-bar]').exists()).toBe(false)
    expect(wrapper!.find('[data-needs-cards]').attributes('style') ?? '').not.toContain('display: none')
    expect(wrapper!.find('.pending-card').exists()).toBe(true)
  })

  it('folds the waiting cards again when the window reopens', async () => {
    await mountModal(SIGNED_IN)
    await wrapper!.find('[data-needs-open]').trigger('click')
    expect(wrapper!.find('[data-needs-bar]').exists()).toBe(false)
    await wrapper!.setProps({ open: false })
    await wrapper!.setProps({ open: true })
    await flushPromises()
    expect(wrapper!.find('[data-needs-bar]').exists()).toBe(true)
  })

  it('badges the overview with what is waiting, and counts the computers', async () => {
    await mountModal(SIGNED_IN)
    expect(wrapper!.find('[data-nav="overview"] [data-nav-badge]').text()).toBe('1')
    expect(wrapper!.find('[data-nav="computers"] [data-nav-count]').text()).toBe('2')
  })

  it('puts a dot on the account page while the address is unverified', async () => {
    await mountModal({ ...SIGNED_IN, emailVerified: false })
    expect(wrapper!.find('[data-nav="security"] [data-nav-attention]').exists()).toBe(true)
  })

  it('reads the widget count when the phones page opens, and only then', async () => {
    const mock = await mountModal(SIGNED_IN)
    mock.setResponse('agent_widgets.summary', { enabled: true, count: 3 })
    const asked = () => mock.sent.filter((m) => m.type === 'agent_widgets.summary').length
    expect(asked()).toBe(0)
    await wrapper!.find('[data-nav="phones"]').trigger('click')
    await flushPromises()
    expect(asked()).toBe(1)
    expect(wrapper!.find('[data-widget-count]').exists()).toBe(true)
  })

  it('hides the widget count when the read does not answer one', async () => {
    await mountModal(SIGNED_IN, { initialSection: 'phones' })
    expect(wrapper!.find('[data-widget-count]').exists()).toBe(false)
  })

  describe('the phone count', () => {
    const phonesNav = () => wrapper!.find('[data-nav="phones"] [data-nav-count]')
    const phonesTile = () => wrapper!.find('[data-tile="phones"]')
    const phones = (n: number) =>
      Array.from({ length: n }, (_, i) => ({ phoneId: `p${i}`, deviceName: `Phone ${i}` }))
    async function withPhones(response: unknown, opts: { ok?: boolean; status?: Record<string, unknown> } = {}) {
      ;(window as unknown as Record<string, unknown>).agentTeam = {
        trustConfirm: vi.fn().mockResolvedValue({ token: 't' }),
      }
      const mock = createMockBackend('connected')
      mock.setResponse('p2p.link.status', { status: opts.status ?? SIGNED_IN })
      mock.setResponse('p2p.mobile.state', response, opts.ok === false
        ? { ok: false, error: { code: 'X', message: 'no' } }
        : {})
      wrapper = mount(AccountModal, {
        props: { open: true, backend: mock.backend as never },
        global: { plugins: [i18n] },
      })
      await flushPromises()
      return mock
    }

    it('shows nothing while the count is unknown', async () => {
      await mountModal(SIGNED_IN)
      expect(phonesNav().exists()).toBe(false)
      expect(phonesTile().exists()).toBe(false)
    })

    it('shows nothing when the read fails', async () => {
      await withPhones(null, { ok: false })
      expect(phonesNav().exists()).toBe(false)
      expect(phonesTile().exists()).toBe(false)
    })

    it('shows nothing for a pasted token without an account', async () => {
      await withPhones({ phones: phones(2) }, { status: { state: 'connected', serverUrl: 'wss://x', hasToken: true } })
      expect(phonesNav().exists()).toBe(false)
    })

    it('shows 0 when there is no phone', async () => {
      await withPhones({ phones: [] })
      expect(phonesNav().text()).toBe('0')
      expect(phonesTile().text()).toContain(i18n.global.t('account.overview.phones-count', { count: 0 }, 0))
    })

    it('shows the number of trusted phones', async () => {
      await withPhones({ phones: phones(3) })
      expect(phonesNav().text()).toBe('3')
      expect(phonesTile().text()).toContain(i18n.global.t('account.overview.phones-count', { count: 3 }, 3))
    })

    it('follows a change to the phone list', async () => {
      const mock = await withPhones({ phones: phones(1) })
      expect(phonesNav().text()).toBe('1')
      mock.setResponse('p2p.mobile.state', { phones: phones(2) })
      mock.emit('p2p.mobile.changed', {})
      await flushPromises()
      expect(phonesNav().text()).toBe('2')
      expect(phonesTile().text()).toContain(i18n.global.t('account.overview.phones-count', { count: 2 }, 2))
    })
  })
})
