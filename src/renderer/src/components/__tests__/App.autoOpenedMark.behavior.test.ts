// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { joinedRealizeOutcome } from '../../lib/paneOpenAnswer'
import { createRevivalHolds } from '../../lib/paneRevival'

// Claude's resume menu may be answered for the user only in a pane Navide
// opened (noteAutoOpened), not in one the user opened just as a message came.
// One its own restore was bringing back at that time counts as before.
// The real App functions; only the CLI's start is made up.
const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)
const NAMES = ['realizeRestoredPane', 'openPlaceholderForMessage']

function harness() {
  const functions = ast.statements.filter((n) => ts.isFunctionDeclaration(n) && NAMES.includes(n.name?.text ?? ''))
  const open = ast.statements.flatMap((n) =>
    ts.isExpressionStatement(n) && ts.isCallExpression(n.expression) && n.expression.expression.getText(ast) === 'registerCommand'
      && n.expression.arguments[0].getText(ast) === "'ui.pane.open'" ? [n.expression.arguments[1].getText(ast)] : [])
  const helper = ast.statements.filter((n) => ts.isVariableStatement(n) && n.declarationList.declarations[0].name.getText(ast) === 'restoredByNavide')
  expect([functions.length, helper.length, open.length]).toEqual([NAMES.length, 1, 1])
  const js = ts.transpileModule(`${[...helper, ...functions].map((n) => n.getText(ast)).join('\n')}\nconst uiPaneOpen = ${open[0]}`,
    { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
  const panes = ref([{ id: 'old', realized: false, formerPaneIds: [] as string[] }])
  const noteAutoOpened = vi.fn()
  const scheduledRestoreIds = new Set<string>()
  const revivalHolds = createRevivalHolds()
  const starts: Array<() => void> = []
  const slots: Array<() => void> = []
  let full = false
  let clearsAtEnd = false
  const scope: Record<string, unknown> = {
    panes, noteAutoOpened, scheduledRestoreIds, revivalHolds, joinedRealizeOutcome, restoringPanePromises: new Map(), realizedPaneIds: new Map(),
    openedByNavide: new Set(), openedByOthers: new Set(),
    wakeClaims: { settle: () => {} }, waitForPanePrepSettled: async () => {}, placeholderRunsElsewhere: () => false,
    startingSlots: { acquire: async () => { if (full) await new Promise<void>((free) => slots.push(free)); return () => {} } },
    missingPaneIdMessage: () => '', unknownPaneIdError: () => new Error('unknown'), realizeSettled: async () => {},
    paneOpenAnswer: (a: unknown) => a, openPaneSessionId: () => '', paneResumeSessionId: () => '',
    performRealizeRestoredPane: async (id: string) => {
      const placeholder = panes.value.find((p) => p.id === id)
      if (!placeholder) {
        if (clearsAtEnd) scheduledRestoreIds.clear()
        return 'superseded'
      }
      if (placeholder.realized) return 'already-open'
      await new Promise<void>((started) => starts.push(started))
      panes.value = [{ id: 'new', realized: true, formerPaneIds: ['old'] }]
      revivalHolds.transfer('old', 'new') // as the queue is handed over
      await new Promise<void>((settled) => starts.push(settled))
      if (clearsAtEnd) scheduledRestoreIds.clear()
      return 'opened'
    },
  }
  const fns = new Function(...Object.keys(scope), `${js}\nreturn { ${NAMES.join(',')}, uiPaneOpen }`)(...Object.values(scope)) as Record<string, any>
  const tick = () => new Promise((done) => setTimeout(done))
  return {
    noteAutoOpened, tick,
    message: () => { void fns.uiPaneOpen({ paneId: 'old', throttle: true }) },
    tool: () => { void fns.uiPaneOpen({ paneId: 'old' }) },
    bringBack: () => { void fns.uiPaneOpen({ paneId: 'old', byUser: true, throttle: true }) },
    click: () => { void fns.realizeRestoredPane('old') },
    /** Navide's own restore opens it: in its batch, or in the retries after that. */
    restore: (by: 'batch' | 'retries') => {
      if (by === 'batch') scheduledRestoreIds.add('old')
      else revivalHolds.hold(['old'])
      void fns.realizeRestoredPane('old')
    },
    /** The restore's list is emptied in the very moment the open is over. */
    listClearsAtEnd: () => { clearsAtEnd = true },
    /** The project's restore starts and lists it too. */
    listed: (by: 'batch' | 'retries') => { if (by === 'batch') scheduledRestoreIds.add('old'); else revivalHolds.hold(['old']) },
    slotsFull: () => { full = true },
    freeSlot: async () => { full = false; for (const free of slots.splice(0)) free(); await tick() },
    /** The pane is there under its new id, its opening not over yet. */
    swapped: async () => { await tick(); expect(starts).toHaveLength(1); starts.shift()!(); await tick() },
    opened: async () => {
      await tick()
      expect(starts.length).toBeGreaterThan(0)
      while (starts.length) { starts.shift()!(); await tick() }
      expect(panes.value[0].id).toBe('new')
    },
  }
}

describe('a pane counted as opened by Navide', () => {
  it.each(['message', 'tool'] as const)('is one it opened itself (%s)', async (by) => {
    const h = harness()
    h[by]()
    await h.opened()
    expect(h.noteAutoOpened.mock.calls).toEqual([['new']])
  })

  it('is counted once when two messages come for it', async () => {
    const h = harness()
    h.message()
    await h.tick()
    h.message()
    await h.opened()
    expect(h.noteAutoOpened.mock.calls).toEqual([['new']])
  })

  it.each(['message', 'tool'] as const)('is not one the user was opening already (%s)', async (by) => {
    const h = harness()
    h.click()
    await h.tick()
    h[by]()
    await h.opened()
    expect(h.noteAutoOpened).not.toHaveBeenCalled()
  })

  it.each([
    ['is opening', false],
    ['has opened', true],
  ])('is not one the user %s while the message waited for its turn', async (_how, done) => {
    const h = harness()
    h.slotsFull()
    h.message()
    await h.tick()
    h.click()
    if (done) await h.opened()
    else await h.tick()
    await h.freeSlot()
    if (!done) await h.opened()
    expect(h.noteAutoOpened).not.toHaveBeenCalled()
  })

  it("is not one the user brought back from a chat", async () => {
    const h = harness()
    h.bringBack()
    await h.opened()
    expect(h.noteAutoOpened).not.toHaveBeenCalled()
  })

  it.each(['batch', 'retries'] as const)('is not one the user was opening before the restore listed it (%s)', async (by) => {
    const h = harness()
    h.click()
    await h.tick()
    h.message()
    await h.tick()
    h.listed(by)
    await h.opened()
    expect(h.noteAutoOpened).not.toHaveBeenCalled()
  })

  it.each(['is opening', 'has opened'])('is one its restore %s, the list emptied as the open ends', async (how) => {
    const h = harness()
    h.slotsFull()
    h.message()
    await h.tick()
    h.restore('batch')
    if (how === 'has opened') await h.opened()
    else await h.tick()
    h.listClearsAtEnd()
    await h.freeSlot()
    if (how === 'is opening') await h.opened()
    expect(h.noteAutoOpened.mock.calls).toEqual([['new']])
  })

  describe.each(['batch', 'retries'] as const)("is one Navide's own restore was bringing back (%s)", (by) => {
    it.each(['message', 'tool'] as const)('while it opens (%s)', async (asked) => {
      const h = harness()
      h.restore(by)
      await h.tick()
      h[asked]()
      await h.opened()
      expect(h.noteAutoOpened.mock.calls).toEqual([['new']])
    })

    it.each(['opened', 'swapped'] as const)('while the message waited for its turn (%s)', async (then) => {
      const h = harness()
      h.slotsFull()
      h.message()
      await h.tick()
      h.restore(by)
      await h[then]()
      await h.freeSlot()
      if (then === 'swapped') await h.opened()
      expect(h.noteAutoOpened.mock.calls).toEqual([['new']])
    })
  })
})
