// @vitest-environment node
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'
import { computed, ref } from 'vue'
import { CARRIED_DRAFT_TIMEOUT_MS, createCarriedDrafts, type SwitchCarry } from '../../lib/switchCarryOver'

// The bottom line of a pane's header, from App.vue's own paneSubtitle, while the
// text typed before an account switch waits to go back into its input box.
const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)

const HINT = 'cli-account.draft-waiting'
const USUAL = 'Codex · role · label.manual'

/** The named function of App.vue, run as it is. */
function appFunction<T>(name: string, scope: Record<string, unknown>): T {
  const fn = ast.statements.find((n) => ts.isFunctionDeclaration(n) && n.name?.text === name)!
  const js = ts.transpileModule(fn.getText(ast), { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
  return new Function(...Object.keys(scope), `${js}\nreturn ${name}`)(...Object.values(scope)) as T
}

function header(pane: Partial<{ id: string; realized: boolean }> = {}, preparing = '') {
  const carriedDrafts = createCarriedDrafts()
  const scope: Record<string, unknown> = {
    carriedDrafts, richViewPanes: new Set(), paneWaitingForSessionId: () => false, panePreparationLabel: () => preparing,
    agentSpecs: [{ agentKey: 'codex', label: 'Codex' }], roleLabel: () => 'role',
    stagesApi: { stageById: { value: {} } }, builtinTextForUi: (s: string) => s, i18n: { global: { t: (key: string) => key } },
  }
  const paneSubtitle = appFunction<(p: object) => string>('paneSubtitle', scope)
  const p = ref({ id: 'p', agentKey: 'codex', roleKey: 'r', origin: 'manual', stageId: '', realized: true, preparationStatus: 'ready', ...pane })
  // As a template reads it: again only when something it depends on changed.
  const line = computed(() => paneSubtitle(p.value))
  const tick = (now: number, how: { ready?: boolean; typed?: boolean } = {}): string[] => {
    const kept: string[] = []
    carriedDrafts.tick(now, { typedIn: () => !!how.typed, ready: () => !!how.ready, put: () => true, keep: (id) => { kept.push(id) } })
    return kept
  }
  return { carriedDrafts, line, tick, p }
}

describe('the header line of a pane whose unsent text is on its way back', () => {
  it('says so while it waits, and is itself again once the text is back', () => {
    const h = header()
    expect(h.line.value).toBe(USUAL)
    h.carriedDrafts.arm('p', 'half a line', 0)
    expect(h.line.value).toBe(HINT)
    h.tick(1_000)
    expect(h.line.value).toBe(HINT)
    h.tick(2_000, { ready: true })
    expect(h.line.value).toBe(USUAL)
  })

  it('is itself again when the text went to Messages instead', () => {
    for (const [now, how] of [[1_000, { typed: true }], [CARRIED_DRAFT_TIMEOUT_MS, {}]] as const) {
      const h = header()
      h.carriedDrafts.arm('p', 'half a line', 0)
      expect(h.line.value).toBe(HINT)
      expect(h.tick(now, how)).toEqual(['p'])
      expect(h.line.value).toBe(USUAL)
    }
  })

  it('says nothing for a pane with no text of its own on the way', () => {
    const h = header()
    h.carriedDrafts.arm('other', 'half a line', 0)
    expect(h.line.value).toBe(USUAL)
  })

  it('follows the pane to the id it has after another restart', () => {
    const h = header()
    h.carriedDrafts.arm('p', 'half a line', 0)
    expect(h.line.value).toBe(HINT)
    h.carriedDrafts.rekey('p', 'p2', 1_000)
    expect(h.line.value).toBe(USUAL)
    h.p.value.id = 'p2'
    expect(h.line.value).toBe(HINT)
  })

  it('leaves nothing behind on a pane rebuilt again while it waits, or closed', () => {
    const h = header()
    h.carriedDrafts.arm('p', 'half a line', 0)
    h.carriedDrafts.rekey('p', 'p2', 1_000)
    Object.assign(h.p.value, { id: 'p2', formerPaneIds: ['p'] })
    expect(h.line.value).toBe(HINT)
    h.tick(2_000, { ready: true })
    expect(h.line.value).toBe(USUAL)
    // Closed: nothing is ready for it any more, and it is given up in time.
    h.carriedDrafts.arm('p2', 'half a line', 3_000)
    expect(h.tick(3_000 + CARRIED_DRAFT_TIMEOUT_MS)).toEqual(['p2'])
    expect(h.carriedDrafts.has('p2')).toBe(false)
    expect(h.carriedDrafts.size()).toBe(0)
  })

  it('leaves the line of a pane that is not running alone', () => {
    const h = header({ realized: false })
    h.carriedDrafts.arm('p', 'half a line', 0)
    expect(h.line.value).toBe(USUAL)
  })

  it('keeps saying so while the pane already reads ready', () => {
    const h = header({}, 'ready')
    expect(h.line.value).toBe(`${USUAL} · ready`)
    h.carriedDrafts.arm('p', 'half a line', 0)
    for (let now = 1_000; now <= 90_000; now += 1_000) {
      h.tick(now)
      expect(h.line.value).toBe(HINT)
    }
    h.tick(91_000, { ready: true })
    expect(h.line.value).toBe(`${USUAL} · ready`)
  })

  /** App.vue's rebuildCarrying over a restart that `reopen` stands for. */
  function restart(draft: SwitchCarry['draft'], reopen: (h: ReturnType<typeof header>, opts: { heldBeforeKill: () => boolean; onReplaced: (id: string) => void }) => Promise<string | undefined>) {
    const h = header()
    const kept: string[] = []
    const rebuildCarrying = appFunction<(...args: unknown[]) => Promise<string | undefined>>('rebuildCarrying', {
      carriedDrafts: h.carriedDrafts, sendUnreadReplies: async () => {}, unrestoredCarries: new Map(), leftByTwin: () => false, joinedToTwin: () => false,
      takeSwitchCarry: () => ({ draft, question: false, background: [], inTurn: false }), leftoverStash: { entries: { value: [] }, clearPane: () => {}, add: () => {} },
      keepCarriedDraft: (id: string) => { kept.push(id) }, panes: { value: [] }, promptSafeAccountName: () => 'Work', cliProfilesApi: {},
      restoreSwitchCarry: (id: string, carry: SwitchCarry) => { if (carry.draft?.exact) h.carriedDrafts.arm(id, carry.draft.text, 0) },
      rebuildPaneViaResume: (_id: string, opts: Parameters<typeof reopen>[1]) => reopen(h, opts),
    })
    return { h, kept, run: () => rebuildCarrying('p', {}, 'work', { whole: true }) }
  }

  it('says so from the moment the text is taken, over the pane that takes the place of the old one', async () => {
    const seen: string[] = []
    const r = restart({ text: 'half a line', exact: true }, async (h, opts) => {
      seen.push(h.line.value)
      expect(opts.heldBeforeKill()).toBe(false)
      seen.push(h.line.value) // the old CLI is being stopped
      Object.assign(h.p.value, { id: 'p2', formerPaneIds: ['p'] })
      seen.push(h.line.value) // the new one is starting
      opts.onReplaced('p2')
      seen.push(h.line.value)
      h.tick(1_000, { ready: true })
      seen.push(h.line.value) // back in the box, whatever the restart still has to do
      return undefined
    })
    await r.run()
    expect(seen).toEqual([USUAL, HINT, HINT, HINT, USUAL])
    expect(r.h.line.value).toBe(USUAL)
  })

  it('is itself again when the restart fails or the pane was closed meanwhile, and the text went to Messages', async () => {
    for (const end of [async () => 'spawn-failed', async () => 'missing-pane', async () => { throw new Error('x') }]) {
      const r = restart({ text: 'half a line', exact: true }, async (h, opts) => { opts.heldBeforeKill(); expect(h.line.value).toBe(HINT); return end() })
      await r.run().catch(() => {})
      expect(r.kept).toEqual(['p'])
      expect(r.h.line.value).toBe(USUAL)
    }
  })

  it('says nothing of text that does not go back into the box, or when there was none', async () => {
    for (const draft of [null, { text: 'half a line', exact: false }]) {
      const r = restart(draft, async (h, opts) => { opts.heldBeforeKill(); expect(h.line.value).toBe(USUAL); opts.onReplaced('p'); return undefined })
      await r.run()
      expect(r.h.line.value).toBe(USUAL)
    }
  })
})
