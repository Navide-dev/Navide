// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import ts from 'typescript'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { parse } from 'vue/compiler-sfc'
import { applyScreenWatch, hasAwaitingPattern, matchAwaitingInput } from '../../lib/cliAwaitingInput'
import { readAccountMismatch } from '../../lib/accountMismatch'
import {
  askedByFormerRun, awaitingPromptText, boldMenuRow, CHOICE_ROW_LABELS, isChoiceRowVendor, parseMenuOptions, readsBoldCursor, resolveAnswerKeys, screenShowsPaidMenu, writeAnswerSteps,
} from '../../lib/paneAnswerKeys'
import { screenShowsResumeMenu } from '../../lib/paneRescue'
import {
  normalizeResumeMenuAuto, numberedMenuUp, resumeMenuAutoOption, resumeMenuModeFor, RESUME_MENU_AUTO_SETTING_KEY, RESUME_MENU_AUTO_WINDOW_MS,
  RESUME_MENU_MAX_PRESSES, RESUME_MENU_RETRY_MS, RESUME_MENU_SETTLE_MS,
} from '../../lib/resumeMenuAuto'
import { claudeTrustDialog, readStartupPrompt } from '../../lib/startupPrompts'

// 12-17: a pane Navide opened on its own (a message, a schedule, a chat's
// wake) answers Claude Code's resume menu as agentTeam.resumeMenuAuto says;
// a pane the user opens is always asked. App.vue is not practical to mount:
// these parse its wiring. The rule is unit tested in lib/__tests__/resumeMenuAuto.test.ts.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function block(startMarker: string, endMarker: string): string {
  const start = appSource.indexOf(startMarker)
  expect(start, `${startMarker} should exist`).toBeGreaterThan(-1)
  const end = appSource.indexOf(endMarker, start + startMarker.length)
  expect(end, `${endMarker} should exist after ${startMarker}`).toBeGreaterThan(-1)
  return appSource.slice(start, end)
}

describe('answering the resume menu of a pane opened automatically', () => {
  it('marks the opens a message, a schedule or a chat asks for', () => {
    expect(block('async function openPlaceholderForMessage(', '\n}\n')).toContain('noteAutoOpened(opened.id)')
    expect(block("registerCommand('ui.pane.open', async (args) => {", '\nregisterCommand(')).toContain('noteAutoOpened(opened.id)')
  })

  it('never marks an open the user made', () => {
    expect(appSource.match(/noteAutoOpened\(/g)).toHaveLength(4) // the definition, the two opens above and an account switch
  })

  it("does not mark a chat's Bring back now, which the user pressed (byUser)", () => {
    const viaMessage = block('async function openPlaceholderForMessage(', '\n}\n')
    expect(viaMessage).toContain('byUser = false,')
    expect(viaMessage).toContain("reason !== 'already-open' && !byUser) noteAutoOpened(opened.id)")
    const open = block("registerCommand('ui.pane.open', async (args) => {", '\nregisterCommand(')
    expect(open).toContain('openPlaceholderForMessage(paneId, required, byUser === true, ')
    expect(open).toContain("reason !== 'already-open' && byUser !== true) noteAutoOpened(opened.id)")
  })

  it('looks every second within the window after the open, and asks by default', () => {
    const poll = block('function pollAwaitingPanes(): void {', '\n}\n')
    // The key is refused on a pane whose badge does not read awaiting yet.
    expect(poll.indexOf('syncPaneResumeMenu(pane, screenKey, screen)')).toBeGreaterThan(poll.indexOf('applyScreenWatch(ref, screenKey, boxOnScreen)'))
    const sync = block('function syncPaneResumeMenu(', '\n}\n')
    expect(sync).toContain('RESUME_MENU_AUTO_WINDOW_MS')
    expect(sync).toContain("screenKey === 'claude' && resumeMenuUp(screen)")
    expect(sync).toContain('resumeMenuModeFor(opened.cause, normalizeResumeMenuAuto(settingsGet<string | null>(RESUME_MENU_AUTO_SETTING_KEY, null)))')
    // Pressed through the same guarded path as a chat's answer: a changed screen is not answered.
    expect(sync).toContain("invokeCommand('ui.pane.sendKeys'")
    expect(sync).toContain('expected: { prompt: awaitingPromptText(screen), options: parseMenuOptions(screen) }')
  })
})

// 12-26: an account switch of many panes answers the menu; a pane moved on its
// own, one on an API key account, a rescue and the user's own opens leave it to them.
describe('the resume menu after an account switch', () => {
  const SUMMARY_MENU = [
    ' This session is 12h 3m old and 354.4k tokens.',
    '',
    ' ❯ 1. Resume from summary (instant, recommended)',
    '   2. Resume full session as-is',
    '',
    ' Enter to confirm · Esc to cancel',
  ].join('\n')
  const CONVERSATION_MENU = [
    ' Resume this conversation?',
    '',
    ' This conversation has been inactive for 3d 4h and is 412.3k tokens long.',
    ' Resuming it will use about 38% of your 5-hour usage limit.',
    '',
    ' ❯ 1. Resume',
    '   2. Start a new conversation',
    '',
    ' Enter to confirm · Esc to resume',
  ].join('\n')
  const menu = (lines: string[], options: string[]) =>
    ['', ...lines.map((l) => ` ${l}`), '', ...options.map((o, i) => ` ${i ? ' ' : '❯'} ${i + 1}. ${o}`), '', ' Enter to confirm · Esc to cancel'].join('\n')

  /** The real poll and the real ui.pane.sendKeys, on panes not awaiting to begin
   *  with: only the terminal is made up. Like Claude's, its menu ignores keys for
   *  500 ms after it comes up; a key it takes (`input`) takes the menu down. `other` is a second pane, never reopened. Accounts: `b` a login, `key` an API key. */
  function harness(setting: string | null = 'ask', resolved = true, input: () => boolean | 'ignored' | Promise<boolean> = () => true, windows = false) {
    const script = parse(appSource).descriptor.scriptSetup!.content
    const ast = ts.createSourceFile('App.ts', script, ts.ScriptTarget.Latest, true)
    const names = ['noteAutoOpened', 'pollAwaitingPanes', 'syncPaneResumeMenu', 'resumeMenuUp', 'leftOnOtherMenu', 'paneOnLoginAccount', 'paneAnswerScreen']
    const code = ast.statements
      .filter((n): n is ts.FunctionDeclaration => ts.isFunctionDeclaration(n) && names.includes(n.name?.text ?? ''))
      .map((n) => n.getText(ast)).join('\n')
    const sendKeys = ast.statements.flatMap((n) =>
      ts.isExpressionStatement(n) && ts.isCallExpression(n.expression) && n.expression.expression.getText(ast) === 'registerCommand'
        && n.expression.arguments[0].getText(ast) === "'ui.pane.sendKeys'" ? [n.expression.arguments[1].getText(ast)] : [])
    expect(sendKeys).toHaveLength(1)
    const js = ts.transpileModule(`${code}\nconst sendKeys = ${sendKeys[0]}`, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
    const pressed: string[] = []
    const log: string[] = []
    const told: string[] = []
    const checks = new Set<string>()
    const turns = new Map<string, number>()
    let upSince = 0
    const pane = { id: 'p', agentKey: 'claude', realized: true, profileId: 'b' }
    const other = { ...pane, id: 'other' }
    const terminal = (sessionId: string) => {
      const term = {
        sessionId, screen: '', displayStatus: 'idle',
        readScreenTail: () => term.screen,
        markBoxOnScreen: (on: boolean) => { term.displayStatus = on ? 'awaiting' : 'idle' },
      }
      return term
    }
    const terms: Record<string, ReturnType<typeof terminal>> = { p: terminal('s-p'), other: terminal('s-other') }
    const scope: Record<string, unknown> = {
      autoOpenedAt: new Map(), paneAwaitingScreen: new Map(), openedByNavide: new Set(), RESUME_MENU_AUTO_SETTING_KEY, RESUME_MENU_AUTO_WINDOW_MS,
      RESUME_MENU_MAX_PRESSES, RESUME_MENU_RETRY_MS, RESUME_MENU_SETTLE_MS,
      normalizeResumeMenuAuto, resumeMenuAutoOption, resumeMenuModeFor, screenShowsResumeMenu, parseMenuOptions, awaitingPromptText,
      applyScreenWatch, hasAwaitingPattern, matchAwaitingInput, AWAITING_SCREEN_LINES: 25, STARTUP_PROMPT_SCREEN_LINES: 120, claudeTrustDialog,
      panes: { value: [other, pane] }, paneRefs: terms, paneScreenAgentKey: () => 'claude',
      screenShowsPaidMenu, paneVisibleScreen: (id: string) => terms[id].screen, limitMenuShown: () => false,
      syncPaneAccountMismatch: () => {}, accountDialogAwaiting: (o: { boxMatched: boolean }) => o.boxMatched, updatePromptHolds: () => false,
      settingsGet: () => setting, isWindows: () => windows,
      numberedMenuUp, screenShowsLimitMenu: () => false, paneTurnStartedAt: turns,
      DEFAULT_SLOT_ID: '__default__', accountResolvedPanes: new Set(resolved ? ['p', 'other'] : []),
      cliProfilesApi: { findProfile: (id?: string) => [{ id: 'b' }, { id: 'key', authKind: 'api-key' }].find((p) => p.id === id) },
      readStartupPrompt, readAccountMismatch, askedByFormerRun, resolveAnswerKeys, writeAnswerSteps, readsBoldCursor, boldMenuRow, isChoiceRowVendor, CHOICE_ROW_LABELS,
      relayedKeysAt: new Map(), ANSWER_STEP_GAP_MS: 60, accountMismatchInFlight: new Set(),
      invokeCommand: async (name: string, args: unknown) => {
        expect(name).toBe('ui.pane.sendKeys')
        return { ok: true, result: await fns.sendKeys(args) }
      },
      backend: {
        send: async (_type: string, { terminal_session_id, data }: { terminal_session_id: string; data: string }) => {
          const early = Date.now() - upSince < 500
          const taken = await input()
          if (!taken) return { ok: false, error: { message: 'terminal.input failed' } }
          pressed.push(terminal_session_id === 's-p' ? data : `${terminal_session_id}: ${data}`)
          if (taken === true && !early) terms[terminal_session_id.slice(2)].screen = '❯ '
          return { ok: true }
        },
      },
      pipelineLog: (line: string) => { log.push(line) },
      switchChecksRunning: 0, paneRecoveryTimers: checks, notifyAttention: (id: string) => { told.push(id) },
    }
    const fns = new Function(...Object.keys(scope), `${js}\nreturn { ${names.join(', ')}, sendKeys }`)(...Object.values(scope)) as Record<string, (...a: any[]) => any>
    return {
      pressed, log, terms, told, checks, turns,
      opened: (cause?: string) => fns.noteAutoOpened('p', cause),
      poll: () => fns.pollAwaitingPanes(),
      /** `screen` comes up (or stays), and is polled for three seconds. */
      shows: async (screen: string, profileId = 'b') => {
        if (terms.p.screen !== screen) upSince = Date.now()
        terms.p.screen = screen
        pane.profileId = profileId
        for (let i = 0; i < 3; i++) {
          fns.pollAwaitingPanes()
          await vi.advanceTimersByTimeAsync(1_000)
        }
      },
    }
  }

  beforeEach(() => { vi.useFakeTimers() })
  afterEach(() => { vi.useRealTimers() })

  it.each([['ask', '1'], [null, '1'], ['summary', '1'], ['full', '2']] as const)('set to %s, presses %s, once', async (setting, option) => {
    const h = harness(setting)
    h.opened('switch')
    await h.shows(SUMMARY_MENU)
    await h.shows(SUMMARY_MENU)
    expect(h.pressed).toEqual([option])
  })

  // It resumes in full only: no switch takes that for the user, who is told instead.
  it.each([
    ['ask', [], ['p']],
    [null, [], ['p']],
    ['summary', [], ['p']],
    ['full', ['1'], []],
  ] as const)('on the menu with no summary to take, set to %s, presses %j and tells %j', async (setting, pressed, told) => {
    for (const screen of [CONVERSATION_MENU, CONVERSATION_MENU.replace('about 38%', 'all')]) {
      const h = harness(setting)
      h.opened('switch')
      await h.shows(screen)
      await vi.advanceTimersByTimeAsync(RESUME_MENU_AUTO_WINDOW_MS + 1)
      await h.shows(h.terms.p.screen)
      expect(h.pressed).toEqual(pressed)
      expect(h.told).toEqual(told)
    }
  })

  it('still resumes on that menu in a woken pane set to the summary', async () => {
    const h = harness('summary')
    h.opened()
    await h.shows(CONVERSATION_MENU)
    expect(h.pressed).toEqual(['1'])
  })

  it('never takes "Don\'t ask me again"', async () => {
    for (const [setting, option] of [['ask', '1'], ['summary', '1'], ['full', '2']] as const) {
      const h = harness(setting)
      h.opened('switch')
      await h.shows(menu(['This session is 12h 3m old and 354.4k tokens.'], ['Resume from summary (recommended)', 'Resume full session as-is', "Don't ask me again"]))
      expect(h.pressed, setting).toEqual([option])
    }
  })

  // The limit menu, the folder dialog and the sign-in menu read as Claude Code
  // draws them; the other two are made up to look like the resume menu.
  it.each([
    ['usage credits', menu(['What do you want to do?'], ['Stop and wait for limit to reset', 'Wait here, then continue automatically', 'Switch to usage credits'])],
    ['buying credits', menu(['Resume this conversation?', 'You are out of credits.'], ['Buy credits and resume', 'Not now'])],
    ['an upgrade', menu(['This session is 12h 3m old and 354.4k tokens.'], ['Upgrade your plan', 'Resume from summary after the limit resets'])],
    ['signing in', menu(['Select login method:'], ['Claude account with subscription', 'Anthropic Console account', '3rd-party platform'])],
    ['a folder to trust', [" This session hasn't worked here before. Is this a directory you created or one you trust?", '', ' ❯ No, exit', '   Yes, add it', '', ' Enter to confirm · Esc to cancel'].join('\n')],
    ['an ordinary question', menu(['Resume from summary or in full?'], ['Yes', 'No'])],
    ['the menu quoted above the input box', [SUMMARY_MENU, '', '─'.repeat(40), '❯ ', '─'.repeat(40)].join('\n')],
  ])('presses nothing on %s', async (_what, screen) => {
    for (const setting of ['ask', 'summary', 'full']) {
      const h = harness(setting)
      h.opened('switch')
      await h.shows(screen)
      expect(h.pressed, setting).toEqual([])
    }
  })

  it.each([
    ['an API key account', 'key', true],
    ['an account Navide does not know', 'gone', true],
    ['no account named', '', true],
    ['an account the backend has not confirmed', 'b', false],
  ])('leaves the menu to the user on %s', async (_what, profileId, resolved) => {
    for (const setting of ['ask', 'summary', 'full']) {
      const h = harness(setting, resolved)
      h.opened('switch')
      await h.shows(SUMMARY_MENU, profileId)
      expect(h.pressed, setting).toEqual([])
    }
  })

  it('answers it on the built-in Default account, a login', async () => {
    const h = harness()
    h.opened('switch')
    await h.shows(SUMMARY_MENU, '__default__')
    expect(h.pressed).toEqual(['1'])
  })

  it('leaves alone a pane no switch reopened, one woken while set to ask, and a menu that comes late', async () => {
    const unmarked = harness('summary')
    await unmarked.shows(SUMMARY_MENU)
    const woken = harness('ask')
    woken.opened()
    await woken.shows(SUMMARY_MENU)
    const late = harness()
    late.opened('switch')
    vi.advanceTimersByTime(RESUME_MENU_AUTO_WINDOW_MS + 1)
    await late.shows(SUMMARY_MENU)
    expect([...unmarked.pressed, ...woken.pressed, ...late.pressed]).toEqual([])
  })

  it('goes from the menu coming up to the menu gone', async () => {
    const h = harness()
    h.opened('switch')
    expect(h.terms.p.displayStatus).toBe('idle') // the first poll marks it
    await h.shows(SUMMARY_MENU)
    expect(h.pressed).toEqual(['1'])
    expect(screenShowsResumeMenu(h.terms.p.screen)).toBe(false)
    expect(h.log).toEqual([expect.stringMatching(/ option 1 pressed$/), expect.stringMatching(/ answered$/)])
  })

  it('leaves another pane that happens to be on the menu too', async () => {
    const h = harness()
    h.terms.other.screen = SUMMARY_MENU
    await h.shows('❯ ') // nothing reopened, as after a switch of one pane
    h.opened('switch')
    await h.shows(SUMMARY_MENU)
    await h.shows('❯ ')
    expect(h.pressed).toEqual(['1'])
    expect(h.terms.other).toMatchObject({ screen: SUMMARY_MENU, displayStatus: 'awaiting' })
  })

  it('says nothing was answered when the menu is not known in full', async () => {
    const h = harness()
    h.opened('switch')
    await h.shows(SUMMARY_MENU.replace('as-is', 'as-is\n   3. Upgrade your plan'))
    expect([...h.pressed, ...h.log]).toEqual([])
    expect(h.terms.p.displayStatus).toBe('awaiting')
  })

  describe('a menu it did not answer', () => {
    const UNKNOWN = SUMMARY_MENU.replace('as-is', 'as-is\n   3. Upgrade your plan')
    const wait = () => vi.advanceTimersByTime(RESUME_MENU_AUTO_WINDOW_MS + 1)

    it('is told once, when no check of the switch is to come', async () => {
      const h = harness()
      h.opened('switch')
      h.checks.add('switch:claude')
      await h.shows(UNKNOWN)
      wait()
      await h.shows(UNKNOWN)
      expect(h.told).toEqual([]) // the check names it with the others
      h.checks.clear()
      await h.shows(UNKNOWN)
      await h.shows(UNKNOWN)
      expect(h.told).toEqual(['p'])
      expect(h.pressed).toEqual([])
    })

    it.each([['summary', ['p']], ['ask', []]])('is told of a woken pane only when Settings say to answer it (%s)', async (setting, told) => {
      const h = harness(setting)
      h.opened()
      await h.shows(UNKNOWN)
      wait()
      await h.shows(UNKNOWN)
      expect(h.told).toEqual(told)
    })

    it('is not told once it was answered, by Navide or the user', async () => {
      for (const screen of [SUMMARY_MENU, UNKNOWN]) {
        const h = harness()
        h.opened('switch')
        await h.shows(screen)
        await h.shows('❯ ')
        wait()
        await h.shows('❯ ')
        expect(h.told).toEqual([])
      }
    })
  })

  it('says it in words there already are', () => {
    expect(block('function reportUnrecoveredPanes(', '\n}\n')).toContain("problem === 'resume-menu' ? 'rescue.problem.resume-menu'")
  })

  it('tries again until the key goes in, then never', async () => {
    let up = false
    const h = harness('ask', true, () => up)
    h.opened('switch')
    await h.shows(SUMMARY_MENU)
    await h.shows(SUMMARY_MENU)
    expect(h.pressed).toEqual([])
    expect(h.log).toHaveLength(1) // said once, as it was
    expect(h.log[0]).toContain('not pressed: terminal.input failed')
    up = true
    await h.shows(SUMMARY_MENU)
    await h.shows(SUMMARY_MENU)
    expect(h.pressed).toEqual(['1'])
    expect(h.log[2]).toMatch(/ answered$/)
  })

  it('looks again before it presses: a menu that changed or went is not answered', async () => {
    const h = harness()
    h.opened('switch')
    const changed = SUMMARY_MENU.replace('as-is', 'as-is\n   3. Upgrade your plan')
    h.terms.p.screen = SUMMARY_MENU
    h.poll()
    h.terms.p.screen = changed
    await h.shows(changed)
    expect(h.pressed).toEqual([])
  })

  it('is not pressed after a switch on Windows, and the user is told', async () => {
    const h = harness('summary', true, () => true, true)
    h.opened('switch')
    for (let i = 0; i < 4; i++) await h.shows(SUMMARY_MENU)
    expect(h.pressed).toEqual([])
    expect(h.told).toEqual([])
    vi.advanceTimersByTime(RESUME_MENU_AUTO_WINDOW_MS)
    await h.shows(SUMMARY_MENU)
    expect(h.told).toEqual(['p'])
  })

  it('is still answered on Windows on a woken pane, as the user set it', async () => {
    const h = harness('summary', true, () => true, true)
    h.opened()
    await h.shows(SUMMARY_MENU)
    expect(h.pressed).toEqual(['1'])
    expect(h.log.at(-1)).toMatch(/ answered$/)
  })

  it('on Windows, one worded otherwise on a woken pane is left there, and the user is told', async () => {
    const h = harness('summary', true, () => true, true)
    const other = SUMMARY_MENU.replace('tokens.', 'tokens in all.')
    h.opened()
    await h.shows(other)
    vi.advanceTimersByTime(RESUME_MENU_AUTO_WINDOW_MS)
    await h.shows(other)
    expect(h.pressed).toEqual([])
    expect(h.told).toEqual(['p'])
  })

  describe('a menu whose rows are worded otherwise', () => {
    const REWORDED = SUMMARY_MENU.replace('Resume from summary (instant, recommended)', 'Continue from a short version').replace('Resume full session as-is', 'Continue with everything')
    const BOX = `${'─'.repeat(40)}\n❯ \n${'─'.repeat(40)}\n  status line`

    it.each(['switch', undefined])('is not pressed, and the user is told once after 90 seconds (%s)', async (cause) => {
      const h = harness('ask')
      h.opened(cause)
      await h.shows(REWORDED)
      expect(h.told).toEqual([])
      vi.advanceTimersByTime(RESUME_MENU_AUTO_WINDOW_MS)
      await h.shows(REWORDED)
      await h.shows(REWORDED)
      expect(h.told).toEqual(['p'])
      expect(h.pressed).toEqual([])
    })

    it('waits for the check of the switch, which names it with the others', async () => {
      const h = harness('ask')
      h.checks.add('switch:claude')
      h.opened('switch')
      vi.advanceTimersByTime(RESUME_MENU_AUTO_WINDOW_MS + 1)
      await h.shows(REWORDED)
      expect(h.told).toEqual([])
    })

    it.each([
      ['a pane back at its input box', BOX],
      ['one whose restored screen shows an old menu above the box', `${REWORDED}\n\n${BOX}`],
      ['one that is still empty', ''],
    ])('nothing is said about %s', async (_what, screen) => {
      const h = harness('ask')
      h.opened('switch')
      vi.advanceTimersByTime(RESUME_MENU_AUTO_WINDOW_MS + 1)
      await h.shows(screen)
      expect(h.told).toEqual([])
    })

    it.each(['a turn began', 'the user typed'])('nothing is said once %s', async (what) => {
      const h = harness('ask')
      h.opened('switch')
      vi.advanceTimersByTime(RESUME_MENU_AUTO_WINDOW_MS + 1)
      if (what === 'a turn began') h.turns.set('p', Date.now())
      else Object.assign(h.terms.p, { lastUserKeyAt: Date.now() })
      await h.shows(REWORDED)
      expect(h.told).toEqual([])
    })
  })

  it('gives up after three keys the menu ignored, never says it was answered, and tells the user', async () => {
    const h = harness('ask', true, () => 'ignored')
    h.opened('switch')
    for (let i = 0; i < 8; i++) await h.shows(SUMMARY_MENU)
    expect(h.pressed).toEqual(['1', '1', '1'])
    expect(h.log.at(-1)).toMatch(/still up, left to the user$/)
    expect(h.log.join('\n')).not.toMatch(/ answered$/m)
    vi.advanceTimersByTime(RESUME_MENU_AUTO_WINDOW_MS)
    await h.shows(SUMMARY_MENU)
    expect(h.told).toEqual(['p'])
  })

  it('is answered by the second key when the first was ignored', async () => {
    const answers = ['ignored', true] as const
    let n = 0
    const h = harness('ask', true, () => answers[n++])
    h.opened('switch')
    for (let i = 0; i < 3; i++) await h.shows(h.terms.p.screen || SUMMARY_MENU)
    expect(h.pressed).toEqual(['1', '1'])
    expect(h.log.at(-1)).toMatch(/ answered$/)
  })

  it('presses once while the key is on its way', async () => {
    let done: (ok: boolean) => void = () => {}
    const h = harness('ask', true, () => new Promise<boolean>((resolve) => { done = resolve }))
    h.opened('switch')
    await h.shows(SUMMARY_MENU)
    await h.shows(SUMMARY_MENU)
    done(true)
    await vi.advanceTimersByTimeAsync(0)
    await h.shows(h.terms.p.screen)
    expect(h.pressed).toEqual(['1'])
  })

  it('answers a woken pane as set', async () => {
    for (const [setting, key] of [['summary', '1'], ['full', '2']] as const) {
      const h = harness(setting)
      h.opened()
      await h.shows(SUMMARY_MENU)
      expect(h.pressed, setting).toEqual([key])
    }
  })

  it('marks every way many panes are switched', () => {
    const fn = (name: string) => block(`function ${name}(`, '\n}\n')
    expect(fn('rebuildPaneViaResume')).toContain('if (opts?.switchCause && !joins) noteAutoOpened(newId, opts.switchCause)')
    expect(fn('restartAgentPanes').match(/switchCause: 'switch'/g)).toHaveLength(2) // idle, and forced
    expect(fn('quotaRestartPane')).toContain("switchCause: 'switch' as const,")
    expect(fn('checkRecoveredPanes')).toContain("scope.bulk ? 'switch' : undefined)")
    expect(fn('moveFollowPanes')).toContain("cause: SwitchCause | null = 'together',")
    expect(fn('unpinAllAccountPanes')).toContain("moveFollowPanes(ids, '', sessions, 'follow-all')")
    expect(fn('fixDescendantsToAccount')).toContain("switchCause: 'fix-children'")
    // A spent quota: to an account with its own folder, or to a key, where the menu asks.
    expect(block('useApiKeyTakeover(backend, {', '\n})\n')).toContain("switchCause: 'switch',")
    expect(fn('releaseExhaustedPin')).toContain("moveFollowPanes([pane.id], '', sessions, 'spent-pin', spentAccount, true)")
  })

  it('checks after a queued switch of one pane without answering the menu', () => {
    // Each queued switch says which it is: the first moves every pane, the second one.
    expect(appSource.match(/onSettled: onQueuedAccountSwitchSettled\(String\(args\.requestId \?\? ''\), ctx, (?:true|false)\)/g)?.map((m) => m.includes('true'))).toEqual([true, false])
    const one = appSource.slice(appSource.indexOf('await runAgentPaneAccountSwitch(args, {'), appSource.indexOf('/** Whether a move of this one pane waits'))
    expect(one).toContain("onSettled: onQueuedAccountSwitchSettled(String(args.requestId ?? ''), ctx, false)")
  })

  it('marks no pane moved on its own, rescued or rebuilt by the user', () => {
    // The user's one pane out of quota, with no others ticked.
    expect(block('async function onQuotaSwitchAccount(', '\n}\n')).toContain("choice.paneIds.length ? 'together' : null, undefined, true)")
    for (const name of ['moveAgentPaneAccount', 'toggleAccountPin', 'moveFixedAccountPane', 'rescuePane', 'resumePaneInPlace', 'rebuildPanesViaResume', 'retryInterruptedPane']) {
      expect(block(`async function ${name}(`, '\n}\n'), name).not.toContain('switchCause')
    }
    // follow_all moves many; one pane unfixed by an agent is asked.
    expect(block('async function unfixAgentPaneAccount(', '\n}\n')).toContain("switchCause: followAll ? 'follow-all' : undefined,")
    expect(appSource).toContain('followPane: (paneId) => unfixAgentPaneAccount(paneId),')
    expect(block('function queuePaneFollow(', '\n}\n')).toContain("onQueuedAccountSwitchSettled('', ctx, true)(outcome)")
  })
})

describe('the Settings row (agreed mockup, 12-17)', () => {
  const modal = readFileSync(resolve(process.cwd(), 'src/renderer/src/components/SettingsModal.vue'), 'utf8')

  it('sits right after the resume behavior row and saves the same setting the window reads', () => {
    const behavior = modal.indexOf('data-settings-section="general-resume-behavior"')
    const auto = modal.indexOf('data-settings-section="general-resume-menu-auto"')
    expect(behavior).toBeGreaterThan(-1)
    expect(auto).toBeGreaterThan(behavior)
    expect(modal.slice(behavior, auto).match(/<SettingRow/g) ?? []).toHaveLength(1)
    expect(modal).toContain('settingsSet(RESUME_MENU_AUTO_SETTING_KEY, resumeMenuAutoModel.value)')
    expect(modal).toContain("normalizeResumeMenuAuto(settingsGet(RESUME_MENU_AUTO_SETTING_KEY, 'ask'))")
    for (const value of ['ask', 'summary', 'full']) {
      expect(modal).toContain(`<option value="${value}">{{ $t('settings.appearance.resume-menu-auto-${value}') }}</option>`)
    }
  })
})
