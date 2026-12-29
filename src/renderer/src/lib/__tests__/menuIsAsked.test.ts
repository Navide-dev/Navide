// Whether the numbered rows a waiting pane's screen holds are the prompt the
// CLI asks with, or a list left in the conversation above another kind of box.
import { describe, expect, it } from 'vitest'
import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { menuIsAsked, readMenu } from '../paneAnswerKeys'
import { inputBoxRows, unframeScreen } from '../richLiveScreen'

const ROOT = join(__dirname, 'fixtures')
const OLD_LIST = ['⏺ Two things changed:', '  1. The colour of the button', '  2. The width of the panel', '']
const vendorOf = (name: string): string => (name.startsWith('cli-prompts/') ? name.slice(12) : name).split(/[-/]/)[0]
const rows = (name: string): string[] => readFileSync(join(ROOT, name), 'utf8').replace(/\s+$/, '').split('\n')
/** As the card reads a pane: the last 25 rows, and the same without frames. */
const asked = (agent: string, tail: string): boolean => menuIsAsked(agent, unframeScreen(tail), tail)
const labels = (tail: string): string[] => readMenu(unframeScreen(tail)).options.map((o) => o.label)

// Every captured screen in fixtures/ whose last 25 lines hold numbered options.
const MENUS = [
  'claude-2.1.327-first-run-login-method.txt',
  'claude-2.1.352/59x19-question-pasted.txt',
  'claude-2.1.352/59x19-question.txt',
  'claude-question/classic-pasted.txt',
  'claude-question/classic.txt',
  'claude-question/full-pasted.txt',
  'claude-question/full.txt',
  'cli-prompts/copilot-folder-trust.txt',
  'cli-prompts/copilot-permission.txt',
  'cli-prompts/qwen-permission.from-source.txt',
  'hermes-1.0.3-classic-approval.txt',
  'hermes-classic-approval.composed.txt',
  'hermes-classic-smart-deny.composed.txt',
  'kimi-0.39.0-approval.composed.txt',
  'muse-1.4.28-approval.txt',
]
// Screens with no numbered menu where an older list above is not the prompt:
// the box under it has rows of its own.
const OTHER_BOX = [
  'antigravity-1.6.4-trust.txt',
  'claude-2.1.327-first-run-theme.txt',
  'claude-2.1.327-prompt-login-typed.txt',
  'claude-2.1.329/full/60x16-d2.txt',
  'claude-2.1.339/106x40-long.txt',
  'claude-slash/classic-106x40-compact.txt',
  'claude-slash/classic-57x20-compact.txt',
  'claude-turn-ends-on-numbered-list.txt',
  'cli-prompts/kilo-always-allow-confirm.txt',
  'cli-prompts/kilo-permission-narrow.txt',
  'cli-prompts/kilo-permission.txt',
  'cli-prompts/opencode-permission.from-source.txt',
  'cursor-2026.08.25-approval.composed.txt',
  'cursor-2026.08.25-write.composed.txt',
  'devin-command-approval.composed.txt',
  'droid-0.204.0-approval.composed.txt',
  'goose-1.63.0-tool-approval.txt',
  'goose-tool-approval-answered.composed.txt',
  'goose-tool-approval.composed.txt',
  'hermes-classic-answered.composed.txt',
  'hermes-tui-approval.composed.txt',
  'kimi-0.39.0-question-first.composed.txt',
  'kimi-0.39.0-question-multi.composed.txt',
  'kimi-0.39.0-question-other-typing.composed.txt',
  'kimi-0.39.0-question-submit.composed.txt',
  'kimi-0.39.0-question.composed.txt',
  'kiro-tool-approval.composed.txt',
  'kiro-trust-workspace.composed.txt',
  'mcode-0.4.12-approval.composed.txt',
  'mcode-0.4.12-ask-multi.composed.txt',
  'openclaw-plugin-approval.composed.txt',
  'pi-0.84.0-project-trust.txt',
]

describe('menuIsAsked', () => {
  const names = (readdirSync(ROOT, { recursive: true }) as string[]).filter((n) => n.endsWith('.txt')).sort()

  it('covers every captured screen', () => {
    expect(names.length).toBe(132)
    for (const name of [...MENUS, ...OTHER_BOX]) expect(names).toContain(name)
  })

  it.each(MENUS)('keeps the menu of %s, alone and under an older list', (name) => {
    const tail = rows(name).slice(-25).join('\n')
    const under = [...OLD_LIST, ...rows(name).slice(-21)].join('\n')
    expect(asked(vendorOf(name), tail)).toBe(true)
    expect(asked(vendorOf(name), under)).toBe(true)
    expect(labels(under)).toEqual(labels(tail))
  })

  it.each(OTHER_BOX)('does not take an older list for the prompt of %s', (name) => {
    expect(asked(vendorOf(name), [...OLD_LIST, ...rows(name).slice(-21)].join('\n'))).toBe(false)
  })

  // Under an older list the rest stay read as that list wherever the CLI's
  // input box is read. Of those with no box read (a draft too long for it, a
  // screen with none), the ones with more text past an empty line no longer are.
  it('leaves every other screen as it was read, and the list above it wherever the input box is up', () => {
    const rest = names.filter((n) => !MENUS.includes(n) && !OTHER_BOX.includes(n))
    expect(rest.filter((name) => asked(vendorOf(name), rows(name).slice(-25).join('\n')))).toEqual([])
    const under = (name: string): string[] => [...OLD_LIST, ...rows(name).slice(-21)]
    const listed = rest.filter((name) => asked(vendorOf(name), under(name).join('\n')))
    expect(rest.filter((name) => inputBoxRows(under(name)).size > 0 && !listed.includes(name))).toEqual([])
    expect([rest.length, listed.length]).toEqual([85, 58])
    expect(rest.filter((name) => !listed.includes(name))).toEqual([
      'claude-2.1.329/classic/60x12-b2.txt',
      'claude-2.1.329/classic/60x12-e1.txt',
      'claude-2.1.329/classic/60x12-e2.txt',
      'claude-2.1.329/full/24x12-b1.txt',
      'claude-2.1.329/full/24x12-b2.txt',
      'claude-2.1.329/full/24x12-d2.txt',
      'claude-2.1.329/full/40x12-b1.txt',
      'claude-2.1.329/full/40x12-b2.txt',
      'claude-2.1.329/full/40x12-d2.txt',
      'claude-2.1.329/full/40x12-e1.txt',
      'claude-2.1.329/full/60x12-b1.txt',
      'claude-2.1.329/full/60x12-b2.txt',
      'claude-2.1.329/full/60x12-d2.txt',
      'claude-2.1.329/full/60x12-e1.txt',
      'claude-2.1.329/full/60x16-b1.txt',
      'claude-2.1.329/full/60x16-b2.txt',
      'claude-2.1.329/full/80x24-b2.txt',
      'claude-2.1.339/100x30-long.txt',
      'claude-2.1.339/57x20-long.txt',
      'claude-2.1.352/59x19-long.txt',
      'claude-about-credits/1-after-scrolled.txt',
      'claude-about-credits/1-after.txt',
      'claude-about-credits/1-sent.txt',
      'claude-about-credits/2-sent.txt',
      'claude-about-credits/3-sent.txt',
      'mcode-0.4.12-ask-typing.composed.txt',
      'openclaw-plugin-approval-answered.composed.txt',
    ])
  })

  it('keeps a list the CLI offers in words, its input box still up', () => {
    const tail = [...OLD_LIST, '────────────', '❯ ', '────────────', '  ? for shortcuts'].join('\n')
    expect(asked('claude', tail)).toBe(true)
  })

  it('keeps a list for a vendor it has no table for', () => {
    expect(asked('some-new-cli', ['Pick one', '❯ 1. Yes', '  2. No'].join('\n'))).toBe(true)
    expect(asked('some-new-cli', [...OLD_LIST, 'Proceed?', '❯ Yes', '  No'].join('\n'))).toBe(false)
  })

  // Prompts with no cursor mark and no numbers, under an older list and with no input box.
  it.each([
    ['rows marked by colour alone', ['Apply the change?', '  Yes', '  No', '', 'Enter to confirm']],
    ['a code to paste', ['Paste code here if prompted >']],
    ['a line taking y/n', ['Overwrite the file? (y/n)']],
  ])('does not take an older list for %s', (_what, box) => {
    expect(asked('some-new-cli', [...OLD_LIST, ...box].join('\n'))).toBe(false)
  })

  it('still takes a list with no cursor when nothing follows an empty line', () => {
    expect(asked('claude', ['Pick one', '  1. Yes', '  2. No'].join('\n'))).toBe(true)
    expect(asked('claude', ['Pick one', '  1. Yes', '  2. No', 'Enter to select · Esc to cancel'].join('\n'))).toBe(true)
  })

  it('does not join a menu whose first row is marked with a dot onto an older list', () => {
    const menu = ['Allow execution?', '● 1. Yes, allow once', '  2. Yes, allow always', '  3. No']
    expect(labels([...OLD_LIST, ...menu].join('\n'))).toEqual(['The colour of the button', 'The width of the panel', 'No'])
    expect(asked('gemini', [...OLD_LIST, ...menu].join('\n'))).toBe(false)
  })

  it('reads a multi-select menu whose cursor is on Submit', () => {
    const menu = ['Which checks?', '  1. [ ] Lint', '  2. [✔] Tests', '❯    Submit', '────────', '  3. Chat about this']
    expect(asked('claude', menu.join('\n'))).toBe(true)
  })
})
