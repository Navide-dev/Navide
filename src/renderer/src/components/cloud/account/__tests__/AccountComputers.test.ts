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
      paneFilter: null, paneQuery: '',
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
})
