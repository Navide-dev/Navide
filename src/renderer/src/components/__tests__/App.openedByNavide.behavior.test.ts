// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'
import { ref } from 'vue'
import { joinedRealizeOutcome } from '../../lib/paneOpenAnswer'
import { createRevivalHolds } from '../../lib/paneRevival'

// An account switch may reopen a pane left on Claude's resume menu only when
// Navide opened it. How a pane gets on that list, on the real App functions:
// only the CLI's start (performRealizeRestoredPane) is made up.
const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)
const NAMES = ['realizeRestoredPane', 'realizeRestoredPaneSettled', 'openPlaceholderForMessage', 'noteAutoOpened', 'parkedOnResumeMenu']
const LISTS = ['openedByNavide', 'openedByOthers', 'restoringPanePromises', 'scheduledRestoreIds', 'restoredByNavide', 'realizedPaneIds']

function harness() {
  const functions = ast.statements.filter((n) => ts.isFunctionDeclaration(n) && NAMES.includes(n.name?.text ?? ''))
  const lists = ast.statements.filter((n) => ts.isVariableStatement(n) && LISTS.includes(n.declarationList.declarations[0].name.getText(ast)))
  const open = ast.statements.flatMap((n) =>
    ts.isExpressionStatement(n) && ts.isCallExpression(n.expression) && n.expression.expression.getText(ast) === 'registerCommand'
      && n.expression.arguments[0].getText(ast) === "'ui.pane.open'" ? [n.expression.arguments[1].getText(ast)] : [])
  expect([functions.length, lists.length, open.length]).toEqual([NAMES.length, LISTS.length, 1])
  const js = ts.transpileModule(`${[...lists, ...functions].map((n) => n.getText(ast)).join('\n')}\nconst uiPaneOpen = ${open[0]}`,
    { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
  const panes = ref([{ id: 'old', agentKey: 'claude', realized: false, formerPaneIds: [] as string[] }])
  const terminal = { lastUserKeyAt: 0, reattached: false }
  const starts: Array<() => void> = []
  const slots: Array<() => void> = []
  let full = false
  const scope: Record<string, unknown> = {
    panes, paneRefs: { new: terminal }, autoOpenedAt: new Map(), joinedRealizeOutcome, revivalHolds: createRevivalHolds(),
    wakeClaims: { settle: () => {} }, waitForPanePrepSettled: async () => {}, placeholderRunsElsewhere: () => false,
    startingSlots: { acquire: async () => { if (full) await new Promise<void>((free) => slots.push(free)); return () => {} } },
    paneScreenAgentKey: () => 'claude', paneVisibleScreen: () => '', resumeMenuAutoOption: () => 1,
    missingPaneIdMessage: () => '', unknownPaneIdError: () => new Error('unknown'), realizeSettled: async () => {},
    paneOpenAnswer: (a: unknown) => a, openPaneSessionId: () => '', paneResumeSessionId: () => '',
    performRealizeRestoredPane: async () => {
      if (panes.value[0].realized) return 'already-open'
      await new Promise<void>((started) => starts.push(started))
      panes.value = [{ ...panes.value[0], id: 'new', realized: true, formerPaneIds: ['old'] }]
      fns.realizedPaneIds.set('old', 'new')
      await new Promise<void>((settled) => starts.push(settled))
      return 'opened'
    },
  }
  const fns = new Function(...Object.keys(scope), `${js}\nreturn { ${[...NAMES, ...LISTS].join(',')}, uiPaneOpen }`)(...Object.values(scope)) as Record<string, any>
  const tick = () => new Promise((done) => setTimeout(done))
  return {
    terminal, tick,
    /** What App.vue calls for each of them. */
    restore: () => { void fns.realizeRestoredPaneSettled('old', undefined, true) },
    message: () => { void fns.uiPaneOpen({ paneId: 'old', throttle: true }) },
    tool: () => { void fns.uiPaneOpen({ paneId: 'old' }) },
    bringBack: () => { void fns.uiPaneOpen({ paneId: 'old', byUser: true, throttle: true }) },
    movedHere: () => { void fns.uiPaneOpen({ paneId: 'old', evenIfRunning: true }) },
    click: (id = 'old') => { void fns.realizeRestoredPane(id) },
    slotsFull: () => { full = true },
    freeSlots: async () => { full = false; for (const free of slots.splice(0)) free(); await tick() },
    /** The pane is there, its opening not over yet. */
    started: async () => { await tick(); expect(starts).toHaveLength(1); starts.shift()!(); await tick() },
    opened: async () => {
      await tick()
      while (starts.length) { starts.shift()!(); await tick() }
      expect(panes.value[0].id).toBe('new')
    },
    mayReopen: (): boolean => fns.parkedOnResumeMenu('new'),
  }
}

describe('a pane an account switch may reopen from the resume menu', () => {
  it.each(['restore', 'message', 'tool'] as const)('is one Navide opened (%s)', async (by) => {
    const h = harness()
    h[by]()
    await h.opened()
    expect(h.mayReopen()).toBe(true)
  })

  it.each(['click', 'bringBack', 'movedHere'] as const)('is not one opened otherwise (%s)', async (by) => {
    const h = harness()
    h[by]()
    await h.opened()
    expect(h.mayReopen()).toBe(false)
  })

  describe.each(['restore', 'message', 'tool'] as const)('is not one the user opened too (%s)', (by) => {
    it('the user first', async () => {
      const h = harness()
      h.click()
      await h.tick()
      h[by]()
      await h.opened()
      expect(h.mayReopen()).toBe(false)
    })

    it('the user while it opens', async () => {
      const h = harness()
      h[by]()
      await h.tick()
      h.click()
      await h.opened()
      expect(h.mayReopen()).toBe(false)
    })

    it('the user on the new pane, its opening not over', async () => {
      const h = harness()
      h[by]()
      await h.started()
      h.click('new')
      await h.opened()
      expect(h.mayReopen()).toBe(false)
    })
  })

  it.each(['restore', 'message'] as const)('is not one the user opened while Navide waited for its turn (%s)', async (by) => {
    const h = harness()
    h.slotsFull()
    h[by]()
    await h.tick()
    h.click()
    await h.tick()
    await h.freeSlots()
    await h.opened()
    expect(h.mayReopen()).toBe(false)
  })

  it('is not one taken back while its CLI ran', async () => {
    const h = harness()
    h.message()
    await h.opened()
    h.terminal.reattached = true
    expect(h.mayReopen()).toBe(false)
  })
})
