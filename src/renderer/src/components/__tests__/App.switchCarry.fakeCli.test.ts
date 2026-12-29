// @vitest-environment node
import { spawn, type ChildProcess } from 'node:child_process'
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { createInterface } from 'node:readline'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { createPaneContinueRegistry } from '../../lib/paneContinueRegistry'
import { createCarriedDrafts, draftOfPanes, readCarriedDraft, switchCarryText, withOwedCarry } from '../../lib/switchCarryOver'
import { leftoverStash } from '../../lib/leftoverStash'
import { richPaneState } from '../../lib/richPaneState'

// The restart for real: a fake CLI in a process of its own is stopped and a
// second one resumes its conversation from disk. App.vue's own functions take
// along what the first one held.
const FAKE_CLI = `
const fs = require('node:fs')
const file = process.argv[2]
const said = () => JSON.parse(fs.readFileSync(file, 'utf8'))
let box = ''
const show = () => process.stdout.write(JSON.stringify({ box, said: said() }) + '\\n')
require('node:readline').createInterface({ input: process.stdin }).on('line', (line) => {
  const { insert, enter } = JSON.parse(line)
  if (insert) box += insert
  if (enter) { fs.writeFileSync(file, JSON.stringify([...said(), box])); box = '' }
  show()
})
show()
`

const NAMES = ['panesOnCli', 'paneBackgroundTaskIds', 'injectUnlessDialog', 'paneContinueState', 'switchTurnOpen', 'switchDraft', 'partlySentFromBox', 'unsentOnCli', 'takeSwitchCarry', 'restoreSwitchCarry', 'paneTakesDraft', 'keepCarriedDraft', 'rebuildCarrying', 'armPaneContinue']
const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)

interface Cli { proc: ChildProcess; state: { box: string; said: string[] }; send: (msg: object) => Promise<void> }

let dir = ''
const started: ChildProcess[] = []
beforeEach(() => { dir = mkdtempSync(join(tmpdir(), 'navide-fake-cli-')); leftoverStash.reset() })
afterEach(async () => {
  for (const proc of started.splice(0)) await stop(proc)
  rmSync(dir, { recursive: true, force: true })
})

function stop(proc: ChildProcess): Promise<void> {
  if (proc.exitCode !== null || proc.signalCode !== null) return Promise.resolve()
  return new Promise((done) => { proc.once('exit', () => done()); proc.kill() })
}

async function startCli(): Promise<Cli> {
  const proc = spawn(process.execPath, [join(dir, 'cli.cjs'), join(dir, 'session.json')], { stdio: ['pipe', 'pipe', 'inherit'] })
  started.push(proc)
  const waiting: Array<() => void> = []
  const cli: Cli = {
    proc,
    state: { box: '', said: [] },
    send: (msg) => new Promise((done) => { waiting.push(done); proc.stdin!.write(`${JSON.stringify(msg)}\n`) }),
  }
  await new Promise<void>((ready) => {
    waiting.push(ready)
    createInterface({ input: proc.stdout! }).on('line', (line) => { cli.state = JSON.parse(line); waiting.shift()?.() })
  })
  return cli
}

it('a restarted CLI goes on with its conversation, is told what was cut off, and has the typed text back unsent', async () => {
  writeFileSync(join(dir, 'cli.cjs'), FAKE_CLI)
  writeFileSync(join(dir, 'session.json'), '[]')
  const DRAFT = 'half a line\nand another'
  const first = await startCli()
  await first.send({ insert: 'build it', enter: true })
  await first.send({ insert: DRAFT })

  const panes = ref([{ id: 'p', agentKey: 'claude', usageLimitAt: null }])
  const clis: Record<string, Cli> = { p: first }
  const draftOf = (id: string): string => (id === 'p' ? DRAFT : clis[id].state.box)
  const scope: Record<string, unknown> = {
    window: globalThis, panes,
    paneRefs: new Proxy({}, {
      get: (_t, id: string) => clis[id] && {
        displayStatus: id === 'p' ? 'awaiting' : 'idle', unsentPrompt: () => draftOf(id), draftText: () => draftOf(id),
        trackedBackgroundTaskIds: () => (id === 'p' ? ['bash-1'] : []),
        insertText: (text: string) => { void clis[id].send({ insert: text }); return true },
      },
    }),
    paneScreenAgentKey: () => 'claude', paneVisibleScreen: (id: string) => clis[id].state.box, readComposerLine: (_agent: string, screen: string) => screen,
    switchHoldsDraft: (id: string) => !!clis[id].state.box, switchQuestionOpen: (id: string) => id === 'p', limitMenuShown: () => false, parkedOnResumeMenu: () => false, paneOnPaidLimitMenu: () => false, userDialogShown: () => false,
    paneIsDead: () => false, paneTurnActiveAt: new Map(), paneTurnCompleteAt: new Map(), paneTurnInterruptedAt: new Map(),
    draftOfPanes, readCarriedDraft, switchCarryText, withOwedCarry, leftoverStash, richPaneState, leftoverToast: vi.fn(), notifyRestore: { toast: vi.fn() },
    carriedDrafts: createCarriedDrafts(), carriedDraftTimer: null, switchCutBackground: new Map(), unrestoredCarries: new Map(),
    terminalTwins: () => [], joinedToTwin: () => false, leftByTwin: () => false, paneContinues: createPaneContinueRegistry(), paneContinueTimer: { id: null }, paneContinueTold: new Map(), loopFailoverResumeArmed: new Map(), loopResumeSending: new Set(), LOOP_LIMIT_POLL_MS: 20,
    messagingHoldKey: () => null, messaging: { queuedCountFor: () => 0 },
    acquireInjectionSlot: async () => {}, releaseInjectionSlot: () => {},
    injectPane: async (id: string, text: string) => { await clis[id].send({ insert: text, enter: true }); return true },
    i18n: { global: { t: (key: string, params?: object) => `${key} ${JSON.stringify(params ?? {})}` } },
    cliProfilesApi: {}, promptSafeAccountName: () => 'Work', sendUnreadReplies: async () => {},
    rebuildPaneViaResume: async (id: string, o: { heldBeforeKill: () => boolean; onReplaced: (id: string) => void }) => {
      if (o.heldBeforeKill()) return 'busy'
      await stop(clis[id].proc)
      clis.p2 = await startCli()
      panes.value = [{ ...panes.value[0], id: 'p2' }]
      o.onReplaced('p2')
      return undefined
    },
  }
  const selected = ast.statements.filter((n) => ts.isFunctionDeclaration(n) && NAMES.includes(n.name?.text ?? ''))
  expect(selected).toHaveLength(NAMES.length)
  const js = ts.transpileModule(selected.map((n) => n.getText(ast)).join('\n'), {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None },
  }).outputText
  const rebuildCarrying = new Function(...Object.keys(scope), `${js}\nreturn rebuildCarrying`)(...Object.values(scope)) as (...args: unknown[]) => Promise<string | undefined>

  expect(await rebuildCarrying('p', {}, 'work', { whole: true })).toBeUndefined()
  expect(first.proc.exitCode ?? first.proc.signalCode).not.toBeNull()
  expect(clis.p2.proc.pid).not.toBe(first.proc.pid)
  await vi.waitFor(() => expect(clis.p2.state.box).toBe(DRAFT), { timeout: 8_000 })
  const [before, told, ...more] = clis.p2.state.said
  expect(before).toBe('build it')
  expect(told).toContain('carry-question')
  expect(told).toContain('bash-1')
  expect(told).not.toContain(DRAFT)
  expect(more).toEqual([])
}, 20_000)
