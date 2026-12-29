// Runs App.vue's own functions with fake I/O (mounting App would start backend
// and terminal lifecycles). A pane put away while idle is rebuilt from the live
// pane, whose command is the line Navide composed for the launch. That line is
// not a stored command: taken for one, it is looked up, found unrecorded, and
// held with a notice in the user's own project.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'
import * as shell from '@navide/plugin-shell'
import * as resumeBehavior from '../../lib/resumeBehavior'
import * as sessionHeal from '../../lib/sessionHeal'

const source = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
function fn(name: string): string {
  const found = new RegExp(`^(async )?function ${name}\\(`, 'm').exec(source)
  if (!found) throw new Error(`no ${name}`)
  return source.slice(found.index, source.indexOf('\n}\n', found.index) + 2)
}
/** The lines of performRealizeRestoredPane that pick the command to launch. */
function realizeLines(): string {
  const strip = source.indexOf('const fallbackCommand = isResume ? savedFallbackCommand : stripPinnedSessionId(')
  const start = source.lastIndexOf('const savedFallbackCommand', strip)
  const last = "const commandOverride = resumeCmd || fallbackCommand || ''"
  const end = source.indexOf(last, strip) + last.length
  if (strip < 0 || start < 0 || end < strip) throw new Error('the realize lines moved')
  return source.slice(start, end)
}

type Row = Record<string, any>
function app(opts: { guard: boolean; storeAnswers?: boolean }) {
  const panes: { value: Row[] } = { value: [] }
  const launched: string[] = []
  // As the backend's record store: a pane is known by the command a main window
  // wrote down for it (the conversation id a launch adds aside), never an empty one.
  const known = new Map<string, string>()
  // The project's pane records: the command last written down for each pane.
  const records = new Map<string, string>()
  const own = { ...shell, ...resumeBehavior, ...sessionHeal } as unknown as Row
  let next = 0
  const deps: Row = {
    agentSpecs: own.AGENT_SPECS,
    NO_MODEL_REQUEST: { model: '', effort: '' },
    chooseLaunchCommand: own.chooseLaunchCommand, cliCommandKey: own.cliCommandKey, modelArgsFor: own.modelArgsFor,
    settingsGet: (_k: string, otherwise: unknown) => otherwise,
    skipFlagFor: (_a: string, spec?: Row) => spec?.skipPermissionFlag ?? '',
    stripDeadOpencodeAutoFlag: own.stripDeadOpencodeAutoFlag, stripPinnedSessionId: own.stripPinnedSessionId,
    resolveGuardGate: own.resolveGuardGate, restoreOptionActive: own.restoreOptionActive,
    withholdStoredCommandOnFreshStart: own.withholdStoredCommandOnFreshStart,
    withholdStoredCommandWithRegistry: own.withholdStoredCommandWithRegistry,
    storedCommandIsTrusted: own.storedCommandIsTrusted,
    guardStore: {
      settled: { value: true }, available: { value: true }, enabled: { value: opts.guard }, whenSettled: async () => true,
    },
    GUARD_SETTLE_TIMEOUT_MS: 3000, FRESH_START_COMMAND: 'follow-guard',
    checkStoredCommandRegistration: async (_w: string, id: string, command: string) =>
      opts.storeAnswers === false ? 'unknown' : command && known.get(id) === own.stripPinnedSessionId(command) ? 'registered' : 'unregistered',
    panes, isLocalWorkspace: () => true,
    stagesApi: { stages: { value: [] } }, paneResumeSessionId: (p: Row) => p.pinnedSessionId,
    minimizedPanes: { value: new Set() }, collapsedPanes: { value: new Set() }, paneRefs: {},
    isPaneMuted: () => false, isPaneFavorite: () => false,
    autoNameSourceOf: () => undefined, persistedMessagingName: () => '', dropPersistedMessagingName: () => {},
    rekeyLineage: () => {}, tellReopenedOnKey: () => {}, savedRemoteTarget: () => undefined, savedSshTarget: () => undefined, onKill: async () => {},
    sendQuiet: async (type: string, p: Row) => {
      if (type !== 'manual_pane.spawn') return
      records.set(p.pane_id, p.command ?? '')
      if (!p.command) return
      const had = known.get(p.previous_pane_id)
      if (had !== undefined) known.set(p.pane_id, had)
      else if (p.command_trusted) known.set(p.pane_id, own.stripPinnedSessionId(p.command))
    },
    // Only what matters of spawnPane: the line it launches is what the pane holds.
    spawnPane: async (o: Row) => {
      const id = `pane-${++next}`
      const line = api.resolveCommand(o.agentKey, o.commandOverride, undefined, { model: '', effort: '' }).command
      const pinned = own.pinFreshSessionAtLaunch(
        o.agentKey, o.isResume ?? false, line, o.freshSessionId, () => `00000000-0000-4000-8000-00000000000${next}`)
      launched.push(pinned.command)
      panes.value = panes.value.filter((p) => p.id !== o.replacePaneId)
      panes.value.push({ id, agentKey: o.agentKey, roleKey: '', origin: 'manual', command: pinned.command,
        pinnedSessionId: pinned.explicitSessionId || o.resumeSessionId || 'found-by-marker' })
      return id
    },
  }
  const code = [
    ...['resolveCommand', 'looksLikeResumeCommand', 'projectPaneFromActive',
      'freshStartWithholdsStoredCommand', 'spawnRestoredPane'].map(fn),
    `function pickCommand(saved, resumeCmd) { const isResume = !!resumeCmd; ${realizeLines()}; return { isResume, fallbackCommand, commandOverride } }`,
  ].join('\n')
  const js = ts.transpileModule(code, { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText
  const api = new Function(...Object.keys(deps),
    `${js}; return { resolveCommand, projectPaneFromActive, spawnRestoredPane, pickCommand }`)(...Object.values(deps)) as Row
  return {
    launched, known, records,
    pane: (id: string) => panes.value.find((p) => p.id === id)!,
    open: (agentKey: string): Promise<string> => deps.spawnPane({ agentKey, commandOverride: '' }),
    putAway: (id: string): Row => api.projectPaneFromActive(panes.value.find((p) => p.id === id)),
    async reopen(saved: Row, resumeCmd = ''): Promise<string> {
      const r = await api.spawnRestoredPane({
        saved, workspacePath: '/own', replacePaneId: saved.pane_id, resumeSessionId: saved.session_id,
        ...api.pickCommand(saved, resumeCmd),
      })
      return r.paneId
    },
  }
}

const FOREIGN = { pane_id: 'x', agent: 'claude', role: '', command: 'echo from-elsewhere', session_id: '' }

describe('a pane put away while idle, then opened on a new conversation', () => {
  it.each(['claude', 'codex', 'grok'])('%s: the line Navide composed is not held', async (agent) => {
    const a = app({ guard: true })
    const again = await a.reopen(a.putAway(await a.open(agent)))
    expect(a.pane(again).restoreWithheldCommand).toBeUndefined()
    expect(a.records.get(again)).toBe('')
  })

  it('is not held later either, once it was resumed in between', async () => {
    const a = app({ guard: true })
    const resumed = await a.reopen(a.putAway(await a.open('claude')), 'claude --resume abc')
    expect(a.records.get(resumed)).toBe('')
    // The next launch reads the record from the project.
    const later = await a.reopen({ pane_id: resumed, agent: 'claude', role: '', command: a.records.get(resumed), session_id: 'abc' })
    expect(a.pane(later).restoreWithheldCommand).toBeUndefined()
  })

  it('goes by the current settings while Guard is off too', async () => {
    const a = app({ guard: false })
    const again = await a.reopen(a.putAway(await a.open('claude')))
    expect(a.pane(again).restoreWithheldCommand).toBeUndefined()
    expect(a.launched[1]).toMatch(/^claude .*--session-id /)
    expect(a.records.get(again)).toBe('')
  })
})

describe('what is held stays held', () => {
  it.each([true, false])('a command from elsewhere is held again after the pane was put away (store answers: %s)', async (storeAnswers) => {
    const a = app({ guard: true, storeAnswers })
    const held = await a.reopen(FOREIGN)
    expect(a.pane(held).restoreWithheldCommand).toBe(FOREIGN.command)
    const again = await a.reopen(a.putAway(held))
    expect(a.pane(again).restoreWithheldCommand).toBe(FOREIGN.command)
    expect(a.records.get(again)).toBe(FOREIGN.command)
    expect(a.launched.some((line) => line.includes('from-elsewhere'))).toBe(false)
  })

  it('also when its notice was closed before', async () => {
    const a = app({ guard: true })
    const held = await a.reopen(FOREIGN)
    a.pane(held).restoreWithheldCommand = undefined
    const again = await a.reopen(a.putAway(held))
    expect(a.pane(again).restoreWithheldCommand).toBe(FOREIGN.command)
  })
})

describe('what ran before still runs', () => {
  it('a stored command recorded here runs again after the pane was put away', async () => {
    const a = app({ guard: true })
    a.known.set('x', FOREIGN.command)
    const first = await a.reopen(FOREIGN)
    const again = await a.reopen(a.putAway(first))
    // Each launch pins a conversation id of its own after the stored line.
    expect(a.launched.map((line) => line.split(' --session-id ')[0])).toEqual([FOREIGN.command, FOREIGN.command])
    expect(a.pane(again).restoreWithheldCommand).toBeUndefined()
  })

  it('with Guard off a stored command runs again after the pane was put away', async () => {
    const a = app({ guard: false })
    await a.reopen(a.putAway(await a.reopen(FOREIGN)))
    // Each launch pins a conversation id of its own after the stored line.
    expect(a.launched.map((line) => line.split(' --session-id ')[0])).toEqual([FOREIGN.command, FOREIGN.command])
  })

  it('a pane reopened by the retry keeps the stored command it was reopened on', () => {
    expect(fn('rebuildPaneClean')).toContain('if (reopened && recordCommand) reopened.recordedCommand = recordCommand')
  })

  it('a resume line is kept, so a conversation that is gone can still be told', async () => {
    const a = app({ guard: true })
    const resumed = await a.reopen(a.putAway(await a.open('claude')), 'claude --resume abc')
    expect(a.putAway(resumed).command).toMatch(/^claude --resume abc/)
  })
})
