// A folder-trust prompt is read only when its menu sits at the bottom of the
// screen: the question, then its option rows, then the footer or nothing.
// The phrase in a tool's output or a reply is not one.
//
// RUNNING_GREP is rewritten from the structure of a real screen (2026-12-14,
// a Claude Code pane whose code search hit a test string; the pane was
// running and the rescue watch flagged it as stopped on a trust prompt). The
// buffer itself had scrolled away; paths and text are neutral stand-ins.
import { describe, expect, it } from 'vitest'
import { readStartupPrompt } from '../startupPrompts'
import { diagnosePane, type RescueInput } from '../paneRescue'

const RUNNING_GREP = [
  '⏺ Search(pattern: "Trust this folder", path: "src/lib/__tests__")',
  '  ⎿  Found 2 lines',
  "     src/lib/__tests__/spawn.test.ts:253:        r('blocked-by-prompt', 'not this workspace', { prompt: 'Trust this folder?' })",
  "     src/lib/__tests__/spawn.test.ts:325:        r('blocked-by-prompt', 'left for a person', { prompt: 'Trust this folder?' })",
  '',
  '✶ Whirlpooling… (9m 25s · ↓ 7.2k tokens)',
  '──────────────────────────────────────────────────────────────────────────',
  '❯ ',
].join('\n')

// The real dialogs (see startupPrompts.test.ts for their sources).
const CLAUDE_LIVE = [
  ' Accessing workspace:', '', ' /Users/alex/other', '',
  " Claude Code'll be able to read, edit, and execute files here.", '',
  ' Security guide', '',
  ' ❯ No, exit',
  '   Yes, I trust this folder', '',
  ' Enter to confirm · Esc to cancel',
].join('\n')
const CODEX = [
  ' You are in ~/other', '',
  ' Trust this folder? Codex can read, edit, and run files here, subject to your permission settings.', '',
  ' › 1. Trust and continue',
  '   2. Open restricted',
].join('\n')

describe('a trust phrase that is not a trust prompt', () => {
  it.each(['claude', 'codex', 'copilot', 'gemini'])('%s: the phrase in tool output, the pane still working', (agentKey) => {
    expect(readStartupPrompt(agentKey, RUNNING_GREP)).toBeNull()
  })

  it.each([['claude', CLAUDE_LIVE], ['codex', CODEX]])('%s: the dialog with output after it (scrollback)', (agentKey, dialog) => {
    expect(readStartupPrompt(agentKey, `${dialog}\n\n⏺ Bash(npm test)\n  ⎿  12 passed\n\n❯ `)).toBeNull()
  })

  it('the phrase far above an unrelated menu at the bottom', () => {
    const filler = Array.from({ length: 20 }, (_, i) => `     line ${i} of a long command output that goes on`).join('\n')
    const permission = ' Bash command\n\n   npm test\n\n Do you want to proceed?\n ❯ 1. Yes\n   2. No, and tell Claude what to do differently (esc)'
    expect(readStartupPrompt('claude', `${RUNNING_GREP}\n${filler}\n${permission}`)).toBeNull()
  })
})

describe('a trust prompt at the bottom of the screen', () => {
  it('reads the dialogs as they are drawn, with or without the footer', () => {
    expect(readStartupPrompt('claude', CLAUDE_LIVE)).toMatchObject({ kind: 'workspace-trust' })
    expect(readStartupPrompt('claude', CLAUDE_LIVE.replace('\n\n Enter to confirm · Esc to cancel', ''))).toMatchObject({ kind: 'workspace-trust' })
    expect(readStartupPrompt('codex', CODEX)).toMatchObject({ kind: 'workspace-trust' })
  })
})

const quiet: RescueInput = {
  status: 'idle', hasPty: true, deadBefore: false, accountDialog: false, staleLimitMenu: false,
  loginExpired: false, wrongAccount: false, queued: 0, deliveryOpen: true, realized: true,
  updatePrompt: 'none', trustPrompt: 'other-folder', quotaOut: false, hungSince: null,
  liveWork: false, taskDone: false, queuedWaitMs: null, ptyQuietMs: null,
}

describe('the rescue watch and a trust prompt', () => {
  it('still flags a pane stuck on it (its badge reads idle there)', () => {
    expect(diagnosePane(quiet).needsUser).toEqual(['trust-folder'])
    expect(diagnosePane({ ...quiet, trustPrompt: 'own-folder' }).remedies).toEqual(['accept-trust'])
  })

  it('does not flag a pane that is running', () => {
    const running = diagnosePane({ ...quiet, status: 'running' })
    expect(running.problems).not.toContain('trust-folder')
    expect(running.needsUser).toEqual([])
  })
})
