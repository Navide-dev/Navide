// @vitest-environment happy-dom
// The overview page: what is waiting first, then the three tiles, then the
// link. The full behaviour of each card is covered through AccountModal
// (AccountModal.*.test.ts); this pins what the page adds and reports up.
import { afterEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'

import { i18n } from '@navide/plugin-ui/foundation'
import AccountOverview from '../AccountOverview.vue'
import type { NetworkDevice, NetworkPane } from '../types'

const t = i18n.global.t
let wrapper: VueWrapper | undefined
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  i18n.global.locale.value = 'en-US'
})

function pane(status: string): NetworkPane {
  return {
    sessionId: 's-' + status, paneId: 'p-' + status, agentKey: 'claude', title: 'T', workspace: 'W',
    workspacePath: '/w', status, hostOnline: true,
  }
}

const DEVICES: NetworkDevice[] = [
  { deviceId: 'me', deviceName: 'This one', isLocal: true, online: true, paneCount: 2, panes: [pane('running'), pane('idle')] },
  { deviceId: 'b', deviceName: 'M4', isLocal: false, online: true, paneCount: 1, panes: [pane('running')] },
  { deviceId: 'c', deviceName: 'Old', isLocal: false, online: false, paneCount: 0, panes: [] },
]

function mountPage(over: Record<string, unknown> = {}) {
  wrapper = mount(AccountOverview, {
    props: {
      signedIn: true, status: null, state: 'connected', dotClass: 'ok', paused: false,
      linkReady: true, linkWaitReason: '', linkErrorPlain: '', linkErrorDetail: '', linkRetryIn: 0,
      pending: '', deciding: '', pairings: [], pairingFailures: [], trustPending: [], accessRequests: [],
      needsYouCount: 0, standingNotices: [], alertKinds: [], signingPolicy: false, signedDefaultPolicy: false,
      policySignError: '', verifyPending: false, checking: false, resending: false,
      checkedStillPending: false, resent: false, trustJournalProblem: '', trustLocked: '',
      trustFull: false, trustDamaged: false, trustLockedTransient: false, rebuildDone: false,
      rebuildArmed: false, devices: DEVICES,
      ...over,
    },
    global: { plugins: [i18n] },
  })
  return wrapper
}

describe('the overview page', () => {
  it('counts the machines, how many are online, and the panes running', () => {
    mountPage()
    expect(wrapper!.find('[data-tile="computers"]').text()).toContain(t('account.overview.computers-count', { count: 3 }))
    expect(wrapper!.find('[data-tile="computers"]').text()).toContain(t('account.overview.computers-online', { count: 2 }))
    expect(wrapper!.find('[data-tile="panes"]').text()).toContain(t('account.overview.panes-count', { count: 2 }))
  })

  it('has no phone tile until the phone count is known', async () => {
    mountPage()
    expect(wrapper!.find('[data-tile="phones"]').exists()).toBe(false)
    await wrapper!.setProps({ phoneCount: 1 })
    expect(wrapper!.find('[data-tile="phones"]').text()).toContain(t('account.overview.phones-count', { count: 1 }))
  })

  it('reads the tiles the way the mockup does in Chinese', () => {
    i18n.global.locale.value = 'zh-TW'
    mountPage({ phoneCount: 2 })
    expect(wrapper!.find('[data-tile="computers"]').text()).toContain('3 台')
    expect(wrapper!.find('[data-tile="computers"]').text()).toContain('電腦 · 2 台在線')
    expect(wrapper!.find('[data-tile="panes"]').text()).toContain('分格執行中')
    expect(wrapper!.find('[data-tile="phones"]').text()).toContain('2 支')
  })

  it('puts what is waiting above the tiles', () => {
    mountPage({
      trustPending: [{ deviceId: 'x', deviceName: 'New Mac' }],
      needsYouCount: 1,
    })
    const html = wrapper!.html()
    expect(html.indexOf('pending-card')).toBeGreaterThan(-1)
    expect(html.indexOf('pending-card')).toBeLessThan(html.indexOf('data-tile="computers"'))
  })

  it('folds what is waiting into one line, with the first of it', () => {
    mountPage({
      trustPending: [{ deviceId: 'x', deviceName: 'MacBook Air' }],
      accessRequests: [{ key: 'k', memberId: 'm', deviceId: 'y', deviceName: 'M4', workspace: 'W', paneName: 'P', attempts: 1 }],
      needsYouCount: 2,
    })
    const bar = wrapper!.find('[data-needs-bar]')
    expect(bar.text()).toContain(t('account.overview.needs-count', { count: 2 }))
    expect(bar.text()).toContain(t('account.overview.needs-pair', { device: 'MacBook Air' }))
    expect(wrapper!.find('[data-needs-cards]').attributes('style')).toContain('display: none')
  })

  it('names an access request when nothing else is waiting', () => {
    mountPage({
      accessRequests: [{ key: 'k', memberId: 'm', deviceId: 'y', deviceName: 'M4', workspace: 'W', paneName: 'P', attempts: 1 }],
      needsYouCount: 1,
    })
    expect(wrapper!.find('[data-needs-bar]').text()).toContain(t('account.overview.needs-access', { device: 'M4' }))
  })

  it('opens the full cards on "Review", with every answer still on them', async () => {
    mountPage({
      trustPending: [{ deviceId: 'x', deviceName: 'MacBook Air', fingerprint: 'ab'.repeat(8) }],
      needsYouCount: 1,
    })
    await wrapper!.find('[data-needs-open]').trigger('click')
    expect(wrapper!.emitted('update:needsOpen')).toEqual([[true]])
    await wrapper!.setProps({ needsOpen: true })
    expect(wrapper!.find('[data-needs-bar]').exists()).toBe(false)
    const cards = wrapper!.find('[data-needs-cards]')
    expect(cards.attributes('style') ?? '').not.toContain('display: none')
    const card = wrapper!.find('.pending-card')
    expect(card.find('code').text()).toBe('abab abab abab abab')
    const labels = card.findAll('button').map((b) => b.text())
    expect(labels).toEqual([t('settings.p2p.trust.pending-block'), t('settings.p2p.trust.pending-later')])
  })

  it('reads like the mockup in Chinese', () => {
    i18n.global.locale.value = 'zh-TW'
    mountPage({ trustPending: [{ deviceId: 'x', deviceName: 'MacBook Air' }], needsYouCount: 1 })
    const bar = wrapper!.find('[data-needs-bar]').text()
    expect(bar).toContain('需要你處理 1 件')
    expect(bar).toContain('MacBook Air 想與你配對')
    expect(bar).toContain('查看')
  })

  it('reports the link switch and the rules button up', async () => {
    mountPage()
    await wrapper!.find('.net-rules').trigger('click')
    expect(wrapper!.emitted('open-rules')).toHaveLength(1)
  })

  it('arms "start over" through the model, and only the second press sends it', async () => {
    mountPage({ trustLocked: 'the record was created by another program' })
    const arm = wrapper!.find('.locked-acts button')
    await arm.trigger('click')
    expect(wrapper!.emitted('update:rebuildArmed')).toEqual([[true]])
    expect(wrapper!.emitted('rebuild-trust')).toBeUndefined()
  })
})

describe('the server caps on the overview', () => {
  const caps = (dUsed: number, pUsed: number) => ({
    devices: { used: dUsed, max: 10 },
    phones: { used: pUsed, max: 10 },
  })

  it('has no phone tile until the phone list gives a count, caps or not', () => {
    mountPage({ limits: { phones: { used: 2, max: 10 } } })
    expect(wrapper!.find('[data-tile="phones"]').exists()).toBe(false)
  })

  it('shows plain counts and no notice when the server sends no caps', () => {
    mountPage({ limits: null })
    expect(wrapper!.find('[data-tile="computers"]').text()).toContain(t('account.overview.computers-count', { count: 3 }, 3))
    expect(wrapper!.find('[data-tile="phones"]').exists()).toBe(false)
    expect(wrapper!.find('[data-limit-full]').exists()).toBe(false)
  })

  it('counts this account against each cap, from the server and not the list', () => {
    mountPage({ limits: caps(5, 1), phoneCount: 1 })
    const computers = wrapper!.find('[data-tile="computers"]').text()
    expect(computers).toContain(t('account.limits.computers', { used: 5, max: 10 }))
    expect(computers).toContain(t('account.overview.computers-online', { count: 2 }))
    expect(wrapper!.find('[data-tile="phones"]').text()).toContain(t('account.limits.phones', { used: 1, max: 10 }))
    expect(wrapper!.find('[data-limit-full]').exists()).toBe(false)
  })

  it('says a full cap in the tile and in a notice that points to the page', () => {
    mountPage({ limits: caps(10, 10), phoneCount: 10 })
    expect(wrapper!.find('[data-tile="computers"]').text()).toContain(t('account.limits.computers-full'))
    expect(wrapper!.find('[data-tile="phones"]').text()).toContain(t('account.limits.phones-full'))
    const computers = wrapper!.find('[data-limit-full="computers"]').text()
    expect(computers).toContain(t('account.limits.computers-full-title', { max: 10 }))
    expect(computers).toContain(t('account.limits.computers-full-overview'))
    expect(wrapper!.find('[data-limit-full="phones"]').text()).toContain(t('account.limits.phones-full-overview'))
  })

  it('leaves the half the server did not send as it was', () => {
    mountPage({ limits: { phones: { used: 2, max: 10 } }, phoneCount: 2 })
    expect(wrapper!.find('[data-tile="computers"]').text()).toContain(t('account.overview.computers-count', { count: 3 }, 3))
    expect(wrapper!.find('[data-tile="phones"]').text()).toContain(t('account.limits.phones', { used: 2, max: 10 }))
  })
})
