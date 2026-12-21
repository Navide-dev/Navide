// @vitest-environment happy-dom
import { readdirSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import { computed, ref } from 'vue'
import ApiKeyDetail from '../accounts/ApiKeyDetail.vue'
import CliAccountsPane from '../CliAccountsPane.vue'
import type { ApiKeyProfile } from '../accounts/apiKeyAccount'
import type { AccountStatus, ApiKeySpendRow } from '../accounts/accountStatus'

vi.mock('@navide/plugin-ui/foundation', async (original) => ({
  ...(await original<object>()),
  useNotify: () => ({ confirm: async () => true, toast: vi.fn() }),
}))

const KEY: ApiKeyProfile = {
  id: 'k1',
  agentKey: 'claude',
  name: 'Project',
  createdAt: '2026-11-01',
  authKind: 'api-key',
  last4: '7F2A',
  monthlyReminderUsd: 50,
  autoSwitch: false,
}
const LOGINS = ['p-expired', 'p-unknown', 'p-ok', 'p-out'].map((id) => ({
  id, agentKey: 'claude', name: id, createdAt: '2026-11-01',
}))

function fakeApi(profiles: unknown[]) {
  return {
    apiKeyAgents: ref<Record<string, { perPane: boolean }>>({}),
    error: ref(''),
    supportedAgents: computed(() => ['claude']),
    paneDefaults: ref<Record<string, string>>({}),
    profiles: ref(profiles),
    profilesForAgent: (agent: string) => (agent === 'claude' ? profiles : []),
    orderedSlotIds: () => [null, ...(profiles as { id: string }[]).map((p) => p.id)],
    findProfile: (id: string) => (profiles as { id: string }[]).find((p) => p.id === id),
    defaultProfileId: () => null,
    newPaneProfileId: () => null,
    identityFor: (_agent: string, id: string | null) => ({ email: null, signedIn: id !== 'p-out' }),
    aliasFor: () => null,
    duplicateFor: () => null,
    accountDirFor: () => null,
    scopesFor: () => [],
    loginIsGlobal: () => false,
    setDefault: vi.fn(async () => ({ ok: true })),
    setPaneDefault: vi.fn(async () => ({ ok: true })),
    remove: vi.fn(async () => true),
  }
}

const STATUS: AccountStatus = {
  loginStates: {
    claude: {
      __default__: 'ok',
      'p-expired': 'expired',
      'p-unknown': 'unknown',
      'p-ok': 'ok',
      'p-out': 'expired',
    },
  },
  apiKeySpend: {
    available: true,
    since: '2026-12-01T00:00:00+08:00',
    accounts: [{ profileId: 'k1', estimatedUsd: 38.2, calls: 120, unpricedCalls: 3 }],
  },
}

async function mountPane(status: AccountStatus | null = STATUS) {
  const send = vi.fn(async (type: string) =>
    type === 'cli_profiles.account_status' && status ? { ok: true, payload: status } : { ok: false },
  )
  const w = mount(CliAccountsPane, {
    props: { api: fakeApi([...LOGINS, KEY]) as never, backend: { send } as never, workspaceOpen: true },
    global: { plugins: [i18n] },
  })
  await flushPromises()
  return { w, send }
}

const t = (key: string) => i18n.global.t(key)

describe('CliAccountsPane login state on the second line', () => {
  it('asks for the account status when it opens', async () => {
    const { send } = await mountPane()
    expect(send).toHaveBeenCalledWith('cli_profiles.account_status', {})
  })

  it('shows only the expired note in red, without "Signed in" or the in-use dot', async () => {
    const { w } = await mountPane()
    const kind = w.get('[data-account="claude/p-expired"] .acct-row-kind')
    expect(kind.text()).toBe(t('settings.accounts.api-keys.list.login-expired'))
    expect(kind.find('.acct-row-login .expired').exists()).toBe(true)
    expect(kind.find('.acct-row-dot').exists()).toBe(false)
  })

  it('drops the in-use dot of an expired account that new panes use', async () => {
    const api = fakeApi([...LOGINS, KEY])
    api.newPaneProfileId = () => 'p-expired' as never
    const send = vi.fn(async () => ({ ok: true, payload: STATUS }))
    const w = mount(CliAccountsPane, {
      props: { api: api as never, backend: { send } as never, workspaceOpen: true },
      global: { plugins: [i18n] },
    })
    await flushPromises()
    expect(w.get('[data-account="claude/p-expired"]').find('.acct-row-dot').exists()).toBe(false)
    expect(w.get('[data-account="claude/p-expired"] .acct-row-kind').text()).toBe(t('settings.accounts.api-keys.list.login-expired'))
  })

  it('adds the unknown note, not in red', async () => {
    const { w } = await mountPane()
    const note = w.get('[data-account="claude/p-unknown"] .acct-row-login')
    expect(note.text()).toBe(`· ${t('settings.accounts.api-keys.list.login-unknown')}`)
    expect(note.find('.expired').exists()).toBe(false)
  })

  it('leaves a working login, a signed-out one and an API key row as they were', async () => {
    const { w } = await mountPane()
    for (const id of ['__default__', 'p-ok', 'p-out', 'k1']) {
      expect(w.get(`[data-account="claude/${id}"]`).find('.acct-row-login').exists()).toBe(false)
    }
    expect(w.get('[data-account="claude/p-out"] .acct-row-kind').text()).toBe(t('settings.accounts.cli.not-signed-in'))
  })

  it('shows no note when the status cannot be read', async () => {
    const { w } = await mountPane(null)
    expect(w.find('.acct-row-login').exists()).toBe(false)
  })

  it('hands the selected API key its spend estimate', async () => {
    const { w } = await mountPane()
    await w.get('[data-account="claude/k1"]').trigger('click')
    expect(w.get('[data-testid="api-key-spend"]').text()).toContain('US$38.20')
  })
})

describe('ApiKeyDetail spend estimate', () => {
  function mountDetail(spend: { row: ApiKeySpendRow; since: string } | null) {
    return mount(ApiKeyDetail, {
      props: {
        calls: {} as never, row: KEY, agentLabel: 'Claude Code', inUse: false, perPane: true, switching: false, spend,
      },
      global: { plugins: [i18n] },
    })
  }

  it('puts the estimate above the reminder amount, with what it is based on', () => {
    const w = mountDetail({ row: STATUS.apiKeySpend.accounts[0], since: STATUS.apiKeySpend.since })
    const rows = w.findAll('.key-row')
    expect(rows[0].attributes('data-testid')).toBe('api-key-spend')
    expect(rows[1].text()).toContain(t('settings.accounts.api-keys.form.reminder'))
    const spend = rows[0]
    expect(spend.get('.key-row-title').text()).toBe(t('settings.accounts.api-keys.detail.spend-title'))
    expect(spend.get('.key-spend').text()).toBe(`${t('settings.accounts.api-keys.detail.spend-approx')}US$38.20`)
    expect(spend.get('.ak-hint').text()).toContain(
      i18n.global.t('settings.accounts.api-keys.detail.spend-unpriced', { count: 3 }),
    )
  })

  it('reads US$0.00 before any call, and names no unpriced calls', () => {
    const w = mountDetail({ row: { profileId: 'k1', estimatedUsd: null, calls: null, unpricedCalls: null }, since: STATUS.apiKeySpend.since })
    expect(w.get('.key-spend').text()).toContain('US$0.00')
    expect(w.get('[data-testid="api-key-spend"] .ak-hint').text()).toBe(
      i18n.global.t('settings.accounts.api-keys.detail.spend-hint', {
        date: new Date(STATUS.apiKeySpend.since).toLocaleDateString(String(i18n.global.locale.value), { month: 'long', day: 'numeric' }),
      }),
    )
  })

  it('has no spend row without an estimate', () => {
    expect(mountDetail(null).find('[data-testid="api-key-spend"]').exists()).toBe(false)
  })
})

describe('Account status wording, in every language', () => {
  const dir = resolve(__dirname, '../../i18n/locales')
  const locales = readdirSync(dir).filter((name) => name.endsWith('.json'))
    .map((name) => [name, JSON.parse(readFileSync(resolve(dir, name), 'utf8'))] as const)

  it.each(locales)('%s has every new line', (_name, doc) => {
    const keys = doc.settings.accounts['api-keys']
    for (const text of [
      keys.list['login-expired'], keys.list['login-unknown'], keys.detail['spend-title'], keys.detail['spend-approx'],
    ]) expect(typeof text === 'string' && text.length > 0).toBe(true)
    expect(keys.detail['spend-hint']).toContain('{date}')
    expect(keys.detail['spend-unpriced']).toContain('{count}')
  })

  // The amount now does remind: no language may still say it never does.
  it.each(locales)('%s no longer calls the reminder amount a note', (_name, doc) => {
    const keys = doc.settings.accounts['api-keys']
    for (const text of [keys.form.reminder, keys.error['invalid-reminder'], doc.settings.help.cliAgents.s5.apiKeys.p3]) {
      expect(text).not.toMatch(/budget note|Budgetnotiz|nota de presupuesto|note de budget|予算メモ|예산 메모|Заметк|Ghi chú|备注|備註/i)
    }
  })
})
