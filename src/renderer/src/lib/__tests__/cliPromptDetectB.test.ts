import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

import { AGENT_SPECS } from '@navide/plugin-shell'

import { matchAwaitingInput } from '../cliAwaitingInput'
import { IDLE_RECLAIM_DEFAULT_MINUTES, reclaimBlockedBy, type ReclaimCandidate } from '../idleReclaim'
import { boldMenuRow, parseMenuOptions, resolveAnswerKeys, stillOnMenu, writeAnswerSteps, type AnswerKeys, type PaneAnswer } from '../paneAnswerKeys'

// A permission prompt nobody detects reads as an idle pane, and an idle pane is
// reclaimed after IDLE_RECLAIM_DEFAULT_MINUTES: the CLI is closed while it waits
// for the user, who is never asked. Each vendor below is checked three ways on
// its own prompt screen: the prompt is detected, it can be answered from a
// chat, and a pane showing it is not reclaimed.
//
// Fixtures named *.composed.txt are built from the vendor's own source or docs
// (that CLI was not signed in on the machine that captured them); the others
// are rendered screens captured from a real pane. Paths keep placeholders for
// the home and temp folders, filled in here.

const HOME = ['', 'Users', 'tester'].join('/')
const TMP = ['', 'private', 'tmp', 'navide-test'].join('/')

function fixture(name: string): string {
  return readFileSync(resolve(__dirname, 'fixtures', name), 'utf8')
    .replaceAll('{{HOME}}', HOME)
    .replaceAll('{{TMP}}', TMP)
}

const NOW = 1_700_000_000_000
const THRESHOLD = IDLE_RECLAIM_DEFAULT_MINUTES * 60_000

/** A pane quiet for twice the reclaim threshold, holding on to nothing. Its
 *  badge is what the screen watcher makes of `screen`. */
function quietPane(agentKey: string, screen: string): ReclaimCandidate {
  return {
    realized: true,
    restoring: false,
    focused: false,
    resumeSessionId: 'sess-1',
    rebuilding: false,
    loopActive: false,
    preparationStatus: 'ready',
    injectionStatus: 'done',
    spawnReportPending: false,
    hasRef: true,
    displayStatus: matchAwaitingInput(agentKey, screen) ? 'awaiting' : 'idle',
    hasDraft: false,
    lastTouchedAt: NOW - 2 * THRESHOLD,
    managerRouting: false,
    globalManagerRouting: false,
    stageWatched: false,
    hasQueuedMessages: false,
    turnInFlight: false,
  }
}

function keys(agentKey: string, screen: string, answer: PaneAnswer) {
  return resolveAnswerKeys({ agentKey, displayStatus: 'awaiting', awaitingKind: 'permission', screen, answer })
}

const allow: PaneAnswer = { kind: 'permission', choice: 'allow' }
const deny: PaneAnswer = { kind: 'permission', choice: 'deny' }
const option = (n: number): PaneAnswer => ({ kind: 'question', option: n })

describe('cursor — approval menu (cursor-agent 2026.08.25, from its bundle)', () => {
  const shell = fixture('cursor-2026.08.25-approval.composed.txt')
  const write = fixture('cursor-2026.08.25-write.composed.txt')

  it('detects the shell and file-write approval menus', () => {
    expect(matchAwaitingInput('cursor', shell)).toBe(true)
    expect(matchAwaitingInput('cursor', write)).toBe(true)
  })

  it('does not take the conversation without a menu for a prompt', () => {
    const answered = shell.slice(0, shell.indexOf(' Run this command?'))
    expect(matchAwaitingInput('cursor', answered)).toBe(false)
    expect(matchAwaitingInput('cursor', 'Run this command? I would rather not.')).toBe(false)
  })

  it('reads the unnumbered menu', () => {
    expect(parseMenuOptions(shell)).toEqual([
      'Run (once) (y)',
      'Add Shell(echo) to allowlist? (tab)',
      'Run Everything (shift+tab)',
      'Skip & tell the agent what to do instead (esc or n)',
    ])
  })

  it('answers from a chat with the key each option names', () => {
    expect(keys('cursor', shell, allow)).toEqual({ ok: true, keys: 'y' })
    expect(keys('cursor', shell, deny)).toEqual({ ok: true, keys: '\x1b' })
    expect(keys('cursor', shell, option(4))).toEqual({ ok: true, keys: '\x1b' })
    expect(keys('cursor', write, allow)).toEqual({ ok: true, keys: 'y' })
    expect(keys('cursor', write, deny)).toEqual({ ok: true, keys: '\x1b' })
  })

  it('never presses allowlisting or Run Everything from here', () => {
    expect(keys('cursor', shell, option(2))).toMatchObject({ ok: false })
    expect(keys('cursor', shell, option(3))).toMatchObject({ ok: false })
    expect(keys('cursor', write, option(3))).toMatchObject({ ok: false })
  })

  it('keeps a pane waiting on it from being reclaimed', () => {
    expect(reclaimBlockedBy(quietPane('cursor', shell), THRESHOLD, NOW)).toBe('not-idle')
  })
})

describe('droid — approval box (droid 0.204.0, from its binary)', () => {
  const box = fixture('droid-0.204.0-approval.composed.txt')

  it('detects the approval box', () => {
    expect(matchAwaitingInput('droid', box)).toBe(true)
  })

  it('does not take the conversation without the box for a prompt', () => {
    expect(matchAwaitingInput('droid', box.slice(0, box.indexOf('╭')))).toBe(false)
    expect(matchAwaitingInput('droid', 'Yes, allow it. No, cancel the rest.')).toBe(false)
  })

  it('reads the boxed menu', () => {
    expect(parseMenuOptions(box)).toEqual([
      'Yes, allow',
      'Yes, and always allow low impact commands (file edits and read-only commands)',
      'No, cancel',
    ])
  })

  // droid marks the selected row only by drawing it bold: the terminal's own
  // cells say which row that is. Without exactly one bold row no key goes in
  // for an allow or an option; a refusal the user chose is still Esc, the
  // menu's own refusal, which lands whatever row is selected.
  const styled = (bold: string[]) =>
    box.split('\n').map((line) => ({ runs: [{ text: line, style: bold.some((b) => line.includes(b)) ? 'font-weight:bold' : '' }] }))
  const withBold = (answer: PaneAnswer, boldRow: number | null) =>
    resolveAnswerKeys({ agentKey: 'droid', displayStatus: 'awaiting', awaitingKind: 'permission', screen: box, answer, boldRow })

  it('reads the cursor off the one row drawn bold', () => {
    expect(boldMenuRow(box, styled(['No, cancel']))).toBe(2)
    expect(boldMenuRow(box, styled(['Yes, and always allow']))).toBe(1)
  })

  it('moves from a bold middle row to the one asked for, checking the bold row at each step', () => {
    expect(withBold(allow, 1)).toEqual({ ok: true, keys: '\x1b[A\r', steps: ['\x1b[A', '\r'], checks: [null, { boldRow: 0 }] })
    expect(withBold(option(3), 1)).toEqual({ ok: true, keys: '\x1b[B\r', steps: ['\x1b[B', '\r'], checks: [null, { boldRow: 2 }] })
    expect(withBold(allow, 0)).toEqual({ ok: true, keys: '\r' })
  })

  const unanswered = { ok: false, error: 'the screen cannot be read safely; nothing was answered' }

  it('with no bold row, sends no key for an allow or an option', () => {
    expect(boldMenuRow(box, styled([]))).toBeNull()
    expect(withBold(allow, null)).toEqual(unanswered)
    expect(withBold(option(3), null)).toEqual(unanswered)
    expect(keys('droid', box, allow)).toEqual(unanswered)
  })

  it('with two bold rows, sends no key for an allow or an option', () => {
    const boldRow = boldMenuRow(box, styled(['Yes, allow', 'No, cancel']))
    expect(boldRow).toBeNull()
    expect(withBold(allow, boldRow)).toEqual(unanswered)
    expect(withBold(option(1), boldRow)).toEqual(unanswered)
  })

  it('still refuses with Esc when the user chose to refuse', () => {
    expect(withBold(deny, null)).toEqual({ ok: true, keys: '\x1b' })
  })

  it('stops when the bold row is not where the last arrow put it', async () => {
    const run = (bold: number | null) =>
      writeAnswerSteps({
        steps: ['\x1b[A', '\r'],
        checks: [null, { boldRow: 0 }],
        menu: box,
        read: () => ({ displayStatus: 'awaiting', screen: box }),
        readBoldRow: () => bold,
        write: async () => ({ ok: true }),
        gapMs: 0,
      })
    expect(await run(1)).toBe('prompt-changed')
    expect(await run(null)).toBe('prompt-changed')
    expect(await run(0)).toEqual({ ok: true })
  })

  it('never raises the autonomy level from here', () => {
    expect(keys('droid', box, option(2))).toMatchObject({ ok: false })
  })

  it('keeps a pane waiting on it from being reclaimed', () => {
    expect(reclaimBlockedBy(quietPane('droid', box), THRESHOLD, NOW)).toBe('not-idle')
  })
})

describe('kimi — approval panel and question (kimi 0.39.0, from its binary)', () => {
  const approval = fixture('kimi-0.39.0-approval.composed.txt')
  const question = fixture('kimi-0.39.0-question.composed.txt')

  it('detects the approval panel and the agent asking a question', () => {
    expect(matchAwaitingInput('kimi', approval)).toBe(true)
    expect(matchAwaitingInput('kimi', question)).toBe(true)
  })

  it('does not take the conversation without the panel for a prompt', () => {
    expect(matchAwaitingInput('kimi', approval.slice(0, approval.indexOf('  ▶ 1.')))).toBe(false)
    expect(matchAwaitingInput('kimi', '1. Approve once, then confirm.')).toBe(false)
  })

  it('reads the numbered menu', () => {
    expect(parseMenuOptions(approval)).toEqual([
      'Approve once',
      'Approve for this session',
      'Reject',
      'Reject with feedback',
    ])
  })

  it('answers from a chat with the option digits', () => {
    expect(keys('kimi', approval, allow)).toEqual({ ok: true, keys: '1' })
    expect(keys('kimi', approval, option(3))).toEqual({ ok: true, keys: '3' })
    expect(keys('kimi', approval, deny)).toEqual({ ok: true, keys: '\x1b' })
  })

  it('never approves for the session from here', () => {
    expect(keys('kimi', approval, option(2))).toMatchObject({ ok: false })
  })

  it('keeps a pane waiting on either from being reclaimed', () => {
    expect(reclaimBlockedBy(quietPane('kimi', approval), THRESHOLD, NOW)).toBe('not-idle')
    expect(reclaimBlockedBy(quietPane('kimi', question), THRESHOLD, NOW)).toBe('not-idle')
  })
})

// kimi's question dialog draws one tab per question and a Submit tab (screens
// composed from kimi 0.39.0's question-dialog source; not run on a real pane).
// A chat answers it a page at a time, as it shows: a digit picks a row and
// moves on, "Other" takes the digit, the text and Enter, a multi-select page
// ticks with digits and leaves with Tab, and Submit is a row of its own.
describe('kimi — question dialog answered from a chat (kimi 0.39.0, from its binary)', () => {
  const first = fixture('kimi-0.39.0-question-first.composed.txt')
  const typing = fixture('kimi-0.39.0-question-other-typing.composed.txt')
  const multi = fixture('kimi-0.39.0-question-multi.composed.txt')
  const submit = fixture('kimi-0.39.0-question-submit.composed.txt')
  const text = (n: number, t: string): PaneAnswer => ({ kind: 'question', option: n, text: t })
  const ticks = (...n: number[]): PaneAnswer => ({ kind: 'multi', options: n })

  it('detects every page of it, typing into "Other" and the Submit tab included', () => {
    for (const page of [first, typing, multi, submit]) expect(matchAwaitingInput('kimi', page)).toBe(true)
  })

  it('reads each page as the rows it offers', () => {
    expect(parseMenuOptions(first)).toEqual(['navide-probe.txt', 'notes/navide-probe.txt', 'Other'])
    expect(parseMenuOptions(multi)).toEqual(['[ ] Lint', '[✓] Unit tests', '[ ] Other'])
    expect(parseMenuOptions(submit)).toEqual(['Submit', 'Cancel'])
  })

  it('picks a row with its digit, and types "Other" after its digit', () => {
    expect(keys('kimi', first, option(2))).toEqual({ ok: true, keys: '2' })
    expect(keys('kimi', first, text(3, 'docs/probe.txt'))).toEqual({
      ok: true,
      keys: '3docs/probe.txt\r',
      steps: ['3', 'docs/probe.txt', '\r'],
    })
    expect(keys('kimi', first, option(3))).toMatchObject({ ok: false })
    expect(keys('kimi', first, text(1, 'x'))).toMatchObject({ ok: false })
  })

  it('ticks the boxes that differ on a multi-select page, then moves on with Tab', () => {
    expect(keys('kimi', multi, ticks(1, 2))).toEqual({ ok: true, keys: '1\t', steps: ['1', '\t'] })
    expect(keys('kimi', multi, ticks(1))).toEqual({ ok: true, keys: '12\t', steps: ['1', '2', '\t'] })
    expect(keys('kimi', multi, option(1))).toMatchObject({ ok: false })
  })

  it('submits or cancels with the Submit tab row', () => {
    expect(keys('kimi', submit, option(1))).toEqual({ ok: true, keys: '1' })
    expect(keys('kimi', submit, option(2))).toEqual({ ok: true, keys: '2' })
  })

  it('never presses Esc, which would throw every answer away', () => {
    for (const [page, answer] of [[first, deny], [first, allow], [multi, deny], [submit, deny]] as const) {
      const got = keys('kimi', page, answer)
      expect(got.ok && got.keys.includes('\x1b')).toBe(false)
    }
  })

  it('goes on between keys only while the same question, tab and rows are up', () => {
    expect(stillOnMenu(first, 'awaiting', typing)).toBe(true)
    expect(stillOnMenu(multi, 'awaiting', multi.replace('[ ] Lint', '[✓] Lint'))).toBe(true)
    expect(stillOnMenu(first, 'awaiting', multi)).toBe(false)
    expect(stillOnMenu(first, 'awaiting', submit)).toBe(false)
    expect(stillOnMenu(first, 'awaiting', first.replace('(○) Scope', '(✓) Scope'))).toBe(false)
    expect(stillOnMenu(first, 'awaiting', first.replace('notes/navide-probe.txt', 'notes/other.txt'))).toBe(false)
    expect(stillOnMenu(first, 'idle', typing)).toBe(false)
  })

  it('keeps a pane waiting on any page from being reclaimed', () => {
    for (const page of [first, typing, multi, submit]) {
      expect(reclaimBlockedBy(quietPane('kimi', page), THRESHOLD, NOW)).toBe('not-idle')
    }
  })

  it('answers the approval panel drawn under a question page left higher up', () => {
    const approval = fixture('kimi-0.39.0-approval.composed.txt')
    const both = `${first}\n${approval}`
    expect(parseMenuOptions(both)).toEqual(['Approve once', 'Approve for this session', 'Reject', 'Reject with feedback'])
    expect(keys('kimi', both, text(3, 'docs/probe.txt'))).toMatchObject({ ok: false })
    expect(stillOnMenu(first, 'awaiting', `${first}\n${approval}`)).toBe(false)
  })

  it('does not take a reply quoting a question page for one', () => {
    expect(matchAwaitingInput('kimi', 'Kimi shows [ ] Lint [✓] Unit tests [ ] Other ↑↓ select 1-3 / ↵ toggle ←/→/tab switch esc cancel')).toBe(false)
    expect(matchAwaitingInput('kimi', 'Then → [1] Submit [2] Cancel ↑↓ select 1/2 choose ↵ confirm ←/→/tab switch esc cancel')).toBe(false)
  })
})

// A digit confirms its row at once in kimi's approval panel and question
// dialog and in mcode's approval and Ask boxes (each CLI's source), except the
// rows that open a screen of their own: kimi's "Reject with feedback" and
// mcode's "Deny and guide MCode" take Enter there, pressed only once that
// screen is up (composed from the source; neither CLI ran on a real pane).
describe('rows that open a screen of their own take Enter once it is up', () => {
  const approval = fixture('kimi-0.39.0-approval.composed.txt')
  const feedback = approval
    .replace('  ▶ 1. Approve once', '    1. Approve once')
    .replace('    4. Reject with feedback', '  ▶ 4. Reject with feedback  █')
    .replace('  ↑/↓ select · 1/2/3/4 choose · ↵ confirm', '  Type feedback · ↵ submit.')
  const box = fixture('mcode-0.4.12-approval.composed.txt')
  const denyScreen = `${box.slice(0, box.indexOf('╭'))}╭─ × Deny action ─────────────────────────────── Bash ─╮
│ Add guidance for MCode, or leave this blank.          │
│ █                                                     │
├───────────────────────────────────────────────────────┤
│ Enter deny · Esc go back                              │
╰───────────────────────────────────────────────────────╯
`
  const run = (menu: string, keysOut: ReturnType<typeof keys>, now: string) =>
    keysOut.ok
      ? writeAnswerSteps({
          steps: keysOut.steps ?? [keysOut.keys],
          checks: keysOut.checks,
          menu,
          read: () => ({ displayStatus: 'awaiting', screen: now }),
          write: async () => ({ ok: true }),
          gapMs: 0,
        })
      : Promise.resolve('refused')

  it('presses the digit, then Enter on the screen it opened', () => {
    expect(keys('kimi', approval, option(4))).toMatchObject({ ok: true, keys: '4\r', steps: ['4', '\r'] })
    expect(keys('mcode', box, option(3))).toMatchObject({ ok: true, keys: '3\r', steps: ['3', '\r'] })
  })

  it('presses Enter only once that screen is up', async () => {
    expect(await run(approval, keys('kimi', approval, option(4)), feedback)).toEqual({ ok: true })
    expect(await run(approval, keys('kimi', approval, option(4)), approval)).toBe('prompt-changed')
    expect(await run(box, keys('mcode', box, option(3)), denyScreen)).toEqual({ ok: true })
    expect(await run(box, keys('mcode', box, option(3)), box)).toBe('prompt-changed')
  })

  it('does not take that screen left higher up, under a new box, for the one it opened', async () => {
    expect(await run(box, keys('mcode', box, option(3)), `${denyScreen}\n${box}`)).toBe('prompt-changed')
    expect(await run(approval, keys('kimi', approval, option(4)), `${feedback}\n${approval}`)).toBe('prompt-changed')
  })

  it('keeps a pane on that screen waiting, so it is not reclaimed', () => {
    expect(matchAwaitingInput('kimi', feedback)).toBe(true)
    expect(matchAwaitingInput('mcode', denyScreen)).toBe(true)
  })
})

// A permanent row is the user's own call from a private chat, as at the
// computer; a group chat or an agent answering never presses one.
describe('a permanent row, from the user own private chat only', () => {
  const box = fixture('mcode-0.4.12-approval.composed.txt')
  const approval = fixture('kimi-0.39.0-approval.composed.txt')
  const answer = (agentKey: string, screen: string, a: PaneAnswer, allowPermanent: boolean) =>
    resolveAnswerKeys({ agentKey, displayStatus: 'awaiting', awaitingKind: 'permission', screen, answer: a, allowPermanent })

  it('lets mcode allow for the conversation from a private chat, and nowhere else', () => {
    expect(answer('mcode', box, allow, true)).toEqual({ ok: true, keys: '1' })
    expect(answer('mcode', box, option(1), true)).toEqual({ ok: true, keys: '1' })
    expect(answer('mcode', box, allow, false)).toMatchObject({ ok: false })
  })

  it('saves mcode rule with Enter once its "Save permission rule" screen is up', () => {
    expect(answer('mcode', box, option(2), true)).toMatchObject({ ok: true, keys: '2\r', steps: ['2', '\r'] })
    expect(answer('mcode', box, option(2), false)).toMatchObject({ ok: false })
  })

  it('lets kimi approve for the session from a private chat only', () => {
    expect(answer('kimi', approval, option(2), true)).toEqual({ ok: true, keys: '2' })
    expect(answer('kimi', approval, option(2), false)).toMatchObject({ ok: false })
  })
})

describe('muse — approval box (muse 1.4.28, captured from a real pane)', () => {
  const box = fixture('muse-1.4.28-approval.txt')

  it('detects the approval box', () => {
    expect(matchAwaitingInput('muse', box)).toBe(true)
  })

  it('does not take the conversation without the box for a prompt', () => {
    expect(matchAwaitingInput('muse', box.slice(0, box.indexOf('Would you like')))).toBe(false)
    expect(matchAwaitingInput('muse', '1. Allow this stage once (y) is what the menu says.')).toBe(false)
  })

  it('reads the numbered menu under its "⟩" cursor', () => {
    expect(parseMenuOptions(box)).toEqual(['Allow this stage once (y)', 'Abort the entire command (esc)'])
  })

  it('answers from a chat with the key each option names', () => {
    expect(keys('muse', box, allow)).toEqual({ ok: true, keys: 'y' })
    expect(keys('muse', box, deny)).toEqual({ ok: true, keys: '\x1b' })
    expect(keys('muse', box, option(2))).toEqual({ ok: true, keys: '\x1b' })
  })

  it('keeps a pane waiting on it from being reclaimed', () => {
    expect(reclaimBlockedBy(quietPane('muse', box), THRESHOLD, NOW)).toBe('not-idle')
  })
})

describe('mcode — approval box (mcode 0.4.12, from its package)', () => {
  const box = fixture('mcode-0.4.12-approval.composed.txt')

  it('detects the approval box', () => {
    expect(matchAwaitingInput('mcode', box)).toBe(true)
  })

  it('does not take the conversation without the box for a prompt', () => {
    expect(matchAwaitingInput('mcode', box.slice(0, box.indexOf('╭')))).toBe(false)
    expect(matchAwaitingInput('mcode', 'Approval required: 1 Allow for this conversation')).toBe(false)
  })

  it('reads the numbered menu inside the box, without the hint under the cursor', () => {
    expect(parseMenuOptions(box)).toEqual([
      'Allow for this conversation',
      'Always allow matching actions',
      'Deny and guide MCode',
    ])
  })

  // mcode offers no allow-once: both allows hold past this prompt.
  it('refuses with Esc, and leaves both allows to a chat that may give them', () => {
    expect(keys('mcode', box, deny)).toEqual({ ok: true, keys: '\x1b' })
    expect(keys('mcode', box, allow)).toMatchObject({ ok: false })
    expect(keys('mcode', box, option(2))).toMatchObject({ ok: false })
  })

  // A multi-select Ask page (mcode 0.4.12's launcher chunk): a digit toggles
  // its "○"/"●" box, Enter sends the ticked ones. Enter with none ticked
  // would send the cursor's row, so every toggle is seen on screen first.
  describe('a multi-select Ask page', () => {
    const multi = fixture('mcode-0.4.12-ask-multi.composed.txt')
    const ticked = (state: string) =>
      multi.replace(/[○●](?= (\d) )/g, (_, d: string) => (state.includes(d) ? '●' : '○'))
    const pick = (options: number[]): PaneAnswer => ({ kind: 'multi', options })

    it('reads its rows as a multi-select menu, the ticked ones marked', () => {
      expect(parseMenuOptions(multi)).toEqual(['[ ] Unit tests', '[✓] Lint', '[ ] Type check', '[ ] Other…'])
    })

    it('keeps a pane on it waiting, so it is not reclaimed', () => {
      expect(matchAwaitingInput('mcode', multi)).toBe(true)
      expect(matchAwaitingInput('mcode', multi.slice(0, multi.indexOf('╭')))).toBe(false)
    })

    it('toggles the boxes that differ, then Enter, each seen on screen first', () => {
      expect(keys('mcode', multi, pick([1, 3]))).toEqual({
        ok: true,
        keys: '123\r',
        steps: ['1', '2', '3', '\r'],
        checks: [null, { ticked: [0, 1] }, { ticked: [0] }, { ticked: [0, 2] }],
      })
      expect(keys('mcode', multi, pick([2]))).toEqual({ ok: true, keys: '\r', steps: ['\r'], checks: [null] })
    })

    it('goes on only while each toggle shows', async () => {
      const answer = keys('mcode', multi, pick([1, 3]))
      if (!answer.ok || !answer.steps) throw new Error('no steps')
      const screens = [ticked('12'), ticked('1'), ticked('13')]
      const sent: string[] = []
      const run = (later: string[]) => {
        sent.length = 0
        let at = 0
        return writeAnswerSteps({
          steps: answer.steps!,
          menu: multi,
          read: () => ({ displayStatus: 'awaiting', screen: later[Math.min(at, later.length - 1)] }),
          write: async (d: string) => {
            sent.push(d)
            at = sent.length - 1
            return { ok: true }
          },
          gapMs: 0,
          checks: answer.checks,
        })
      }
      expect(await run(screens)).toEqual({ ok: true })
      expect(sent).toEqual(['1', '2', '3', '\r'])
      expect(await run([ticked('12'), ticked('12'), ticked('12')])).toBe('prompt-changed')
      expect(sent).toEqual(['1', '2'])
    })

    it('refuses what the page cannot take', () => {
      expect(keys('mcode', multi, pick([]))).toMatchObject({ ok: false })
      expect(keys('mcode', multi, pick([4]))).toMatchObject({ ok: false })
      expect(keys('mcode', multi, pick([1, 1]))).toMatchObject({ ok: false })
      expect(keys('mcode', multi, { kind: 'multi', options: [1], text: 'smoke' })).toMatchObject({ ok: false })
      expect(keys('mcode', multi, option(1))).toMatchObject({ ok: false })
      expect(keys('mcode', multi, allow)).toMatchObject({ ok: false })
      const ask = '  ? Overwrite?\n  › 1 Yes\n    2 No\n\n  ↑↓ move · 1-2 select · Enter send\n'
      expect(keys('mcode', ask, pick([1]))).toMatchObject({ ok: false })
    })

    it('refuses a page whose rows run past the box', () => {
      const cut = multi.replace('│   ○ 3  Type check', '│   … 2 more below ')
      expect(keys('mcode', cut, pick([1]))).toMatchObject({ ok: false })
    })
  })

  // "Other…" opens mcode's typing screen ("Type your answer · Enter send"):
  // its digit on a single-select page, "o" on a multi-select one. The text is
  // pasted only once that screen is up, and Enter then sends it (mcode 0.4.12's
  // launcher chunk; its input takes a bracketed paste).
  describe('the "Other…" row', () => {
    const single = '  ? Which checks?\n  › 1 Unit tests\n    2 Lint\n    3 Other…\n\n  ↑↓ move · 1-3 select · Enter send\n'
    const multi = fixture('mcode-0.4.12-ask-multi.composed.txt')
    const typing = fixture('mcode-0.4.12-ask-typing.composed.txt')
    const other = (n: number, text?: string): PaneAnswer => ({ kind: 'question', option: n, ...(text !== undefined ? { text } : {}) })
    const paste = (text: string) => `\x1b[200~${text}\x1b[201~`
    const run = async (menu: string, answer: AnswerKeys, later: string) => {
      if (!answer.ok || !answer.steps) throw new Error('no steps')
      const sent: string[] = []
      const resp = await writeAnswerSteps({
        steps: answer.steps,
        menu,
        read: () => ({ displayStatus: 'awaiting', screen: later }),
        write: async (d: string) => {
          sent.push(d)
          return { ok: true }
        },
        gapMs: 0,
        checks: answer.checks,
      })
      return { resp, sent }
    }

    it('keeps a pane on the typing screen waiting, so it is not reclaimed', () => {
      expect(matchAwaitingInput('mcode', typing)).toBe(true)
      expect(matchAwaitingInput('mcode', 'it said: Type your answer · Enter send · Esc back')).toBe(false)
    })

    it('refuses "Other…" with no text before any key, so no empty box is left open', () => {
      expect(keys('mcode', single, other(3))).toMatchObject({ ok: false })
      expect(keys('mcode', multi, { kind: 'multi', options: [4] })).toMatchObject({ ok: false })
    })

    it('types a single-select page answer once the typing screen is up', async () => {
      const answer = keys('mcode', single, other(3, 'ship it'))
      expect(answer).toMatchObject({ ok: true, steps: ['3', paste('ship it'), '\r'] })
      expect(await run(single, answer, typing)).toEqual({ resp: { ok: true }, sent: ['3', paste('ship it'), '\r'] })
      expect(await run(single, answer, single)).toEqual({ resp: 'prompt-changed', sent: ['3'] })
    })

    it('types a multi-select page answer with "o", when "Other…" is the only row picked', async () => {
      const answer = keys('mcode', multi, { kind: 'multi', options: [4], text: 'ship it' })
      expect(answer).toMatchObject({ ok: true, steps: ['o', paste('ship it'), '\r'] })
      expect(await run(multi, answer, typing)).toEqual({ resp: { ok: true }, sent: ['o', paste('ship it'), '\r'] })
      expect(await run(multi, answer, multi)).toEqual({ resp: 'prompt-changed', sent: ['o'] })
    })

    it('says plainly that "Other…" goes on its own on a multi-select page', () => {
      expect(keys('mcode', multi, { kind: 'multi', options: [1, 4], text: 'ship it' })).toMatchObject({
        ok: false,
        errorCode: 'other-alone',
      })
    })

    // mcode reopens the typing screen with what was typed there before, in
    // its input row (no prompt mark) right above the rule: text pasted after
    // it would send words the user never said.
    const lines = typing.split('\n')
    const inputAt = lines.findIndex((l) => l.startsWith('├')) - 1
    const draft = lines.map((l, i) => (i === inputAt ? l.replace('│      ', '│ half ') : l)).join('\n')

    it('reads the input row right above the rule: blank is empty, anything else a draft', async () => {
      expect(lines[inputAt].slice(1, -1).trim()).toBe('')
      const answer = keys('mcode', single, other(3, 'ship it'))
      expect((await run(single, answer, typing)).sent).toEqual(['3', paste('ship it'), '\r'])
      expect((await run(single, answer, draft)).sent).toEqual(['3', '\x1b'])
    })

    it('takes only the "Esc back" typing screen, where Esc goes back to the menu', async () => {
      const answer = keys('mcode', single, other(3, 'ship it'))
      const cancel = typing.replace('Esc back  ', 'Esc cancel')
      expect(await run(single, answer, cancel)).toEqual({ resp: 'prompt-changed', sent: ['3'] })
    })

    it('leaves a half-typed draft alone, back on the menu, and says so', async () => {
      const answer = keys('mcode', single, other(3, 'ship it'))
      expect(await run(single, answer, draft)).toEqual({ resp: 'draft-present', sent: ['3', '\x1b'] })
      const box = keys('mcode', multi, { kind: 'multi', options: [4], text: 'ship it' })
      expect(await run(multi, box, draft)).toEqual({ resp: 'draft-present', sent: ['o', '\x1b'] })
    })

    it('types nothing when the input row cannot be read', async () => {
      const answer = keys('mcode', single, other(3, 'ship it'))
      // No row of the box above the rule: only its title.
      const unread = lines.filter((l, i) => i > inputAt || !l.startsWith('│')).join('\n')
      expect(await run(single, answer, unread)).toEqual({ resp: 'prompt-changed', sent: ['3', '\x1b'] })
    })

    // A chat's "/cancel <id>" clears it: mcode's Ctrl+E then Ctrl+U, the input
    // seen empty before Esc goes back to the menu.
    it('clears a draft on request, seeing it gone before going back', async () => {
      const clear = keys('mcode', single, { kind: 'clear-draft', option: 3 })
      expect(clear).toMatchObject({ ok: true, steps: ['3', '\x05', '\x15', '\x1b'] })
      expect(await run(single, clear, typing)).toEqual({ resp: { ok: true }, sent: ['3', '\x05', '\x15', '\x1b'] })
      expect(await run(single, clear, draft)).toEqual({ resp: 'draft-present', sent: ['3', '\x05', '\x15', '\x1b'] })
      expect(keys('mcode', multi, { kind: 'clear-draft', option: 4 })).toMatchObject({ ok: true, steps: ['o', '\x05', '\x15', '\x1b'] })
      expect(keys('mcode', single, { kind: 'clear-draft', option: 1 })).toMatchObject({ ok: false })
      expect(keys('kimi', single, { kind: 'clear-draft', option: 3 })).toMatchObject({ ok: false })
    })

    it('takes one line of text, on the "Other…" row only', () => {
      expect(keys('mcode', single, other(1, 'ship it'))).toMatchObject({ ok: false })
      for (const text of ['', '   ', 'ship\nit', 'ship\rit', 'ship\x1b[Ait', 'ship\tit']) {
        expect(keys('mcode', single, other(3, text))).toMatchObject({ ok: false })
        expect(keys('mcode', multi, { kind: 'multi', options: [4], text })).toMatchObject({ ok: false })
      }
    })
  })

  // A question's option is its digit, whatever it says: only a permission
  // answer is a refusal, and Esc goes with that alone.
  it('answers a question row by its digit, a "No" row included', () => {
    const ask = '  ? Overwrite the existing probe file?\n  › 1 Yes\n    2 No\n\n  ↑↓ move · 1-2 select · Enter send\n'
    expect(keys('mcode', ask, option(2))).toEqual({ ok: true, keys: '2' })
    expect(keys('mcode', ask, option(1))).toEqual({ ok: true, keys: '1' })
  })

  it('keeps a pane waiting on it from being reclaimed', () => {
    expect(reclaimBlockedBy(quietPane('mcode', box), THRESHOLD, NOW)).toBe('not-idle')
  })
})

// An answer from a chat must press only what the vendor's own menu means:
// never a key the screen text chose, never a row read off another shape.
describe('answers from a chat stay on the vendor menu they were worked out on', () => {
  const shell = fixture('cursor-2026.08.25-approval.composed.txt')
  const box = fixture('droid-0.204.0-approval.composed.txt')

  it('never sends a key other than y, n or Esc off an option hint', () => {
    const later = shell.replace('Run Everything (shift+tab)', 'Run later (shift+tab)')
    expect(keys('cursor', later, option(3))).toMatchObject({ ok: false })
    const tabFirst = shell.replace('Run (once) (y)', 'Run now (tab)')
    expect(keys('cursor', tabFirst, allow)).toMatchObject({ ok: false })
  })

  it('reads the vendor menu, not a numbered list higher up in the conversation', () => {
    const listed = shell.replace(' > run the shell command', ' 1. Delete the build folder\n 2. Push to main\n > run the shell command')
    expect(parseMenuOptions(listed)[0]).toBe('Run (once) (y)')
    expect(keys('cursor', listed, option(1))).toEqual({ ok: true, keys: 'y' })
  })

  it('answers a vendor only while its own prompt is on screen', () => {
    const claude = ' Do you want to proceed?\n ❯ 1. Yes\n   2. No, and tell Claude what to do differently (esc)\n'
    for (const key of ['cursor', 'droid', 'kimi', 'muse', 'mcode', 'pi']) {
      expect(keys(key, claude, allow), key).toEqual({ ok: false, error: 'no option menu on screen' })
    }
  })

  it('answers claude on its own numbered menu, not on another vendor box quoted above it', () => {
    const quoted = `${fixture('pi-0.84.0-project-trust.txt')}\n Do you want to proceed?\n ❯ 1. Yes\n   2. No, and tell Claude what to do differently (esc)\n`
    expect(keys('claude', quoted, allow)).toEqual({ ok: true, keys: '1' })
    expect(keys('claude', quoted, option(2))).toEqual({ ok: true, keys: '2' })
  })

  it('does not let a numbered list stand in for a box that went away', () => {
    const listed = ` 1. Build\n 2. Test\n${box}`
    expect(stillOnMenu(listed, 'awaiting', ' 1. Build\n 2. Test\n')).toBe(false)
  })

  it('stops a multi-step answer when the box changed or went away between steps', () => {
    expect(stillOnMenu(box, 'awaiting', box)).toBe(true)
    expect(stillOnMenu(box, 'awaiting', box.replaceAll('navide-probe', 'other-probe'))).toBe(false)
    expect(stillOnMenu(box, 'awaiting', box.slice(0, box.indexOf('╭')))).toBe(false)
    expect(stillOnMenu(box, 'idle', box)).toBe(false)
  })
})

describe('pi — project trust at launch (pi 0.84.0, captured from a real pane)', () => {
  const trust = fixture('pi-0.84.0-project-trust.txt')
  const OPTIONS = [
    'Trust',
    `Trust parent folder (${TMP})`,
    'Trust (this session only)',
    'Do not trust',
    'Do not trust (this session only)',
  ]

  it('detects the trust menu', () => {
    expect(matchAwaitingInput('pi', trust)).toBe(true)
  })

  it('does not take the folder question without its menu for a prompt', () => {
    expect(matchAwaitingInput('pi', trust.slice(0, trust.indexOf(' → Trust')))).toBe(false)
  })

  it('reads the unnumbered menu', () => {
    expect(parseMenuOptions(trust)).toEqual(OPTIONS)
  })

  it('says which options are remembered: trusting a folder is, a refusal never allows', () => {
    const pi = AGENT_SPECS.find((s) => s.agentKey === 'pi')
    expect(pi?.optionScopes?.(OPTIONS)).toEqual(['permanent', 'permanent', 'once', 'once', 'once'])
  })

  // The wording alone read these two the wrong way round: "Trust" says nothing
  // of being remembered, and "this session only" sounded like a session-wide
  // allow.
  it('does not press a remembered trust, nor a row whose wording reads as lasting', () => {
    expect(keys('pi', trust, allow)).toMatchObject({ ok: false })
    expect(keys('pi', trust, option(1))).toMatchObject({ ok: false })
    expect(keys('pi', trust, option(2))).toMatchObject({ ok: false })
    // Marked once, but "this session" in the wording still counts as lasting.
    expect(keys('pi', trust, option(3))).toMatchObject({ ok: false })
    expect(keys('pi', trust, option(5))).toMatchObject({ ok: false })
  })

  it('refuses with the menu own cancel, which stores nothing', () => {
    expect(keys('pi', trust, deny)).toEqual({ ok: true, keys: '\x1b' })
    expect(keys('pi', trust, option(4))).toEqual({
      ok: true,
      keys: '\x1b[B\x1b[B\x1b[B\r',
      steps: ['\x1b[B', '\x1b[B', '\x1b[B', '\r'],
    })
  })

  it('keeps a pane waiting on it from being reclaimed', () => {
    expect(reclaimBlockedBy(quietPane('pi', trust), THRESHOLD, NOW)).toBe('not-idle')
  })
})

// A pane wrongly held as awaiting gets no dispatch and is never reclaimed, so
// each rule has to be bound to what only the live menu draws (its cursor row,
// its box, the help line under it): an agent's reply that quotes the menu, or
// what is left on screen once it was answered, must not read as a prompt.
describe('muse option scopes', () => {
  it('says which options are remembered: the captured once and abort are not', () => {
    const scopes = AGENT_SPECS.find((s) => s.agentKey === 'muse')!.optionScopes!
    expect(scopes(['Allow this stage once (y)', 'Abort the entire command (esc)'])).toEqual(['once', 'once'])
    expect(scopes(['Allow for this session (a)', 'Something else'])).toEqual(['permanent', null])
  })
})

describe('prose and answered menus are not prompts', () => {
  const notAPrompt = (key: string, screen: string) => expect(matchAwaitingInput(key, screen)).toBe(false)

  it('cursor: a reply quoting its approval menu', () => {
    notAPrompt('cursor', 'Cursor will ask Run this command? and offer Run (once) (y), Add Shell(echo) to allowlist? (tab), Run Everything (shift+tab) and Skip & tell the agent what to do instead (esc or n).')
  })
  it('cursor: the screen once the menu was answered', () => {
    const shell = fixture('cursor-2026.08.25-approval.composed.txt')
    notAPrompt('cursor', `${shell.slice(0, shell.indexOf('  → Run'))} ✓ Ran echo navide-probe\n navide-probe\n`)
  })

  it('droid: a reply quoting its approval box', () => {
    notAPrompt('droid', 'Droid shows "Command to approve", then Yes, allow, Yes, and always allow low impact commands, No, cancel, with ↑↓ navigate · Enter select · Esc cancel under them.')
  })
  it('droid: the screen once the box was answered', () => {
    const box = fixture('droid-0.204.0-approval.composed.txt')
    notAPrompt('droid', `${box.slice(0, box.indexOf('╭'))}  ⎿ Yes, allow\n  navide-probe\n`)
  })

  it('kimi: a reply quoting its approval panel and question', () => {
    notAPrompt('kimi', 'Kimi lists 1. Approve once 2. Approve for this session 3. Reject 4. Reject with feedback ↑/↓ select · 1/2/3/4 choose · ↵ confirm')
    notAPrompt('kimi', 'Its question dialog says [1] navide-probe.txt [2] Other ↑↓ select  1-2 / ↵ choose  ←/→/tab switch  esc cancel')
  })
  it('kimi: the screen once the panel was answered', () => {
    const approval = fixture('kimi-0.39.0-approval.composed.txt')
    notAPrompt('kimi', `${approval.slice(0, approval.indexOf('  ▶ 1.'))}  ✓ Approved once\n`)
  })

  it('muse: a reply quoting its approval box', () => {
    notAPrompt('muse', 'Muse asks: 1. Allow this stage once (y) 2. Abort the entire command (esc) Change approval defaults in /permissions')
  })
  it('muse: the screen once the box was answered', () => {
    const box = fixture('muse-1.4.28-approval.txt')
    notAPrompt('muse', `${box.slice(0, box.indexOf('⟩ 1.'))}✓ Allowed this stage once\n`)
  })

  it('mcode: a reply quoting its approval box and question', () => {
    notAPrompt('mcode', 'MiniMax Code shows ◆ Approval required with 1 Allow for this conversation, 2 Always allow matching actions and 3 Deny and guide MCode.')
    notAPrompt('mcode', 'The Ask box ends with ↑↓ move · 1-3 select · Enter send')
  })
  it('mcode: the screen once the box was answered', () => {
    const box = fixture('mcode-0.4.12-approval.composed.txt')
    notAPrompt('mcode', `${box.slice(0, box.indexOf('│ › 1')).replace('◆ Approval required', '◌ Applying permission…')}│ Allowed for this conversation │\n`)
  })

  it('pi: a reply quoting its trust menu', () => {
    notAPrompt('pi', 'pi asks Trust project folder? with Trust, Trust (this session only), Do not trust and ↑↓ navigate  enter select  escape/ctrl+c cancel.')
  })
  it('pi: the screen once the menu was answered', () => {
    const trust = fixture('pi-0.84.0-project-trust.txt')
    notAPrompt('pi', `${trust.slice(0, trust.indexOf(' → Trust'))} Trusted for this session\n`)
  })
})
