// @vitest-environment happy-dom
import { readdirSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import { computed, effectScope, ref } from 'vue'
import AddAccountPanel from '../accounts/AddAccountPanel.vue'
import ApiKeyDetail from '../accounts/ApiKeyDetail.vue'
import CliAccountsPane from '../CliAccountsPane.vue'
import { useCliProfiles } from '../../composables/useCliProfiles'
import { createMockBackend } from '../../composables/__tests__/mockBackend'
import { apiKeyAccountCalls, isApiKeyProfile, type ApiKeyProfile } from '../accounts/apiKeyAccount'

const platform = vi.hoisted(() => ({ windows: false }))
vi.mock('../../../../shared/osplat', async (original) => ({
  ...(await original<object>()),
  isWindows: () => platform.windows,
}))

vi.mock('@navide/plugin-ui/foundation', async (original) => ({
  ...(await original<object>()),
  useNotify: () => ({ confirm: async () => true, toast: vi.fn() }),
}))

const FAKE_KEY = 'sk-ant-' + 'api03-' + 'fake7F2A'
const ROW: ApiKeyProfile = {
  id: 'k1',
  agentKey: 'claude',
  name: 'Project',
  createdAt: '2026-11-01',
  authKind: 'api-key',
  last4: '7F2A',
  monthlyReminderUsd: 50,
  autoSwitch: false,
}

type Calls = ReturnType<typeof apiKeyAccountCalls>

function fakeCalls(overrides: Partial<Record<keyof Calls, unknown>> = {}): Calls {
  return {
    testPasted: vi.fn(async () => ({ ok: true, result: 'ok' })),
    testStored: vi.fn(async () => ({ ok: true, result: 'ok' })),
    create: vi.fn(async () => ({ ok: true, profile: ROW })),
    update: vi.fn(async () => ({ ok: true, profile: ROW })),
    replaceSecret: vi.fn(async () => ({ ok: true, profile: ROW })),
    remove: vi.fn(async () => ({ ok: true })),
    storeCheck: vi.fn(async () => ({ ok: true, available: true })),
    ...overrides,
  } as unknown as Calls
}

/** A key test the test answers by hand, to land after what it races. */
function heldTest() {
  let answer: (result: string) => void = () => {}
  const call = vi.fn(() => new Promise((done) => {
    answer = (result) => done({ ok: true, result })
  }))
  return { call, answer: (result: string) => answer(result) }
}

const AGENTS = [
  { agentKey: 'claude', label: 'Claude Code' },
  { agentKey: 'kimi', label: 'Kimi' },
]

beforeEach(() => {
  vi.clearAllMocks()
  platform.windows = false
})

describe('apiKeyAccountCalls', () => {
  it('reads the answer from the envelope payload', async () => {
    const send = vi.fn(async () => ({ ok: true, payload: { ok: false, error_code: 'wrong-vendor' } }))
    const calls = apiKeyAccountCalls({ send } as never)
    expect(await calls.create('claude', 'n', FAKE_KEY, null)).toEqual({ ok: false, error_code: 'wrong-vendor' })
    expect(send).toHaveBeenCalledWith('cli_profiles.api_key_create', {
      agentKey: 'claude', name: 'n', secret: FAKE_KEY, monthlyReminderUsd: null,
    })
  })

  it('sends the provider a key is for only when there is one', async () => {
    const send = vi.fn(async () => ({ ok: true, payload: { ok: true } }))
    const calls = apiKeyAccountCalls({ send } as never)
    await calls.create('opencode', 'n', FAKE_KEY, null, 'anthropic')
    expect(send).toHaveBeenCalledWith('cli_profiles.api_key_create', {
      agentKey: 'opencode', name: 'n', secret: FAKE_KEY, monthlyReminderUsd: null, scope: 'anthropic',
    })
  })

  it('answers instead of throwing when the backend is gone', async () => {
    const calls = apiKeyAccountCalls({ send: vi.fn(async () => { throw new Error('down') }) } as never)
    expect(await calls.remove('k1')).toEqual({ ok: false, error_code: 'internal-error' })
  })
})

describe('isApiKeyProfile', () => {
  it('is false for a login account, which has no authKind', () => {
    expect(isApiKeyProfile({ id: 'a', agentKey: 'claude', name: 'A', createdAt: '' })).toBe(false)
    expect(isApiKeyProfile(null)).toBe(false)
    expect(isApiKeyProfile(ROW)).toBe(true)
  })
})

describe('AddAccountPanel', () => {
  function mountAdd(calls = fakeCalls(), agentKey = 'claude') {
    return mount(AddAccountPanel, {
      props: { calls, agents: AGENTS, agentKey, scopes: [], scope: '' },
      global: { plugins: [i18n] },
    })
  }

  async function openForm(w: ReturnType<typeof mountAdd>): Promise<void> {
    await w.get('[data-way="api-key"]').trigger('click')
  }

  it('says other programs can read the key when the CLI takes it from the environment', async () => {
    const plain = mountAdd()
    await openForm(plain)
    expect(plain.find('[data-testid="api-key-env-disclosure"]').exists()).toBe(false)
    const env = mount(AddAccountPanel, {
      props: { calls: fakeCalls(), agents: AGENTS, agentKey: 'claude', scopes: [], scope: '', keyReadable: true },
      global: { plugins: [i18n] },
    })
    await openForm(env)
    expect(env.get('[data-testid="api-key-env-disclosure"]').text()).toBe(
      i18n.global.t('settings.accounts.api-keys.form.env-disclosure'),
    )
  })

  // 0.2.55 screenshot report ⑤: the form only said so on Save.
  it('warns on opening the form when a key cannot be saved here', async () => {
    const w = mountAdd(fakeCalls({ storeCheck: vi.fn(async () => ({ ok: true, available: false })) }))
    await openForm(w)
    await flushPromises()
    expect(w.get('[data-testid="api-key-store-unavailable"]').text()).toBe(
      i18n.global.t('settings.accounts.api-keys.form.store-unavailable'),
    )
  })

  it('says nothing when a key can be saved, or the check did not answer', async () => {
    for (const answer of [{ ok: true, available: true }, { ok: false, error_code: 'internal-error' }]) {
      const calls = fakeCalls({ storeCheck: vi.fn(async () => answer) })
      const w = mountAdd(calls)
      await openForm(w)
      await flushPromises()
      expect(calls.storeCheck).toHaveBeenCalledTimes(1)
      expect(w.find('[data-testid="api-key-store-unavailable"]').exists()).toBe(false)
    }
  })

  it('hands the sign-in path back to the page', async () => {
    const w = mountAdd()
    await w.findAll('.add-way')[0].trigger('click')
    expect(w.emitted('subscribe')).toEqual([['claude']])
  })

  it('keeps cloud services and custom endpoints visible but off', () => {
    const buttons = mountAdd().findAll('.add-way')
    expect(buttons.map((b) => b.attributes('disabled') !== undefined)).toEqual([false, false, true, true])
  })

  it('says so when a CLI has no API key support', () => {
    expect(mountAdd(fakeCalls(), 'devin').get('[data-way="api-key"]').attributes('disabled')).toBeDefined()
  })

  it.each(['antigravity', 'copilot', 'cursor', 'droid', 'grok', 'kilo', 'kimi', 'muse', 'qwen'])(
    'offers API keys for %s',
    (agentKey) => {
      expect(mountAdd(fakeCalls(), agentKey).get('[data-way="api-key"]').attributes('disabled')).toBeUndefined()
    },
  )

  it.each(['aider', 'opencode', 'mcode', 'pi'])('offers API keys for %s, which name a provider', (agentKey) => {
    expect(mountAdd(fakeCalls(), agentKey).get('[data-way="api-key"]').attributes('disabled')).toBeUndefined()
  })

  function mountKeyScopes(calls: Calls, props: Record<string, unknown> = {}) {
    return mount(AddAccountPanel, {
      props: {
        calls, agents: AGENTS, agentKey: 'aider', scopes: [], scope: '',
        keyScopes: ['openrouter', 'openai', 'anthropic'], ...props,
      },
      global: { plugins: [i18n] },
    })
  }

  it('picks the provider from the list the backend sent, and saves and tests with it', async () => {
    const calls = fakeCalls()
    const w = mountKeyScopes(calls)
    await openForm(w)
    const picker = w.get('#api-key-provider')
    expect(picker.findAll('option').map((o) => o.text())).toEqual(['openrouter', 'openai', 'anthropic'])
    expect((picker.element as HTMLSelectElement).value).toBe('openrouter')
    await picker.setValue('anthropic')
    await w.get('#api-key-name').setValue('Project')
    await w.get('#api-key-secret').setValue(FAKE_KEY)
    await w.get('.ak-secret button').trigger('click')
    await w.get('form').trigger('submit')
    await flushPromises()
    expect(calls.testPasted).toHaveBeenCalledWith('aider', FAKE_KEY, 'anthropic')
    expect(calls.create).toHaveBeenCalledWith('aider', 'Project', FAKE_KEY, null, 'anthropic')
  })

  it('starts the picker on the provider chosen for sign-in, when keys take it', async () => {
    const w = mountKeyScopes(fakeCalls(), { scope: 'anthropic' })
    await openForm(w)
    expect((w.get('#api-key-provider').element as HTMLSelectElement).value).toBe('anthropic')
  })

  it('shows no picker for a CLI that takes keys for one provider, and still names it', async () => {
    const calls = fakeCalls()
    const w = mountKeyScopes(calls, { agentKey: 'qwen', keyScopes: ['coding-plan'] })
    await openForm(w)
    expect(w.find('#api-key-provider').exists()).toBe(false)
    await w.get('#api-key-name').setValue('Project')
    await w.get('#api-key-secret').setValue(FAKE_KEY)
    await w.get('form').trigger('submit')
    await flushPromises()
    expect(calls.create).toHaveBeenCalledWith('qwen', 'Project', FAKE_KEY, null, 'coding-plan')
  })

  it('says a key will not be used while the CLI is set to sign in another way', async () => {
    const w = mount(AddAccountPanel, {
      props: {
        calls: fakeCalls(), agents: [{ agentKey: 'qwen', label: 'Qwen Code' }], agentKey: 'qwen',
        scopes: [], scope: '', keyScopes: ['coding-plan'], keyIgnoredNow: true,
      },
      global: { plugins: [i18n] },
    })
    await openForm(w)
    expect(w.get('[data-testid="api-key-ignored"]').text()).toBe(
      i18n.global.t('settings.accounts.api-keys.form.key-ignored-now', { agent: 'Qwen Code' }),
    )
    expect(w.get('button[type="submit"]').attributes('disabled')).toBeDefined()
    await w.get('#api-key-name').setValue('Project')
    await w.get('#api-key-secret').setValue(FAKE_KEY)
    expect(w.get('button[type="submit"]').attributes('disabled')).toBeUndefined()
  })

  it('says a key will not be used only for the providers already signed in to', async () => {
    const w = mountKeyScopes(fakeCalls(), { keyIgnoredScopes: ['anthropic'] })
    await openForm(w)
    expect(w.find('[data-testid="api-key-ignored"]').exists()).toBe(false)
    await w.get('#api-key-provider').setValue('anthropic')
    expect(w.get('[data-testid="api-key-ignored"]').text()).toBe(
      i18n.global.t('settings.accounts.api-keys.form.key-ignored-scope'),
    )
  })

  it('offers Claude API keys on Windows too', () => {
    platform.windows = true
    const way = mountAdd().get('[data-way="api-key"]')
    expect(way.attributes('disabled')).toBeUndefined()
    expect(way.text()).not.toContain(i18n.global.t('settings.accounts.api-keys.error.unsupported-platform'))
  })

  it('leaves Codex API keys on, on Windows too', () => {
    platform.windows = true
    expect(mountAdd(fakeCalls(), 'codex').get('[data-way="api-key"]').attributes('disabled')).toBeUndefined()
  })

  it('saves and forgets the pasted key', async () => {
    const calls = fakeCalls()
    const w = mountAdd(calls)
    await openForm(w)
    await w.get('#api-key-name').setValue('Project')
    await w.get('#api-key-secret').setValue(FAKE_KEY)
    await w.get('#api-key-reminder').setValue('50')
    await w.get('form').trigger('submit')
    await flushPromises()
    expect(calls.create).toHaveBeenCalledWith('claude', 'Project', FAKE_KEY, 50)
    expect(w.emitted('saved')).toEqual([[ROW]])
    expect((w.get('#api-key-secret').element as HTMLInputElement).value).toBe('')
  })

  it('forgets the pasted key on cancel', async () => {
    const w = mountAdd()
    await openForm(w)
    await w.get('#api-key-secret').setValue(FAKE_KEY)
    await w.findAll('.ak-actions button')[0].trigger('click')
    await openForm(w)
    expect((w.get('#api-key-secret').element as HTMLInputElement).value).toBe('')
  })

  it('blocks saving a key the vendor rejected, until it changes', async () => {
    const calls = fakeCalls({ testPasted: vi.fn(async () => ({ ok: true, result: 'rejected' })) })
    const w = mountAdd(calls)
    await openForm(w)
    await w.get('#api-key-name').setValue('Project')
    await w.get('#api-key-secret').setValue(FAKE_KEY)
    const save = () => w.get('button[type="submit"]').attributes('disabled')
    expect(save()).toBeUndefined()
    await w.get('.ak-secret button').trigger('click')
    await flushPromises()
    expect(save()).toBeDefined()
    await w.get('#api-key-secret').setValue(FAKE_KEY + 'x')
    expect(save()).toBeUndefined()
  })

  it('drops a test answer for a key that has since changed', async () => {
    const held = heldTest()
    const w = mountAdd(fakeCalls({ testPasted: held.call }))
    await openForm(w)
    await w.get('#api-key-name').setValue('Project')
    await w.get('#api-key-secret').setValue(FAKE_KEY)
    await w.get('.ak-secret button').trigger('click')
    await w.get('#api-key-secret').setValue(FAKE_KEY + 'x')
    held.answer('rejected')
    await flushPromises()
    expect(w.find('.ak-result').exists()).toBe(false)
    expect(w.get('button[type="submit"]').attributes('disabled')).toBeUndefined()
    expect(w.get('.ak-secret button').text()).toBe(i18n.global.t('settings.accounts.api-keys.form.test'))
  })

  it.each(['subscription-token', 'unsupported-platform', 'login-policy', 'account-active', 'main-window-only'])('shows the %s error the backend sent', async (code) => {
    const calls = fakeCalls({ create: vi.fn(async () => ({ ok: false, error_code: code })) })
    const w = mountAdd(calls)
    await openForm(w)
    await w.get('#api-key-name').setValue('Project')
    await w.get('#api-key-secret').setValue(FAKE_KEY)
    await w.get('form').trigger('submit')
    await flushPromises()
    expect(w.get('.ak-error').text()).toBe(i18n.global.t(`settings.accounts.api-keys.error.${code}`))
    expect(w.text()).not.toContain(FAKE_KEY)
  })
})

// Settings is where it is read: a refusal there says to try again, not to go to Settings.
const LOCALES = import.meta.glob<{ settings: Record<string, unknown> }>('../../i18n/locales/*.json', { eager: true, import: 'default' })
it.each(Object.entries(LOCALES))('says a refused window can be tried again: %s', (_file, messages) => {
  const accounts = messages.settings.accounts as { 'api-keys': { error: Record<string, string> } }
  const text = accounts['api-keys'].error['main-window-only']!
  expect(text).toMatch(/try again|erneut|inténtalo|réessayez|もう一度|다시|tente novamente|повторите|thử lại|再试|再試/i)
  expect(text).not.toMatch(/settings|einstellung|ajustes|paramètres|設定|설정|configura|настройк|cài đặt|设置/i)
})

describe('ApiKeyDetail', () => {
  function mountDetail(calls = fakeCalls(), props: Record<string, unknown> = {}) {
    return mount(ApiKeyDetail, {
      props: { calls, row: ROW, agentLabel: 'Claude Code', inUse: false, perPane: true, switching: false, ...props },
      global: { plugins: [i18n] },
    })
  }

  it('shows the last four, and no quota figure', () => {
    const text = mountDetail().text()
    expect(text).toContain('7F2A')
    expect(text).not.toContain('%')
  })

  it('makes no promise about agents', () => {
    expect(mountDetail().findAll('.ak-safe li')).toHaveLength(2)
  })

  it('writes the auto-switch opt-in, which starts off', async () => {
    const calls = fakeCalls()
    const w = mountDetail(calls)
    const toggle = w.get('[data-testid="api-key-auto-switch"]')
    expect(toggle.attributes('aria-checked')).toBe('false')
    await toggle.trigger('click')
    expect(calls.update).toHaveBeenCalledWith('k1', { autoSwitch: true })
  })

  it('writes the agent opt-in, which starts off', async () => {
    const calls = fakeCalls()
    const w = mountDetail(calls)
    const toggle = w.get('[data-testid="api-key-allow-agents"]')
    expect(toggle.attributes('aria-checked')).toBe('false')
    await toggle.trigger('click')
    expect(calls.update).toHaveBeenCalledWith('k1', { allowAgents: true })
  })

  it('shows the agent opt-in as on once set', () => {
    const w = mountDetail(fakeCalls(), { row: { ...ROW, allowAgents: true } })
    expect(w.get('[data-testid="api-key-allow-agents"]').attributes('aria-checked')).toBe('true')
  })

  it('asks once, after saving, whether new panes should use the key', async () => {
    const w = mountDetail(fakeCalls(), { offerUse: true })
    expect(w.get('[data-testid="api-key-offer"]').text()).toContain('Project')
    await w.get('[data-testid="api-key-offer-use"]').trigger('click')
    expect(w.emitted('switch')).toHaveLength(1)
    expect(w.emitted('dismiss-offer')).toHaveLength(1)
  })

  it('lets the question be put off without choosing the key', async () => {
    const w = mountDetail(fakeCalls(), { offerUse: true })
    await w.get('[data-testid="api-key-offer-later"]').trigger('click')
    expect(w.emitted('switch')).toBeUndefined()
    expect(w.emitted('dismiss-offer')).toHaveLength(1)
  })

  it('does not ask for a key already in use, or one that switches every pane', () => {
    expect(mountDetail(fakeCalls(), { offerUse: true, inUse: true }).find('[data-testid="api-key-offer"]').exists()).toBe(false)
    const global = mountDetail(fakeCalls(), { offerUse: true, perPane: false, row: { ...ROW, agentKey: 'codex' } })
    expect(global.find('[data-testid="api-key-offer"]').exists()).toBe(false)
  })

  it('tests the stored key by id', async () => {
    const calls = fakeCalls()
    const w = mountDetail(calls)
    await w.get('[data-testid="api-key-test"]').trigger('click')
    await flushPromises()
    expect(calls.testStored).toHaveBeenCalledWith('k1')
    expect(w.get('.ak-result').text()).toBe(i18n.global.t('settings.accounts.api-keys.form.test-ok'))
  })

  it('drops a stored-key test answer once another account is showing', async () => {
    const held = heldTest()
    const w = mountDetail(fakeCalls({ testStored: held.call }))
    await w.get('[data-testid="api-key-test"]').trigger('click')
    await w.setProps({ row: { ...ROW, id: 'k2', name: 'Other', last4: '9B1C' } })
    held.answer('ok')
    await flushPromises()
    expect(w.find('.ak-result').exists()).toBe(false)
    expect(w.get('[data-testid="api-key-test"]').text()).toBe(i18n.global.t('settings.accounts.api-keys.form.test'))
  })

  it('drops a pasted-key test answer for a key that has since changed', async () => {
    const held = heldTest()
    const w = mountDetail(fakeCalls({ testPasted: held.call }))
    await w.get('[data-testid="api-key-replace"]').trigger('click')
    await w.get('#api-key-secret').setValue(FAKE_KEY)
    await w.get('.ak-secret button').trigger('click')
    await w.get('#api-key-secret').setValue(FAKE_KEY + 'x')
    held.answer('rejected')
    await flushPromises()
    expect(w.find('.ak-result').exists()).toBe(false)
    expect(w.get('.ak-btn.primary').attributes('disabled')).toBeUndefined()
  })

  it('drops a stored-key test answer once the key was replaced', async () => {
    const held = heldTest()
    const w = mountDetail(fakeCalls({ testStored: held.call }))
    await w.get('[data-testid="api-key-test"]').trigger('click')
    await w.get('[data-testid="api-key-replace"]').trigger('click')
    await w.get('#api-key-secret').setValue(FAKE_KEY)
    await w.get('.ak-btn.primary').trigger('click')
    await flushPromises()
    held.answer('rejected')
    await flushPromises()
    expect(w.find('.ak-result').exists()).toBe(false)
  })

  it('replaces a key and clears the field', async () => {
    const calls = fakeCalls()
    const w = mountDetail(calls)
    await w.get('[data-testid="api-key-replace"]').trigger('click')
    await w.get('#api-key-secret').setValue(FAKE_KEY)
    await w.get('.ak-btn.primary').trigger('click')
    await flushPromises()
    expect(calls.replaceSecret).toHaveBeenCalledWith('k1', FAKE_KEY)
    expect(w.find('#api-key-secret').exists()).toBe(false)
  })

  it('tells a Claude account it applies to new panes', () => {
    const w = mountDetail()
    expect(w.get('[data-testid="api-key-switch"]').text()).toBe(i18n.global.t('settings.accounts.api-keys.detail.use-for-new-panes'))
    expect(w.text()).toContain(i18n.global.t('settings.accounts.api-keys.detail.switch-hint'))
  })

  it('offers a key that is not chosen per pane the plain switch', () => {
    const w = mountDetail(fakeCalls(), { row: { ...ROW, agentKey: 'codex' }, perPane: false })
    expect(w.get('[data-testid="api-key-switch"]').text()).toBe(i18n.global.t('settings.accounts.cli.set-default'))
    expect(w.text()).not.toContain(i18n.global.t('settings.accounts.api-keys.detail.switch-hint'))
  })

  it('lets a per-pane key in use be stopped; a swapped-in one has nothing to stop', () => {
    expect(mountDetail(fakeCalls(), { inUse: true }).find('[data-testid="api-key-stop-using"]').exists()).toBe(true)
    const codex = mountDetail(fakeCalls(), { inUse: true, row: { ...ROW, agentKey: 'codex' }, perPane: false })
    expect(codex.find('[data-testid="api-key-stop-using"]').exists()).toBe(false)
    expect(codex.find('[data-testid="api-key-switch"]').exists()).toBe(false)
  })
})

describe('CliAccountsPane with an API key account', () => {
  function fakeApi(profiles: unknown[], agentKey = 'claude') {
    const paneDefaults = ref<Record<string, string>>({})
    return {
      apiKeyAgents: ref<Record<string, { perPane: boolean }>>({}),
      error: ref(''),
      supportedAgents: computed(() => [agentKey]),
      paneDefaults,
      profilesForAgent: (agent: string) => (agent === agentKey ? profiles : []),
      orderedSlotIds: (agent: string) => [null, ...(agent === agentKey ? (profiles as { id: string }[]) : []).map((p) => p.id)],
      findProfile: (id: string) => (profiles as { id: string }[]).find((p) => p.id === id),
      defaultProfileId: () => null,
      newPaneProfileId: () => null,
      identityFor: (_agent: string): { email: string | null; signedIn: boolean } => ({ email: 'me@example.com', signedIn: true }),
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

  function mountPane(api: ReturnType<typeof fakeApi>) {
    return mount(CliAccountsPane, {
      props: { api: api as never, backend: { send: vi.fn() } as never, workspaceOpen: true },
      global: { plugins: [i18n] },
    })
  }

  it('lists the account once, as a row of its CLI, with no second list', async () => {
    const w = mountPane(fakeApi([ROW]))
    const row = w.get(`[data-account="claude/${ROW.id}"]`)
    expect(row.text()).toContain('Project')
    expect(row.text()).toContain(i18n.global.t('settings.accounts.api-keys.kind'))
    expect(w.get('[data-account="claude/__default__"]').text()).toContain(i18n.global.t('settings.accounts.api-keys.list.login'))
  })

  it('turns a CLI nobody signed in to into one line, under one heading', () => {
    const api = { ...fakeApi([ROW]), identityFor: (agent: string) => ({ email: agent === 'claude' ? 'me@example.com' : null, signedIn: agent === 'claude' }) }
    api.supportedAgents = computed(() => ['codex', 'claude'])
    const w = mountPane(api)
    expect(w.get('.acct-rows').text()).toMatch(/Claude[\s\S]*Project[\s\S]*Codex/)
    expect(w.get('[data-account="codex/__default__"]').find('.acct-row-kind').exists()).toBe(false)
  })

  it('lists a CLI with no sign-in by its API keys alone, none to reorder', () => {
    const key = { ...ROW, id: 'g1', agentKey: 'goose', name: 'Goose key' }
    const api = { ...fakeApi([key], 'goose'), apiKeyOnlyAgents: ref(['goose']) }
    api.supportedAgents = computed(() => ['claude'])
    const w = mountPane(api)
    const row = w.get('[data-account="goose/g1"]')
    expect(row.text()).toContain('Goose key')
    expect(row.attributes('draggable')).toBeUndefined()
    expect(w.find('[data-account="goose/__default__"]').exists()).toBe(false)
    expect(w.find('[data-scope-for="goose"]').exists()).toBe(false)
    expect(w.find('.cli-unsupported-list [data-agent="goose"]').exists()).toBe(false)
  })

  it('adds a key to a CLI with no sign-in, but offers it no sign-in', async () => {
    const api = {
      ...fakeApi([], 'goose'),
      apiKeyOnlyAgents: ref(['goose']),
      apiKeyAgents: ref({ goose: { perPane: true, scopes: ['anthropic', 'openrouter'] } }),
    }
    api.supportedAgents = computed(() => ['claude'])
    const w = mountPane(api)
    await w.get('.acct-add').trigger('click')
    const panel = w.getComponent(AddAccountPanel)
    await panel.get(`select[aria-label="${i18n.global.t('settings.accounts.api-keys.add.agent-label')}"]`).setValue('goose')
    expect(panel.findAll('.add-way')[0].attributes('disabled')).toBeDefined()
    expect(panel.get('[data-way="api-key"]').attributes('disabled')).toBeUndefined()
    await panel.get('[data-way="api-key"]').trigger('click')
    expect(panel.get('#api-key-provider').findAll('option').map((o) => o.text())).toEqual(['anthropic', 'openrouter'])
  })

  it('keeps every login card mounted while an API key account is open', async () => {
    const w = mountPane(fakeApi([ROW]))
    await w.get(`[data-account="claude/${ROW.id}"]`).trigger('click')
    expect(w.findComponent(ApiKeyDetail).exists()).toBe(true)
    expect(w.findAll('.cli-card').length).toBeGreaterThan(0)
    expect((w.get('section.cli-agent').element as HTMLElement).style.display).toBe('none')
  })

  it('never sends a Claude API key account through set_default', async () => {
    const api = fakeApi([ROW])
    const w = mountPane(api)
    await w.get(`[data-account="claude/${ROW.id}"]`).trigger('click')
    await w.get('[data-testid="api-key-switch"]').trigger('click')
    await flushPromises()
    expect(api.setPaneDefault).toHaveBeenCalledWith('claude', ROW.id)
    expect(api.setDefault).not.toHaveBeenCalled()
  })

  it('chooses a Codex API key account for new panes, leaving the live login alone', async () => {
    const row = { ...ROW, agentKey: 'codex' }
    const api = fakeApi([row], 'codex')
    api.apiKeyAgents.value = { codex: { perPane: true } }
    const w = mountPane(api)
    await w.get(`[data-account="codex/${ROW.id}"]`).trigger('click')
    expect(w.get('[data-testid="api-key-switch"]').text()).toBe(i18n.global.t('settings.accounts.api-keys.detail.use-for-new-panes'))
    await w.get('[data-testid="api-key-switch"]').trigger('click')
    await flushPromises()
    expect(api.setPaneDefault).toHaveBeenCalledWith('codex', ROW.id)
    expect(api.setDefault).not.toHaveBeenCalled()
  })

  it('switches a key the CLI cannot give one pane through set_default', async () => {
    const row = { ...ROW, agentKey: 'codex' }
    const api = fakeApi([row], 'codex')
    const w = mountPane(api)
    await w.get(`[data-account="codex/${ROW.id}"]`).trigger('click')
    await w.get('[data-testid="api-key-switch"]').trigger('click')
    await flushPromises()
    expect(api.setDefault).toHaveBeenCalledWith('codex', ROW.id)
    expect(api.setPaneDefault).not.toHaveBeenCalled()
  })

  it('deletes through api_key_delete, never the generic delete, and says when a pane holds the account', async () => {
    const api = fakeApi([ROW])
    const send = vi.fn(async () => ({ payload: { ok: false, error_code: 'account-in-use' } }))
    const w = mount(CliAccountsPane, {
      props: { api: api as never, backend: { send } as never, workspaceOpen: true },
      global: { plugins: [i18n] },
    })
    await w.get(`[data-account="claude/${ROW.id}"]`).trigger('click')
    await w.get('[data-testid="api-key-delete"]').trigger('click')
    await flushPromises()
    expect(send).toHaveBeenCalledWith('cli_profiles.api_key_delete', { id: ROW.id })
    expect(api.remove).not.toHaveBeenCalled()
    expect(w.get('.ak-error').text()).toBe(i18n.global.t('settings.accounts.api-keys.error.account-in-use'))
  })

  it('offers the key it just saved for new panes, and only that once', async () => {
    const api = fakeApi([ROW])
    const send = vi.fn(async () => ({ payload: { ok: true, profile: ROW } }))
    const w = mount(CliAccountsPane, {
      props: { api: api as never, backend: { send } as never, workspaceOpen: true },
      global: { plugins: [i18n] },
    })
    await w.get('.acct-add').trigger('click')
    w.findComponent(AddAccountPanel).vm.$emit('saved', ROW)
    await flushPromises()
    await w.get('[data-testid="api-key-offer-use"]').trigger('click')
    await flushPromises()
    expect(api.setPaneDefault).toHaveBeenCalledWith('claude', ROW.id)
    expect(w.find('[data-testid="api-key-offer"]').exists()).toBe(false)
  })

  it('clears the pane default when a Claude account stops being used', async () => {
    const api = fakeApi([ROW])
    api.paneDefaults.value = { claude: ROW.id }
    const w = mountPane(api)
    await w.get(`[data-account="claude/${ROW.id}"]`).trigger('click')
    await w.get('[data-testid="api-key-stop-using"]').trigger('click')
    await flushPromises()
    expect(api.setPaneDefault).toHaveBeenCalledWith('claude', null)
  })
})

describe('the key a takeover chose for new panes, once the quota is back', () => {
  it('is no longer said to be used by new panes after the accounts are sent again', async () => {
    const mock = createMockBackend('connected')
    const login = { id: 'a1', agentKey: 'claude', name: 'Work', createdAt: '2026-11-01' }
    const accounts = { profiles: [login, ROW], defaults: { claude: 'a1' } }
    mock.setResponse('cli_profiles.list', { ...accounts, paneDefaults: { claude: ROW.id }, supported_agents: ['claude'] })
    const scope = effectScope()
    const api = scope.run(() => useCliProfiles(mock.backend))!
    await flushPromises()
    const w = mount(CliAccountsPane, {
      props: { api: api as never, backend: mock.backend as never, workspaceOpen: true },
      global: { plugins: [i18n] },
    })
    await w.get(`[data-account="claude/${ROW.id}"]`).trigger('click')
    const inUse = i18n.global.t('settings.accounts.api-keys.detail.in-use')
    expect(w.text()).toContain(inUse)
    expect(w.find('[data-testid="api-key-stop-using"]').exists()).toBe(true)

    mock.emit('cli_profiles.changed', { ...accounts, paneDefaults: {}, reason: 'quota-back' })
    await flushPromises()

    expect(w.text()).not.toContain(inUse)
    expect(w.find('[data-testid="api-key-stop-using"]').exists()).toBe(false)
    expect(w.find('[data-testid="api-key-switch"]').exists()).toBe(true)
    w.unmount()
    scope.stop()
  })
})

describe('API key account wording, in every language', () => {
  const dir = resolve(__dirname, '../../i18n/locales')
  const locales = readdirSync(dir).filter((name) => name.endsWith('.json'))
    .map((name) => [name, JSON.parse(readFileSync(resolve(dir, name), 'utf8'))] as const)

  it('finds the languages', () => {
    expect(locales).toHaveLength(11)
  })

  // The new-pane choices for a key say it is billed by usage, in every language.
  it.each(locales)('%s names the key in the Account choice', (_name, doc) => {
    expect(doc.spawn.account['key-option']).toContain('{name}')
  })

  // Only Claude on macOS uses the Keychain: a Codex key is a file in the
  // account's folder, and Linux has no Keychain at all.
  it.each(locales)('%s does not call every key location a keychain', (_name, doc) => {
    const { error, form } = doc.settings.accounts['api-keys']
    for (const text of [error['store-failed'], error['secret-missing'], form['store-unavailable']]) {
      expect(text).not.toMatch(/keychain|Schlüsselbund|llavero|trousseau|キーチェーン|키체인|chaveiro|связк|钥匙圈|鑰匙圈/i)
    }
  })

  // Global rule 14 (0.2.55 screenshot report ⑦): on-screen text names no tool,
  // no release and nothing still to come.
  it.each(locales)('%s keeps tool names and release plans off the screen', (_name, doc) => {
    expect(doc.settings.accounts.cli['switch-log-hint']).not.toMatch(/cli_|_switch/)
    expect(doc.settings.accounts['api-keys'].add['coming-soon']).toBeUndefined()
    expect(doc.commander.create['machine-remote-next']).not.toMatch(/[（(]/)
  })

  it('shows no coming-soon tag on the add-account choices', () => {
    const w = mount(AddAccountPanel, {
      props: { calls: fakeCalls(), agents: AGENTS, agentKey: 'claude', scopes: [], scope: '' },
      global: { plugins: [i18n] },
    })
    expect(w.findAll('.add-way em')).toHaveLength(0)
  })

  // The bar shows on any pane that hit a limit, a pane on an API key included.
  it.each(locales)('%s names no kind of account on the out-of-quota bar', (_name, doc) => {
    expect(doc.settings.accounts['api-keys'].pane.title).not.toMatch(/subscription|abonnement|suscripción|サブスクリプション|구독|assinatura|подписк|đăng ký|订阅|訂閱/i)
  })

  // The count includes panes that are not busy, such as one with no session,
  // and it can be 1, so the sentence must not need a plural.
  it.each(locales)('%s does not call the panes that stayed busy', (_name, doc) => {
    expect(doc['cli-account']['api-key-takeover-partial']).not.toMatch(/busy|beschäftigt|ocupad|occupés|処理中|작업 중|Занят|đang bận|忙碌/i)
  })
})

describe('Styles only a real window applies', () => {
  const sfc = (path: string) => readFileSync(resolve(__dirname, path), 'utf8')

  // Adding moved to the list, and AddAccountPanel has its own provider picker.
  it('hides the provider picker of the detail head along with its add button', () => {
    expect(sfc('../CliAccountsPane.vue')).toMatch(/\.acct-detail \.cli-scope-select\s*\{\s*display: none;/)
  })

  // The bar sits where the banner sits, and nothing on it works with the backend away.
  it('takes the out-of-quota bar off a pane showing the disconnected banner', () => {
    expect(sfc('../accounts/PaneAccountBar.vue')).toMatch(/:global\(\.pane:has\(\.disconnected-banner\) \.pane-account-bar\)\s*\{\s*display: none;/)
  })
})
