import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'
import { userSpawnProfileId, type PaneDefaultSource } from '../../lib/spawnAccountOptions'

// "Use this key for new panes" for a CLI whose key reaches a pane only when the
// pane names it (every CLI but claude and codex, which the backend resolves).
// The window names it for the panes the user opens; a pane an agent opens
// names its own account through cli_open_agent, where the key must allow
// agents, so the window never adds the key to one.

const source = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function appFunction(name: string): string {
  const sync = source.indexOf(`function ${name}(`)
  const start = source.slice(sync - 6, sync) === 'async ' ? sync - 6 : sync
  return source.slice(start, source.indexOf('\n}\n', start) + 2)
}

function keyProfile(id: string, agentKey: string) {
  return { id, agentKey, name: id, createdAt: '2026-12-08', authKind: 'api-key' as const, last4: '0000' }
}

function profilesSource(defaults: Record<string, string>, perPane = true): PaneDefaultSource {
  const profiles = [
    keyProfile('k-kimi', 'kimi'),
    keyProfile('k-goose', 'goose'),
    keyProfile('k-claude', 'claude'),
    { id: 'login-kimi', agentKey: 'kimi', name: 'Work', createdAt: '2026-12-08' },
  ]
  return {
    findProfile: (id) => profiles.find((p) => p.id === id) as never,
    paneDefaults: { value: defaults },
    apiKeyAgents: { value: Object.fromEntries(['kimi', 'goose', 'claude'].map((a) => [a, { perPane }])) as never },
  }
}

describe('userSpawnProfileId', () => {
  it.each([['kimi', 'k-kimi'], ['goose', 'k-goose']])('opens a %s pane on its key chosen for new panes', (agent, key) => {
    expect(userSpawnProfileId(profilesSource({ [agent]: key }), agent)).toBe(key)
  })

  it('keeps the account the user picked', () => {
    expect(userSpawnProfileId(profilesSource({ kimi: 'k-kimi' }), 'kimi', 'login-kimi')).toBe('login-kimi')
  })

  it('adds nothing with no key chosen, or a login chosen', () => {
    expect(userSpawnProfileId(profilesSource({}), 'kimi')).toBeUndefined()
    expect(userSpawnProfileId(profilesSource({ kimi: 'login-kimi' }), 'kimi')).toBeUndefined()
  })

  it("adds nothing for claude and codex, whose backend resolves the key", () => {
    expect(userSpawnProfileId(profilesSource({ claude: 'k-claude' }), 'claude')).toBeUndefined()
  })

  it("never names another CLI's key, or a key that cannot run in one pane", () => {
    expect(userSpawnProfileId(profilesSource({ kimi: 'k-goose' }), 'kimi')).toBeUndefined()
    expect(userSpawnProfileId(profilesSource({ kimi: 'k-kimi' }, false), 'kimi')).toBeUndefined()
  })
})

describe('the panes the user opens', () => {
  function withPaneDefaultKey(defaults: Record<string, string>) {
    const javascript = ts.transpileModule(appFunction('withPaneDefaultKey'), {
      compilerOptions: { target: ts.ScriptTarget.ES2022 },
    }).outputText
    const build = new Function('userSpawnProfileId', 'cliProfilesApi', `${javascript}\nreturn withPaneDefaultKey`)
    return build(userSpawnProfileId, profilesSource(defaults)) as (p: Record<string, unknown>) => Record<string, unknown>
  }

  it.each([['kimi', 'k-kimi'], ['goose', 'k-goose']])('name the %s key chosen for new panes', (agent, key) => {
    const spawn = withPaneDefaultKey({ [agent]: key })
    expect(spawn({ agentKey: agent, roleKey: '', stageId: '', workspacePath: '/w' }).profileId).toBe(key)
  })

  it('leave a sign-in pane alone', () => {
    const spawn = withPaneDefaultKey({ kimi: 'k-kimi' })
    const login = { agentKey: 'kimi', roleKey: '', stageId: '', workspacePath: '/w', isLogin: true }
    expect(spawn(login)).toEqual(login)
  })

  it('are the ＋ menu, the Manual spawn dialog and an agent identity', () => {
    expect(source).toContain('@spawn="(p: SpawnPayload, byHand?: boolean) => onManualSpawn(withPaneDefaultKey(p), undefined, byHand)"')
    expect(source).toContain('@spawn-acp="(p: SpawnPayload, byHand?: boolean) => onAcpSpawn(withPaneDefaultKey(p), byHand)"')
    expect(appFunction('openAgentIdentity')).toContain('onManualSpawn(withPaneDefaultKey(')
  })

  it.each(['createRequestedPane', 'createStandaloneRequestedPane', 'spawnRestoredPane', 'rebuildPaneViaResume',
    'dispatchPromptToPane', 'onHandleIssue', 'spawnPipelineStage'])(
    'never include %s, which a person did not open as a new pane',
    (name) => {
      expect(appFunction(name)).not.toMatch(/withPaneDefaultKey|userSpawnProfileId|paneDefaults/)
    },
  )
})
