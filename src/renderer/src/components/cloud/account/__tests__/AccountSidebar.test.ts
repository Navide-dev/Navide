// @vitest-environment happy-dom
// The account window's sidebar: who, whether the link is up, the four pages
// with their counts, and the way out.
import { afterEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'

import { i18n } from '@navide/plugin-ui/foundation'
import AccountSidebar from '../AccountSidebar.vue'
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
}

function mountSidebar(over: Record<string, unknown> = {}) {
  wrapper = mount(AccountSidebar, {
    props: {
      signedIn: true, tokenOnly: false, status: STATUS, verified: true, loaded: true,
      state: 'connected', dotClass: 'ok', busy: false,
      overviewCount: 0, computersCount: null, phonesCount: null, securityAttention: false,
      section: 'overview',
      ...over,
    },
    global: { plugins: [i18n] },
  })
  return wrapper
}

describe('the account sidebar', () => {
  it('names the account and its address', () => {
    mountSidebar()
    expect(wrapper!.text()).toContain('Neil')
    expect(wrapper!.text()).toContain('neil@example.com')
    expect(wrapper!.find('.tick').exists()).toBe(true)
  })

  it('flags an address that is not verified', () => {
    mountSidebar({ verified: false })
    expect(wrapper!.text()).toContain(t('settings.p2p.account.not-verified'))
  })

  for (const [state, dot] of [
    ['unconfigured', 'idle'], ['connecting', 'warn'], ['waiting-for-keychain', 'warn'],
    ['connected', 'ok'], ['unreachable', 'err'], ['unauthorized', 'err'],
  ] as const) {
    it(`says "${state}" with its dot`, () => {
      mountSidebar({ state, dotClass: dot })
      const pill = wrapper!.find('[data-link-state]')
      expect(pill.text()).toContain(t('settings.p2p.state-' + state))
      expect(pill.classes()).toContain('st-' + dot)
    })
  }

  it('lists the four pages and marks the current one', () => {
    mountSidebar({ section: 'computers' })
    const keys = wrapper!.findAll('[data-nav]').map((b) => b.attributes('data-nav'))
    expect(keys).toEqual(['overview', 'computers', 'phones', 'security'])
    expect(wrapper!.find('[data-nav="computers"]').attributes('aria-current')).toBe('page')
    expect(wrapper!.find('[data-nav="overview"]').attributes('aria-current')).toBeUndefined()
  })

  it('switches page on click', async () => {
    mountSidebar()
    await wrapper!.find('[data-nav="security"]').trigger('click')
    expect(wrapper!.emitted('update:section')).toEqual([['security']])
  })

  it('shows what is waiting, the counts it knows, and nothing it does not', () => {
    mountSidebar({ overviewCount: 2, computersCount: 3, phonesCount: null })
    expect(wrapper!.find('[data-nav="overview"] [data-nav-badge]').text()).toBe('2')
    expect(wrapper!.find('[data-nav="computers"] [data-nav-count]').text()).toBe('3')
    expect(wrapper!.find('[data-nav="phones"] [data-nav-count]').exists()).toBe(false)
    expect(wrapper!.find('[data-nav="overview"] [data-nav-count]').exists()).toBe(false)
  })

  it('puts a dot on the account page when it needs attention', () => {
    mountSidebar({ securityAttention: true })
    expect(wrapper!.find('[data-nav="security"] [data-nav-attention]').attributes('aria-label'))
      .toBe(t('account.nav.attention'))
  })

  it('signs out, or removes a pasted token, and opens the legal pages', async () => {
    mountSidebar()
    const out = wrapper!.find('.side-out')
    expect(out.text()).toBe(t('settings.p2p.account.sign-out'))
    await out.trigger('click')
    expect(wrapper!.emitted('sign-out')).toHaveLength(1)
    const legal = wrapper!.findAll('.side-legal .legal-link')
    await legal[0].trigger('click')
    await legal[1].trigger('click')
    expect(wrapper!.emitted('open-legal')).toEqual([['privacy'], ['boundaries']])

    await wrapper!.setProps({ tokenOnly: true, signedIn: false })
    expect(wrapper!.find('.side-out').text()).toBe(t('settings.p2p.account.remove-token'))
    expect(wrapper!.text()).toContain(t('account.token-linked'))
  })

  it('holds sign-out while something is in flight', () => {
    mountSidebar({ busy: true })
    expect(wrapper!.find('.side-out').attributes('disabled')).toBeDefined()
  })
})
