// @vitest-environment happy-dom
// The Mobile App section tells which paired phones still receive prompts and
// replies unencrypted (an app that cannot encrypt yet), and only when the
// server encrypts at all: with an older server every phone would look old.
import { afterEach, describe, expect, it } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'

import { i18n } from '@navide/plugin-ui/foundation'

import MobileAppSection from '../MobileAppSection.vue'
import { createMockBackend } from '../../composables/__tests__/mockBackend'

let wrapper: VueWrapper | undefined

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
})

const t = (key: string, args?: Record<string, unknown>) => i18n.global.t(key, args ?? {})

let mock: ReturnType<typeof createMockBackend>

async function mountWith(state: Record<string, unknown>) {
  mock = createMockBackend('connected')
  mock.setResponse('p2p.mobile.state', {
    configured: true,
    reachable: true,
    linkError: '',
    offer: null,
    requests: [],
    ...state,
  })
  wrapper = mount(MobileAppSection, {
    props: { backend: mock.backend as never },
    global: { plugins: [i18n] },
  })
  await flushPromises()
  return wrapper
}

const PHONES = [
  { phoneId: 'ph-1', deviceName: 'Pixel', encrypted: true },
  { phoneId: 'ph-2', deviceName: 'Old iPhone', encrypted: false },
]

describe('MobileAppSection unencrypted phones', () => {
  it('shows the banner and tags the phone that is not encrypted', async () => {
    const w = await mountWith({ e2eAvailable: true, phones: PHONES })
    expect(w.find('[data-mobile-unencrypted-banner]').text()).toBe(
      t('settings.p2p.mobile.legacy-banner', { n: 1 }),
    )
    const rows = w.findAll('[data-mobile-phone]')
    expect(rows[0].find('[data-mobile-unencrypted]').exists()).toBe(false)
    expect(rows[1].find('[data-mobile-unencrypted]').text()).toBe(t('settings.p2p.mobile.unencrypted'))
    expect(rows[1].text()).toContain(t('settings.p2p.mobile.unencrypted-hint'))
  })

  it('says nothing when every phone is encrypted', async () => {
    const w = await mountWith({ e2eAvailable: true, phones: [PHONES[0]] })
    expect(w.find('[data-mobile-unencrypted-banner]').exists()).toBe(false)
    expect(w.find('[data-mobile-unencrypted]').exists()).toBe(false)
  })

  it('says sending is paused to an encrypted phone the server cannot carry', async () => {
    const w = await mountWith({ e2eAvailable: false, phones: [{ ...PHONES[0], paused: true }] })
    expect(w.find('[data-mobile-e2e-paused]').text()).toBe(t('settings.p2p.mobile.e2e-paused'))
    expect(w.find('[data-mobile-unencrypted]').exists()).toBe(false)
  })

  it('says a phone whose key is not usable needs pairing again', async () => {
    const w = await mountWith({ e2eAvailable: true, phones: [{ ...PHONES[0], needsRepair: true }] })
    expect(w.find('[data-mobile-needs-repair]').text()).toBe(t('settings.p2p.mobile.needs-repair'))
    const ok = await mountWith({ e2eAvailable: true, phones: [PHONES[0]] })
    expect(ok.find('[data-mobile-needs-repair]').exists()).toBe(false)
  })

  it('says nothing when the server does not encrypt for phones', async () => {
    const w = await mountWith({ e2eAvailable: false, phones: PHONES })
    expect(w.find('[data-mobile-unencrypted-banner]').exists()).toBe(false)
    expect(w.find('[data-mobile-unencrypted]').exists()).toBe(false)
  })
})

describe('MobileAppSection rebuilt pairing list', () => {
  it('tells the user once and lets them dismiss it', async () => {
    const w = await mountWith({ phones: [], trustRebuilt: true })
    expect(w.find('[data-mobile-trust-rebuilt]').text()).toContain(t('settings.p2p.mobile.pairing-rebuilt'))
    mock.setResponse('p2p.mobile.state', {
      configured: true, reachable: true, linkError: '', offer: null, requests: [], phones: [],
    })
    await w.find('[data-mobile-trust-rebuilt-dismiss]').trigger('click')
    await flushPromises()
    expect(mock.sent.some((r) => r.type === 'p2p.mobile.rebuilt.dismiss')).toBe(true)
    expect(w.find('[data-mobile-trust-rebuilt]').exists()).toBe(false)
  })

  it('says nothing when the list was read', async () => {
    const w = await mountWith({ phones: PHONES })
    expect(w.find('[data-mobile-trust-rebuilt]').exists()).toBe(false)
  })
})
