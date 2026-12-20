// @vitest-environment happy-dom
// The computers page: the device list, search, and the remove button that is
// only offered where removing is possible. The list's own behaviour is pinned
// through AccountModal (AccountModal.deviceRow / paneGroups / staleness).
import { afterEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'

import { i18n } from '@navide/plugin-ui/foundation'
import AccountComputers from '../AccountComputers.vue'
import type { NetworkDevice, NetworkSnapshot } from '../types'

const t = i18n.global.t
let wrapper: VueWrapper | undefined
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
})

const DEVICES: NetworkDevice[] = [
  { deviceId: 'me', deviceName: 'This one', isLocal: true, online: true, paneCount: 0, panes: [] },
  { deviceId: 'b', deviceName: 'M4', isLocal: false, online: true, paneCount: 0, panes: [], trustState: 'trusted' },
]
const NETWORK: NetworkSnapshot = { state: 'connected', deviceId: 'me', devices: DEVICES }

function mountPage(over: Record<string, unknown> = {}) {
  wrapper = mount(AccountComputers, {
    props: {
      signedIn: true, network: NETWORK, networkUnavailable: false, readFailed: false,
      devices: DEVICES, trustPending: [], blocked: [], pending: '', deciding: '',
      linkReady: true, linkWaitReason: '', canRemoveComputer: false,
      paneFilter: '', paneQuery: '',
      ...over,
    },
    global: { plugins: [i18n] },
  })
  return wrapper
}

describe('the computers page', () => {
  it('lists every machine', () => {
    mountPage()
    expect(wrapper!.text()).toContain('This one')
    expect(wrapper!.text()).toContain('M4')
  })

  it('puts the three state tiles under the search, outside the list card', () => {
    mountPage({
      devices: [{ ...DEVICES[0], paneCount: 1, panes: [{ sessionId: 's', paneId: 'p', agentKey: 'claude', title: 'T', workspace: 'W', workspacePath: '/w', status: 'running', hostOnline: true }] }, DEVICES[1]],
    })
    const tiles = wrapper!.find('.pane-tiles')
    expect(tiles.exists()).toBe(true)
    expect(wrapper!.find('.net-card .pane-tiles').exists()).toBe(false)
    const html = wrapper!.html()
    expect(html.indexOf('cmp-bar')).toBeLessThan(html.indexOf('pane-tiles'))
    expect(html.indexOf('pane-tiles')).toBeLessThan(html.indexOf('net-card'))
    expect(tiles.findAll('.pane-tile')).toHaveLength(3)
  })

  it('puts the device pills right after the name, before the grey facts', () => {
    mountPage({
      devices: [
        DEVICES[0],
        DEVICES[1],
        { deviceId: 'c', deviceName: 'Air', isLocal: false, online: false, paneCount: 0, panes: [], trustState: 'pending' },
      ],
    })
    const heads = wrapper!.findAll('.dev-head')
    const order = (i: number) => [...heads[i].element.children].map((el) => el.className)
    for (let i = 0; i < 3; i++) {
      const cls = order(i)
      const name = cls.findIndex((c) => c.includes('dev-name'))
      const tag = cls.findIndex((c) => c.includes('dev-tag'))
      const meta = cls.findIndex((c) => c.includes('dev-meta'))
      expect(name).toBeLessThan(tag)
      expect(tag).toBeLessThan(meta)
    }
    expect(heads[0].find('.dev-tag').classes()).toContain('ts-local')
    expect(heads[1].find('.dev-tag').classes()).toContain('ts-trusted')
    expect(heads[2].find('.dev-tag').classes()).toContain('ts-pending')
  })

  it('offers no remove button while removing is not possible', () => {
    mountPage()
    expect(wrapper!.find('.dev-remove').exists()).toBe(false)
  })

  it('offers remove on other machines only, and reports which one', async () => {
    mountPage({ canRemoveComputer: true })
    const buttons = wrapper!.findAll('.dev-remove')
    expect(buttons).toHaveLength(1)
    expect(buttons[0].text()).toBe(t('account.remove.row'))
    await buttons[0].trigger('click')
    const [[device]] = wrapper!.emitted('remove-computer') as [[NetworkDevice]]
    expect(device.deviceId).toBe('b')
  })

  it('reports unpair and the rules button up', async () => {
    mountPage()
    await wrapper!.find('.net-rules').trigger('click')
    expect(wrapper!.emitted('open-rules')).toHaveLength(1)
  })

  it('sends "review" up so the window can show the waiting card', async () => {
    mountPage({
      devices: [...DEVICES, { deviceId: 'n', deviceName: 'New', isLocal: false, online: true, paneCount: 0, panes: [], trustState: 'pending' }],
      trustPending: [{ deviceId: 'n', deviceName: 'New' }],
    })
    const review = wrapper!.findAll('button.dev-review').find((b) => b.text() === t('settings.p2p.trust.review'))
    expect(review).toBeTruthy()
    await review!.trigger('click')
    expect(wrapper!.emitted('review-pending')).toHaveLength(1)
  })

  describe('computers not seen for over 30 days', () => {
    const DAY = 24 * 60 * 60 * 1000
    const ago = (days: number) => new Date(Date.now() - days * DAY).toISOString()
    const offline = (id: string, days: number, trustState: NetworkDevice['trustState'] = 'pending'): NetworkDevice =>
      ({ deviceId: id, deviceName: id, isLocal: false, online: false, paneCount: 0, panes: [], trustState, lastSeenAt: ago(days) })

    it('marks them and says when they were last seen', () => {
      const devices = [DEVICES[0], offline('old', 92), offline('recent', 29)]
      mountPage({ devices, network: { ...NETWORK, devices }, canRemoveComputer: true })
      const heads = wrapper!.findAll('.dev-head')
      expect(heads[1].find('[data-stale-tag]').text()).toBe(t('account.stale.tag'))
      expect(heads[1].find('.dev-meta').text()).toMatch(new RegExp('^' + t('account.stale.last-seen', { ago: '' }).trim()))
      // A not-paired row shows the mark instead of "not paired".
      expect(heads[1].find('.ts-pending').exists()).toBe(false)
      expect(heads[2].find('[data-stale-tag]').exists()).toBe(false)
      expect(wrapper!.find('[data-stale-note]').text()).toBe(t('account.stale.note'))
    })

    it('keeps the paired tag beside the mark, and never marks this machine or an online one', () => {
      const devices = [
        { ...DEVICES[0], lastSeenAt: ago(90) },
        offline('paired', 60, 'trusted'),
        { ...offline('online', 90), online: true },
      ]
      mountPage({ devices, network: { ...NETWORK, devices } })
      const heads = wrapper!.findAll('.dev-head')
      expect(heads[0].find('[data-stale-tag]').exists()).toBe(false)
      expect(heads[1].find('[data-stale-tag]').exists()).toBe(true)
      expect(heads[1].find('.ts-trusted').exists()).toBe(true)
      expect(heads[2].find('[data-stale-tag]').exists()).toBe(false)
    })

    it('keeps the note about removing them hidden while the remove button is', () => {
      const devices = [DEVICES[0], offline('old', 92)]
      mountPage({ devices, network: { ...NETWORK, devices }, canRemoveComputer: false })
      expect(wrapper!.find('[data-stale-tag]').exists()).toBe(true)
      expect(wrapper!.find('.dev-remove').exists()).toBe(false)
      expect(wrapper!.find('[data-stale-note]').exists()).toBe(false)
    })

    it('says nothing when no computer is that old, or the last visit is unknown', () => {
      const devices = [DEVICES[0], offline('recent', 3), { ...offline('unknown', 0), lastSeenAt: undefined }]
      mountPage({ devices, network: { ...NETWORK, devices }, canRemoveComputer: true })
      expect(wrapper!.find('[data-stale-tag]').exists()).toBe(false)
      expect(wrapper!.find('[data-stale-note]').exists()).toBe(false)
    })
  })
})

describe('the server cap on the computers page', () => {
  it('has no count in the heading when the server sends no caps', () => {
    mountPage({ limits: null })
    expect(wrapper!.find('[data-page-cap]').exists()).toBe(false)
    expect(wrapper!.find('[data-limit-full]').exists()).toBe(false)
  })

  it('names the count as this account\'s own, which the list may not match', () => {
    // Two machines in the list (one seen through an organisation, say) and
    // five of the account's own: the heading says "your computers".
    mountPage({ limits: { devices: { used: 5, max: 10 } } })
    expect(wrapper!.find('[data-page-cap]').text()).toBe(t('account.limits.mine-computers', { used: 5, max: 10 }))
    expect(wrapper!.find('[data-limit-full]').exists()).toBe(false)
  })

  it('at the cap points to the list below', () => {
    mountPage({ limits: { devices: { used: 10, max: 10 } } })
    const note = wrapper!.find('[data-limit-full="computers"]').text()
    expect(note).toContain(t('account.limits.computers-full-page'))
    expect(note).not.toContain(t('account.limits.computers-full-overview'))
  })
})
