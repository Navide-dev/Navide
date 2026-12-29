// @vitest-environment happy-dom
// 0.2.51: the Navide Cloud page's account card — one account, what it covers.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import CloudAccountCard from '../cloud/CloudAccountCard.vue'

const developer = {
  registry: 'https://registry.example.test', signedIn: { account: true, publisher: true }, namespace: 'acme',
  tokenExpiresAt: { account: null, publisher: null }, keyFingerprint: null, keyRegistered: true, keyConflictFingerprint: null,
  cloudMemberId: 'm_1', reauthRequired: false, publishAutoRenew: true,
}

describe('CloudAccountCard', () => {
  let wrapper: VueWrapper | null = null
  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
  })

  async function mountWith(status: Record<string, unknown> | null, dev: unknown = developer): Promise<VueWrapper> {
    ;(window as unknown as { agentTeam: unknown }).agentTeam = { developer: { state: vi.fn(async () => dev) } }
    wrapper = mount(CloudAccountCard, { props: { status: status as never }, global: { plugins: [i18n] } })
    await flushPromises()
    return wrapper
  }

  it('shows the signed-in account and every service it covers, the developer row from the Host state', async () => {
    const card = await mountWith({ state: 'connected', hasToken: true, accountEmail: 'neo@example.test', displayName: 'Neo' })
    expect(card.find('[data-testid="cloud-account-card"]').attributes('data-state')).toBe('signed-in')
    expect(card.text()).toContain('Neo · neo@example.test')
    expect(card.findAll('[data-service]').map((row) => row.attributes('data-service'))).toEqual(['sync', 'developer', 'registry', 'share'])
    expect(card.find('[data-service="developer"]').text()).toContain(i18n.global.t('settings.cloud.account.dev-publisher', { namespace: 'acme' }))
    expect(card.text()).toContain(i18n.global.t('settings.cloud.account.local-note'))
    expect(card.find('[data-testid="cloud-account-open"]').text()).toBe(i18n.global.t('settings.cloud.account.manage'))
  })

  it('signed out: one sign-in button that opens the account window', async () => {
    const card = await mountWith({ state: 'unconfigured', hasToken: false }, { ...developer, signedIn: { account: false, publisher: false } })
    expect(card.find('[data-testid="cloud-account-state"]').text()).toBe(i18n.global.t('settings.cloud.account.state-signed-out'))
    const button = card.find('[data-testid="cloud-account-open"]')
    expect(button.text()).toBe(i18n.global.t('settings.cloud.account.sign-in'))
    await button.trigger('click')
    expect(card.emitted('open-account')).toHaveLength(1)
  })

  it('an unauthorized link reads as needing a new sign-in', async () => {
    const card = await mountWith({ state: 'unauthorized', hasToken: true })
    expect(card.find('[data-testid="cloud-account-card"]').attributes('data-state')).toBe('reauth')
    expect(card.find('[data-testid="cloud-account-state"]').text()).toBe(i18n.global.t('identity.status.needs-login'))
  })

  it('not read yet is reading, never signed out', async () => {
    const card = await mountWith(null, null)
    const reading = i18n.global.t('settings.p2p.loading')
    expect(card.find('[data-testid="cloud-account-card"]').attributes('data-state')).toBe('loading')
    expect(card.find('[data-testid="cloud-account-state"]').text()).toBe(reading)
    expect(card.findAll('.cac-value').map((value) => value.text())).toEqual([reading, reading, reading, reading])
    expect(card.text()).not.toContain(i18n.global.t('settings.cloud.account.sign-in'))
  })
})
