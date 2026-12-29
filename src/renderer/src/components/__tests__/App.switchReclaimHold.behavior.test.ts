// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createPaneContinueRegistry } from '../../lib/paneContinueRegistry'
import { createSwitchPendingPanes } from '../../lib/switchPendingPanes'

// The real App.vue function over the real lists it reads.
const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)
const text = (name: string): string =>
  ast.statements.find((n) => ts.isFunctionDeclaration(n) && n.name?.text === name)?.getText(ast) ?? ''
const HOLD_MS = 30 * 60_000

function harness() {
  const switchPending = createSwitchPendingPanes({ log: () => {}, attention: () => {}, setTimer: () => 0 })
  const paneContinues = createPaneContinueRegistry()
  const js = ts.transpileModule(text('paneSwitchUnfinished'), {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None },
  }).outputText
  const unfinished = new Function('switchPending', 'paneContinues', 'SWITCH_RECLAIM_HOLD_MS', `${js}\nreturn paneSwitchUnfinished`)(
    switchPending, paneContinues, HOLD_MS) as (id: string) => boolean
  switchPending.track('p', { agentKey: 'claude', workspace: '/ws', target: 'b' })
  return { switchPending, paneContinues, unfinished }
}

describe('a pane an account switch is not done with is not reclaimed as idle', () => {
  afterEach(() => { vi.useRealTimers() })

  it('holds it from the reclaims nobody asked for, and from no other', () => {
    expect(source).toContain('const SWITCH_RECLAIM_HOLD_MS = 30 * 60_000')
    expect(text('reclaimCandidate')).toContain('rebuilding: paneRebuilding(pane) || (automatic && (paneSwitchUnfinished(pane.id) || terminalTwins(pane.id).length > 0))')
    for (const name of ['paneReclaimable', 'idleSweepDue', 'reclaimCompletedStagePanes', 'sweepIdlePanes', 'autoReclaimPanes']) {
      expect(text(name), name).toMatch(/reclaimCandidate\((pane|after|p), true\)/)
      expect(text(name), name).not.toMatch(/reclaimCandidate\((pane|after|p)\)/)
    }
    expect(text('reclaimPanesNow')).toContain('reclaimCandidate(pane)')
    expect(text('reclaimPanesNow')).not.toContain(', true)')
  })

  it('lets go of a pane the switch has not reached in half an hour', () => {
    vi.useFakeTimers({ now: 1_000 })
    const h = harness()
    vi.setSystemTime(1_000 + HOLD_MS - 1)
    expect(h.unfinished('p')).toBe(true)
    vi.setSystemTime(1_000 + HOLD_MS)
    expect(h.unfinished('p')).toBe(false)
  })

  it.each([
    ['queued', true], ['waiting-turn', true],
    ['failed', false], ['no-resume', false], ['background-stopped', false],
  ] as const)('%s: held %s', (state, held) => {
    const h = harness()
    h.switchPending.mark('p', state)
    expect(h.unfinished('p')).toBe(held)
  })

  it('holds a pane still owed its continue, and lets go once it is not', () => {
    const h = harness()
    h.switchPending.drop('p')
    expect(h.unfinished('p')).toBe(false)
    h.paneContinues.arm('p', 'continue', 0)
    expect(h.unfinished('p')).toBe(true)
    h.paneContinues.rekey('p', 'new', 0)
    expect([h.unfinished('p'), h.unfinished('new')]).toEqual([false, true])
  })
})
