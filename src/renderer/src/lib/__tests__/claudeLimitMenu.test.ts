import { describe, expect, it } from 'vitest'
import { leaveLimitMenuAndResume, LIMIT_MENU_DISMISS_KEY, paneParkedOnLimitMenu, quotaHoldsMessages, screenShowsLimitMenu, screenShowsUserDialog } from '../claudeLimitMenu'

// The real screen, as backend/tests/channels/test_manager.py records it.
const MENU = [
  "  ⎿  You've hit your limit · resets 12pm (Asia/Taipei)",
  '',
  ' What do you want to do?',
  '',
  ' ❯ 1. Stop and wait for limit to reset',
  '   2. Wait here, then continue automatically at Oct 16 at 12pm',
  '   3. Switch to usage credits',
  '',
  ' Enter to confirm · Esc to cancel',
].join('\n')
const PROMPT = '╭────────╮\n│ >      │\n╰────────╯'

function fake(screens: string[], resumeOk = true) {
  const writes: string[] = []
  let i = 0
  let resumed = 0
  return {
    writes,
    resumed: () => resumed,
    deps: {
      read: () => screens[Math.min(i, screens.length - 1)],
      write: (d: string) => { writes.push(d); i++ },
      sleep: async () => { if (writes.length) i++ },
      resume: async () => { resumed++; return resumeOk },
      pollMs: 10, timeoutMs: 50, settleMs: 0,
    },
  }
}

describe('claudeLimitMenu', () => {
  it('recognises the limit menu and nothing else', () => {
    expect(screenShowsLimitMenu(MENU)).toBe(true)
    expect(screenShowsLimitMenu("You've hit your limit · resets 12pm (Asia/Taipei)")).toBe(false)
    expect(screenShowsLimitMenu(PROMPT)).toBe(false)
  })

  it('counts only the live menu at the bottom of the screen', () => {
    // The same words higher up (scrollback, an agent printing them) are not the menu.
    expect(screenShowsLimitMenu(`${MENU}\n\n> tell me about the limit menu\n${PROMPT}`)).toBe(false)
    // A different prompt with the same footer but no limit header is not it either.
    const permission = ' Do you want to proceed?\n ❯ 1. Stop and wait for limit to reset\n Enter to confirm · Esc to cancel'
    expect(screenShowsLimitMenu(permission)).toBe(false)
    expect(screenShowsLimitMenu(`${'x\n'.repeat(50)}${MENU}\n\n`)).toBe(true)
  })

  it('leaves with Esc, never a choice', () => {
    expect(LIMIT_MENU_DISMISS_KEY).toBe('\x1b')
  })

  it('dismisses the menu, then continues the task', async () => {
    const f = fake([MENU, PROMPT])
    expect(await leaveLimitMenuAndResume(f.deps)).toBe('resumed')
    expect(f.writes).toEqual(['\x1b'])
    expect(f.resumed()).toBe(1)
  })

  it('does nothing when the pane is not on the menu', async () => {
    const f = fake([PROMPT])
    expect(await leaveLimitMenuAndResume(f.deps)).toBe('not-on-menu')
    expect(f.writes).toEqual([])
    expect(f.resumed()).toBe(0)
  })

  it('never types the continue text while the menu is still up', async () => {
    const f = fake([MENU])
    expect(await leaveLimitMenuAndResume(f.deps)).toBe('menu-stuck')
    expect(f.writes).toEqual(['\x1b'])
    expect(f.resumed()).toBe(0)
  })

  it('only leaves the menu when no resume is wanted', async () => {
    const f = fake([MENU, PROMPT])
    expect(await leaveLimitMenuAndResume({ ...f.deps, resume: undefined })).toBe('dismissed')
    expect(f.resumed()).toBe(0)
  })

  it('reports a continue that could not go in', async () => {
    const f = fake([MENU, PROMPT], false)
    expect(await leaveLimitMenuAndResume(f.deps)).toBe('resume-failed')
  })
})

// A permission box under a lit quota badge (the case a failover restart must
// never mistake for the limit menu).
const PERMISSION = [
  ' Do you want to make this edit to app.ts?',
  ' ❯ 1. Yes',
  '   2. Yes, allow all edits during this session (shift+tab)',
  '   3. No, and tell Claude what to do differently (esc)',
].join('\n')

describe('paneParkedOnLimitMenu', () => {
  it('is parked when the limit was flagged and the live menu is on screen', () => {
    expect(paneParkedOnLimitMenu(Date.now(), MENU)).toBe(true)
  })

  it('is not parked on a permission prompt, even with the limit flagged', () => {
    expect(paneParkedOnLimitMenu(Date.now(), PERMISSION)).toBe(false)
  })

  it('is not parked on the menu text alone when no limit was flagged', () => {
    expect(paneParkedOnLimitMenu(null, MENU)).toBe(false)
    expect(paneParkedOnLimitMenu(undefined, MENU)).toBe(false)
  })
})

// G5 (plan 0-2-55_72703f): the menu's rows are numbered, so a queued message
// starting with "3" could pick "Switch to usage credits".
describe('quotaHoldsMessages', () => {
  it("holds while Claude's limit menu is the live thing on screen", () => {
    expect(quotaHoldsMessages({ agentKey: 'claude', screen: MENU })).toBe(true)
  })

  // Review 12-09: a flag alone held every message, a chat user's too, until
  // the reset, and a wrong flag held them for good where no check could see.
  it('lets messages through at a free prompt, whatever the quota flag says', () => {
    expect(quotaHoldsMessages({ agentKey: 'claude', screen: PROMPT })).toBe(false)
    expect(quotaHoldsMessages({ agentKey: 'claude', screen: `${MENU}\n${PROMPT}` })).toBe(false)
  })

  // Any CLI's menu with a paid row holds too (lib/paidOption); one without does not.
  it("holds on any CLI's menu with a paid row, and only on such a menu", () => {
    expect(quotaHoldsMessages({ agentKey: 'codex', screen: MENU })).toBe(true)
    expect(quotaHoldsMessages({ agentKey: 'codex', screen: MENU.replace('Switch to usage credits', 'Update now') })).toBe(false)
    expect(quotaHoldsMessages({ agentKey: 'terminal', screen: MENU })).toBe(false)
  })
})

describe('screenShowsUserDialog', () => {
  const RULE = '─'.repeat(40)
  const box = (text: string, above = '') => `${above}\n${RULE}\n❯ ${text}\n${RULE}\n  ? for shortcuts`

  it.each([
    ['a footer to confirm', ' Buy more for this month?\n ❯ 1. Go ahead\n   2. Not now\n Enter to confirm · Esc to cancel'],
    ['a footer in lower case', ' Which account?\n enter to confirm · esc to exit'],
    ['a marked row and no footer', ' How do you want to sign in?\n ❯ 1. With a plan\n   2. With a key'],
    ['a sign-in code to paste', ' Open the page in your browser.\n Paste the code here >'],
  ])('knows a dialog by %s', (_what, screen) => {
    expect(screenShowsUserDialog(screen)).toBe(true)
  })

  it.each([
    ['nothing', ''],
    ['the limit menu', MENU],
    ['an empty input box', box('')],
    ['a numbered line typed in the box', box('1. fix the tests')],
    ['the words of a dialog in the conversation', box('', ' Then paste the code there.\n ❯ 1. Go ahead\n Enter to confirm · Esc to cancel')],
    ['a turn at work', '✻ Working… (12s · esc to interrupt)'],
  ])('does not take %s for one', (_what, screen) => {
    expect(screenShowsUserDialog(screen)).toBe(false)
  })
})
