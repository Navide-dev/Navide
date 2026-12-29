import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import ts from 'typescript'
import { describe, expect, it, vi } from 'vitest'

// What follows a start that waited for the user (lib/heldPaneStarts.ts): the
// rest of spawnPane, once the pane has started.
const source = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
const at = source.indexOf('function settleHeldSpawn(')
const body = ts.transpileModule(source.slice(at, source.indexOf('\n}\n', at) + 3), {
  compilerOptions: { target: ts.ScriptTarget.ES2022 },
}).outputText

function settle(pane: Record<string, unknown>, ref: Record<string, unknown> | undefined, trust = false) {
  const calls = {
    startPaneHealthWatcher: vi.fn(), watchStartupTrust: vi.fn(), scheduleInjection: vi.fn(), setPrepStatus: vi.fn(),
  }
  const entry = { paneId: 'p1', outputLogFile: 'asked.log' }
  const deps = { paneRefs: { p1: ref }, spawnHistory: { value: [entry] }, ...calls }
  const full = { id: 'p1', agentKey: 'claude', workspacePath: '/w', outputLogFile: 'asked.log', ...pane }
  new Function(...Object.keys(deps), `${body}; return settleHeldSpawn`)(...Object.values(deps))(full, trust)
  return { ...calls, entry, pane: full }
}

describe('what follows a start that waited for the user', () => {
  it('watches the pane and keeps the log it really writes to', () => {
    const done = settle({}, { status: 'running', attachedOutputLogFile: 'real.log' })
    expect(done.startPaneHealthWatcher).toHaveBeenCalledExactlyOnceWith('p1')
    expect([done.pane.outputLogFile, done.entry.outputLogFile]).toEqual(['real.log', 'real.log'])
    expect(done.watchStartupTrust).not.toHaveBeenCalled()
    expect(done.scheduleInjection).not.toHaveBeenCalled()
    expect(done.setPrepStatus).not.toHaveBeenCalled()
  })

  it('answers the launch prompt and gives a role its first text, as any other start', () => {
    expect(settle({}, { status: 'running' }, true).watchStartupTrust).toHaveBeenCalledExactlyOnceWith('p1', 'claude', '/w')
    for (const pane of [{ origin: 'pipeline' }, { roleKey: 'reviewer' }, { kickoffPrompt: 'go' }]) {
      expect(settle(pane, { status: 'running' }).scheduleInjection).toHaveBeenCalledTimes(1)
    }
  })

  it('a start that failed after all types nothing and is shown as failed', () => {
    const done = settle({ roleKey: 'reviewer' }, { status: 'error' }, true)
    expect(done.scheduleInjection).not.toHaveBeenCalled()
    expect(done.watchStartupTrust).not.toHaveBeenCalled()
    expect(done.setPrepStatus).toHaveBeenCalledExactlyOnceWith(done.pane, 'failed')
    expect(settle({}, { status: 'starting' }).setPrepStatus).not.toHaveBeenCalled()
  })

  it('does nothing for a pane that is gone', () => {
    expect(settle({}, undefined).startPaneHealthWatcher).not.toHaveBeenCalled()
  })
})
