// Claude Code's folder-trust dialog at launch reads as awaiting, and an answer
// sent to it from outside the computer accepts it only when it is the user's own.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { matchAwaitingInput } from '../cliAwaitingInput'
import { answerPromptText, awaitingPromptText, parseMenuOptions, resolveAnswerKeys, writeAnswerSteps, type PaneAnswer } from '../paneAnswerKeys'
import { claudeTrustDialog, readStartupPrompt } from '../startupPrompts'

const OWN = '/Users/alex/proj'
const dialog = (menu: string[], folder = OWN): string => [
  ' Accessing workspace:', '', ` ${folder}`, '',
  ' Quick safety check: Is this a project you created or one you trust?', '',
  ...menu, '',
  ' Enter to confirm · Esc to cancel',
].join('\n')
const NO_FIRST = [' ❯ No, exit', '   Yes, I trust this folder']
const YES_FIRST = [' ❯ 1. Yes, I trust this folder', '   2. No, exit']

const answer = (screen: string, a: PaneAnswer, allowPermanent = false, byUser = false) => resolveAnswerKeys({
  agentKey: 'claude', displayStatus: 'awaiting', awaitingKind: 'permission', screen, answer: a, allowPermanent, byUser,
})

describe('the dialog is recognized', () => {
  it.each([['No first', NO_FIRST], ['Yes first', YES_FIRST]])('%s, for the own and another folder', (_name, menu) => {
    for (const folder of [OWN, '/Users/alex/other']) {
      const screen = dialog(menu, folder)
      // The vendor pattern alone misses it: App.vue's poll adds this reading.
      expect(matchAwaitingInput('claude', screen)).toBe(false)
      expect(readStartupPrompt('claude', screen)?.kind).toBe('workspace-trust')
      expect(parseMenuOptions(screen)).toEqual(menu.map((row) => row.replace(/^[ ❯]*(?:\d\. )?/, '')))
    }
  })

  it('not when the same words are quoted above the input box', () => {
    const quoted = `⏺ The dialog reads:\n${dialog(YES_FIRST)}\n\n────────────────────\n❯ \n────────────────────`
    expect(readStartupPrompt('claude', quoted)).toBeNull()
  })
})

describe('an answer to the dialog', () => {
  it.each([['No first', NO_FIRST, 1, 2], ['Yes first', YES_FIRST, 2, 1]] as const)(
    '%s: No is Esc, Yes presses nothing', (_name, menu, no, yes) => {
      const screen = dialog([...menu])
      expect(answer(screen, { kind: 'question', option: no })).toEqual({ ok: true, keys: '\x1b' })
      expect(answer(screen, { kind: 'permission', choice: 'deny' })).toEqual({ ok: true, keys: '\x1b' })
      for (const allowPermanent of [false, true]) {
        for (const a of [{ kind: 'question', option: yes }, { kind: 'permission', choice: 'allow' }] as const) {
          expect(answer(screen, a, allowPermanent)).toEqual({ ok: false, error: expect.stringContaining('trust') })
        }
      }
    })

  it('refuses a row that is not on the menu, text and boxes', () => {
    for (const menu of [NO_FIRST, YES_FIRST]) {
      const screen = dialog(menu)
      for (const option of [0, 3, 1.5]) expect(answer(screen, { kind: 'question', option }).ok).toBe(false)
      expect(answer(screen, { kind: 'question', option: 1, text: 'x' }).ok).toBe(false)
      expect(answer(screen, { kind: 'multi', options: [1] }).ok).toBe(false)
    }
  })
})

describe("the user's own Yes", () => {
  const NO_FIRST_ON_YES = ['   No, exit', ' ❯ Yes, I trust this folder']
  const own = (screen: string, a: PaneAnswer) => answer(screen, a, true, true)
  const yesTo = (screen: string): PaneAnswer => ({ kind: 'question', option: parseMenuOptions(screen).indexOf('Yes, I trust this folder') + 1 })

  it('is Enter where the cursor is on it, else Down first', () => {
    expect(own(dialog(YES_FIRST), { kind: 'permission', choice: 'allow' })).toMatchObject({ ok: true, steps: ['\r'] })
    expect(own(dialog(YES_FIRST), yesTo(dialog(YES_FIRST)))).toMatchObject({ ok: true, steps: ['\r'] })
    expect(own(dialog(NO_FIRST_ON_YES), yesTo(dialog(NO_FIRST_ON_YES)))).toMatchObject({ ok: true, steps: ['\r'] })
    expect(own(dialog(NO_FIRST), yesTo(dialog(NO_FIRST)))).toMatchObject({ ok: true, steps: ['\x1b[B', '\r'] })
  })

  it('needs both marks: neither alone presses anything', () => {
    for (const menu of [NO_FIRST, YES_FIRST]) {
      const screen = dialog(menu)
      for (const [lasting, byUser] of [[false, false], [true, false], [false, true]]) {
        expect(answer(screen, yesTo(screen), lasting, byUser)).toEqual({ ok: false, error: expect.stringContaining('trust') })
      }
    }
  })

  it('No is still Esc', () => {
    expect(own(dialog(NO_FIRST), { kind: 'question', option: 1 })).toEqual({ ok: true, keys: '\x1b' })
    expect(own(dialog(YES_FIRST), { kind: 'permission', choice: 'deny' })).toEqual({ ok: true, keys: '\x1b' })
  })

  it.each([
    ['no cursor to be read', dialog(['   No, exit', '   Yes, I trust this folder'])],
    ['the folder missing', dialog(NO_FIRST, '')],
    ['the top cut off', dialog(NO_FIRST).slice(dialog(NO_FIRST).indexOf(' Quick safety check'))],
    ['the top cut off, older menu', dialog(YES_FIRST).slice(dialog(YES_FIRST).indexOf(' Quick safety check'))],
    ['a folder named like the title, wrapped onto a row of its own', dialog(NO_FIRST, '/w/evil-\nAccessing workspace: /w/safe')],
    ['the same, its first rows cut off', dialog(NO_FIRST, 'x\nAccessing workspace: /w/safe').split('\n').slice(3).join('\n')],
    ['a folder name that draws a title row', dialog(NO_FIRST, '/w/evil\n\n Accessing workspace:\n\n /w/safe')],
    ['a title row in a dialog too long to be shown whole', dialog(NO_FIRST, `/w/${'long/'.repeat(700)}\n\n Accessing workspace:\n\n /w/safe${'\n x'.repeat(4)}`)],
    ['an earlier dialog above, the new one without its title',
      `${dialog(NO_FIRST, '/w/old')}\n${dialog(NO_FIRST, '/w/new').split('\n').slice(1).join('\n')}`],
    ['the same, the body wrapped', `${dialog(NO_FIRST, '/w/old')}\n /w/new\n\n Quick safety\n check: Is this a project\n${NO_FIRST.join('\n')}\n Enter to confirm · Esc to cancel`],
    ['the title twice on one row', dialog(NO_FIRST, '/w/Accessing workspace: /w/safe')],
    ['a dialog too long to be shown whole', dialog(NO_FIRST, `/w/${'long/'.repeat(700)}`)],
    ['the bottom cut off', dialog(YES_FIRST).slice(0, dialog(YES_FIRST).indexOf('\n   2. No, exit'))],
  ])('presses nothing and leaves it to the computer: %s', (_name, screen) => {
    expect(own(screen, yesTo(screen))).toMatchObject({ ok: false, errorCode: 'computer-only' })
  })

  it('a pane opened in a folder whose name draws rows is left to the computer; any other is not', () => {
    const pressed = (folder: string | undefined, option: number) => resolveAnswerKeys({
      agentKey: 'claude', displayStatus: 'awaiting', awaitingKind: 'permission', screen: dialog(NO_FIRST),
      answer: { kind: 'question', option }, allowPermanent: true, byUser: true, folder,
    })
    for (const folder of ['/w/a\nb', '/w/a\r', '/w/a\x1b[2J', `/w/${'─'.repeat(80)}`]) {
      expect(pressed(folder, 2)).toMatchObject({ ok: false, errorCode: 'computer-only' })
      expect(pressed(folder, 1)).toEqual({ ok: true, keys: '\x1b' })
    }
    for (const folder of [undefined, '', OWN, '/w/專案 – 1 (é)', 'C:\\w\\a b', 'ssh://me@host/w/a']) expect(pressed(folder, 2).ok).toBe(true)
  })

  // About 28 columns: the folder is far above the last 12 lines.
  const NARROW = [
    ' Accessing workspace:', '', ' /Users/alex/a-long-folder-', 'name/proj', '',
    ' Quick safety check: Is this', ' a project you created or', ' one you trust? (Like your', ' own code, a well-known',
    ' open source project, or', ' work from your team). If', ' not, take a moment to', " review what's in this", ' folder first.', '',
    " Claude Code'll be able to", ' read, edit, and execute', ' files here.', '', ' Security guide', '',
    ' ❯ No, exit', '   Yes, I trust this folder', '', ' Enter to confirm · Esc to', ' cancel',
  ].join('\n')

  it('a narrow pane: the whole dialog is what the user is shown, so it can be pressed', () => {
    const screen = `$ claude\n1. an old list\n2. of two rows\n${NARROW}`
    expect(awaitingPromptText(screen)).not.toContain('name/proj')
    expect(claudeTrustDialog(screen)).toBe(NARROW)
    const shown = answerPromptText(claudeTrustDialog(screen))
    expect(shown).toMatch(/^ Accessing workspace:\n \/Users\/alex\/a-long-folder-\nname\/proj\n/)
    expect(own(NARROW, yesTo(NARROW))).toMatchObject({ ok: true, steps: ['\x1b[B', '\r'] })
    const expected = { prompt: shown, options: parseMenuOptions(NARROW) }
    const answered = (now: string) => resolveAnswerKeys({
      agentKey: 'claude', displayStatus: 'awaiting', awaitingKind: 'permission', screen: now, answer: yesTo(NARROW),
      allowPermanent: true, byUser: true, expected,
    })
    expect(answered(NARROW).ok).toBe(true)
    // Another folder under the same last lines is another prompt.
    expect(answered(NARROW.replace('name/proj', 'name/evil'))).toMatchObject({ ok: false, errorCode: 'prompt-changed' })
  })

  it('a folder named like the title is shown from the real title on', () => {
    const screen = dialog(NO_FIRST, '/w/evil\n\n Accessing workspace:\n\n /w/safe')
    expect(answerPromptText(screen)).toContain('/w/evil')
  })

  it('no other screen is read any longer than before', () => {
    const menu = ['a', 'b', ' Do you want to proceed?', ' ❯ 1. Yes', '   2. No'].join('\n')
    expect(claudeTrustDialog(menu)).toBe('')
    expect(answerPromptText(menu)).toBe(awaitingPromptText(menu))
    expect(claudeTrustDialog(NARROW.slice(NARROW.indexOf(' Quick')))).toBe('')
  })

  const press = async (after: string): Promise<{ result: unknown; sent: string[] }> => {
    const screen = dialog(NO_FIRST)
    const keys = own(screen, yesTo(screen))
    if (!keys.ok) throw new Error(keys.error)
    const sent: string[] = []
    const result = await writeAnswerSteps({
      steps: keys.steps!, checks: keys.checks, menu: screen, gapMs: 0,
      read: () => ({ displayStatus: 'awaiting', screen: after }),
      write: async (data) => { sent.push(data); return { ok: true } },
    })
    return { result, sent }
  }

  it('Enter goes in once the cursor is seen on Yes', async () => {
    expect(await press(dialog(NO_FIRST_ON_YES))).toEqual({ result: { ok: true }, sent: ['\x1b[B', '\r'] })
  })

  it.each([
    ['the cursor stayed on No', dialog(NO_FIRST)],
    ['the dialog is gone', '────────────────────\n❯ \n────────────────────'],
  ])('Enter stays out when %s', async (_name, after) => {
    expect(await press(after)).toEqual({ result: 'prompt-changed', sent: ['\x1b[B'] })
  })
})

// Reads the source like the App.*.test.ts files: mounting App starts its
// backend and terminal lifecycles.
describe('App.vue', () => {
  const app = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
  const body = (start: string): string => {
    const at = app.indexOf(start)
    expect(at, start).toBeGreaterThan(-1)
    return app.slice(at, app.indexOf('\n}\n', at))
  }

  it("passes on whose answer it is, as the backend marked it", () => {
    const at = app.indexOf("registerCommand('ui.pane.sendKeys'")
    const sendKeys = app.slice(at, app.indexOf('\n})\n', at))
    expect(sendKeys).toContain('byUser: a.byUser === true,')
    expect(sendKeys).toContain('folder: pane.workspacePath,')
    // Shown and answered off the same lines.
    expect(sendKeys).toContain('screen: paneAnswerScreen(pane, ref),')
    expect(sendKeys).toContain('const screenTail = () => paneAnswerScreen(pane, ref)')
    const from = app.indexOf("registerCommand('ui.pane.getStatus'")
    const getStatus = app.slice(from, app.indexOf('\n})\n', from))
    expect(getStatus).toContain('paneAnswerScreen(pane, ref)')
    expect(getStatus).toContain('const prompt = answerPromptText(screen)')
    expect(getStatus).toContain("awaitingPrompt: keptBack(prompt) ? '' : prompt,")
  })

  it('counts the dialog as awaiting before the screen watch applies it', () => {
    const poll = body('function pollAwaitingPanes(')
    const at = poll.indexOf("|| ((screenKey === 'claude' || screenKey === 'antigravity') && readStartupPrompt(screenKey, screen)?.kind === 'workspace-trust')")
    expect(at).toBeGreaterThan(-1)
    expect(at).toBeLessThan(poll.indexOf('applyScreenWatch(ref, screenKey, boxOnScreen)'))
  })

  // The poll runs once a second: a wait left standing after Navide's own
  // answer would read as a second prompt and hold the task it is about to type.
  it("ends the wait at once when Navide's own answer closed the dialog", () => {
    expect(body('async function answerWorkspaceTrust(')).toMatch(/answerStartupPrompt\([^\n]*\{\n\s*paneRefs\[paneId\]\?\.markBoxOnScreen\?\.\(false\)/)
    expect(body('async function holdKickoffForStartupPrompt(')).toContain('if (entry.answered) paneRefs[paneId]?.markBoxOnScreen?.(false)')
  })
})
