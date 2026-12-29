import { describe, expect, it } from 'vitest'
import { normalizeResumeMenuAuto, numberedMenuUp, resumeMenuAutoOption, resumeMenuModeFor, SWITCH_ANSWERS_MENU, type SwitchCause } from '../resumeMenuAuto'

describe('normalizeResumeMenuAuto', () => {
  it('defaults to asking', () => {
    expect(normalizeResumeMenuAuto(undefined)).toBe('ask')
    expect(normalizeResumeMenuAuto('anything')).toBe('ask')
    expect(normalizeResumeMenuAuto('summary')).toBe('summary')
    expect(normalizeResumeMenuAuto('full')).toBe('full')
  })
})

describe('resumeMenuModeFor', () => {
  const causes = Object.keys(SWITCH_ANSWERS_MENU) as SwitchCause[]

  it.each(causes)('takes the summary after a switch (%s) when set to ask, and follows the other two', (cause) => {
    expect(resumeMenuModeFor(cause, 'ask')).toBe('summary')
    expect(resumeMenuModeFor(cause, 'summary')).toBe('summary')
    expect(resumeMenuModeFor(cause, 'full')).toBe('full')
  })

  it('leaves a wake as set', () => {
    for (const setting of ['ask', 'summary', 'full'] as const) expect(resumeMenuModeFor('wake', setting)).toBe(setting)
  })

  it.each(causes)('can leave one kind of switch (%s) to the user without the others', (off) => {
    const answers = { ...SWITCH_ANSWERS_MENU, [off]: false }
    for (const setting of ['ask', 'summary', 'full'] as const) expect(resumeMenuModeFor(off, setting, answers)).toBe('ask')
    for (const other of causes.filter((c) => c !== off)) expect(resumeMenuModeFor(other, 'ask', answers)).toBe('summary')
  })
})

// The screens of claudeResumeSummaryMenu.test.ts and claudeResumeQuotaDialog.test.ts.
describe('resumeMenuAutoOption: only a menu known in full is answered', () => {
  const TITLE = 'This session is 12h 3m old and 354.4k tokens.'
  const BODY = 'Resuming the full session uses a lot of your usage limits. Resuming from a summary uses less.'
  const OLD_BODY = 'Resuming the full session will consume a substantial portion of your usage limits. We recommend resuming from a summary.'
  const SUMMARY = 'Resume from summary (instant, recommended)'
  const FULL = 'Resume full session as-is'
  const NEVER = "Don't ask me again"
  const ASK = 'Resume this conversation?'
  const INACTIVE = 'This conversation has been inactive for 3d 4h and is 412.3k tokens long.'
  const COST = 'Resuming it will use about 38% of your 5-hour usage limit.'
  const HINT = 'Start a new conversation\n      Claude can look this one up if you refer to it later'
  const FOOTER = 'Enter to confirm · Esc to cancel'
  const menu = (head: string[], rows: string[], below: string[] = [FOOTER]) =>
    ['', ...head.map((l) => ` ${l}`), '', ...rows.map((o, i) => ` ${i ? ' ' : '❯'} ${i + 1}. ${o}`), '', ...below.map((l) => ` ${l}`)].join('\n')
  const answers = (screen: string) => (['ask', 'summary', 'full'] as const).map((mode) => resumeMenuAutoOption(mode, screen))
  const known = menu([TITLE, BODY], [SUMMARY, FULL])
  /** `text` as a pane `width` columns wide wraps it, at spaces. */
  const narrow = (text: string, width: number) => text.split('\n').flatMap((line) => {
    const out = ['']
    for (const word of line.split(' ')) {
      if (out[out.length - 1].length + word.length >= width) out.push('')
      out[out.length - 1] += `${word} `
    }
    return out
  }).join('\n')

  it.each([
    ['2.1.339', known, [null, 1, 2]],
    ['2.1.304', menu([TITLE, OLD_BODY], ['Resume from summary (recommended)', FULL, NEVER]), [null, 1, 2]],
    ['without its body', menu([TITLE], [SUMMARY, FULL]), [null, 1, 2]],
    ['in another order', menu([TITLE, BODY], [NEVER, FULL, SUMMARY]), [null, 3, 2]],
    ['with the Windows cursor', known.replace('❯', '>'), [null, 1, 2]],
    ['in a box', ['╭' + '─'.repeat(98) + '╮', ...known.split('\n').map((l) => `│${l} │`), '╰' + '─'.repeat(98) + '╯'].join('\n'), [null, 1, 2]],
    ['wrapped by a narrow pane, rows too', narrow(known, 24), [null, 1, 2]],
    ['with Windows\' lower-case footer', known.replace(FOOTER, FOOTER.toLowerCase()), [null, 1, 2]],
    ['with the spaces left out by a first paint', known.replace(/(\S) (?=\S)/g, '$1'), [null, 1, 2]],
    ['with words broken by a narrow pane', known.replace('usage', 'us\nage').replace('Resume from', 'Resu\n   me from'), [null, 1, 2]],
    ['of a million tokens', known.replace('354.4k', '1.2m'), [null, 1, 2]],
    ['above a status line that names versions', `${known}\n\n  v2.1.339 · $0.52`, [null, 1, 2]],
    ['above a status line', `${known}\n\n  ~/git/navide · main · Opus 5.6 · 42% context`, [null, 1, 2]],
    ['below older text', `● Done.\n${known}`, [null, 1, 2]],
    ['resume or start over', menu([ASK, INACTIVE, COST], ['Resume', HINT], ['Enter to confirm · Esc to resume']), [null, 1, 1]],
    ['the same, at the whole limit', menu([ASK, INACTIVE, COST.replace('about 38%', 'all')], ['Resume', HINT]), [null, 1, 1]],
  ])('answers the menu %s', (_what, screen, expected) => {
    expect(answers(screen)).toEqual(expected)
  })

  it('leaves a menu with no summary to take to the user, when only that was agreed to', () => {
    const inFull = menu([ASK, INACTIVE, COST.replace('about 38%', 'all')], ['Resume', HINT])
    expect((['ask', 'summary', 'full'] as const).map((mode) => resumeMenuAutoOption(mode, inFull, false))).toEqual([null, null, 1])
    expect((['ask', 'summary', 'full'] as const).map((mode) => resumeMenuAutoOption(mode, known, false))).toEqual([null, 1, 2])
  })

  it.each([
    // Made up: none of these has been seen.
    ['a summary row that costs usage credits', menu([TITLE, BODY], ['Resume from summary (uses usage credits)', FULL])],
    ['a full row that says more', menu([TITLE, BODY], [SUMMARY, `${FULL} and buy credits`])],
    ['a full row that says more on its next line', menu([TITLE, BODY], [SUMMARY, `${FULL}\n      and buy credits`], [])],
    ['a body that says resuming uses extra usage', menu([ASK, INACTIVE, 'Resuming it will use extra usage.'], ['Resume', HINT])],
    ['one more sentence than known', menu([TITLE, BODY, 'Your plan will be upgraded.'], [SUMMARY, FULL])],
    ['a row never seen before', menu([TITLE, BODY], [SUMMARY, FULL, 'Upgrade your plan'])],
    ['a paid way to resume', menu([ASK, INACTIVE, COST], ['Resume with extra usage', HINT])],
    ['a third way to go on', menu([ASK, INACTIVE, COST], ['Resume', HINT, 'Buy credits'])],
    ['a question below it', `${known}\n\n Buy more usage?`],
    ...['Now using usage credits', 'Extra usage on', 'Upgrade to Max', 'buy more', 'Purchase usage'].map((line): [string, string] =>
      [`a line below it about paying (${line})`, `${known}\n\n  ${line}`]),
    ['Windows\' footer of another dialog below it', `${known}\n\n  enter to confirm`],
    ['the folder dialog below an older menu', `${known}\n\n Is this a directory you trust?\n\n ❯ No, exit\n   Yes, add it\n\n ${FOOTER}`],
    ['the limit menu below an older menu', `${known}\n${menu(['What do you want to do?'], ['Stop and wait for limit to reset', 'Switch to usage credits'])}`],
    ['the title of another screen', menu(['You are out of usage.'], [SUMMARY, FULL])],
    ['the right title over other rows', menu([TITLE, BODY], ['Yes', 'No'])],
    ['the rows of the one under the title of the other', menu([ASK], [SUMMARY, FULL])],
    ['only the summary row', menu([TITLE, BODY], [SUMMARY])],
    ['the same row twice', menu([TITLE, BODY], [SUMMARY, SUMMARY, FULL])],
    ['only "Don\'t ask me again"', menu([TITLE, BODY], [NEVER])],
    ['a menu still being drawn', menu([TITLE, BODY], [])],
    ['numbers that skip one', known.replace('2. ', '3. ')],
  ])('leaves it to the user: %s', (_what, screen) => {
    expect(answers(screen)).toEqual([null, null, null])
  })
})

describe('numberedMenuUp', () => {
  const menu = ' Pick one\n\n ❯ 1. This\n   2. That\n\n Enter to confirm'
  const rule = '─'.repeat(40)

  it.each([
    ['the mark on the first row', menu],
    ['the mark on another row', ' Pick one\n   1. This\n ❯ 2. That'],
    ['no spaces in its rows', '❯1.This\n2.That\nEntertoconfirm'],
    ['a row that wraps', ' ❯ 1. This one is\n      long\n   2. That'],
    ['an old input box above it', `${rule}\n❯ \n${rule}\n${menu}`],
  ])('sees a menu with %s', (_what, screen) => {
    expect(numberedMenuUp(screen)).toBe(true)
  })

  it.each([
    ['an empty screen', ''],
    ['the input box', `${rule}\n❯ \n${rule}\n  status`],
    ['a menu further up, the input box below', `${menu}\n\n${rule}\n❯ \n${rule}`],
    ['a menu further up, a box drawn without rules below', `${menu}\n\n> \n  status`],
    ['a plain numbered list', ' 1. This\n 2. That'],
    ['a quoted list', '> 1. This\n> 2. That'],
    ['one row', ' ❯ 1. This'],
    ['much text after it', `${menu}\n${'more\n'.repeat(9)}`],
  ])('does not take %s for one', (_what, screen) => {
    expect(numberedMenuUp(screen)).toBe(false)
  })
})
