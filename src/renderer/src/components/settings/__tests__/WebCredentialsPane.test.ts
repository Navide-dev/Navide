// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createI18n } from 'vue-i18n'
import type { WebCredentialEntry, WebCredentialRemoveResult } from '../../../../../shared/webCredentialSettings'
import WebCredentialsPane from '../WebCredentialsPane.vue'

const handle = (n: number): string => `${String(n).padStart(8, '0')}-0000-4000-8000-000000000000`
const entry = (n: number, origin: string, over: Partial<WebCredentialEntry> = {}): WebCredentialEntry => ({
  handle: handle(n), origin, username: 'a•••@example.com', risk: 'normal', savedAt: '2026-12-01T10:00:00.000Z', ...over,
})

async function mountPane(opts: {
  items?: WebCredentialEntry[]
  available?: boolean
  list?: () => Promise<unknown>
  remove?: (h: string) => Promise<WebCredentialRemoveResult>
} = {}) {
  const list = vi.fn(opts.list ?? (async () => ({ ok: true, available: opts.available ?? true, items: opts.items ?? [] })))
  const remove = vi.fn(opts.remove ?? (async () => ({ ok: true }) as WebCredentialRemoveResult))
  ;(window as unknown as { agentTeam: unknown }).agentTeam = { webCredentials: { list, remove } }
  const i18n = createI18n({ legacy: false, locale: 'en', missing: (_l, key) => key, messages: { en: {} } })
  const wrapper = mount(WebCredentialsPane, { global: { plugins: [i18n] }, attachTo: document.body })
  await flushPromises()
  return { wrapper, list, remove }
}

const confirmDialog = () => document.body.querySelector('[data-testid="web-credentials-confirm"]')
const click = async (selector: string) => {
  ;(document.body.querySelector(selector) as HTMLButtonElement).click()
  await flushPromises()
}

afterEach(() => {
  document.body.innerHTML = ''
  delete (window as unknown as { agentTeam?: unknown }).agentTeam
})

describe('WebCredentialsPane', () => {
  it('lists each saved sign-in by site with its masked user name, sorted by site', async () => {
    const { wrapper } = await mountPane({ items: [
      entry(2, 'https://zeta.example'),
      entry(1, 'https://alpha.example:8443', { usedAt: '2026-12-10T10:00:00.000Z' }),
    ] })
    const rows = wrapper.findAll('.wc-row')
    expect(rows.map((r) => r.find('.wc-site').text())).toEqual(['alpha.example:8443', 'zeta.example'])
    expect(rows[0].find('.wc-site').attributes('title')).toBe('https://alpha.example:8443')
    expect(rows[0].text()).toContain('a•••@example.com')
    expect(rows[0].find('.wc-when').text()).toBe('settings.webCredentials.used')
    expect(rows[1].find('.wc-when').text()).toBe('settings.webCredentials.saved')
    expect(wrapper.html()).not.toMatch(/type="password"/)
  })

  it('marks each row with its risk level before the date', async () => {
    const { wrapper } = await mountPane({ items: [
      entry(1, 'https://a.example'),
      entry(2, 'https://b.example', { risk: 'high' }),
    ] })
    const rows = wrapper.findAll('.wc-row')
    const normal = rows[0].find('[data-testid="web-credentials-risk"]')
    const high = rows[1].find('[data-testid="web-credentials-risk"]')
    expect(normal.text()).toBe('settings.webCredentials.risk.normal')
    expect(normal.classes()).not.toContain('wc-risk--high')
    expect(normal.find('svg').exists()).toBe(false)
    expect(high.text()).toBe('settings.webCredentials.risk.high')
    expect(high.classes()).toContain('wc-risk--high')
    expect(high.find('svg').exists()).toBe(true)
    // The badge sits right before the date.
    expect(high.element.nextElementSibling?.classList.contains('wc-when')).toBe(true)
  })

  it('shows the empty state', async () => {
    const { wrapper } = await mountPane()
    expect(wrapper.find('[data-testid="web-credentials-empty"]').text()).toBe('settings.webCredentials.empty')
  })

  it('says when the list could not be read', async () => {
    const { wrapper } = await mountPane({ list: async () => ({ ok: false, error: 'read-failed' }) })
    expect(wrapper.text()).toContain('settings.webCredentials.loadFailed')
    expect(wrapper.find('[data-testid="web-credentials-empty"]').exists()).toBe(false)
  })

  it('cannot delete while the keychain is unavailable', async () => {
    const { wrapper } = await mountPane({ items: [entry(1, 'https://example.com')], available: false })
    expect(wrapper.text()).toContain('settings.webCredentials.unavailable')
    expect(wrapper.find('[data-testid="web-credentials-delete"]').attributes('disabled')).toBeDefined()
  })

  it('asks before deleting, and Cancel deletes nothing', async () => {
    const { wrapper, remove } = await mountPane({ items: [entry(1, 'https://example.com')] })
    await wrapper.find('[data-testid="web-credentials-delete"]').trigger('click')
    await flushPromises()
    const dialog = confirmDialog()
    expect(dialog?.textContent).toContain('https://example.com')
    expect(dialog?.textContent).toContain('a•••@example.com')
    expect(document.activeElement?.classList.contains('wc-cancel')).toBe(true)
    await click('.wc-cancel')
    expect(confirmDialog()).toBeNull()
    expect(remove).not.toHaveBeenCalled()
    expect(wrapper.findAll('.wc-row')).toHaveLength(1)
  })

  it('removes the row once main confirms the deletion', async () => {
    const { wrapper, remove } = await mountPane({ items: [entry(1, 'https://a.example'), entry(2, 'https://b.example')] })
    await wrapper.findAll('[data-testid="web-credentials-delete"]')[0].trigger('click')
    await flushPromises()
    await click('[data-testid="web-credentials-confirm-delete"]')
    expect(remove).toHaveBeenCalledWith(handle(1))
    expect(confirmDialog()).toBeNull()
    expect(wrapper.findAll('.wc-site').map((s) => s.text())).toEqual(['b.example'])
  })

  it('keeps the row and says so when the confirmation on the computer is declined', async () => {
    const { wrapper } = await mountPane({
      items: [entry(1, 'https://example.com')],
      remove: async () => ({ ok: false, error: 'not-verified' }),
    })
    await wrapper.find('[data-testid="web-credentials-delete"]').trigger('click')
    await flushPromises()
    await click('[data-testid="web-credentials-confirm-delete"]')
    expect(confirmDialog()?.textContent).toContain('settings.webCredentials.error.notVerified')
    expect(wrapper.findAll('.wc-row')).toHaveLength(1)
  })

  it('drops a row that is already gone', async () => {
    const { wrapper } = await mountPane({
      items: [entry(1, 'https://example.com')],
      remove: async () => ({ ok: false, error: 'not-found' }),
    })
    await wrapper.find('[data-testid="web-credentials-delete"]').trigger('click')
    await flushPromises()
    await click('[data-testid="web-credentials-confirm-delete"]')
    expect(confirmDialog()).toBeNull()
    expect(wrapper.findAll('.wc-row')).toHaveLength(0)
  })
})
