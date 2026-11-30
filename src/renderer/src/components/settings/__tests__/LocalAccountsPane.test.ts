// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createI18n } from 'vue-i18n'
import LocalAccountsPane, { type LocalAccountsStatus } from '../LocalAccountsPane.vue'

// Built at run time so no token-shaped literal sits in the repository. The
// secret uses only uppercase letters the pane never renders in a row (no hex,
// no digits, no i18n key or scoped-style hash can form a 4-letter run of them),
// so a 4-character piece found in the HTML can only be a leak, never chance.
const SECRET_ALPHABET = 'JKQVWXZ'
const fakeToken = (prefix: string) =>
  prefix + '-' + Array.from(crypto.getRandomValues(new Uint8Array(32)), (b) => SECRET_ALPHABET[b % SECRET_ALPHABET.length]).join('')

const pieces = (token: string) => {
  const secret = token.split('-')[1]
  return Array.from({ length: secret.length - 3 }, (_, i) => secret.slice(i, i + 4))
}

const status = (over: Partial<LocalAccountsStatus> = {}): LocalAccountsStatus => ({
  cli: { available: true, storage: { claude: 'keychain' }, agents: [
    { agent: 'claude', accounts: [{ id: '__default__', name: 'Personal', kind: 'login', email: 'me.example', signed_in: true }] },
  ] },
  bots: { available: true, storage: 'keychain', items: [{ platform: 'telegram', account: 'default', name: 'Ops bot', enabled: true, state: 'connected' }] },
  webhooks: { available: true, storage: 'keychain', triggers: 2, enabled: 1 },
  ...over,
})

interface Sources {
  status?: () => Promise<unknown>
  git?: () => Promise<unknown>
  plugins?: () => Promise<{ id: string }[]>
  secretCount?: (id: string) => Promise<{ count: number }>
}

async function mountPane(sources: Sources = {}) {
  const send = vi.fn(sources.status ?? (async () => ({ ok: true, payload: status() })))
  ;(window as unknown as { agentTeam: unknown }).agentTeam = {
    gitAccounts: {
      isAvailable: async () => ({ ok: true, available: true }),
      list: sources.git ?? (async () => ({ ok: true, accounts: [{ id: 'g1', label: 'Work', host: 'github.com', username: 'neil', tokenLast4: 'abcd' }] })),
    },
    plugins: {
      listInstalled: sources.plugins ?? (async () => [{ id: 'nt.notes' }, { id: 'nt.empty' }]),
      secretCount: sources.secretCount ?? (async (id: string) => ({ count: id === 'nt.notes' ? 2 : 0 })),
    },
  }
  const i18n = createI18n({ legacy: false, locale: 'en', missing: (_l, key) => key, messages: { en: {} } })
  const wrapper = mount(LocalAccountsPane, { props: { backend: { send } as never }, global: { plugins: [i18n] } })
  await flushPromises()
  return { wrapper, send }
}

afterEach(() => {
  delete (window as unknown as { agentTeam?: unknown }).agentTeam
})

describe('LocalAccountsPane', () => {
  it('lists every local source with its state and storage, and links each group to its page', async () => {
    const { wrapper, send } = await mountPane()
    expect(send).toHaveBeenCalledWith('local_accounts.status', {})
    const text = wrapper.text()
    for (const shown of ['Personal', 'me.example', 'Work', 'neil@github.com', 'Ops bot', 'nt.notes', 'settings.localAccounts.webhooks.rowTitle']) {
      expect(text).toContain(shown)
    }
    expect(text).not.toContain('nt.empty')
    expect(text).toContain('settings.localAccounts.storage.keychain')
    expect(text).toContain('settings.localAccounts.storage.safeStorage')
    expect(text).toContain('settings.localAccounts.notice')

    const targets = wrapper.findAll('[data-local-accounts-open]').map((b) => b.attributes('data-local-accounts-open'))
    expect(targets).toEqual(['cli-accounts', 'accounts', 'channels', 'extensions', 'webhooks'])
    await wrapper.find('[data-local-accounts-open="channels"]').trigger('click')
    expect(wrapper.emitted('open')).toEqual([['channels']])
  })

  it('never shows a token or any piece of one, even when every source echoes it back', async () => {
    const t = { cli: fakeToken('cli'), bot: fakeToken('bot'), git: fakeToken('git'), plugin: fakeToken('plugin') }
    const { wrapper } = await mountPane({
      status: async () => ({ ok: true, payload: status({
        cli: { available: true, agents: [{ agent: 'claude', accounts: [{ id: t.cli, name: t.cli, kind: 'login', email: `${t.cli}.example`, signed_in: true }] }] },
        bots: { available: true, items: [{ platform: 'telegram', account: t.bot, name: `bot ${t.bot}`, enabled: true, state: 'connected' }] },
      }) }),
      git: async () => ({ ok: true, accounts: [{ id: 'g1', label: t.git, host: 'github.com', username: t.git, tokenLast4: t.git.slice(-4), token: t.git }] }),
      plugins: async () => [{ id: t.plugin }],
      secretCount: async () => ({ count: 1 }),
    })
    const html = wrapper.html()
    for (const [source, token] of Object.entries(t)) {
      for (const piece of pieces(token)) expect(html.includes(piece), `a piece of the ${source} secret leaked`).toBe(false)
    }
  })

  it('keeps the other groups when one source fails', async () => {
    const { wrapper } = await mountPane({ status: async () => { throw new Error('down') } })
    const text = wrapper.text()
    expect(text).toContain('settings.localAccounts.unavailable')
    expect(text).toContain('neil@github.com')
    expect(text).toContain('nt.notes')
  })
})
