// Permission prompts of copilot and qwen, read off fixtures.
//
// copilot-*.txt are real screens: copilot 1.0.125 run in a Navide terminal
// pane without its bypass flag, its PTY bytes replayed through a terminal
// emulator (2026-12-13). qwen-permission.from-source.txt is assembled from
// qwen 0.22.2's own source (ToolConfirmationMessage, BaseSelectionList), not
// run on a machine.
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { awaitingClearsOnMiss, matchAwaitingInput } from '../cliAwaitingInput'
import { idleReclaimThresholdMs, reclaimBlockedBy, type ReclaimCandidate } from '../idleReclaim'
import { parseMenuOptions, resolveAnswerKeys, type PaneAnswer } from '../paneAnswerKeys'

const ESC = '\x1b'
const DOWN = '\x1b[B'
const UP = '\x1b[A'
// Fixtures carry a placeholder where the capture showed the working folder.
const WORKSPACE = ['', 'Users', 'dev', 'project'].join('/')

function fixture(name: string): string {
  return readFileSync(join(__dirname, 'fixtures', 'cli-prompts', name), 'utf8').replaceAll('{{WORKSPACE}}', WORKSPACE)
}

function resolve(agentKey: string, answer: PaneAnswer, screen: string, awaitingKind: string | null = answer.kind) {
  return resolveAnswerKeys({ agentKey, displayStatus: 'awaiting', awaitingKind, screen, answer })
}

const NOW = 1_700_000_000_000

/** A pane quiet for 31 minutes whose badge follows the screen watcher. */
function quietPane(agentKey: string, screen: string): ReclaimCandidate {
  return {
    realized: true, restoring: false, focused: false, resumeSessionId: 'sess-1',
    rebuilding: false, loopActive: false, preparationStatus: 'ready', injectionStatus: 'done',
    spawnReportPending: false, hasRef: true,
    displayStatus: matchAwaitingInput(agentKey, screen) ? 'awaiting' : 'idle',
    hasDraft: false, lastTouchedAt: NOW - 31 * 60_000, managerRouting: false,
    globalManagerRouting: false, stageWatched: false, hasQueuedMessages: false,
    turnInFlight: false,
  }
}

const CASES: { agent: string; prompt: string; idle: string }[] = [
  {
    agent: 'qwen',
    prompt: 'qwen-permission.from-source.txt',
    idle: '╭────────╮\n│ >   Type your message or @path/to/file │\n╰────────╯\n~/project   no sandbox   qwen3-coder-plus',
  },
  {
    agent: 'copilot',
    prompt: 'copilot-permission.txt',
    idle: ' ● Tip: /mcp\n   └ Manage MCP server configuration\n project   Session: 0 AIC used\n──────────\n❯ ',
  },
]

describe.each(CASES)('$agent: a permission prompt on screen', ({ agent, prompt, idle }) => {
  it('reads as awaiting', () => {
    expect(matchAwaitingInput(agent, fixture(prompt))).toBe(true)
  })

  it('does not read the idle or busy screen as awaiting', () => {
    expect(matchAwaitingInput(agent, idle)).toBe(false)
  })

  it('keeps the pane from the 30-minute idle sweep', () => {
    const t = idleReclaimThresholdMs('30')
    expect(reclaimBlockedBy(quietPane(agent, fixture(prompt)), t, NOW)).toBe('not-idle')
    expect(reclaimBlockedBy(quietPane(agent, idle), t, NOW)).toBeNull()
  })
})

describe('copilot', () => {
  it("reads its folder-trust prompt as awaiting too", () => {
    expect(matchAwaitingInput('copilot', fixture('copilot-folder-trust.txt'))).toBe(true)
  })

  it('keeps a wait its notification hook raised when the box is off screen', () => {
    expect(awaitingClearsOnMiss('copilot')).toBe(false)
    expect(awaitingClearsOnMiss('qwen')).toBe(false)
  })

  it('reads the options inside the box frame', () => {
    expect(parseMenuOptions(fixture('copilot-permission.txt'))).toEqual([
      'Yes',
      `Yes, and don't ask again for \`touch\` in this directory (${WORKSPACE})`,
      'No, and tell Copilot what to do differently (Esc to stop)',
    ])
  })

  it('allow is Enter on "Yes"; deny is Esc', () => {
    const screen = fixture('copilot-permission.txt')
    expect(resolve('copilot', { kind: 'permission', choice: 'allow' }, screen)).toEqual({ ok: true, keys: '\r', steps: ['\r'] })
    expect(resolve('copilot', { kind: 'permission', choice: 'deny' }, screen)).toEqual({ ok: true, keys: ESC })
    const onThird = screen.replace('❯ 1. Yes', '  1. Yes').replace('  3. No,', '❯ 3. No,')
    expect(resolve('copilot', { kind: 'permission', choice: 'allow' }, onThird)).toEqual({ ok: true, keys: `${UP}${UP}\r`, steps: [UP, UP, '\r'] })
  })

  it('leaves the folder-trust "Yes" to the user\'s own answer in a private chat', () => {
    const screen = fixture('copilot-folder-trust.txt')
    expect(resolve('copilot', { kind: 'permission', choice: 'allow' }, screen).ok).toBe(false)
    expect(resolve('copilot', { kind: 'question', option: 1 }, screen).ok).toBe(false)
    expect(resolve('copilot', { kind: 'permission', choice: 'deny' }, screen)).toEqual({ ok: true, keys: ESC })
    const mine = resolveAnswerKeys({
      agentKey: 'copilot', displayStatus: 'awaiting', awaitingKind: 'permission', screen,
      answer: { kind: 'permission', choice: 'allow' }, allowPermanent: true,
    })
    expect(mine).toEqual({ ok: true, keys: '\r', steps: ['\r'] })
  })

  it('knows the folder-trust box in a narrow pane, where its question wraps, or by its title alone', () => {
    const screen = fixture('copilot-folder-trust.txt')
    const question = screen.split('\n').find((line) => line.includes('Do you trust the files in this folder?'))!
    const wrapped = screen.replace(question, '│ Do you trust the files in │\n│ this folder?              │')
    const titleOnly = screen.replace(question, '│                           │')
    for (const narrow of [wrapped, titleOnly]) {
      expect(resolve('copilot', { kind: 'permission', choice: 'allow' }, narrow).ok).toBe(false)
      expect(resolve('copilot', { kind: 'question', option: 1 }, narrow).ok).toBe(false)
    }
  })

  it('does not read the folder-trust menu as awaiting once its question is off the screen', () => {
    const rows = fixture('copilot-folder-trust.txt').split('\n')
    const menu = rows.slice(rows.findIndex((line) => line.includes('1. Yes'))).join('\n')
    expect(menu).toContain('remember this folder')
    expect(matchAwaitingInput('copilot', menu)).toBe(false)
  })

  it('never presses a "don\'t ask again" or "remember this folder" option', () => {
    expect(resolve('copilot', { kind: 'question', option: 2 }, fixture('copilot-permission.txt')).ok).toBe(false)
    expect(resolve('copilot', { kind: 'question', option: 2 }, fixture('copilot-folder-trust.txt')).ok).toBe(false)
    expect(resolve('copilot', { kind: 'question', option: 3 }, fixture('copilot-permission.txt'))).toEqual({ ok: true, keys: `${DOWN}${DOWN}\r`, steps: [DOWN, DOWN, '\r'] })
  })
})

describe('qwen', () => {
  it('allow is Enter on "Yes, allow once"; deny is Esc; "Always allow" is never pressed', () => {
    const screen = fixture('qwen-permission.from-source.txt')
    expect(parseMenuOptions(screen)[0]).toBe('Yes, allow once')
    expect(resolve('qwen', { kind: 'permission', choice: 'allow' }, screen)).toEqual({ ok: true, keys: '\r', steps: ['\r'] })
    expect(resolve('qwen', { kind: 'permission', choice: 'deny' }, screen)).toEqual({ ok: true, keys: ESC })
    expect(resolve('qwen', { kind: 'question', option: 2 }, screen).ok).toBe(false)
    expect(resolve('qwen', { kind: 'question', option: 3 }, screen).ok).toBe(false)
  })
})

// A pane read as awaiting gets no messages and is never reclaimed, so a prompt
// pattern must hold only while the prompt itself is on screen: an agent reply
// that quotes the prompt's words, or what is left once it was answered, must
// not match.
describe('qwen', () => {
  it('does not read a reply quoting the approval options as awaiting', () => {
    const reply = '✦ The box offers 1. Yes, allow once, 2. Always allow in this project and\n  4. No, suggest changes (esc). Pick the first one.'
    expect(matchAwaitingInput('qwen', reply)).toBe(false)
    expect(matchAwaitingInput('qwen', '✦ Answer 4. No, keep planning (esc) to stay in plan mode.')).toBe(false)
  })

  it('does not read an answered approval as awaiting', () => {
    expect(matchAwaitingInput('qwen', '╭──────╮\n│ ✓  Shell touch navide-probe.txt │\n╰──────╯\n✦ Done.')).toBe(false)
  })
})

describe('copilot', () => {
  it('does not read a reply quoting the approval or folder-trust box as awaiting', () => {
    const reply = ' ● It will ask "Do you want to run this command?" with\n   3. No, and tell Copilot what to do differently (Esc to stop).'
    expect(matchAwaitingInput('copilot', reply)).toBe(false)
    expect(matchAwaitingInput('copilot', ' ● On first launch it asks: Do you trust the files in this folder?')).toBe(false)
  })

  it('does not read an answered approval as awaiting', () => {
    expect(matchAwaitingInput('copilot', ' ✓ Create probe file\n   $ touch navide-probe.txt\n\n ● Done.\n──────────\n❯ ')).toBe(false)
  })
})

