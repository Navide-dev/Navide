// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { transformWithEsbuild } from 'vite'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createOpenCliSwitches } from '../../lib/openCliSwitches'
import { normalizeResumeInterruptedOnLaunch, wasLiveAtLastLaunch } from '../../lib/resumeBehavior'

// Navide closed whole while a pane had not taken the handoff of its switch yet:
// the next launch opens that pane, whatever the restore scope, and no other.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
const source = (name: string): string => {
  const start = appSource.search(new RegExp(`(?:async )?function ${name}\\(`))
  expect(start).toBeGreaterThan(-1)
  return appSource.slice(start, appSource.indexOf('\n}\n', start) + 2)
}
const NOW = 10 * 3_600_000
const WS = '/Users/alex/proj'

async function targets(opts: {
  at?: number | null; saved?: Record<string, unknown>; pane?: Record<string, unknown>
  profiles?: Record<string, unknown>[]; active?: string; loaded?: boolean; loads?: boolean; setting?: boolean
  from?: Record<string, unknown>; old?: Record<string, unknown>[] // the CLI it came from, and its accounts
} = {}): Promise<string[]> {
  const openSwitches = createOpenCliSwitches(localStorage, () => NOW)
  const pane = (id: string, more: Record<string, unknown> = {}, saved: Record<string, unknown> = {}) => ({
    id, agentKey: 'codex', workspacePath: WS, realized: false,
    deferredRestore: { saved: { last_live_launch: 'last', profile_id: 'login', ...saved } }, ...more,
  })
  if (opts.at !== null) openSwitches.set('switched', { agentKey: 'claude', sessionId: 's', handoff: 'carry on', at: opts.at ?? NOW - 60_000, ...opts.from })
  const loaded = { value: opts.loaded ?? true }
  const scope = {
    panes: { value: [pane('ordinary'), pane('switched', opts.pane, opts.saved)] },
    settingsGet: (key: string, unset: unknown) => (key === 'last' ? 'last' : opts.setting ?? unset),
    PREVIOUS_LAUNCH_ID_SETTING_KEY: 'last', RESUME_INTERRUPTED_ON_LAUNCH_SETTING_KEY: 'resume', normalizeResumeInterruptedOnLaunch, normWs: (p: string) => p, wasLiveAtLastLaunch,
    openSwitches: createOpenCliSwitches(localStorage, () => NOW), // the next launch
    cliProfilesApi: {
      loaded, ensureLoaded: vi.fn(async () => { if (opts.loads === false) throw new Error('offline'); loaded.value = true }),
      defaultProfileId: (agent: string) => (agent === 'codex' ? opts.active : undefined) ?? 'login',
      profilesForAgent: (agent: string) => (agent === 'codex' ? opts.profiles : opts.old) ?? [{ id: 'login' }],
    },
  }
  const { code } = await transformWithEsbuild(`${source('openSwitchLaunchTargets')}\nreturn openSwitchLaunchTargets`, 'a.ts', { loader: 'ts' })
  return new Function(...Object.keys(scope), code)(...Object.values(scope))(WS)
}

describe('a relaunch in the middle of a switch to another CLI', () => {
  beforeEach(() => localStorage.clear())

  it('opens the pane that has not taken its handoff, and no other', async () => {
    expect(await targets()).toEqual(['switched'])
    expect(await targets({ loaded: false })).toEqual(['switched'])
  })

  it.each([
    ['whose handoff is in', { at: null }],
    ['switched more than six hours ago', { at: NOW - 7 * 3_600_000 }],
    ['that was stopped', { saved: { stopped: true } }],
    ['put away before Navide closed', { saved: { last_live_launch: '' } }],
    ['already open', { pane: { realized: true } }],
    ['when the user turned bringing panes back off', { setting: false }],
    ['of another workspace', { pane: { workspacePath: '/Users/alex/other' } }],
  ] as [string, Parameters<typeof targets>[0]][])('not one %s', async (_, opts) => {
    expect(await targets(opts)).toEqual([])
  })

  it('not one that would run on a key agents may not use', async () => {
    const key = (allowAgents?: boolean) => [{ id: 'login' }, { id: 'key', authKind: 'api-key', allowAgents }]
    expect(await targets({ saved: { profile_id: 'key' }, profiles: key() })).toEqual([])
    expect(await targets({ saved: { profile_id: '' }, active: 'key', profiles: key(false) })).toEqual([])
    expect(await targets({ saved: { profile_id: 'key' }, profiles: key(true) })).toEqual(['switched'])
    expect(await targets({ profiles: key(false) })).toEqual(['switched']) // on the login
    expect(await targets({ loaded: false, loads: false })).toEqual([]) // not known: left to the user
  })

  it.each([[false], [true]])('nor one whose old CLI, which it may go back to, is on such a key (role: %s)', async (withRole) => {
    const from = { profileId: 'key', withRole }
    expect(await targets({ from, old: [{ id: 'login' }, { id: 'key', authKind: 'api-key' }] })).toEqual([])
    expect(await targets({ from, old: [{ id: 'login' }, { id: 'key', authKind: 'api-key', allowAgents: true }] })).toEqual(['switched'])
  })

  it('is asked on a cold restore that resumes, once, and only adds to what the scope picks', () => {
    const body = source('advanceRestoreSession')
    expect(body).toContain("const switching = trigger === 'cold' && decision === 'resume' ? await openSwitchLaunchTargets(session.workspacePath) : []")
    expect(body).toContain('[...new Set([...scopeIds, ...interrupted, ...switching])].filter((id) => !restoreOpensOnlyOnRequest(id))')
    // Retried or reported as interrupted ones are: no.
    expect(body.match(/\bswitching\b/g)).toHaveLength(2)
  })
})
