// @vitest-environment happy-dom
// The account page: the recovery code first when there is one, then the
// account card and the command log.
import { afterEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'

import { i18n } from '@navide/plugin-ui/foundation'
import AccountSecurity from '../AccountSecurity.vue'
import type { LinkStatus } from '../types'

const t = i18n.global.t
let wrapper: VueWrapper | undefined
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
})

const STATUS: LinkStatus = {
  state: 'connected', serverUrl: 'https://cloud.example', hasToken: true, detail: '',
  deviceId: 'dev-1', accountEmail: 'neil@example.com', displayName: 'Neil', emailVerified: true,
  selfFingerprint: 'abcd1234',
}

function fakeCode(): string {
  let out = ''
  for (let i = 0; i < 24; i++) out += 'CDEFGHJKMNPQRSTUVWXYZ'[(i * 5) % 21]
  return out
}

function mountPage(over: Record<string, unknown> = {}) {
  wrapper = mount(AccountSecurity, {
    props: {
      signedIn: true, tokenOnly: false, status: STATUS,
      verified: true, verifyPending: false, copiedFingerprint: false,
      logNotices: [], logByDevice: [], recovery: null, recoveryAvailable: true,
      ...over,
    },
    global: { plugins: [i18n] },
  })
  return wrapper
}

describe('the account and security page', () => {
  it('has no recovery card when there is no code', () => {
    mountPage()
    expect(wrapper!.find('[data-recovery]').exists()).toBe(false)
  })

  it('puts a new recovery code first, and passes its confirmation up', async () => {
    mountPage({ recovery: { code: fakeCode() } })
    const html = wrapper!.html()
    expect(html.indexOf('data-recovery')).toBeLessThan(html.indexOf('class="card"'))
    await wrapper!.find('#rc-last4').setValue(fakeCode().slice(-4))
    await wrapper!.find('[data-act="confirm"]').trigger('click')
    expect(wrapper!.emitted('confirm-recovery')).toEqual([[fakeCode().slice(-4)]])
  })

  it('keeps the account card: address, name, device and fingerprint', async () => {
    mountPage()
    const text = wrapper!.text()
    // The link state is on the overview and in the sidebar, not repeated here.
    expect(text).not.toContain(t('settings.p2p.status-label'))
    expect(text).toContain('neil@example.com')
    expect(text).toContain('Neil')
    expect(text).toContain('dev-1')
    await wrapper!.find('.fp-copy').trigger('click')
    expect(wrapper!.emitted('copy-fingerprint')).toHaveLength(1)
  })

  it('shows the command log only when there is one', () => {
    mountPage()
    expect(wrapper!.find('.ident').exists()).toBe(false)
    wrapper!.unmount()
    mountPage({
      logNotices: [{ key: 'n1', kind: 'remote-command', deviceId: 'dev-2', at: 1, deviceName: 'M4' }],
      logByDevice: [{ key: 'dev-2', label: 'M4', count: 1 }],
    })
    expect(wrapper!.find('.ident').exists()).toBe(true)
  })
})

describe('a new recovery code waiting on another computer', () => {
  const OTHER = { deviceId: 'imac', name: 'Office-iMac', at: new Date(Date.now() - 10 * 60e3).toISOString(), online: true }

  it('says which computer and when, and is not there without one', () => {
    mountPage()
    expect(wrapper!.find('[data-recovery-elsewhere]').exists()).toBe(false)
    wrapper!.unmount()
    mountPage({ recoveryElsewhere: OTHER })
    const card = wrapper!.find('[data-recovery-elsewhere]').text()
    expect(card).toContain(t('account.recovery.elsewhere-title'))
    expect(card).toContain('Office-iMac')
    expect(card).toContain(t('account.recovery.elsewhere-online', { ago: t('time.ago-minutes', { count: 10 }, 10) }))
  })

  it('says offline when that computer is not reachable', () => {
    mountPage({ recoveryElsewhere: { ...OTHER, online: false } })
    expect(wrapper!.find('[data-recovery-elsewhere]').text())
      .toContain(t('account.recovery.elsewhere-offline', { ago: t('time.ago-minutes', { count: 10 }, 10) }))
  })

  it('gives way to this computer\'s own code, which is the one to save here', () => {
    mountPage({ recovery: { code: fakeCode() }, recoveryElsewhere: OTHER })
    expect(wrapper!.find('[data-recovery-elsewhere]').exists()).toBe(false)
  })
})

describe('after another computer replaced the code first', () => {
  const OTHER = { deviceId: 'imac', name: 'Office-iMac', at: new Date().toISOString(), online: true }

  it('says this computer need not replace it, lights the card, and can be dismissed', async () => {
    mountPage({ recoveryElsewhere: OTHER, recoveryRaced: true })
    const bar = wrapper!.find('[data-recovery-raced]')
    expect(bar.text()).toContain(t('account.recovery.raced-body', { device: 'Office-iMac' }))
    expect(wrapper!.find('[data-recovery-elsewhere]').classes()).toContain('lit')
    await bar.find('[data-act="dismiss-raced"]').trigger('click')
    expect(wrapper!.emitted('dismiss-raced')).toHaveLength(1)
  })

  it('is not shown otherwise', () => {
    mountPage({ recoveryElsewhere: OTHER })
    expect(wrapper!.find('[data-recovery-raced]').exists()).toBe(false)
    expect(wrapper!.find('[data-recovery-elsewhere]').classes()).not.toContain('lit')
  })
})

describe('the recovery code entry and a new code', () => {
  it('is there while signed in and asks the window to open the code dialog', async () => {
    mountPage()
    const entry = wrapper!.find('[data-recovery-entry]')
    expect(entry.text()).toContain(t('account.recovery.entry-title'))
    await entry.find('[data-act="enter-recovery"]').trigger('click')
    expect(wrapper!.emitted('enter-recovery')).toHaveLength(1)
  })

  it('is not there, and no new code can be made, while the account has no widget keys', () => {
    mountPage({ recoveryAvailable: false })
    expect(wrapper!.find('[data-recovery-entry]').exists()).toBe(false)
    expect(wrapper!.find('[data-recovery-replace]').exists()).toBe(false)
  })

  it('is not there when signed out', () => {
    mountPage({ signedIn: false })
    expect(wrapper!.find('[data-recovery-entry]').exists()).toBe(false)
  })

  it('asks once before making a new code, and can be called off', async () => {
    mountPage()
    await wrapper!.find('[data-act="replace-recovery"]').trigger('click')
    expect(wrapper!.find('[data-recovery-replace]').text()).toContain(t('account.recovery.replace-confirm'))
    expect(wrapper!.emitted('replace-recovery')).toBeUndefined()
    await wrapper!.find('[data-act="replace-cancel"]').trigger('click')
    expect(wrapper!.find('[data-act="replace-recovery"]').exists()).toBe(true)
    await wrapper!.find('[data-act="replace-recovery"]').trigger('click')
    await wrapper!.find('[data-act="replace-go"]').trigger('click')
    expect(wrapper!.emitted('replace-recovery')).toHaveLength(1)
  })

  it('leaves the new-code button out while a new code waits to be saved here', () => {
    mountPage({ recovery: { code: fakeCode() } })
    expect(wrapper!.find('[data-recovery-replace]').exists()).toBe(false)
    expect(wrapper!.find('[data-recovery-entry]').exists()).toBe(true)
  })

  it('says why a new code was not made, and waits while one is being made', () => {
    mountPage({ replaceError: 'account.recovery.replace-needs-code', replaceBusy: true })
    expect(wrapper!.find('[data-replace-error]').text()).toBe(t('account.recovery.replace-needs-code'))
    expect(wrapper!.find('[data-act="replace-recovery"]').attributes('disabled')).toBeDefined()
  })
})
