import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { INTERRUPT_ACTIVITY_DETAIL } from '../../lib/agentMessaging'

// A refused tool call leaves no result and its turn no end: the wait its box
// raised ends on the CLI's record that the user interrupted the turn. What a
// pane's terminal is told of each activity, run as App.vue has it.
const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)

function relay(pane: Record<string, unknown> = {}) {
  const told: Array<[boolean, number | undefined]> = []
  const fn = ast.statements.find((node) => ts.isFunctionDeclaration(node) && node.name?.text === 'relayTurnInterrupt')
  if (!fn) throw new Error('Missing App declaration')
  const js = ts.transpileModule(fn.getText(ast), { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
  const scope = {
    panes: { value: [{ id: 'p1', ...pane }] },
    paneRefs: { p1: { markTurnInterrupted: (on: boolean, at?: number) => { told.push([on, at]) } } },
    INTERRUPT_ACTIVITY_DETAIL,
  }
  const run = new Function(...Object.keys(scope), `${js}\nreturn relayTurnInterrupt`)(...Object.values(scope)) as
    (paneId: string, ev: { detail?: string; ends_turn?: boolean; timestamp?: string }) => void
  return { told, run }
}

describe('what a pane\'s terminal is told of an interrupted turn', () => {
  const NOW = Date.parse('2026-12-28T06:00:10Z')
  const WRITTEN = '2026-12-28T06:00:03Z'
  beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(NOW) })
  afterEach(() => vi.useRealTimers())

  it('that it was, at the time the record was written', () => {
    const h = relay()
    h.run('p1', { detail: INTERRUPT_ACTIVITY_DETAIL, ends_turn: true, timestamp: WRITTEN })
    expect(h.told).toEqual([[true, Date.parse(WRITTEN)]])
  })

  it('that it went on, for the same words quoted in a tool result or a prompt', () => {
    const h = relay()
    h.run('p1', { detail: INTERRUPT_ACTIVITY_DETAIL, timestamp: WRITTEN })
    expect(h.told).toEqual([[false, Date.parse(WRITTEN)]])
  })

  it('that it went on, for any other activity; nothing for a notification', () => {
    const h = relay()
    h.run('p1', { detail: 'assistant', timestamp: WRITTEN })
    h.run('p1', { detail: 'hook:pre_tool_use' })
    h.run('p1', { detail: 'hook:notification', timestamp: WRITTEN })
    expect(h.told).toEqual([[false, Date.parse(WRITTEN)], [false, undefined]])
  })

  it('as read now, for a record another machine stamped or one stamped ahead of this clock', () => {
    for (const pane of [{ remote: { id: 'r' } }, { sshRemote: { host: 'h' } }]) {
      const h = relay(pane)
      h.run('p1', { detail: INTERRUPT_ACTIVITY_DETAIL, ends_turn: true, timestamp: WRITTEN })
      expect(h.told).toEqual([[true, undefined]])
    }
    const h = relay()
    h.run('p1', { detail: INTERRUPT_ACTIVITY_DETAIL, ends_turn: true, timestamp: '2026-12-28T06:00:30Z' })
    expect(h.told).toEqual([[true, NOW]])
  })

  it('is told for every activity that counts as work, after the interrupt is noted', () => {
    const at = source.indexOf('paneRefs[ev.pane_id]?.noteInterruptEvidence?.()')
    expect(at).toBeGreaterThan(-1)
    expect(source.slice(at, at + 120)).toMatch(/noteInterruptEvidence\?\.\(\)\s*\}\s*relayTurnInterrupt\(ev\.pane_id, ev\)/)
  })
})
