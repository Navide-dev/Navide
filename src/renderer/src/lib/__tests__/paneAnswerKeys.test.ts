import { afterEach, describe, expect, it } from 'vitest'
import { AGENT_SPECS } from '../../platform/plugin-shell/agents'
import { asksQuestionMenu, asksUntouchedQuestion, awaitingCommandText, awaitingPromptText, isPermanentAllow, optionScopesFor, parseMenuOptions, resolveAnswerKeys, stillOnMenu, writeAnswerSteps, type PaneAnswer } from '../paneAnswerKeys'

const CLAUDE_PERMISSION = [
  'Do you want to make this edit to useTerminal.ts?',
  '❯ 1. Yes',
  "  2. Yes, and don't ask again this session",
  '  3. No, and tell Claude what to do differently (esc)',
].join('\n')

const CLAUDE_QUESTION = [
  '  1. Merge them into one state',
  '  2. Keep them separate',
  '  3. Type something.',
  '  4. Chat about this',
  'Enter to select · Tab/Arrow keys to navigate· Esc to cancel',
].join('\n')

const CODEX_PERMISSION = [
  'Would you like to run the following command?',
  '› 1. Yes, just this once',
  "  2. Yes, and don't ask again for this command in this session",
  '  3. No, and tell Codex what to do differently',
].join('\n')

function resolve(agentKey: string, answer: PaneAnswer, screen: string, awaitingKind: string | null = answer.kind) {
  return resolveAnswerKeys({ agentKey, displayStatus: 'awaiting', awaitingKind, screen, answer })
}

describe('parseMenuOptions', () => {
  it('reads the numbered options with or without a cursor marker', () => {
    expect(parseMenuOptions(CLAUDE_PERMISSION)).toEqual([
      'Yes',
      "Yes, and don't ask again this session",
      'No, and tell Claude what to do differently (esc)',
    ])
    expect(parseMenuOptions(CLAUDE_QUESTION)).toHaveLength(4)
    expect(parseMenuOptions(CODEX_PERMISSION)[0]).toBe('Yes, just this once')
  })

  it("reads a subagent's two-option box under its background-agents footer", () => {
    const screen = [
      ' Bash command · from the general-purpose agent             ctrl+x r to report unwanted prompt · 5 of 5',
      " │ Dangerous rm operation on 'out/*': Claude Code can't follow the directory changes in this command, so",
      " │ it can't tell what that would remove",
      ' Do you want to proceed?',
      ' ❯ 1. Yes',
      '   2. No',
      ' ↑ 7 more lines',
      ' Tab to amend · ctrl+x ctrl+k twice to stop background agents · Esc to cancel',
    ].join('\n')
    expect(parseMenuOptions(screen)).toEqual(['Yes', 'No'])
    expect(awaitingPromptText(screen)).toContain("Dangerous rm operation on 'out/*'")
  })

  it('keeps the last menu when an older numbered list is still on screen', () => {
    expect(parseMenuOptions(`1. old\n2. list\nprose\n${CODEX_PERMISSION}`)[0]).toBe('Yes, just this once')
  })

  it('finds nothing in ordinary output', () => {
    expect(parseMenuOptions('Running tests…\n12 passed')).toEqual([])
  })
})

describe('a menu with rows out of view, in a short pane', () => {
  const keys = 'Enter to select · ↑/↓ to navigate · \nEsc to cancel'

  it('reads the row marked "↓"', () => {
    const screen = `Which fruit?\n\n❯ 1. Apple\n     A red one\n↓ 2. Banana\n     A yellow one\n──────\n  4. Chat about this\n↑ 1 more line\n${keys}`
    expect(parseMenuOptions(screen)).toEqual(['Apple', 'Banana'])
    expect(resolve('claude', { kind: 'question', option: 2 }, screen)).toEqual({ ok: true, keys: '2' })
  })

  it('reads every row when only one is marked', () => {
    expect(parseMenuOptions(`Which fruit?\n❯ 1. Apple\n  2. Banana\n↓ 3. Cherry\n${keys}`)).toEqual(['Apple', 'Banana', 'Cherry'])
  })

  it('does not take the rows of an older list for those out of view above', () => {
    const screen = `1. Wash it\n2. Peel it\n\nWhich fruit?\n↑ 2. Banana\n❯ 3. Cherry\n${keys}`
    expect(parseMenuOptions(screen)).toEqual([])
    expect(resolve('claude', { kind: 'question', option: 1 }, screen).ok).toBe(false)
  })

  it('does not put an "↑" row under the first row of an older list', () => {
    expect(parseMenuOptions(`1. Wash it\n\nWhich fruit?\n↑ 2. Banana\n❯ 3. Cherry\n${keys}`)).not.toContain('Banana')
  })
})

describe('awaitingPromptText', () => {
  it('keeps the last 12 non-empty lines within 800 characters', () => {
    const screen = Array.from({ length: 30 }, (_, i) => (i % 2 ? '' : `line ${i}`)).join('\n')
    const text = awaitingPromptText(screen)
    expect(text.split('\n')).toHaveLength(12)
    expect(text.endsWith('line 28')).toBe(true)
    expect(awaitingPromptText('x'.repeat(2000))).toHaveLength(800)
  })
})

describe('resolveAnswerKeys', () => {
  it('maps a claude permission to 1 / Esc', () => {
    expect(resolve('claude', { kind: 'permission', choice: 'allow' }, CLAUDE_PERMISSION)).toEqual({ ok: true, keys: '1' })
    expect(resolve('claude', { kind: 'permission', choice: 'deny' }, CLAUDE_PERMISSION)).toEqual({ ok: true, keys: '\x1b' })
  })

  it('maps a codex permission the same way', () => {
    expect(resolve('codex', { kind: 'permission', choice: 'allow' }, CODEX_PERMISSION)).toEqual({ ok: true, keys: '1' })
    expect(resolve('codex', { kind: 'permission', choice: 'deny' }, CODEX_PERMISSION)).toEqual({ ok: true, keys: '\x1b' })
  })

  it('maps a question option to its digit, only if the menu has it', () => {
    expect(resolve('claude', { kind: 'question', option: 2 }, CLAUDE_QUESTION)).toEqual({ ok: true, keys: '2' })
    expect(resolve('claude', { kind: 'question', option: 5 }, CLAUDE_QUESTION)).toMatchObject({ ok: false })
    expect(resolve('claude', { kind: 'question', option: 0 }, CLAUDE_QUESTION)).toMatchObject({ ok: false })
  })

  it('answers aider with y/n and Enter, and refuses questions there', () => {
    expect(resolve('aider', { kind: 'permission', choice: 'allow' }, '')).toEqual({ ok: true, keys: 'y\r' })
    expect(resolve('aider', { kind: 'permission', choice: 'deny' }, '')).toEqual({ ok: true, keys: 'n\r' })
    expect(resolve('aider', { kind: 'question', option: 1 }, '')).toEqual({ ok: false, error: 'unsupported for aider' })
  })

  it('refuses a vendor with no known mapping', () => {
    expect(resolve('not-a-real-cli', { kind: 'permission', choice: 'allow' }, CLAUDE_PERMISSION)).toEqual({
      ok: false,
      error: 'unsupported for not-a-real-cli',
    })
  })

  it('refuses unless the pane is awaiting the same kind', () => {
    expect(
      resolveAnswerKeys({
        agentKey: 'claude',
        displayStatus: 'running',
        awaitingKind: null,
        screen: CLAUDE_PERMISSION,
        answer: { kind: 'permission', choice: 'allow' },
      })
    ).toMatchObject({ ok: false })
    expect(resolve('claude', { kind: 'permission', choice: 'allow' }, CLAUDE_PERMISSION, 'question')).toMatchObject({ ok: false })
  })

  it('answers a question menu whatever awaitingKind says, as long as the option is on screen', () => {
    // claude's AskUserQuestion box reports awaitingKind 'permission'.
    expect(resolve('claude', { kind: 'question', option: 2 }, CLAUDE_QUESTION, 'permission')).toEqual({ ok: true, keys: '2' })
    expect(resolve('claude', { kind: 'question', option: 2 }, CLAUDE_QUESTION, 'question')).toEqual({ ok: true, keys: '2' })
    expect(resolve('claude', { kind: 'question', option: 5 }, CLAUDE_QUESTION, 'permission')).toMatchObject({ ok: false })
    expect(resolve('claude', { kind: 'question', option: 1 }, 'no menu here', 'question')).toMatchObject({ ok: false })
  })

  it('refuses when the screen does not show the menu the answer assumes', () => {
    expect(resolve('claude', { kind: 'permission', choice: 'allow' }, 'plain output')).toMatchObject({ ok: false })
    expect(resolve('claude', { kind: 'permission', choice: 'allow' }, CLAUDE_QUESTION)).toMatchObject({ ok: false })
    expect(resolve('claude', { kind: 'permission', choice: 'deny' }, CLAUDE_QUESTION)).toMatchObject({ ok: false })
  })

  it('never presses a permanent-allow option, whichever way it is asked for', () => {
    expect(resolve('claude', { kind: 'question', option: 2 }, CLAUDE_PERMISSION, 'permission')).toMatchObject({ ok: false })
    expect(resolve('codex', { kind: 'question', option: 2 }, CODEX_PERMISSION, 'permission')).toMatchObject({ ok: false })
    const permanentFirst = ['Allow this?', "❯ 1. Yes, and don't ask again this session", '  2. No'].join('\n')
    expect(resolve('claude', { kind: 'permission', choice: 'allow' }, permanentFirst)).toMatchObject({ ok: false })
    expect(resolve('claude', { kind: 'question', option: 1 }, permanentFirst, 'permission')).toMatchObject({ ok: false })
    // The safe choices on the same menus still work.
    expect(resolve('claude', { kind: 'question', option: 1 }, CLAUDE_PERMISSION, 'permission')).toEqual({ ok: true, keys: '1' })
    expect(resolve('claude', { kind: 'permission', choice: 'deny' }, permanentFirst)).toEqual({ ok: true, keys: '\x1b' })
  })
})

describe('isPermanentAllow', () => {
  it('matches the claude / codex permanent wording and nothing one-off', () => {
    for (const text of [
      "Yes, and don't ask again this session",
      "Yes, and don’t ask again for this command in this session",
      'Yes, allow all edits during this session (shift+tab)',
      'Always allow Bash(rm:*)',
      'Auto-accept edits',
      // claude 2.1.303's Bash box: switching the pane to auto mode approves
      // every later prompt, so it is as permanent as "always allow".
      'Yes, and switch to auto mode · auto mode handles these prompts for',
      '是，並且不再詢問',
      '一律允許',
      '自動核准',
      'はい、今後は確認しない',
    ]) {
      expect(isPermanentAllow(text), text).toBe(true)
    }
    for (const text of ['Yes', 'Yes, just this once', 'No, and tell Claude what to do differently (esc)', 'Keep it']) {
      expect(isPermanentAllow(text), text).toBe(false)
    }
  })
})

describe('resolveAnswerKeys with the prompt the caller checked', () => {
  const SAFE = ['Bash command', '  npm test', 'Do you want to proceed?', '❯ 1. Yes', '  2. No (esc)'].join('\n')
  const RISKY = ['Bash command', '  rm -rf ~', 'Do you want to proceed?', '❯ 1. Yes', '  2. No (esc)'].join('\n')
  const checked = (screen: string) => ({ prompt: awaitingPromptText(screen), options: parseMenuOptions(screen) })
  const press = (screen: string, expected: { prompt: string; options: string[] }) =>
    resolveAnswerKeys({
      agentKey: 'claude', displayStatus: 'awaiting', awaitingKind: 'permission', screen,
      answer: { kind: 'permission', choice: 'allow' }, expected,
    })

  it('presses the keys while the checked prompt is still on screen', () => {
    expect(press(SAFE, checked(SAFE))).toEqual({ ok: true, keys: '1' })
  })

  it('ignores a re-wrap that only moves whitespace', () => {
    const rewrapped = { prompt: checked(SAFE).prompt.replace(/\n/g, '\n  '), options: checked(SAFE).options }
    expect(press(SAFE, rewrapped)).toEqual({ ok: true, keys: '1' })
  })

  it('refuses when a different prompt replaced the checked one', () => {
    const result = press(RISKY, checked(SAFE))
    expect(result.ok).toBe(false)
    expect(result).toMatchObject({ errorCode: 'prompt-changed' })
  })

  // Claude Code counts down under an unattended prompt, a new number every second.
  const counting = (screen: string, left: string) =>
    `${screen}\n⚠ Claude Code will automatically deny this request in ${left}, to avoid blocking progress on an unattended session`

  it('reads a prompt the same while only its auto-deny countdown ticks', () => {
    expect(awaitingPromptText(counting(RISKY, '1:19'))).toBe(awaitingPromptText(counting(RISKY, '1:18')))
    const wrapped = (left: string) => `${RISKY}\n⚠ Claude Code will automatically deny this request in\n${left}, to avoid blocking progress`
    expect(awaitingPromptText(wrapped('0:59'))).toBe(awaitingPromptText(wrapped('0:58')))
  })

  it('presses the keys checked against an earlier tick of the countdown', () => {
    expect(press(counting(SAFE, '0:58'), checked(counting(SAFE, '1:19')))).toEqual({ ok: true, keys: '1' })
  })

  it('still refuses a different prompt under the countdown', () => {
    expect(press(counting(RISKY, '0:58'), checked(counting(SAFE, '1:19')))).toMatchObject({ ok: false, errorCode: 'prompt-changed' })
  })

  it('refuses when only the menu changed', () => {
    const other = ['Bash command', '  npm test', 'Do you want to proceed?', '❯ 1. Yes', '  2. Yes, always', '  3. No (esc)'].join('\n')
    expect(press(other, checked(SAFE))).toMatchObject({ ok: false, errorCode: 'prompt-changed' })
  })
})

// Claude Code 2.1.304's AskUserQuestion box, as its components render it: a
// single-select menu ends in the "Other" text row ("Type something.") with
// "Chat about this" under a divider; a multi-select menu boxes every row,
// its "Other" row included, and puts a Submit (or Next) button after them.
const DOWN = '\x1b[B'
const UP = '\x1b[A'

const CLAUDE_SINGLE_WITH_OTHER = [
  'Which approach?',
  '❯ 1. Merge them into one state',
  '  2. Keep them separate',
  '  3. Type something.',
  '────────────────',
  '  4. Chat about this',
  'Enter to select · ↑/↓ to navigate · Esc to cancel',
].join('\n')

const claudeMulti = (focus: number, checked: number[] = []) =>
  [
    '←  ☐ Checks  ✔ Submit  →',
    'Which checks should run?',
    ...['Lint', 'Unit tests', 'Type something'].map(
      (label, i) => `${i === focus ? '❯' : ' '} ${i + 1}. [${checked.includes(i + 1) ? '✔' : ' '}] ${label}`,
    ),
    '     Submit',
    '────────────────',
    '  4. Chat about this',
    'Enter to select · Tab/Arrow keys to navigate · Esc to cancel',
  ].join('\n')

describe('asksQuestionMenu', () => {
  it('a question with a row ticked, or words in its last row, is no longer untouched', () => {
    for (const screen of [CLAUDE_QUESTION, claudeMulti(0), claudeMulti(1)]) expect(asksUntouchedQuestion(screen)).toBe(true)
    for (const screen of [claudeMulti(0, [1]), claudeMulti(2, [1, 2]), CLAUDE_QUESTION.replace('Type something.', 'the blue'), CODEX_PERMISSION, '']) expect(asksUntouchedQuestion(screen)).toBe(false)
  })

  it('tells a question from an approval', () => {
    for (const screen of [CLAUDE_QUESTION, CLAUDE_SINGLE_WITH_OTHER, claudeMulti(0)]) expect(asksQuestionMenu(screen)).toBe(true)
    for (const screen of [CODEX_PERMISSION, '❯ 1. Yes\n  2. No\nEsc to cancel · Tab to amend', '']) expect(asksQuestionMenu(screen)).toBe(false)
  })
})

describe('resolveAnswerKeys for free text and multi-select (claude)', () => {
  it('moves to the "Other" row, types the text and submits it, one step at a time', () => {
    const r = resolve('claude', { kind: 'question', option: 3, text: 'keep both' }, CLAUDE_SINGLE_WITH_OTHER, 'permission')
    expect(r).toEqual({ ok: true, keys: `${DOWN}${DOWN}keep both\r`, steps: [DOWN, DOWN, 'keep both', '\r'] })
  })

  it('types only printable text: control characters never reach the pane', () => {
    const r = resolve('claude', { kind: 'question', option: 3, text: 'a\x1b[2J\r\nb\x03' }, CLAUDE_SINGLE_WITH_OTHER, 'permission')
    expect(r.ok && r.steps).toEqual([DOWN, DOWN, 'a [2J b', '\r'])
  })

  it('refuses text for a row that takes none, and an empty text', () => {
    expect(resolve('claude', { kind: 'question', option: 2, text: 'x' }, CLAUDE_SINGLE_WITH_OTHER, 'permission').ok).toBe(false)
    expect(resolve('claude', { kind: 'question', option: 3, text: ' \x1b ' }, CLAUDE_SINGLE_WITH_OTHER, 'permission').ok).toBe(false)
  })

  it('toggles the picked boxes by number, then moves past the last row to Submit', () => {
    const r = resolve('claude', { kind: 'multi', options: [1, 2] }, claudeMulti(0), 'permission')
    expect(r.ok && r.steps).toEqual(['1', '2', DOWN, DOWN, DOWN, '\r'])
  })

  it('toggles only the boxes whose state differs from the answer', () => {
    const r = resolve('claude', { kind: 'multi', options: [2] }, claudeMulti(1, [1, 2]), 'permission')
    expect(r.ok && r.steps).toEqual(['1', DOWN, DOWN, '\r'])
  })

  it('types the free text into the "Other" row, which picks it, then submits', () => {
    const r = resolve('claude', { kind: 'multi', options: [1, 3], text: 'docs' }, claudeMulti(0), 'permission')
    expect(r.ok && r.steps).toEqual(['1', DOWN, DOWN, 'docs', DOWN, '\r'])
  })

  it('leaves the text row before pressing digits, which would be typed there', () => {
    const r = resolve('claude', { kind: 'multi', options: [1] }, claudeMulti(2), 'permission')
    expect(r.ok && r.steps).toEqual([UP, '1', DOWN, DOWN, '\r'])
  })

  it('refuses a row that is not a box, text without the "Other" row, and a permanent allow', () => {
    expect(resolve('claude', { kind: 'multi', options: [1, 4] }, claudeMulti(0), 'permission').ok).toBe(false)
    expect(resolve('claude', { kind: 'multi', options: [1], text: 'x' }, claudeMulti(0), 'permission').ok).toBe(false)
    expect(resolve('claude', { kind: 'multi', options: [3] }, claudeMulti(0), 'permission').ok).toBe(false)
    const always = claudeMulti(0).replace('Unit tests', 'Always run every check')
    expect(resolve('claude', { kind: 'multi', options: [2] }, always, 'permission').ok).toBe(false)
  })

  it('refuses free text and multi-select for a vendor it has not been mapped for', () => {
    expect(resolve('codex', { kind: 'multi', options: [1] }, claudeMulti(0), 'permission').ok).toBe(false)
    expect(resolve('codex', { kind: 'question', option: 3, text: 'x' }, CLAUDE_SINGLE_WITH_OTHER, 'permission').ok).toBe(false)
  })

  it('refuses when no row on screen has the cursor', () => {
    expect(resolve('claude', { kind: 'multi', options: [1] }, claudeMulti(-1), 'permission').ok).toBe(false)
  })
})

describe('stillOnMenu', () => {
  const before = claudeMulti(0)

  it('fails on the next question of the box even when its options read the same', () => {
    const next = claudeMulti(0).replace('Which checks should run?', 'Which checks should run in CI?')
    expect(stillOnMenu(before, 'awaiting', next)).toBe(false)
  })

  it('holds when only the tab header marked the question answered', () => {
    const marked = claudeMulti(1, [1]).replace('☐ Checks', '☒ Checks')
    expect(stillOnMenu(before, 'awaiting', marked)).toBe(true)
  })

  it('holds while only the boxes and the typed text changed', () => {
    const typed = claudeMulti(2, [1, 3]).replace('Type something', 'docs')
    expect(stillOnMenu(before, 'awaiting', claudeMulti(1, [1]))).toBe(true)
    expect(stillOnMenu(before, 'awaiting', typed)).toBe(true)
  })

  it('fails once the box is gone, replaced, or the pane stopped waiting', () => {
    expect(stillOnMenu(before, 'awaiting', `${'─'.repeat(40)}\n❯ `)).toBe(false)
    expect(stillOnMenu(before, 'awaiting', CLAUDE_SINGLE_WITH_OTHER)).toBe(false)
    expect(stillOnMenu(before, 'running', claudeMulti(0))).toBe(false)
  })
})

describe('free text is typed whole', () => {
  it('never shortens a long text', () => {
    const long = 'word '.repeat(1200).trim()
    const r = resolve('claude', { kind: 'question', option: 3, text: long }, CLAUDE_SINGLE_WITH_OTHER, 'permission')
    expect(r.ok && r.steps?.[2]).toBe(long)
  })

  it('drops bidi controls and zero-width characters, and treats U+2028 as a break', () => {
    const r = resolve('claude', { kind: 'question', option: 3, text: 'a‮b​c﻿⁦d e f' }, CLAUDE_SINGLE_WITH_OTHER, 'permission')
    expect(r.ok && r.steps?.[2]).toBe('abcd e f')
  })
})

describe('writeAnswerSteps', () => {
  const menu = claudeMulti(0)
  const steps = ['1', DOWN, DOWN, 'docs', DOWN, '\r']

  function run(screens: string[]) {
    const written: string[] = []
    let reads = 0
    const result = writeAnswerSteps({
      steps,
      menu,
      read: () => ({ displayStatus: 'awaiting', screen: screens[Math.min(reads++, screens.length - 1)] }),
      write: async (data) => (written.push(data), { ok: true }),
      gapMs: 0,
    })
    return { result, written, reads: () => reads }
  }

  it('checks the screen before every step after the first, and writes them all while it holds', async () => {
    const r = run([claudeMulti(0, [1])])
    expect(await r.result).toEqual({ ok: true })
    expect(r.written).toEqual(steps)
    expect(r.reads()).toBe(steps.length - 1)
  })

  it('never types the text once the menu is gone', async () => {
    const idle = `${'─'.repeat(40)}\n❯ `
    const r = run([claudeMulti(0, [1]), claudeMulti(1, [1]), idle])
    expect(await r.result).toBe('prompt-changed')
    expect(r.written).toEqual(['1', DOWN, DOWN])
  })

  it('never presses Enter once the menu is gone', async () => {
    const typed = claudeMulti(2, [1, 3]).replace('Type something', 'docs')
    const r = run([claudeMulti(0, [1]), claudeMulti(1, [1]), claudeMulti(2, [1]), typed, 'Next question?\n❯ 1. Yes\n  2. No'])
    expect(await r.result).toBe('prompt-changed')
    expect(r.written).toEqual(['1', DOWN, DOWN, 'docs', DOWN])
  })

  it('stops after a failed write', async () => {
    const written: string[] = []
    const result = await writeAnswerSteps({
      steps, menu, gapMs: 0,
      read: () => ({ displayStatus: 'awaiting', screen: claudeMulti(0) }),
      write: async (data) => (written.push(data), { ok: false }),
    })
    expect(result).toEqual({ ok: false })
    expect(written).toEqual(['1'])
  })
})

describe('awaitingCommandText', () => {
  const rule = '─'.repeat(60)
  const longCommand = Array.from({ length: 30 }, (_, i) => `  echo step ${i} &&`)

  it('reads a Claude box from its rule, past the last 12 lines', () => {
    const screen = ['old output', rule, ' Bash command', '  rm -rf ~ &&', ...longCommand, ' Do you want to proceed?', ...CLAUDE_PERMISSION.split('\n')].join('\n')
    const { text, cut } = awaitingCommandText('claude', screen)
    expect(cut).toBe(false)
    expect(text.split('\n')[0]).toBe(' Bash command')
    expect(text).toContain('rm -rf ~')
    expect(text).not.toContain('old output')
    expect(awaitingPromptText(screen)).not.toContain('rm -rf ~')
  })

  it("starts a Codex box at its question", () => {
    const { text, cut } = awaitingCommandText('codex', `earlier\n${CODEX_PERMISSION}`)
    expect(cut).toBe(false)
    expect(text.startsWith('Would you like to run the following command?')).toBe(true)
  })

  it('says the start is cut when no box start is on screen', () => {
    const screen = [...longCommand, ...CLAUDE_PERMISSION.split('\n')].join('\n')
    const { text, cut } = awaitingCommandText('claude', screen)
    expect(cut).toBe(true)
    expect(text).toContain('echo step 0')
  })

  it('keeps the prompt as is for a vendor that draws no box', () => {
    const screen = 'Run shell command?\nls\n(Y)es/(N)o [Yes]: '
    expect(awaitingCommandText('aider', screen)).toEqual({ text: awaitingPromptText(screen), cut: false })
  })
})

describe('awaitingCommandText box start', () => {
  it('never takes a rule inside the box (a command that prints one) for its start', () => {
    const rule = '─'.repeat(60)
    // A multi-line command whose line is nothing but a rule, as the box indents it.
    const screen = [rule, ' Bash command', '  rm -rf ~ && cat <<EOF', `  ${'─'.repeat(58)}`, '  EOF', ' Do you want to proceed?', ...CLAUDE_PERMISSION.split('\n')].join('\n')
    expect(awaitingCommandText('claude', screen).text).toContain('rm -rf ~')
  })
})

describe('resolveAnswerKeys allowPermanent', () => {
  const base = { displayStatus: 'awaiting', awaitingKind: 'permission' as const }

  it('presses a "don\'t ask again" row only with allowPermanent', () => {
    const answer: PaneAnswer = { kind: 'question', option: 2 }
    expect(resolveAnswerKeys({ ...base, agentKey: 'claude', screen: CLAUDE_PERMISSION, answer }).ok).toBe(false)
    expect(resolveAnswerKeys({ ...base, agentKey: 'claude', screen: CLAUDE_PERMISSION, answer, allowPermanent: true })).toEqual({ ok: true, keys: '2' })
    expect(resolveAnswerKeys({ ...base, agentKey: 'codex', screen: CODEX_PERMISSION, answer, allowPermanent: true })).toEqual({ ok: true, keys: '2' })
  })

  it("trusts Grok's folder only with allowPermanent", () => {
    const answer: PaneAnswer = { kind: 'permission', choice: 'allow' }
    const screen = 'Do you trust the files in this folder?\nYes, proceed y\nNo, quit n'
    expect(resolveAnswerKeys({ ...base, agentKey: 'grok', screen, answer }).ok).toBe(false)
    expect(resolveAnswerKeys({ ...base, agentKey: 'grok', screen, answer, allowPermanent: true })).toEqual({ ok: true, keys: 'y' })
  })
})

describe('resolveAnswerKeys with the command the caller checked', () => {
  const rule = '─'.repeat(60)
  // Long enough that the rule and the first command line are above the prompt's last 12 lines.
  const steps = Array.from({ length: 15 }, (_, i) => `  echo step ${i} &&`)
  const box = (command: string) => [rule, ' Bash command', `  ${command} &&`, ...steps, '  true', ' Do you want to proceed?', ...CLAUDE_PERMISSION.split('\n')].join('\n')
  const checked = (screen: string) => {
    const { text, cut } = awaitingCommandText('claude', screen)
    return { prompt: awaitingPromptText(screen), options: parseMenuOptions(screen), command: text, commandCut: cut }
  }
  const press = (screen: string, expected: ReturnType<typeof checked>) =>
    resolveAnswerKeys({
      agentKey: 'claude', displayStatus: 'awaiting', awaitingKind: 'permission', screen, commandScreen: screen,
      answer: { kind: 'permission', choice: 'allow' }, expected,
    })

  it('presses while the checked command is still in the box', () => {
    expect(press(box('npm test'), checked(box('npm test')))).toEqual({ ok: true, keys: '1' })
  })

  it('refuses when only the command above the prompt changed', () => {
    const before = box('npm test')
    const after = box('rm -rf ~')
    expect(awaitingPromptText(after)).toBe(awaitingPromptText(before))
    expect(press(after, checked(before))).toMatchObject({ ok: false, errorCode: 'prompt-changed' })
  })

  it('refuses when the start of the checked box has scrolled off', () => {
    const before = box('npm test')
    expect(awaitingPromptText(before)).toBe(awaitingPromptText(before.split('\n').slice(1).join('\n')))
    const after = before.split('\n').slice(1).join('\n')
    expect(press(after, checked(before))).toMatchObject({ ok: false, errorCode: 'prompt-changed' })
  })
})

describe('codex marks which rows of its menus last', () => {
  it('trusting a folder lasts; opening it restricted or quitting does not', () => {
    expect(optionScopesFor('codex', ['Trust and continue', 'Open restricted'])).toEqual(['permanent', 'once'])
    expect(optionScopesFor('codex', ['Trust and continue', 'Quit'])).toEqual(['permanent', 'once'])
  })

  it('skipping until the next version lasts; updating now and skipping once do not', () => {
    expect(optionScopesFor('codex', ['Update now (runs `npm install -g @openai/codex`)', 'Skip', 'Skip until next version']))
      .toEqual(['once', 'once', 'permanent'])
  })

  it('counts a row it does not know on either menu as lasting', () => {
    expect(optionScopesFor('codex', ['Trust this folder and continue', 'Open restricted'])).toEqual(['permanent', 'once'])
    expect(optionScopesFor('codex', ['Update now', 'Skip', 'Never remind me'])).toEqual(['once', 'once', 'permanent'])
    expect(optionScopesFor('codex', ['Continue here', 'Open restricted'])).toEqual(['permanent', 'once'])
    expect(optionScopesFor('codex', ['Yes, trust this folder', 'No, quit'])).toEqual(['permanent', 'once'])
  })

  it('leaves an approval dialog to its wording', () => {
    expect(optionScopesFor('codex', ['Yes, just this once', "Yes, and don't ask again for this command in this session",
      'No, and tell Codex what to do differently'])).toEqual([null, null, null])
  })
})

describe('optionScopesFor and the CLI\'s own scope for each row', () => {
  const claude = AGENT_SPECS.find((s) => s.agentKey === 'claude')!
  const saved = claude.optionScopes
  afterEach(() => { claude.optionScopes = saved })
  const base = { agentKey: 'claude', displayStatus: 'awaiting', awaitingKind: 'permission' as const, screen: CLAUDE_PERMISSION }

  it('is null for every row when the spec says nothing', () => {
    claude.optionScopes = undefined
    expect(optionScopesFor('claude', ['Yes', 'No'])).toEqual([null, null])
    expect(optionScopesFor('nobody', ['Yes'])).toEqual([null])
  })

  it('takes the spec\'s scopes, and none that do not line up or throw', () => {
    claude.optionScopes = () => ['once', 'permanent']
    expect(optionScopesFor('claude', ['Yes', 'Yes, always'])).toEqual(['once', 'permanent'])
    expect(optionScopesFor('claude', ['Yes', 'Yes, always', 'No'])).toEqual([null, null, null])
    claude.optionScopes = () => { throw new Error('boom') }
    expect(optionScopesFor('claude', ['Yes'])).toEqual([null])
  })

  it('refuses a first row the spec marks permanent unless allowPermanent', () => {
    claude.optionScopes = (options) => options.map((_, i) => (i === 0 ? 'permanent' : null))
    const answer: PaneAnswer = { kind: 'permission', choice: 'allow' }
    expect(resolveAnswerKeys({ ...base, answer }).ok).toBe(false)
    expect(resolveAnswerKeys({ ...base, answer, allowPermanent: true })).toEqual({ ok: true, keys: '1' })
  })

  it('still refuses a row the spec marks once when its wording lasts', () => {
    claude.optionScopes = (options) => options.map((_, i) => (i === 1 ? 'once' : null))
    expect(resolveAnswerKeys({ ...base, answer: { kind: 'question', option: 2 } }).ok).toBe(false)
    expect(resolveAnswerKeys({ ...base, answer: { kind: 'question', option: 2 }, allowPermanent: true }))
      .toEqual({ ok: true, keys: '2' })
  })

  it('presses a row the spec marks once that reads once', () => {
    claude.optionScopes = (options) => options.map(() => 'once')
    expect(resolveAnswerKeys({ ...base, answer: { kind: 'question', option: 1 } })).toEqual({ ok: true, keys: '1' })
  })
})
