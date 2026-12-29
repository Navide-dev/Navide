// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import ts from 'typescript'
import { describe, expect, it, vi } from 'vitest'
import { claudePickerLabel, liveModelCommand } from '../../lib/liveModelSwitch'
import * as keys from '../../lib/paneAnswerKeys'

// Reads the source like the other App.*.test.ts files: mounting App starts
// its backend and terminal lifecycles. The keys themselves are unit-tested in
// lib/__tests__/paneAnswerKeys.modelPicker.test.ts.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function block(start: string, end: string): string {
  const at = appSource.indexOf(start)
  expect(at, start).toBeGreaterThan(-1)
  return appSource.slice(at, appSource.indexOf(end, at))
}

const picker = block('async function setModelViaPicker(', '\n}\n')
const action = block("registerCommand('ui.pane.setModel'", '\n})\n')
const list = block("registerCommand('ui.pane.listModels'", '\n})\n')
const reader = block('async function readModelPickerChoices(', '\n}\n')

describe('cli_set_model: claude through the /model picker', () => {
  it('opens the bare picker, never /model <id>', () => {
    expect(picker).toContain("injectPane(paneId, '/model', 'set-model', true)")
    expect(picker).not.toContain('/model ${')
  })

  it('presses the computed keys only while the same picker is up', () => {
    expect(picker).toContain('modelPickerKeys(menu, label)')
    expect(picker).toContain('stillOn: stillOnModelPicker,')
    expect(picker).toContain("return switched === 'default' ? fallBack('saved-as-default') : null")
  })

  it('closes the picker with Esc before every fallback after it opened', () => {
    for (const reason of ['picker-not-shown', 'model-not-in-picker', 'picker-changed', 'keys-failed', 'switch-not-confirmed']) {
      expect(picker).toContain(`return cancel('${reason}')`)
    }
    expect(picker).toContain("await write('\\x1b')")
  })

  it('answers the "Switch model?" box with Yes only for the target, else Esc twice', () => {
    expect(picker).toContain('onModelSwitchConfirm(text) || sawResult()')
    expect(picker).toContain('modelConfirmKeys(confirm, label)')
    expect(picker).toContain('stillOn: stillOnModelSwitchConfirm,')
    for (const reason of ['confirm-not-matched', 'confirm-changed', 'confirm-keys-failed', 'confirm-not-confirmed']) {
      expect(picker).toContain(`return cancel('${reason}', 2)`)
    }
  })

  it('logs one [set-model] line per fallback with the screen shape only, never its text', () => {
    expect(picker).toContain("console.warn('[set-model]', JSON.stringify({ fallback: reason, waitedMs: Date.now() - startedAt, ...modelSwitchDiagnostic(lastScreen) }))")
    expect(picker.match(/console\./g)).toHaveLength(1)
    // lastScreen is only assigned and handed to the shape reader.
    expect(picker.match(/lastScreen/g)).toHaveLength(4)
    expect(picker).toContain("return fallBack('model-not-in-picker')")
    expect(picker).toContain("return fallBack('pane-not-ready')")
    expect(picker).toContain('    return fallBack(reason)\n')
    // Every other return of a reason goes through cancel, which logs it.
    expect(picker).not.toMatch(/return '[a-z-]+'/)
  })

  it('waits longer for the result after Yes than after the picker keys', () => {
    expect(appSource).toContain('const MODEL_PICKER_WAIT_MS = 3000')
    expect(appSource).toContain('const MODEL_CONFIRM_WAIT_MS = 5000')
    expect(picker).toContain('done = await waitFor(sawResult, MODEL_CONFIRM_WAIT_MS)')
    expect(picker).toContain('let done = await waitFor((text) => onModelSwitchConfirm(text) || sawResult())\n')
  })

  it('reads the result line from the whole screen, the boxes from the 25-row tail', () => {
    // A tall full-screen pane keeps the result line far above the tail
    // (lib/__tests__/paneAnswerKeys.modelResultScreen.test.ts).
    expect(picker).toContain('const resultScreen = () => (lastScreen = (ref.readScreenTail?.(MODEL_RESULT_SCREEN_LINES) as string | undefined) ?? \'\')')
    expect(picker).toContain('const sawResult = () => (switched = modelSwitchResult(resultScreen())) !== null')
    expect(picker).toContain('const screen = () => (lastScreen = (ref.readScreenTail?.(AWAITING_SCREEN_LINES) as string | undefined) ?? \'\')')
    expect(picker.match(/modelSwitchResult\(/g)).toHaveLength(1)
  })

  it('answers picker, slash or restart, and falls back to the restart with its reason', () => {
    expect(action).toContain("if (pane.agentKey === 'claude' && !effort) {")
    expect(action).toContain("return { ok: true, method: 'picker', paneId: pane.id }")
    expect(action).toContain('const command = fallback ? null : liveModelCommand(pane.agentKey, model, effort)')
    expect(action).toContain("return { ok: true, method: 'slash', paneId: pane.id }")
    expect(action).toContain("fallback ? { ok: true, method: 'restart', paneId, fallback }")
    expect(action.indexOf('setModelViaPicker(')).toBeLessThan(action.indexOf('rebuildPaneViaResume('))
  })
})

// Run as written on a picker whose Fable row is marked, IO replaced.
describe('cli_set_model: a model that draws on extra usage', () => {
  const PICKER = [
    ' Select model', '',
    ' ❯ 1.  Opus 5.5 ✔   For complex work',
    '   2.  Fable 5.2    Most capable · uses extra usage',
    '   3.  Opus 5.5 (1M context)   Long sessions · uses extra usage', '',
    ' Enter to set as default · s to use this session only · Esc to cancel',
  ].join('\n')

  /** `shown`: what each opening of the picker puts up, the last one again after that. */
  async function ask(args: Record<string, unknown>, shown: string | string[] = PICKER, agentKey = 'claude') {
    let screen = ''
    const screens = [shown].flat()
    let opened = 0
    const sent: string[] = []
    const pane = { id: 'p1', realized: true, agentKey, model: 'opus', effort: '' }
    const rebuild = vi.fn(async (_id: string, _opts: unknown) => undefined)
    const scope: Record<string, unknown> = {
      ...keys, claudePickerLabel, liveModelCommand, AWAITING_SCREEN_LINES: 25, ANSWER_STEP_GAP_MS: 0,
      MODEL_PICKER_WAIT_MS: 50, MODEL_CONFIRM_WAIT_MS: 50, MODEL_PICKER_POLL_MS: 0,
      panes: { value: [pane] }, paneRefs: { p1: { sessionId: 't1', displayStatus: 'idle', readScreenTail: () => screen } },
      sleep: () => new Promise((r) => setTimeout(r, 0)), TERMINAL_AGENT_KEY: 'terminal', SIGN_IN_PANE_INPUT_REFUSAL: '',
      workspaceTrustShown: () => false, userDialogShown: () => false, userDialogNotPicker: () => false,
      acp: { owns: () => false }, messagingHoldKey: () => null, modelSwitchingPanes: new Set(),
      missingPaneIdMessage: () => '', unknownPaneIdError: () => new Error('unknown'), rebuildPaneViaResume: rebuild,
      injectPane: async () => { screen = screens[Math.min(opened++, screens.length - 1)]; return true },
      backend: { send: async (_type: string, payload: { data: string }) => {
        sent.push(payload.data)
        if (payload.data === '\x1b') screen = ''
        if (payload.data === 's') screen = ' ⎿  Set model to Fable 5.2 for this session only'
        return { ok: true }
      } },
    }
    const handler = action.slice(action.indexOf('async (args)'))
    const js = ts.transpileModule(`${picker}\n}\n${reader}\n}\nconst handler = ${handler}\n}`, {
      compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None },
    }).outputText
    const run = new Function(...Object.keys(scope), `${js}\nreturn handler`)(...Object.values(scope))
    return { result: await run({ paneId: 'p1', ...args }), sent, pane, rebuild, opened: () => opened }
  }

  it.each([{ model: 'fable' }, { model: 'fable', effort: 'high' }, { model: 'opus[1m]' }, { model: 'fable', restart: false }])(
    'is refused for %j: the picker is left, nothing restarts, the model stays', async (args) => {
      const { result, sent, pane, rebuild } = await ask(args)
      expect(result).toMatchObject({ ok: false, error_code: 'model-extra-usage' })
      expect(sent).toEqual(['\x1b'])
      expect(rebuild).not.toHaveBeenCalled()
      expect(pane.model).toBe('opus')
    })

  it('is switched to when the user picks it at the computer', async () => {
    const { result, sent } = await ask({ model: 'fable', atComputer: true })
    expect(result).toMatchObject({ ok: true, method: 'picker' })
    expect(sent).toContain('s')
  })

  // As an agent, a chat (it asks for no restart) and a switch with an effort
  // ask; a phone has no request of its own.
  const asks = (model: string) => [{ model }, { model, restart: false }, { model, effort: 'high' }]
  const UNMARKED = PICKER.replaceAll(' · uses extra usage', '')
  const NO_1M = PICKER.split('\n').filter((l) => !l.includes('1M context')).join('\n')

  it.each([
    ...asks('claude-opus-4-1').map((args) => ['the picker marks a row and lists no such model', args, PICKER] as const),
    ...asks('opus[1m]').map((args) => ['it has no 1M row and only another model is marked', args, NO_1M] as const),
  ])('is refused when %s: %j', async (_when, args, shown) => {
    const { result, pane, rebuild } = await ask(args, shown)
    expect(result).toMatchObject({ ok: false, error_code: 'model-extra-usage' })
    expect(rebuild).not.toHaveBeenCalled()
    expect(pane.model).toBe('opus')
    expect((await ask({ ...args, restart: undefined, atComputer: true }, shown)).result).toMatchObject({ ok: true })
  })

  it.each([
    ['nothing is marked and it is not listed', 'claude-opus-4-1', UNMARKED],
    ['nothing is marked, a 1M one', 'opus[1m]', UNMARKED],
  ])('is switched to as before when %s', async (_when, model, shown) => {
    const { result, rebuild } = await ask({ model }, shown)
    expect(result).toMatchObject({ ok: true, method: 'restart' })
    expect(rebuild).toHaveBeenCalledTimes(1)
  })

  it.each([...asks('claude-opus-4-1'), ...asks('fable'), ...asks('opus[1m]')])(
    'is not switched to when the picker does not come up twice: %j', async (args) => {
      const { result, pane, rebuild, opened } = await ask(args, '')
      expect(result).toMatchObject({ ok: false, error_code: 'picker-not-shown' })
      expect(opened()).toBe(2)
      expect(rebuild).not.toHaveBeenCalled()
      expect(pane.model).toBe('opus')
      expect((await ask({ ...args, restart: undefined, atComputer: true }, '')).result).toMatchObject({ ok: true, method: 'restart' })
    })

  it.each(asks('fable'))('is read on the second try, and still refused when marked: %j', async (args) => {
    const { result, rebuild } = await ask(args, ['', PICKER])
    expect(result).toMatchObject({ ok: false, error_code: 'model-extra-usage' })
    expect(rebuild).not.toHaveBeenCalled()
  })

  it.each([{ model: 'claude-opus-5-5' }, { model: 'claude-opus-5-5', effort: 'high' }])('is switched to once the second try shows it unmarked: %j', async (args) => {
    const { result, rebuild } = await ask(args, ['', PICKER])
    expect(result).toMatchObject({ ok: true, method: 'restart' })
    expect(rebuild).toHaveBeenCalledTimes(1)
  })

  it('is not taken for free on a picker painted halfway', async () => {
    const half = PICKER.split('\n').slice(0, PICKER.split('\n').findIndex((l) => l.includes('Fable'))).join('\n')
    expect(keys.onModelPicker(half)).toBe(true)
    for (const [shown, code] of [[[half, PICKER], 'model-extra-usage'], [half, 'picker-not-shown']] as const) {
      const { result, pane, rebuild } = await ask({ model: 'fable' }, typeof shown === 'string' ? shown : [...shown])
      expect(result).toMatchObject({ ok: false, error_code: code })
      expect(rebuild).not.toHaveBeenCalled()
      expect(pane.model).toBe('opus')
    }
  })

  it('may stay on the model the pane is on, picker or not', async () => {
    expect((await ask({ model: 'opus', effort: 'high' }, '')).result).toMatchObject({ ok: true, method: 'restart' })
  })

  it('is no question on another CLI', async () => {
    const { result, sent } = await ask({ model: 'fable', effort: 'high' }, '', 'codex')
    expect(result).toMatchObject({ ok: true, method: 'restart' })
    expect(sent).toEqual([])
  })

  it('leaves every other model alone, restarts included', async () => {
    expect((await ask({ model: 'claude-opus-5-5' })).sent).toContain('s')
    const { result, rebuild } = await ask({ model: 'opus', effort: 'high' })
    expect(result).toMatchObject({ ok: true, method: 'restart' })
    expect(rebuild).toHaveBeenCalledTimes(1)
  })
})

describe('cli_set_model: the message queue is held during the switch', () => {
  const gate = block('function messagingHoldKey(', '\n}\n')

  it('holds every message to a pane while its switch runs', () => {
    expect(gate).toContain("if (modelSwitchingPanes.has(paneId)) return 'model-switch'")
  })

  it('marks the pane after the idle check and always releases it', () => {
    const add = action.indexOf('modelSwitchingPanes.add(pane.id)\n  try {')
    expect(add).toBeGreaterThan(action.indexOf("refuse('pane-busy'"))
    expect(add).toBeLessThan(action.indexOf('setModelViaPicker('))
    expect(action).toContain('} finally {\n    modelSwitchingPanes.delete(pane.id)\n  }')
  })
})

describe('cli_set_model: whose restart it is', () => {
  it('is the user\'s only when the backend says so', () => {
    expect(action.slice(action.indexOf('rebuildPaneViaResume('))).toContain('byUser: a.byUser,')
  })
})

describe('cli_set_model: restart: false never restarts', () => {
  it('refuses with needs-restart before any rebuild, naming the fallback', () => {
    const at = action.indexOf("if (a.restart === false) return refuse('needs-restart'")
    expect(at).toBeGreaterThan(-1)
    expect(at).toBeLessThan(action.indexOf('rebuildPaneViaResume('))
    expect(at).toBeGreaterThan(action.indexOf('const command = fallback ? null'))
  })
})

describe('ui.pane.listModels: the models a claude pane\'s own picker lists', () => {
  it('reads an idle claude pane only, holding its queue while the picker is up', () => {
    expect(list).toContain("if (pane.agentKey !== 'claude') return refuse('unsupported'")
    expect(list).toContain("refuse('pane-busy'")
    expect(list.indexOf('modelSwitchingPanes.add(pane.id)')).toBeGreaterThan(list.indexOf("refuse('pane-busy'"))
    expect(list).toContain('} finally {\n    modelSwitchingPanes.delete(pane.id)\n  }')
  })

  it('opens the bare picker, reads the one open now, and closes it with Esc', () => {
    expect(reader).toContain("injectPane(paneId, '/model', 'set-model', true)")
    expect(reader).toContain('latestModelPicker(')
    expect(reader).toContain('modelPickerChoices(')
    expect(reader).toContain("write('\\x1b')")
    // A failed inject may still have left "/model" in the input box (as in setModelViaPicker).
    expect(reader).toMatch(/if \(!\(await injectPane\(paneId, '\/model', 'set-model', true\)\)\) \{\n\s+await write\('\\x1b'\)/)
  })

  it('sends no Esc into a turn that started, or a prompt that came up, instead of the picker', () => {
    expect(reader).toContain("if (!choices && (ref.displayStatus === 'running' || ref.displayStatus === 'awaiting')) return null")
    expect(reader.indexOf("ref.displayStatus === 'awaiting'")).toBeLessThan(reader.lastIndexOf("await write('\\x1b')"))
    expect(reader).not.toContain("'s'")
    expect(reader).not.toContain("'\\r'")
  })

  it('answers ids the switch takes, rows no id names left out', () => {
    expect(list).toContain('claudeModelId(')
  })
})
