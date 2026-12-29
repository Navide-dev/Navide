// @vitest-environment happy-dom
import { describe, it, expect, vi } from 'vitest'
import {
  createCliAccountSwitchHandler,
  forcedRestartAgentKey,
  paneNeedsAccountRestart,
  runAccountRestartBatch,
  useCliProfiles,
  type CliProfile,
  type SetDefaultResult,
} from '../useCliProfiles'
import { createMockBackend, withScope, flush } from './mockBackend'
import { restoreSpawnPin } from '../../lib/accountFollowPanes'
import { i18n } from '@navide/plugin-ui/foundation'

function profile(id: string, agentKey: string, name: string): CliProfile {
  return { id, agentKey, name, createdAt: '2026-07-01T00:00:00Z' }
}

const SUPPORTED = ['claude', 'codex', 'kimi', 'grok']

describe('useCliProfiles', () => {
  it('loads profiles/defaults/supported agents on connect', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', {
      profiles: [profile('p1', 'claude', 'Work')],
      defaults: { claude: 'p1' },
      supported_agents: SUPPORTED,
    })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    expect(result.profiles.value.map((p) => p.id)).toEqual(['p1'])
    expect(result.defaults.value.claude).toBe('p1')
    expect(result.supportedAgents.value).toEqual(SUPPORTED)
    expect(result.loaded.value).toBe(true)
    scope.stop()
  })

  it('ensureLoaded shares the initial load and does not re-fetch once loaded', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', { profiles: [], defaults: {}, supported_agents: SUPPORTED })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await result.ensureLoaded()
    await flush()
    expect(result.loaded.value).toBe(true)
    await result.ensureLoaded()
    expect(mock.sent.filter((s) => s.type === 'cli_profiles.list')).toHaveLength(1)
    scope.stop()
  })

  it('a failed first load is waited on once: later restores take the main pin without re-sending the list', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    const mock = createMockBackend('connected')
    mock.setRejection('cli_profiles.list', 'request cli_profiles.list timeout')
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    const disclose = vi.fn()
    const gate = { loaded: () => result.loaded.value, load: () => result.ensureLoaded(), disclose }
    const lists = () => mock.sent.filter((s) => s.type === 'cli_profiles.list').length
    for (let i = 0; i < 4; i++) {
      expect(await restoreSpawnPin('old', true, () => false, gate)).toBe('old')
    }
    expect(lists()).toBe(1)
    expect(disclose).toHaveBeenCalledTimes(4)

    // A reconnect starts a new round: the list is asked for again.
    mock.clearRejection('cli_profiles.list')
    mock.setResponse('cli_profiles.list', { profiles: [], defaults: {}, supported_agents: SUPPORTED })
    mock.status.value = 'disconnected'
    vi.advanceTimersByTime(500)
    mock.status.value = 'connected'
    vi.advanceTimersByTime(500)
    await flush()
    expect(lists()).toBe(2)
    expect(result.loaded.value).toBe(true)
    scope.stop()
    vi.useRealTimers()
  })

  it('create sends snake_case payload and adopts the returned lists', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', { profiles: [], defaults: {}, supported_agents: SUPPORTED })
    const created = profile('p2', 'codex', 'Personal')
    mock.setResponse('cli_profiles.create', {
      profile: created,
      profiles: [created],
      defaults: {},
    })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    const out = await result.create('codex', 'Personal')
    expect(out?.id).toBe('p2')
    const call = mock.sent.find((s) => s.type === 'cli_profiles.create')
    expect(call?.payload).toEqual({ agent_key: 'codex', name: 'Personal' })
    expect(result.profiles.value.map((p) => p.id)).toEqual(['p2'])
    scope.stop()
  })

  it('set_default sends profile_id (null for built-in Default) and updates defaults', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', {
      profiles: [profile('p1', 'claude', 'Work')],
      defaults: { claude: 'p1' },
      supported_agents: SUPPORTED,
    })
    mock.setResponse('cli_profiles.set_default', { defaults: { claude: null } })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    const res = await result.setDefault('claude', null)
    expect(res).toEqual({ ok: true, needsLogin: false })
    const call = mock.sent.find((s) => s.type === 'cli_profiles.set_default')
    expect(call?.payload).toEqual({ agent_key: 'claude', profile_id: null })
    expect(result.defaultProfileId('claude')).toBe(null)
    scope.stop()
  })

  it('set_default forwards force: true in the payload', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', { profiles: [], defaults: {}, supported_agents: SUPPORTED })
    mock.setResponse('cli_profiles.set_default', { defaults: { claude: 'p1' } })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    const res = await result.setDefault('claude', 'p1', { force: true })
    expect(res).toEqual({ ok: true, needsLogin: false })
    const call = mock.sent.find((s) => s.type === 'cli_profiles.set_default')
    expect(call?.payload).toEqual({ agent_key: 'claude', profile_id: 'p1', force: true })
    scope.stop()
  })

  it('set_default sends the account prompt\'s switch-back with its live-login fingerprint', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', { profiles: [], defaults: {}, supported_agents: SUPPORTED })
    mock.setResponse('cli_profiles.set_default', { defaults: { claude: 'p1' } })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    await result.setDefault('claude', 'p1', { restoreLive: { liveFingerprint: 'fp-b' } })
    const call = mock.sent.find((s) => s.type === 'cli_profiles.set_default')
    expect(call?.payload).toEqual({
      agent_key: 'claude', profile_id: 'p1', restore_live: true, restore_live_fingerprint: 'fp-b',
    })
    scope.stop()
  })

  it('set_default tells a stale switch-back (LIVE_CHANGED) that nothing was switched', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', { profiles: [], defaults: {}, supported_agents: SUPPORTED })
    mock.setResponse('cli_profiles.set_default', null as unknown as object, {
      ok: false,
      error: { code: 'LIVE_CHANGED', message: 'another claude login is live since this prompt; nothing was switched' },
    })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    const res = await result.setDefault('claude', 'p1', { restoreLive: { liveFingerprint: 'fp-b' } })
    expect(res).toMatchObject({ ok: false, code: 'LIVE_CHANGED' })
    expect(res.ok ? '' : res.message).toContain('nothing was switched')
    scope.stop()
  })

  it('set_default maps PANES_RUNNING to code + count without setting the banner error', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', { profiles: [], defaults: {}, supported_agents: SUPPORTED })
    mock.setResponse('cli_profiles.set_default', null as unknown as object, {
      ok: false,
      error: { code: 'PANES_RUNNING', message: 'panes running', details: { count: 2 } },
    })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    const res = await result.setDefault('claude', 'p1')
    expect(res.ok).toBe(false)
    if (!res.ok) {
      expect(res.code).toBe('PANES_RUNNING')
      expect(res.count).toBe(2)
      expect(res.message).toBeTruthy()
    }
    // The confirm flow (or an alert) handles it — never the pane banner.
    expect(result.error.value).toBe('')
    scope.stop()
  })

  it('set_default maps SWITCH_RATE_LIMITED to a message without setting the banner error', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', { profiles: [], defaults: {}, supported_agents: SUPPORTED })
    mock.setResponse('cli_profiles.set_default', null as unknown as object, {
      ok: false,
      error: { code: 'SWITCH_RATE_LIMITED', message: 'too many', details: { retryAfter: 42.3 } },
    })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    const res = await result.setDefault('claude', 'p1')
    expect(res.ok).toBe(false)
    if (!res.ok) {
      expect(res.code).toBe('SWITCH_RATE_LIMITED')
      // Rounded up: telling the user to wait 42s when 42.3s remain would
      // send them back one retry too early.
      expect(res.message).toContain('43')
    }
    // The limit clears by itself — nothing for a banner to report.
    expect(result.error.value).toBe('')
    scope.stop()
  })

  it('set_default maps LOGIN_IN_PROGRESS to the string delete() already localizes', async () => {
    // Every sibling refusal on this path is localized; this one used to fall
    // through to the backend's untranslated English. Since 599d79bc the pane
    // toasts whatever message it gets, so the raw string would surface as-is.
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', { profiles: [], defaults: {}, supported_agents: SUPPORTED })
    mock.setResponse('cli_profiles.set_default', null as unknown as object, {
      ok: false,
      error: {
        code: 'LOGIN_IN_PROGRESS',
        message: 'a claude sign-in for this account is still running; finish or close its pane first',
      },
    })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    const res = await result.setDefault('claude', 'p1')
    expect(res.ok).toBe(false)
    if (!res.ok) {
      expect(res.code).toBe('LOGIN_IN_PROGRESS')
      expect(res.message).toBeTruthy()
      expect(res.message).not.toContain('finish or close its pane first')
      expect(result.error.value).toBe(res.message)
    }
    scope.stop()
  })

  it('set_default maps PROFILE_SWAP_FAILED to a localized error', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', { profiles: [], defaults: {}, supported_agents: SUPPORTED })
    mock.setResponse('cli_profiles.set_default', null as unknown as object, {
      ok: false,
      error: { code: 'PROFILE_SWAP_FAILED', message: 'swap failed, rolled back' },
    })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    const res = await result.setDefault('claude', 'p1')
    expect(res.ok).toBe(false)
    if (!res.ok) {
      expect(res.code).toBe('PROFILE_SWAP_FAILED')
      expect(res.message).toBeTruthy()
      expect(result.error.value).toBe(res.message)
    }
    scope.stop()
  })

  it('create forwards the provider scope the caller picked, never one of its own', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', {
      profiles: [], defaults: {}, supported_agents: [...SUPPORTED, 'opencode'],
      account_capabilities: {
        opencode: { agentKey: 'opencode', supported: true, authScope: 'opencode', method: 'restart', evidence: 'source', platforms: ['darwin'], scopes: ['anthropic', 'openai'], resume: 'native', todo: '' },
      },
    })
    const created = { ...profile('p9', 'opencode', 'Account 2'), scope: 'openai' }
    mock.setResponse('cli_profiles.create', { profile: created, profiles: [created], defaults: {} })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    expect(result.scopesFor('opencode')).toEqual(['anthropic', 'openai'])
    expect(result.scopesFor('claude')).toEqual([])
    expect(result.capabilityFor('opencode')?.platforms).toEqual(['darwin'])
    await result.create('opencode', 'Account 2', 'openai')
    expect(mock.sent.find((s) => s.type === 'cli_profiles.create')?.payload).toEqual({ agent_key: 'opencode', name: 'Account 2', scope: 'openai' })
    mock.sent.length = 0
    await result.create('codex', 'Personal', null)
    expect(mock.sent.find((s) => s.type === 'cli_profiles.create')?.payload).toEqual({ agent_key: 'codex', name: 'Personal' })
    scope.stop()
  })

  it.each([
    ['UNKNOWN_SCOPE', {}, 'cli-account.preflight-unknown-scope'],
    ['SHADOWED_BY_ENV', { shadowedBy: ['ANTHROPIC_API_KEY'] }, 'cli-account.preflight-shadowed-by-env'],
    ['PLATFORM_UNSUPPORTED', {}, 'cli-account.preflight-platform-unsupported'],
    ['UNSUPPORTED', {}, 'cli-account.preflight-unsupported'],
    ['IDENTITY_UNKNOWN', {}, 'cli-account.preflight-identity-unknown'],
    ['UNRECONCILED_STATE', { transactionId: 'tx' }, 'cli-account.preflight-unreconciled'],
    ['CREDENTIAL_SOURCE_UNKNOWN', { reason: 'uncertain_env' }, 'cli-account.preflight-credential-source-unknown'],
  ])('set_default turns a %s preflight refusal into a sentence, never the raw code', async (code, details, key) => {
    const { i18n } = await import('@navide/plugin-ui/foundation')
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', { profiles: [], defaults: {}, supported_agents: SUPPORTED })
    mock.setResponse('cli_profiles.set_default', null as unknown as object, {
      ok: false, error: { code, message: code, details },
    })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    const res = await result.setDefault('claude', 'p1')
    expect(res.ok).toBe(false)
    if (!res.ok) {
      expect(res.code).toBe(code)
      const expected = i18n.global.t(key, { agent: 'Claude Code (Anthropic)', vars: 'ANTHROPIC_API_KEY' })
      expect(res.message).toBe(expected)
      expect(res.message).not.toContain(code)
      expect(res.message).not.toContain('cli-account.')
      expect(result.error.value).toBe(expected)
    }
    scope.stop()
  })

  it('set_default: LOGIN_IN_PROGRESS with a state, LIVE_DRIFT and adoptedLiveLogin are surfaced as sentences / flags', async () => {
    const { i18n } = await import('@navide/plugin-ui/foundation')
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', { profiles: [], defaults: {}, supported_agents: SUPPORTED })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    mock.setResponse('cli_profiles.set_default', null as unknown as object, {
      ok: false, error: { code: 'LOGIN_IN_PROGRESS', message: 'LOGIN_IN_PROGRESS', details: { agentKey: 'kilo', profileId: null, state: 'running' } },
    })
    let res = await result.setDefault('kilo', 'p1')
    expect(res.ok).toBe(false)
    if (!res.ok) {
      expect(res.message).toBe(i18n.global.t('cli-account.login-in-progress', { agent: 'Kilo Code CLI', state: 'running' }))
      expect(res.message).not.toContain('LOGIN_IN_PROGRESS')
    }

    mock.setResponse('cli_profiles.set_default', null as unknown as object, {
      ok: false, error: { code: 'LIVE_DRIFT', message: 'LIVE_DRIFT', details: { currentSlotId: '__default__', targetSlotId: 'p1' } },
    })
    res = await result.setDefault('kilo', 'p1')
    expect(res.ok).toBe(false)
    if (!res.ok) expect(res.message).toBe(i18n.global.t('cli-account.live-drift', { agent: 'Kilo Code CLI' }))

    mock.setResponse('cli_profiles.set_default', { defaults: { kilo: 'p1' }, adoptedLiveLogin: true })
    res = await result.setDefault('kilo', 'p1')
    expect(res).toEqual({ ok: true, needsLogin: false, needsLoginReason: undefined, adoptedLiveLogin: true })
    scope.stop()
  })

  it('a Copilot plaintext token store is named as such, whatever the error code', async () => {
    const { i18n } = await import('@navide/plugin-ui/foundation')
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', { profiles: [], defaults: {}, supported_agents: [...SUPPORTED, 'copilot'] })
    mock.setResponse('cli_profiles.set_default', null as unknown as object, {
      ok: false, error: { code: 'PROFILE_SWAP_FAILED', message: 'CredentialVaultError: copilot storeTokenPlaintext is enabled; refusing to touch the token file' },
    })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()
    const res = await result.setDefault('copilot', 'p1')
    expect(res.ok).toBe(false)
    if (!res.ok) expect(res.message).toBe(i18n.global.t('cli-account.plaintext-token-store'))
    scope.stop()
  })

  it('loginIsGlobal reads the backend capability and is false when unknown', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', {
      profiles: [], defaults: {}, supported_agents: [...SUPPORTED, 'kilo'],
      account_capabilities: {
        kilo: { agentKey: 'kilo', supported: true, authScope: 'kilo', method: 'restart', evidence: 'source', platforms: [], scopes: [], resume: 'native', todo: '', loginIsolation: 'global' },
        claude: { agentKey: 'claude', supported: true, authScope: 'claude', method: 'hot', evidence: 'source', platforms: [], scopes: [], resume: 'native', todo: '', loginIsolation: 'isolated' },
      },
    })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()
    expect(result.loginIsGlobal('kilo')).toBe(true)
    expect(result.loginIsGlobal('claude')).toBe(false)
    expect(result.loginIsGlobal('codex')).toBe(false)
    scope.stop()
  })

  it('syncs cache from a cli_profiles.changed broadcast', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', { profiles: [], defaults: {}, supported_agents: SUPPORTED })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    mock.emit('cli_profiles.changed', {
      profiles: [profile('p9', 'kimi', 'Alt')],
      defaults: { kimi: 'p9' },
      reason: 'create',
    })
    expect(result.profilesForAgent('kimi').map((p) => p.id)).toEqual(['p9'])
    expect(result.defaultProfileId('kimi')).toBe('p9')
    scope.stop()
  })

  it('loads the Default slots\' aliases and keeps them in sync with the broadcast', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', {
      profiles: [],
      defaults: {},
      defaultNames: { claude: 'Main' },
      supported_agents: SUPPORTED,
    })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    expect(result.defaultNames.value).toEqual({ claude: 'Main' })
    expect(result.aliasFor('claude', null)).toBe('Main')
    expect(result.aliasFor('claude', '__default__')).toBe('Main')
    expect(result.aliasFor('codex', null)).toBeUndefined()

    // Clearing the last alias broadcasts an empty map — it must not be
    // mistaken for "no news" and leave the removed name on screen.
    mock.emit('cli_profiles.changed', { defaultNames: {}, reason: 'rename' })
    expect(result.defaultNames.value).toEqual({})
    expect(result.aliasFor('claude', null)).toBeUndefined()
    scope.stop()
  })

  it('aliasFor tells a user-given name from the generated one', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', {
      profiles: [
        { ...profile('p1', 'claude', 'Work'), nameIsCustom: true },
        profile('p2', 'claude', 'Account 3'),
      ],
      defaults: {},
      supported_agents: SUPPORTED,
    })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    expect(result.aliasFor('claude', 'p1')).toBe('Work')
    // "Account 3" is a placeholder the app minted, not a name the user chose.
    expect(result.aliasFor('claude', 'p2')).toBeUndefined()
    expect(result.aliasFor('claude', 'gone')).toBeUndefined()
    scope.stop()
  })

  it('rename carries the agent key for the built-in Default and adopts the returned aliases', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', { profiles: [], defaults: {}, supported_agents: SUPPORTED })
    mock.setResponse('cli_profiles.rename', {
      profile: null,
      profiles: [],
      defaults: {},
      defaultNames: { claude: 'Main' },
    })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    // The Default has no profile record, so the backend cannot tell whose
    // Default it is without the agent key.
    await result.rename('__default__', 'Main', 'claude')
    const call = mock.sent.find((s) => s.type === 'cli_profiles.rename')
    expect(call?.payload).toEqual({ id: '__default__', name: 'Main', agentKey: 'claude' })
    expect(result.defaultNames.value).toEqual({ claude: 'Main' })
    scope.stop()
  })

  it('a successful rename clears an earlier error, so a null Default reply reads as success', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', { profiles: [], defaults: {}, supported_agents: SUPPORTED })
    mock.setResponse('cli_profiles.rename', null as unknown as object, {
      ok: false,
      error: { code: 'BAD_REQUEST', message: 'too long' },
    })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    expect(await result.rename('__default__', 'x', 'claude')).toBeNull()
    expect(result.error.value).toBe('too long')

    mock.setResponse('cli_profiles.rename', {
      profile: null,
      profiles: [],
      defaults: {},
      defaultNames: { claude: 'Main' },
    })
    expect(await result.rename('__default__', 'Main', 'claude')).toBeNull()
    expect(result.error.value).toBe('')
    scope.stop()
  })

  it('renaming a profile slot sends no agent key when none is given', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', { profiles: [], defaults: {}, supported_agents: SUPPORTED })
    const renamed = { ...profile('p1', 'claude', 'Work'), nameIsCustom: true }
    mock.setResponse('cli_profiles.rename', { profile: renamed, profiles: [renamed], defaults: {} })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    const out = await result.rename('p1', 'Work')
    expect(out?.nameIsCustom).toBe(true)
    expect(mock.sent.find((s) => s.type === 'cli_profiles.rename')?.payload).toEqual({
      id: 'p1',
      name: 'Work',
    })
    expect(result.aliasFor('claude', 'p1')).toBe('Work')
    scope.stop()
  })

  it('clearing a profile alias adopts the row the backend regenerates', async () => {
    const mock = createMockBackend('connected')
    const named = { ...profile('p1', 'claude', 'Work'), nameIsCustom: true }
    mock.setResponse('cli_profiles.list', {
      profiles: [named],
      defaults: {},
      supported_agents: SUPPORTED,
    })
    // What the backend does with an empty name: the custom flag goes and the
    // generated "Account N" comes back (max + 1 over the existing ones).
    const cleared = profile('p1', 'claude', 'Account 2')
    mock.setResponse('cli_profiles.rename', { profile: cleared, profiles: [cleared], defaults: {} })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()
    expect(result.aliasFor('claude', 'p1')).toBe('Work')

    await result.rename('p1', '', 'claude')
    expect(mock.sent.find((s) => s.type === 'cli_profiles.rename')?.payload).toEqual({
      id: 'p1',
      name: '',
      agentKey: 'claude',
    })
    expect(result.aliasFor('claude', 'p1')).toBeUndefined()
    expect(result.findProfile('p1')?.name).toBe('Account 2')

    // Another window clearing it reaches here as a broadcast, not a reply.
    mock.emit('cli_profiles.changed', { profiles: [named], reason: 'rename' })
    expect(result.aliasFor('claude', 'p1')).toBe('Work')
    mock.emit('cli_profiles.changed', { profiles: [cleared], reason: 'rename' })
    expect(result.aliasFor('claude', 'p1')).toBeUndefined()
    scope.stop()
  })

  it('surfaces the error message when a mutation fails', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', { profiles: [], defaults: {}, supported_agents: SUPPORTED })
    mock.setResponse('cli_profiles.create', null as unknown as object, {
      ok: false,
      error: { code: 'BAD_REQUEST', message: 'name taken' },
    })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    const out = await result.create('claude', 'dup')
    expect(out).toBe(null)
    expect(result.error.value).toBe('name taken')
    scope.stop()
  })

  it('hasProfiles / profilesForAgent partition by agent', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', {
      profiles: [profile('a', 'claude', 'One'), profile('b', 'codex', 'Two')],
      defaults: {},
      supported_agents: SUPPORTED,
    })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    expect(result.hasProfiles('claude')).toBe(true)
    expect(result.hasProfiles('grok')).toBe(false)
    expect(result.profilesForAgent('codex').map((p) => p.id)).toEqual(['b'])
    scope.stop()
  })

  it('orderedSlotIds follows the stored order, unranked accounts after it in creation order', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', {
      profiles: [profile('a', 'claude', 'One'), profile('b', 'claude', 'Two'), profile('c', 'claude', 'Three')],
      defaults: {},
      slotOrder: { claude: ['c', '__default__'] },
      supported_agents: SUPPORTED,
    })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    expect(result.orderedSlotIds('claude')).toEqual(['c', null, 'a', 'b'])
    // No order = the old layout: Default first, then creation order.
    expect(result.orderedSlotIds('codex')).toEqual([null])
    mock.emit('cli_profiles.changed', { slotOrder: {}, reason: 'reorder' })
    expect(result.orderedSlotIds('claude')).toEqual([null, 'a', 'b', 'c'])
    scope.stop()
  })

  it('setSlotOrder sends the Default as __default__ and adopts the returned order', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', {
      profiles: [profile('a', 'claude', 'One')], defaults: {}, supported_agents: SUPPORTED,
    })
    mock.setResponse('cli_profiles.reorder', { slotOrder: { claude: ['a', '__default__'] } })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    expect(await result.setSlotOrder('claude', ['a', null])).toEqual({ ok: true })
    expect(mock.sent.find((s) => s.type === 'cli_profiles.reorder')?.payload).toEqual({
      agent_key: 'claude', slot_ids: ['a', '__default__'],
    })
    expect(result.orderedSlotIds('claude')).toEqual(['a', null])
    scope.stop()
  })

  it('loads duplicate account groups on connect and exposes them via duplicateFor', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', {
      profiles: [profile('p1', 'claude', 'Account 3'), profile('p2', 'claude', 'Account 5')],
      defaults: {},
      supported_agents: SUPPORTED,
      duplicates: {
        claude: {
          p1: { email: 'same@example.com', slotIds: ['p1', 'p2'] },
          p2: { email: 'same@example.com', slotIds: ['p1', 'p2'] },
        },
      },
    })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    expect(result.duplicateFor('claude', 'p1')).toEqual({
      email: 'same@example.com',
      slotIds: ['p1', 'p2'],
    })
    expect(result.duplicateFor('claude', null)).toBeNull()
    expect(result.duplicateFor('codex', 'p1')).toBeNull()
    scope.stop()
  })

  it('syncs the duplicate cache from a cli_profiles.changed broadcast, clears included', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', { profiles: [], defaults: {}, supported_agents: SUPPORTED })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()
    expect(result.duplicateFor('claude', '__default__')).toBeNull()

    mock.emit('cli_profiles.changed', {
      duplicates: {
        claude: { __default__: { email: 'dup@example.com', slotIds: ['__default__', 'p1'] } },
      },
      reason: 'poll',
    })
    expect(result.duplicateFor('claude', null)).toEqual({
      email: 'dup@example.com',
      slotIds: ['__default__', 'p1'],
    })

    // The spare row was deleted: an empty map must clear the warning.
    mock.emit('cli_profiles.changed', { duplicates: {}, reason: 'delete' })
    expect(result.duplicateFor('claude', null)).toBeNull()
    scope.stop()
  })
})

describe('createCliAccountSwitchHandler', () => {
  type SetDefaultFn = (
    agentKey: string,
    profileId: string | null,
    opts?: { force?: boolean; restoreLive?: { liveFingerprint: string } },
  ) => Promise<SetDefaultResult>

  function makeCaps(confirmResult = true) {
    return {
      confirm: vi.fn(async () => confirmResult),
      agentLabel: (agentKey: string) => agentKey,
      startLogin: vi.fn(),
    }
  }

  it('passes a clean switch straight through (no confirm)', async () => {
    const setDefault = vi.fn<SetDefaultFn>().mockResolvedValue({ ok: true })
    const caps = makeCaps()
    const handler = createCliAccountSwitchHandler({ setDefault }, caps)

    const res = await handler('claude', 'p1')
    expect(res).toEqual({ ok: true })
    expect(setDefault).toHaveBeenCalledTimes(1)
    expect(setDefault).toHaveBeenCalledWith('claude', 'p1')
    expect(caps.confirm).not.toHaveBeenCalled()
  })

  it('carries the account prompt\'s restoreLive through the first send and the forced resend', async () => {
    const setDefault = vi.fn<SetDefaultFn>()
      .mockResolvedValueOnce({ ok: false, code: 'PANES_RUNNING', count: 1, message: 'busy' })
      .mockResolvedValueOnce({ ok: true })
    const handler = createCliAccountSwitchHandler({ setDefault }, makeCaps())

    const restoreLive = { liveFingerprint: 'fp-b' }
    expect(await handler('claude', 'p1', { restoreLive })).toEqual({ ok: true })
    expect(setDefault.mock.calls).toEqual([
      ['claude', 'p1', { restoreLive }],
      ['claude', 'p1', { force: true, restoreLive }],
    ])
  })

  it('starts a sign-in when the switched-to account has no usable credentials', async () => {
    const setDefault = vi.fn<SetDefaultFn>().mockResolvedValue({
      ok: true,
      needsLogin: true,
      needsLoginReason: 'signed-out',
    })
    const caps = makeCaps()
    const handler = createCliAccountSwitchHandler({ setDefault }, caps)

    const res = await handler('claude', 'p1')
    expect(res).toEqual({ ok: true, needsLogin: true, needsLoginReason: 'signed-out' })
    expect(caps.startLogin).toHaveBeenCalledWith('claude', 'signed-out')
  })

  it('passes the expired reason through so the toast can tell it apart', async () => {
    const setDefault = vi.fn<SetDefaultFn>().mockResolvedValue({
      ok: true,
      needsLogin: true,
      needsLoginReason: 'expired',
    })
    const caps = makeCaps()
    const handler = createCliAccountSwitchHandler({ setDefault }, caps)

    await handler('claude', 'p1')
    expect(caps.startLogin).toHaveBeenCalledWith('claude', 'expired')
  })

  it('starts a sign-in for a backend that sends no reason at all', async () => {
    const setDefault = vi.fn<SetDefaultFn>().mockResolvedValue({ ok: true, needsLogin: true })
    const caps = makeCaps()
    const handler = createCliAccountSwitchHandler({ setDefault }, caps)

    await handler('claude', 'p1')
    expect(caps.startLogin).toHaveBeenCalledWith('claude', undefined)
  })

  it('starts a sign-in after a FORCED switch onto a signed-out account', async () => {
    const setDefault = vi
      .fn<SetDefaultFn>()
      .mockResolvedValueOnce({ ok: false, code: 'PANES_RUNNING', count: 1, message: 'in use' })
      .mockResolvedValueOnce({ ok: true, needsLogin: true, needsLoginReason: 'signed-out' })
    const caps = makeCaps()
    const handler = createCliAccountSwitchHandler({ setDefault }, caps)

    await handler('claude', 'p1')
    expect(caps.startLogin).toHaveBeenCalledWith('claude', 'signed-out')
  })

  it('leaves a usable account alone (no sign-in)', async () => {
    const setDefault = vi.fn<SetDefaultFn>().mockResolvedValue({ ok: true, needsLogin: false })
    const caps = makeCaps()
    const handler = createCliAccountSwitchHandler({ setDefault }, caps)

    await handler('claude', 'p1')
    expect(caps.startLogin).not.toHaveBeenCalled()
  })

  it('PANES_RUNNING: forces the switch without asking — working panes wait for their turn to end (broadcast-driven)', async () => {
    const setDefault = vi
      .fn<SetDefaultFn>()
      .mockResolvedValueOnce({ ok: false, code: 'PANES_RUNNING', count: 2, message: 'in use' })
      .mockResolvedValueOnce({ ok: true })
    const caps = makeCaps()
    const handler = createCliAccountSwitchHandler({ setDefault }, caps)

    const res = await handler('claude', 'p1')
    expect(res).toEqual({ ok: true })
    expect(setDefault).toHaveBeenCalledTimes(2)
    expect(setDefault).toHaveBeenNthCalledWith(1, 'claude', 'p1')
    expect(setDefault).toHaveBeenNthCalledWith(2, 'claude', 'p1', { force: true })
    // 12-11: nothing is cut off any more (restartAgentPanes queues a working
    // pane until its turn ends), so there is nothing to ask the user about.
    expect(caps.confirm).not.toHaveBeenCalled()
  })

  it('a failing forced switch surfaces the forced failure', async () => {
    const setDefault = vi
      .fn<SetDefaultFn>()
      .mockResolvedValueOnce({ ok: false, code: 'PANES_RUNNING', count: 1, message: 'in use' })
      .mockResolvedValueOnce({ ok: false, code: 'PROFILE_SWAP_FAILED', message: 'swap failed' })
    const caps = makeCaps()
    const handler = createCliAccountSwitchHandler({ setDefault }, caps)

    const res = await handler('claude', 'p1')
    expect(res).toEqual({ ok: false, code: 'PROFILE_SWAP_FAILED', message: 'swap failed' })
  })

  it('non-PANES_RUNNING failures pass through without a confirm', async () => {
    const setDefault = vi
      .fn<SetDefaultFn>()
      .mockResolvedValue({ ok: false, code: 'PROFILE_SWAP_FAILED', message: 'swap failed' })
    const caps = makeCaps()
    const handler = createCliAccountSwitchHandler({ setDefault }, caps)

    const res = await handler('claude', 'p1')
    expect(res).toEqual({ ok: false, code: 'PROFILE_SWAP_FAILED', message: 'swap failed' })
    expect(caps.confirm).not.toHaveBeenCalled()
  })
})

describe('createCliAccountSwitchHandler — unverifiable live drift', () => {
  const DRIFT: SetDefaultResult = { ok: false, code: 'LIVE_DRIFT', message: 'drift', liveDrift: { verified: false, currentSlotId: '__default__', epoch: 4, liveFingerprint: 'fp-1' } }
  function driftApi(sequence: SetDefaultResult[]) {
    const setDefault = vi.fn(async () => sequence.shift() ?? ({ ok: true } as SetDefaultResult))
    return { setDefault }
  }
  const caps = () => ({
    confirm: vi.fn(async () => true),
    agentLabel: (k: string) => k,
    accountLabel: (_k: string, id: string | null) => (id ?? 'Default'),
    startLogin: vi.fn(),
  })

  it('asks the user (naming the account the BACKEND reported current) and resends with that slot + epoch as the expected state', async () => {
    const api = driftApi([DRIFT, { ok: true }])
    const c = caps()
    const res = await createCliAccountSwitchHandler(api, c)('kilo', 'p1')
    expect(res).toEqual({ ok: true })
    expect(c.confirm).toHaveBeenCalledTimes(1)
    const [body, opts] = c.confirm.mock.calls[0] as unknown as [string, { confirmText: string }]
    expect(body).toContain('no identity')
    expect(body).toContain('Default')
    expect(body).toContain('p1')
    expect(opts.confirmText).toContain('Default')
    expect(api.setDefault).toHaveBeenNthCalledWith(1, 'kilo', 'p1')
    expect(api.setDefault).toHaveBeenNthCalledWith(2, 'kilo', 'p1', {
      assumeLiveIsCurrent: { expectedCurrentSlotId: '__default__', expectedEpoch: 4, liveFingerprint: 'fp-1' },
    })
  })

  it('a decline resends nothing and returns the refusal', async () => {
    const api = driftApi([DRIFT])
    const c = caps()
    c.confirm.mockResolvedValueOnce(false)
    const res = await createCliAccountSwitchHandler(api, c)('kilo', 'p1')
    expect(res).toMatchObject({ ok: false, code: 'LIVE_DRIFT' })
    expect(api.setDefault).toHaveBeenCalledTimes(1)
  })

  it('a verified drift is returned as-is: no confirm, no assumption', async () => {
    const api = driftApi([{ ...DRIFT, liveDrift: { verified: true, currentSlotId: '__default__', epoch: 4, liveFingerprint: 'fp-1' } } as SetDefaultResult])
    const c = caps()
    const res = await createCliAccountSwitchHandler(api, c)('kilo', 'p1')
    expect(res).toMatchObject({ ok: false, code: 'LIVE_DRIFT' })
    expect(c.confirm).not.toHaveBeenCalled()
    expect(api.setDefault).toHaveBeenCalledTimes(1)
  })

  it('a refusal missing the current slot, the epoch or the fingerprint gets no assumption: refusal shown, nothing resent', async () => {
    for (const drift of [
      { verified: false, currentSlotId: null, epoch: 4, liveFingerprint: 'fp-1' },
      { verified: false, currentSlotId: '__default__', epoch: null, liveFingerprint: 'fp-1' },
      { verified: false, currentSlotId: '__default__', epoch: 4, liveFingerprint: null },
    ]) {
      const api = driftApi([{ ok: false, code: 'LIVE_DRIFT', message: 'drift', liveDrift: drift } as SetDefaultResult])
      const c = caps()
      const res = await createCliAccountSwitchHandler(api, c)('kilo', 'p1')
      expect(res).toMatchObject({ ok: false, code: 'LIVE_DRIFT' })
      expect(c.confirm).not.toHaveBeenCalled()
      expect(api.setDefault).toHaveBeenCalledTimes(1)
    }
  })

  it('a stale refusal on the resend (the account or its epoch moved while the dialog was open, A→C→A included) is returned, never forced or re-asked', async () => {
    const api = driftApi([DRIFT, { ok: false, code: 'STALE_EPOCH', message: 'epoch moved' }])
    const c = caps()
    const res = await createCliAccountSwitchHandler(api, c)('kilo', 'p1')
    expect(res).toMatchObject({ ok: false, code: 'STALE_EPOCH' })
    expect(api.setDefault).toHaveBeenCalledTimes(2)
    expect(api.setDefault).not.toHaveBeenCalledWith('kilo', 'p1', expect.objectContaining({ force: true }))
    expect(c.confirm).toHaveBeenCalledTimes(1)
  })
})

describe('setDefault — LIVE_DRIFT payload', () => {
  it('carries verified and sends assume_live_is_current only when asked', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', { profiles: [], defaults: {}, supported_agents: [...SUPPORTED, 'kilo'] })
    mock.setResponse('cli_profiles.set_default', null as unknown as object, {
      ok: false, error: { code: 'LIVE_DRIFT', message: 'LIVE_DRIFT', details: { currentSlotId: '__default__', targetSlotId: 'p1', verified: false, liveIdentity: { email: null, signedIn: true } } },
    })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()
    const res = await result.setDefault('kilo', 'p1')
    expect(res).toMatchObject({ ok: false, code: 'LIVE_DRIFT', liveDrift: { verified: false, currentSlotId: '__default__', epoch: null, liveFingerprint: null } })
    expect(mock.sent.find((s) => s.type === 'cli_profiles.set_default')?.payload).toEqual({ agent_key: 'kilo', profile_id: 'p1' })
    mock.sent.length = 0
    await result.setDefault('kilo', 'p1', { assumeLiveIsCurrent: { expectedCurrentSlotId: '__default__', expectedEpoch: 4, liveFingerprint: 'fp-1' } })
    expect(mock.sent.find((s) => s.type === 'cli_profiles.set_default')?.payload).toEqual({
      agent_key: 'kilo', profile_id: 'p1', assume_live_is_current: true, expected_current_slot_id: '__default__', expected_epoch: 4, live_fingerprint: 'fp-1',
    })
    // The backend's epoch and fingerprint are carried back verbatim when it
    // reports them.
    mock.setResponse('cli_profiles.set_default', null as unknown as object, {
      ok: false, error: { code: 'LIVE_DRIFT', message: 'LIVE_DRIFT', details: { currentSlotId: 'p2', targetSlotId: 'p1', verified: false, epoch: 9, liveFingerprint: 'fp-9' } },
    })
    expect(await result.setDefault('kilo', 'p1')).toMatchObject({ liveDrift: { verified: false, currentSlotId: 'p2', epoch: 9, liveFingerprint: 'fp-9' } })
    scope.stop()
  })
})

describe('forcedRestartAgentKey', () => {
  it('returns the agent key for a forced set_default broadcast', () => {
    expect(
      forcedRestartAgentKey({ reason: 'set_default', forced: true, agent_key: 'claude' }),
    ).toBe('claude')
  })

  it('returns null for a quiet (non-forced) set_default', () => {
    expect(
      forcedRestartAgentKey({ reason: 'set_default', forced: false, agent_key: 'claude' }),
    ).toBeNull()
  })

  it('returns null for other reasons and malformed payloads', () => {
    expect(
      forcedRestartAgentKey({ reason: 'login-harvest', forced: true, agent_key: 'claude' }),
    ).toBeNull()
    expect(forcedRestartAgentKey({ reason: 'set_default', forced: true })).toBeNull()
    expect(forcedRestartAgentKey(undefined)).toBeNull()
    expect(forcedRestartAgentKey(null)).toBeNull()
  })
})

describe('paneNeedsAccountRestart', () => {
  const pane = {
    realized: true,
    agentKey: 'claude',
    isLogin: false,
    pinnedSessionId: 'sess-1',
    sessionOnDisk: true,
  }

  it('includes a realized, live pane of the switched agent', () => {
    expect(paneNeedsAccountRestart(pane, 'claude', 'running')).toBe(true)
  })

  it('includes a pane whose terminal ref has not mounted yet (undefined status)', () => {
    expect(paneNeedsAccountRestart(pane, 'claude', undefined)).toBe(true)
  })

  it('excludes login panes, other agents, and unrealized panes', () => {
    expect(paneNeedsAccountRestart({ ...pane, isLogin: true }, 'claude', 'running')).toBe(false)
    expect(paneNeedsAccountRestart(pane, 'codex', 'running')).toBe(false)
    expect(paneNeedsAccountRestart({ ...pane, realized: false }, 'claude', 'running')).toBe(false)
  })

  it('excludes a remote container pane: its CLI signs in inside the container', () => {
    const remote = { host: 'devbox', container: 'app', network: { mode: 'host' as const }, cli: 'claude' as const }
    expect(paneNeedsAccountRestart({ ...pane, agentKey: 'remote', remote }, 'claude', 'running')).toBe(false)
    // The remote guard holds on its own, whatever key the pane carries.
    expect(paneNeedsAccountRestart({ ...pane, remote }, 'claude', 'running')).toBe(false)
  })

  it('excludes exited and errored panes', () => {
    expect(paneNeedsAccountRestart(pane, 'claude', 'exited')).toBe(false)
    expect(paneNeedsAccountRestart(pane, 'claude', 'error')).toBe(false)
  })

  // A resume needs a session to resume into. Without one the rebuild fails
  // every time, and counting that failure reports a problem that is not one.
  it('excludes a pane that has no session yet', () => {
    expect(paneNeedsAccountRestart({ ...pane, pinnedSessionId: '' }, 'claude', 'running')).toBe(false)
  })

  it('excludes a pane whose transcript is not on disk yet', () => {
    expect(paneNeedsAccountRestart({ ...pane, sessionOnDisk: false }, 'claude', 'running')).toBe(false)
  })

  it('excludes an agent with no resume support', () => {
    expect(paneNeedsAccountRestart({ ...pane, agentKey: 'aider' }, 'aider', 'running')).toBe(false)
  })
})

describe('runAccountRestartBatch', () => {
  it('all panes restart cleanly: no toast, no log', async () => {
    const log = vi.fn()
    const toastPartial = vi.fn()
    await runAccountRestartBatch(
      ['pane-1', 'pane-2'],
      vi.fn(async () => undefined),
      log,
      toastPartial,
    )
    expect(toastPartial).not.toHaveBeenCalled()
    expect(log).not.toHaveBeenCalled()
  })

  it('aggregates returned failure tokens and thrown errors into one toast', async () => {
    const log = vi.fn()
    const toastPartial = vi.fn()
    const rebuild = vi
      .fn<(id: string) => Promise<string | undefined>>()
      .mockResolvedValueOnce(undefined)
      .mockResolvedValueOnce('no-session')
      .mockRejectedValueOnce(new Error('boom'))
    await runAccountRestartBatch(['pane-1', 'pane-2', 'pane-3'], rebuild, log, toastPartial)
    expect(toastPartial).toHaveBeenCalledTimes(1)
    expect(toastPartial).toHaveBeenCalledWith(2, 3)
    expect(log).toHaveBeenCalledTimes(2)
    expect(log.mock.calls[0][0]).toContain('no-session')
    expect(log.mock.calls[1][0]).toContain('boom')
  })
})

describe('useCliProfiles – claude accounts with their own config dir', () => {
  it('loads account dirs and pane defaults, and follows the broadcast', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', {
      profiles: [profile('p1', 'claude', 'A'), profile('p2', 'claude', 'B')],
      defaults: { claude: 'p1' },
      supported_agents: SUPPORTED,
      accountDirs: { claude: { p2: { signedIn: true, email: 'b@x.com' } } },
      paneDefaults: { claude: 'p2' },
    })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    expect(result.accountDirFor('claude', 'p2')).toEqual({ signedIn: true, email: 'b@x.com' })
    expect(result.accountDirFor('claude', 'p1')).toBe(null)
    expect(result.accountDirFor('claude', '__default__')).toBe(null)
    expect(result.newPaneProfileId('claude')).toBe('p2')

    // Clearing the last choice broadcasts {} — it must not be ignored.
    mock.emit('cli_profiles.changed', { paneDefaults: {}, accountDirs: {}, reason: 'set_pane_default' })
    expect(result.newPaneProfileId('claude')).toBe('p1')
    expect(result.accountDirFor('claude', 'p2')).toBe(null)
    scope.stop()
  })

  it('reads the built-in Default promoted into its own folder as the backend does', async () => {
    // After the scheme A migration the backend lists __default__ once its own
    // login is usable (claude_switch_dirs.signed_in) and fixes a pane pinned
    // to it — the window must read the same, or it calls Default unsigned.
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', {
      profiles: [profile('p2', 'claude', 'VM-B')],
      defaults: { claude: 'p2' },
      supported_agents: SUPPORTED,
      accountDirs: { claude: { __default__: { signedIn: true, email: null }, p2: { signedIn: true, email: null } } },
    })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    expect(result.accountDirFor('claude', '__default__')?.signedIn).toBe(true)
    expect(result.accountDirFor('claude', null)).toBe(null)

    // A 0.2.50 pane on Default that followed the active account restores
    // following (no pin, so the backend puts it on the active VM-B); one the
    // user fixed keeps its Default pin.
    const dirSignedIn = (id: string) => result.accountDirFor('claude', id)?.signedIn === true
    const gate = { loaded: () => result.loaded.value, load: () => result.ensureLoaded(), disclose: vi.fn() }
    expect(await restoreSpawnPin('__default__', true, dirSignedIn, gate)).toBeUndefined()
    expect(await restoreSpawnPin('__default__', false, dirSignedIn, gate)).toBe('__default__')
    scope.stop()
  })

  it('setPaneDefault sends the choice and adopts the returned map', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', { profiles: [], defaults: {}, supported_agents: SUPPORTED })
    mock.setResponse('cli_profiles.set_pane_default', { paneDefaults: { claude: 'p2' } })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    const res = await result.setPaneDefault('claude', 'p2')
    expect(res).toEqual({ ok: true })
    const call = mock.sent.find((s) => s.type === 'cli_profiles.set_pane_default')
    expect(call?.payload).toEqual({ agent_key: 'claude', profile_id: 'p2' })
    expect(result.newPaneProfileId('claude')).toBe('p2')
    scope.stop()
  })

  it('the keys to ask about follow the backend, and one is answered by either choice', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', {
      profiles: [], defaults: {}, supported_agents: SUPPORTED, paneDefaultAsks: { claude: 'k1' },
    })
    mock.setResponse('cli_profiles.set_pane_default', { paneDefaults: {} })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()
    expect(result.paneDefaultAsks.value).toEqual({ claude: 'k1' })
    expect(result.newPaneProfileId('claude')).toBeNull()

    await result.setPaneDefault('claude', null)
    expect(result.paneDefaultAsks.value).toEqual({})

    mock.emit('cli_profiles.changed', { paneDefaultAsks: { claude: 'k2' } })
    expect(result.paneDefaultAsks.value).toEqual({ claude: 'k2' })
    mock.emit('cli_profiles.changed', { profiles: [] })
    expect(result.paneDefaultAsks.value).toEqual({ claude: 'k2' })
    scope.stop()
  })
})

describe('useCliProfiles – deleting an account its own-dir panes still use', () => {
  it('explains ACCOUNT_DIR_IN_USE in the UI language, with the pane count', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', { profiles: [], defaults: {}, supported_agents: SUPPORTED })
    mock.setResponse('cli_profiles.delete', null as unknown as object, {
      ok: false,
      error: {
        code: 'ACCOUNT_DIR_IN_USE',
        message: "2 running claude pane(s) use this account's own config dir; close them before deleting it",
        details: { count: 2, agent_key: 'claude' },
      },
    })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    expect(await result.remove('p1')).toBe(false)
    expect(result.error.value).toBe(
      i18n.global.t('settings.accounts.cli.account-dir-in-use-error', { count: 2 }),
    )
    expect(result.error.value).not.toContain('config dir')
    scope.stop()
  })
})

describe('useCliProfiles – a pane reports its account dir login expired', () => {
  it('sends the profile to the backend and reports whether it was marked', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('cli_profiles.list', { profiles: [], defaults: {}, supported_agents: SUPPORTED })
    mock.setResponse('cli_profiles.account_dir_expired', { ok: true, marked: true })
    const { result, scope } = withScope(() => useCliProfiles(mock.backend))
    await flush()

    expect(await result.reportAccountDirExpired('p2')).toBe(true)
    const call = mock.sent.find((s) => s.type === 'cli_profiles.account_dir_expired')
    expect(call?.payload).toEqual({ profile_id: 'p2' })
    scope.stop()
  })
})

describe('createCliAccountSwitchHandler — a chat confirms an unverifiable live drift', () => {
  const DRIFT: SetDefaultResult = { ok: false, code: 'LIVE_DRIFT', message: 'drift', liveDrift: { verified: false, currentSlotId: '__default__', epoch: 4, liveFingerprint: 'fp-1' } }
  const caps = () => ({
    confirm: vi.fn(async () => true),
    agentLabel: (k: string) => k,
    startLogin: vi.fn(),
  })
  const unattended = (liveIsCurrent?: string) => ({ restartRunning: async () => true, asClick: true, ...(liveIsCurrent ? { liveIsCurrent } : {}) })

  it('resends with the assumption, without a dialog, for the account the chat confirmed', async () => {
    const setDefault = vi.fn<(...a: unknown[]) => Promise<SetDefaultResult>>()
      .mockResolvedValueOnce(DRIFT).mockResolvedValueOnce({ ok: true })
    const c = caps()
    const res = await createCliAccountSwitchHandler({ setDefault }, c)('kilo', 'p1', { unattended: unattended('__default__') })
    expect(res).toEqual({ ok: true })
    expect(c.confirm).not.toHaveBeenCalled()
    expect(setDefault).toHaveBeenNthCalledWith(2, 'kilo', 'p1', {
      assumeLiveIsCurrent: { expectedCurrentSlotId: '__default__', expectedEpoch: 4, liveFingerprint: 'fp-1' },
    })
  })

  it('resends nothing when the chat confirmed another account, or nothing at all', async () => {
    for (const vouched of ['p-other', undefined]) {
      const setDefault = vi.fn<(...a: unknown[]) => Promise<SetDefaultResult>>().mockResolvedValueOnce(DRIFT)
      const c = caps()
      const res = await createCliAccountSwitchHandler({ setDefault }, c)('kilo', 'p1', { unattended: unattended(vouched) })
      expect(res).toMatchObject({ ok: false, code: 'LIVE_DRIFT' })
      expect(setDefault).toHaveBeenCalledTimes(1)
      expect(c.confirm).not.toHaveBeenCalled()
    }
  })
})
