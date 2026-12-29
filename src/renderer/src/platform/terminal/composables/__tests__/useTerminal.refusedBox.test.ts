// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createMockBackend, withScope } from './mockBackend'

// A permission box the user turned down. Claude Code reports a box twice: its
// PermissionRequest hook as it opens, its Notification hook some seconds later.
// A refused call has no result and its turn no end, so both waits have to end
// on the refusal itself, once the box is gone.

const drawn = vi.hoisted(() => ({ lines: [] as string[] }))
const ctrl = vi.hoisted(() => ({
  applyFit: vi.fn(),
  sendResizeNow: vi.fn(),
  requestResizeRedraw: vi.fn(),
  // Uncapped by default: the real capCols is identity until a cap is set.
  setColsCap: vi.fn(),
  capCols: vi.fn((cols: number) => cols),
  attachObserver: vi.fn(),
  dispose: vi.fn(),
  ackedCols: 0,
  ackedRows: 0,
}))

// The keyboard: the handlers useTerminal registers on xterm's onData, so a test
// can type into the pane the way the user does.
const keyboard = vi.hoisted(() => ({ handlers: [] as Array<(data: string) => void> }))

vi.mock('../useTerminalResize', () => ({
  createResizeController: () => ctrl,
}))

vi.mock('@xterm/xterm', () => {
  class Terminal {
    cols = 80
    rows = 24
    options: Record<string, unknown> = {}
    unicode = { activeVersion: '6' }
    textarea = document.createElement('textarea')
    buffer = {
      active: {
        type: 'normal', viewportY: 0, baseY: 0, cursorX: 0, cursorY: 0,
        get length() { return drawn.lines.length },
        getLine: (n: number) => (drawn.lines[n] === undefined ? undefined : { isWrapped: false, length: 80, translateToString: () => drawn.lines[n], getCell: () => undefined }),
      },
    }
    loadAddon(): void {}
    open(): void {}
    attachCustomWheelEventHandler(): void {}
    attachCustomKeyEventHandler(): void {}
    registerLinkProvider(): { dispose(): void } { return { dispose(): void {} } }
    onResize(): { dispose(): void } { return { dispose(): void {} } }
    onData(handler: (data: string) => void): { dispose(): void } {
      keyboard.handlers.push(handler)
      return { dispose(): void {} }
    }
    write(): void {}
    writeln(): void {}
    resize(): void {}
    focus(): void {}
    select(): void {}
    clearSelection(): void {}
    hasSelection(): boolean { return false }
    onSelectionChange(_handler: () => void): { dispose: () => void } {
      return { dispose: (): void => {} }
    }
    scrollLines(): void {}
    scrollToBottom(): void {}
    dispose(): void {}
  }
  return { Terminal }
})

vi.mock('@xterm/addon-fit', () => ({
  FitAddon: class {
    fit(): void {}
    proposeDimensions(): { cols: number; rows: number } { return { cols: 80, rows: 24 } }
  },
}))

import { useTerminal } from '../useTerminal'
import { applyScreenWatch, keysRefusePermissionBox, matchAwaitingInput } from '../../../../lib/cliAwaitingInput'
import { answeredWhileAwaiting } from '../../../../lib/awaitingMenuMark'

const RULE = '─'.repeat(60)
const box = (command = 'touch notes.txt', row = 1): string =>
  [RULE, ' Bash command', '', `   ${command}`, '', ' Do you want to proceed?', ...['Yes', 'Yes, and always allow access to /work/app from this project', 'No'].map((text, at) => ` ${at + 1 === row ? '❯' : ' '} ${at + 1}. ${text}`), '', ' Esc to cancel · Tab to amend'].join('\n')
const GONE = `⏺ Bash(touch notes.txt)\n  ⎿  Interrupted · What should Claude do instead?\n\n${RULE}\n❯ \n${RULE}\n  ? for shortcuts`
const NOTICE_S = 6

/** One Claude pane, watched once a second as App.vue does. */
async function claude() {
  vi.useFakeTimers()
  vi.setSystemTime(1_000_000)
  const mock = createMockBackend()
  mock.setResponse('terminal.create', { terminal_session_id: 'sess-1', pid: 42 })
  const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend))
  result.mount(document.createElement('div'))
  const spawning = result.spawn({ command: 'claude', cwd: '/tmp', skipReattach: true })
  await vi.advanceTimersByTimeAsync(200)
  await spawning
  let lines = 0
  const show = (screen: string): void => {
    drawn.lines = screen.split('\n')
    mock.emit('terminal.output', { terminal_session_id: 'sess-1', data: `drawn ${lines++}: ${screen.replace(/\n/g, '\r\n')}\r\n` })
  }
  const pass = async (seconds: number): Promise<void> => {
    for (let s = 0; s < seconds; s++) {
      await vi.advanceTimersByTimeAsync(1_000)
      applyScreenWatch(result, 'claude', matchAwaitingInput('claude', drawn.lines.join('\n')))
    }
  }
  const open = (screen = box()): void => {
    result.holdNeedsInput('Bash:aaaa')
    show(screen)
  }
  /** Seconds go by with the box up; its notice comes when it is due. */
  const wait = async (seconds: number): Promise<void> => {
    await pass(Math.min(seconds, NOTICE_S))
    if (seconds < NOTICE_S) return
    result.markNeedsInput('permission_prompt')
    await pass(seconds - NOTICE_S)
  }
  const type = (keys: string): void => keyboard.handlers.at(-1)?.(keys)
  // As ui.pane.sendKeys does for a chat and for the phone: the keys are written
  // first, and the pane is told of them when the backend has answered.
  const relay = async (keys: string, after = GONE): Promise<void> => {
    const answered = drawn.lines.join('\n')
    show(after)
    await vi.advanceTimersByTimeAsync(80)
    result.noteAnswerKeys(keys, answered)
  }
  const status = (): string => result.displayStatus.value
  return { result, scope, show, pass, open, wait, type, relay, status }
}
type Pane = Awaited<ReturnType<typeof claude>>

const ways: [string, (p: Pane) => Promise<void>][] = [
  ['a chat', (p) => p.relay('\x1b')],
  ['the phone', (p) => p.relay('\x1b')],
  ['a chat, by the number of No', (p) => p.relay('3')],
  ['the keyboard, with Esc', async (p) => { p.type('\x1b'); p.show(GONE) }],
  ['the keyboard, with the number of No', async (p) => { p.type('3'); p.show(GONE) }],
  ['the keyboard, with Enter on No', async (p) => { p.show(box(undefined, 3)); p.type('\r'); p.show(GONE) }],
]

// A CLI that announces no box (an older Claude Code): its refusal cannot be
// told from the keys, but Claude records "[Request interrupted by user for tool
// use]" for it, which App.vue passes on (markTurnInterrupted).
describe('a refused box of a CLI that announces none, once its turn is recorded as interrupted', () => {
  afterEach(() => {
    vi.useRealTimers()
    vi.clearAllMocks()
    localStorage.clear()
    keyboard.handlers.length = 0
    drawn.lines = []
  })
  /** The record is read now; `at`: the time it was written, when that was earlier. */
  const recorded = (p: Pane, on = true, at?: number): void => p.result.markTurnInterrupted?.(on, at)

  it.each([1, 2])('ends the wait when it was refused %i s after its notice', async (after) => {
    const p = await claude()
    p.show(box())
    await p.wait(NOTICE_S + after)
    await p.relay('\x1b')
    await p.pass(2)
    recorded(p)
    await p.pass(10)
    expect(p.status()).not.toBe('awaiting')
    p.scope.stop()
  })

  it('ends it when the record comes while the box is still drawn', async () => {
    const p = await claude()
    p.show(box())
    await p.wait(NOTICE_S + 1)
    recorded(p)
    expect(p.status()).toBe('awaiting')
    await p.relay('\x1b')
    await p.pass(10)
    expect(p.status()).not.toBe('awaiting')
    p.scope.stop()
  })

  it.each(['before', 'after'])('takes no wait from the notice that comes late, %s the record', async (order) => {
    const p = await claude()
    p.show(box())
    await p.pass(2)
    await p.relay('\x1b')
    await p.pass(1)
    if (order === 'after') recorded(p)
    await p.pass(3)
    p.result.markNeedsInput('permission_prompt')
    if (order === 'before') recorded(p)
    await p.pass(10)
    expect(p.status()).not.toBe('awaiting')
    p.scope.stop()
  })

  it('leaves the box of the next turn waiting, by its notice alone', async () => {
    const p = await claude()
    p.show(box())
    await p.wait(NOTICE_S + 1)
    await p.relay('\x1b')
    recorded(p)
    await p.pass(5)
    recorded(p, false) // the pane went on: a new turn
    p.show('A question drawn some other way')
    p.result.markNeedsInput('permission_prompt')
    await p.pass(10)
    expect(p.status()).toBe('awaiting')
    p.scope.stop()
  })

  // The log is read seconds late; hooks are not.
  it('ends the wait when the record, read late, was written before the late notice came', async () => {
    const p = await claude()
    p.show(box())
    await p.pass(2)
    await p.relay('\x1b')
    const refusedAt = Date.now()
    await p.pass(4)
    p.result.markNeedsInput('permission_prompt')
    await p.pass(3)
    recorded(p, true, refusedAt)
    await p.pass(10)
    expect(p.status()).not.toBe('awaiting')
    p.scope.stop()
  })

  it('leaves the box of the next turn waiting when the record of the turn before is read late', async () => {
    const p = await claude()
    p.show(box())
    await p.wait(NOTICE_S + 1)
    await p.relay('\x1b')
    const refusedAt = Date.now()
    await p.pass(5)
    // The next turn: its hooks say the pane went on, and its box is announced.
    recorded(p, false)
    p.show('A question drawn some other way')
    p.result.markNeedsInput('permission_prompt')
    await p.pass(2)
    recorded(p, true, refusedAt)
    await p.pass(10)
    expect(p.status()).toBe('awaiting')
    p.scope.stop()
  })

  it('leaves a wait raised after the record was written, by anything but that late notice', async () => {
    const p = await claude()
    p.show(box())
    await p.wait(NOTICE_S + 1)
    await p.relay('\x1b')
    const refusedAt = Date.now()
    await p.pass(3)
    p.result.markNeedsInput('elicitation_dialog')
    await p.pass(2)
    recorded(p, true, refusedAt)
    await p.pass(10)
    expect(p.status()).toBe('awaiting')
    p.scope.stop()
  })

  it('leaves a box that is on screen waiting, whatever was interrupted before it', async () => {
    const p = await claude()
    p.show(box())
    await p.wait(NOTICE_S + 1)
    await p.relay('\x1b')
    recorded(p)
    await p.pass(5)
    p.show(box('touch other.txt'))
    await p.pass(2)
    p.result.markNeedsInput('permission_prompt')
    await p.pass(10)
    expect(p.status()).toBe('awaiting')
    p.scope.stop()
  })

  // The same rows in another language: no pattern knows it, but it is a menu.
  const unknown = [RULE, ' Bash コマンド', '', '   touch other.txt', '', ' 続行しますか？', ' ❯ 1. はい', '   2. はい、今後は確認しない', '   3. いいえ', '', ' Esc でキャンセル · Tab で修正'].join('\n')

  it('still waits when a box it cannot tell comes after the record, the record read first', async () => {
    const p = await claude()
    expect(matchAwaitingInput('claude', unknown)).toBe(false)
    p.show(box())
    await p.wait(NOTICE_S + 1)
    await p.relay('\x1b')
    recorded(p)
    await p.pass(5)
    p.show(unknown)
    await p.pass(2)
    p.result.markNeedsInput('permission_prompt')
    await p.pass(10)
    expect(p.status()).toBe('awaiting')
    expect(p.result.awaitingKind.value).toBe('permission')
    p.scope.stop()
  })

  it('still waits when a box it cannot tell comes after the record, the record read late', async () => {
    const p = await claude()
    expect(matchAwaitingInput('claude', unknown)).toBe(false)
    p.show(box())
    await p.wait(NOTICE_S + 1)
    await p.relay('\x1b')
    // Written now, read only after the next box's notice.
    const writtenAt = Date.now()
    await p.pass(5)
    p.show(unknown)
    await p.pass(2)
    p.result.markNeedsInput('permission_prompt')
    await p.pass(1)
    recorded(p, true, writtenAt)
    await p.pass(10)
    expect(p.status()).toBe('awaiting')
    expect(p.result.awaitingKind.value).toBe('permission')
    p.scope.stop()
  })

  // A message the user sent earlier, starting with "1.", printed above the input box.
  const sentAbove = `❯ 1. make the parser stricter\n\n⏺ Bash(touch notes.txt)\n${GONE}`

  it('takes the late notice as late with a numbered message of the user above the input box, the record read first', async () => {
    const p = await claude()
    p.show(box())
    await p.wait(NOTICE_S + 1)
    await p.relay('\x1b', sentAbove)
    recorded(p)
    await p.pass(2)
    p.result.markNeedsInput('permission_prompt')
    await p.pass(10)
    expect(p.status()).not.toBe('awaiting')
    p.scope.stop()
  })

  it('takes the late notice as late with a numbered message of the user above the input box, the record read late', async () => {
    const p = await claude()
    p.show(box())
    await p.wait(NOTICE_S + 1)
    await p.relay('\x1b', sentAbove)
    const writtenAt = Date.now()
    await p.pass(2)
    p.result.markNeedsInput('permission_prompt')
    await p.pass(1)
    recorded(p, true, writtenAt)
    await p.pass(10)
    expect(p.status()).not.toBe('awaiting')
    p.scope.stop()
  })

  it('takes the late notice as late at the ordinary input box', async () => {
    const p = await claude()
    p.show(box())
    await p.wait(NOTICE_S + 1)
    await p.relay('\x1b')
    recorded(p)
    await p.pass(2)
    p.result.markNeedsInput('permission_prompt')
    await p.pass(10)
    expect(p.status()).not.toBe('awaiting')
    p.scope.stop()
  })

  it('takes the late notice as late when an old line of the conversation is all that shows', async () => {
    // With the input box scrolled off, the lowest cursor is an old line of the
    // conversation with rows under it: not numbered, so not taken for a box.
    const p = await claude()
    p.show(box())
    await p.wait(NOTICE_S + 1)
    await p.relay('\x1b')
    recorded(p)
    await p.pass(2)
    p.show(['❯ make the list shorter', '  first line of the draft', '  second line of the draft', '  third line of the draft'].join('\n'))
    await p.pass(1)
    p.result.markNeedsInput('permission_prompt')
    await p.pass(10)
    expect(p.status()).not.toBe('awaiting')
    p.scope.stop()
  })

  it('leaves what else asks after it waiting', async () => {
    const p = await claude()
    p.show(box())
    await p.wait(NOTICE_S + 1)
    await p.relay('\x1b')
    recorded(p)
    await p.pass(2)
    p.result.markNeedsInput('elicitation_dialog')
    await p.pass(10)
    expect(p.status()).toBe('awaiting')
    p.scope.stop()
  })
})

describe('a permission box that is refused', () => {
  afterEach(() => {
    vi.useRealTimers()
    vi.clearAllMocks()
    localStorage.clear()
    keyboard.handlers.length = 0
    drawn.lines = []
  })

  describe.each(ways)('from %s', (_from, refuse) => {
    it.each([2, 7, 15, 60])('%i s after it opened ends the wait', async (seconds) => {
      const p = await claude()
      p.open()
      await p.wait(seconds)
      expect(p.status()).toBe('awaiting')
      await refuse(p)
      await p.pass(2)
      expect(p.status()).not.toBe('awaiting')
      if (seconds < NOTICE_S) {
        await p.pass(NOTICE_S - seconds)
        p.result.markNeedsInput('permission_prompt')
      }
      await p.pass(5)
      expect(p.status()).not.toBe('awaiting')
      p.scope.stop()
    })

    it('is not over while the box is still up', async () => {
      const p = await claude()
      p.open()
      await p.wait(7)
      const show = p.show
      p.show = () => {}
      if (_from.includes('chat') || _from.includes('phone')) await p.relay('\x1b', box())
      else await refuse(p)
      p.show = show
      p.show(box())
      await p.pass(10)
      expect(p.status()).toBe('awaiting')
      p.scope.stop()
    })

    it('leaves the next box waiting, its own notice included', async () => {
      const p = await claude()
      p.open()
      await p.wait(7)
      await refuse(p)
      await p.pass(3)
      p.open(box('touch other.txt'))
      await p.wait(20)
      expect(p.status()).toBe('awaiting')
      await refuse(p)
      await p.pass(3)
      expect(p.status()).not.toBe('awaiting')
      p.scope.stop()
    })

    it('leaves a box that was behind it waiting, with no hook of its own', async () => {
      for (const between of [0, 2]) {
        const p = await claude()
        p.open()
        await p.wait(7)
        await refuse(p)
        await p.pass(between)
        p.show(box('touch other.txt'))
        await p.wait(20)
        expect(p.status()).toBe('awaiting')
        // Its notice alone holds it where the box cannot be read.
        p.result.markNeedsInput('permission_prompt')
        p.show(GONE)
        await p.pass(1)
        expect(p.status()).toBe('awaiting')
        p.scope.stop()
      }
    })
  })

  // Copilot, Qwen and an older Claude Code have the Notification hook alone.
  it.each([
    ['whose CLI announces no box is', false, true],
    ['whose CLI announces each box is not', true, false],
  ])('a pane %s left waiting by a notice for a box that cannot be read', async (_name, announces, waits) => {
    for (const seconds of [2, 7]) {
      const p = await claude()
      if (announces) p.open()
      else p.show(box())
      await p.wait(seconds)
      await p.relay('\x1b')
      await p.pass(2)
      p.show('A question drawn some other way')
      p.result.markNeedsInput('permission_prompt')
      await p.pass(10)
      expect(p.status() === 'awaiting').toBe(waits)
      p.scope.stop()
    }
  })

  describe('with another request open', () => {
    const UNREAD = 'A question drawn some other way'

    it.each(ways)('leaves that one waiting, though its box cannot be read (%s)', async (_from, refuse) => {
      for (const noticeFirst of [true, false]) {
        const p = await claude()
        p.open()
        p.result.holdNeedsInput('Bash:bbbb')
        await p.wait(7)
        if (noticeFirst) p.result.markNeedsInput('permission_prompt')
        await refuse(p)
        p.show(UNREAD)
        await p.pass(2)
        if (!noticeFirst) p.result.markNeedsInput('permission_prompt')
        await p.pass(10)
        expect(p.status()).toBe('awaiting')
        p.scope.stop()
      }
    })

    it('leaves a third waiting when the first was allowed and the second refused', async () => {
      const p = await claude()
      p.open()
      p.result.holdNeedsInput('Bash:bbbb')
      p.result.holdNeedsInput('Bash:cccc')
      await p.wait(7)
      await p.relay('1', box('touch second.txt'))
      await p.pass(2)
      p.result.markNeedsInput('permission_prompt')
      await p.relay('\x1b', UNREAD)
      await p.pass(10)
      expect(p.status()).toBe('awaiting')
      p.scope.stop()
    })

    it('is over with the turn', async () => {
      const p = await claude()
      p.open()
      p.result.holdNeedsInput('Bash:bbbb')
      await p.wait(7)
      p.result.markTurnComplete()
      p.open()
      await p.wait(7)
      await p.relay('\x1b')
      await p.pass(3)
      expect(p.status()).not.toBe('awaiting')
      p.scope.stop()
    })
  })

  it('ends the wait of one refused after another was allowed', async () => {
    const p = await claude()
    p.open()
    await p.wait(7)
    await p.relay('1', '⏺ Bash(touch notes.txt)\n  ⎿  Done')
    await p.pass(3)
    p.open(box('touch other.txt'))
    await p.wait(7)
    await p.relay('\x1b')
    await p.pass(3)
    expect(p.status()).not.toBe('awaiting')
    p.scope.stop()
  })

  it.each([-500, 200, 700])('leaves a pane whose CLI announces no box waiting by a notice %i ms from the refusal', async (at) => {
    const p = await claude()
    p.show(box())
    await p.wait(7)
    if (at < 0) {
      p.result.markNeedsInput('permission_prompt')
      await vi.advanceTimersByTimeAsync(-at)
    }
    await p.relay('\x1b', 'A question drawn some other way')
    if (at > 0) {
      await vi.advanceTimersByTimeAsync(at - 80)
      p.result.markNeedsInput('permission_prompt')
    }
    await p.pass(10)
    expect(p.status()).toBe('awaiting')
    p.scope.stop()
  })

  it('leaves what else asks after it waiting', async () => {
    const p = await claude()
    p.open()
    await p.wait(7)
    await p.relay('\x1b')
    await p.pass(2)
    p.result.markNeedsInput('elicitation_dialog')
    await p.pass(10)
    expect(p.status()).toBe('awaiting')
    p.scope.stop()
  })

  it('is not taken from an Esc with no box up', async () => {
    const p = await claude()
    p.show('A form of an MCP server')
    p.result.markNeedsInput('elicitation_dialog')
    await p.pass(1)
    p.type('\x1b')
    await p.pass(10)
    expect(p.status()).toBe('awaiting')
    p.scope.stop()
  })

  it('is not taken from words that only say so', async () => {
    const p = await claude()
    p.open()
    await p.wait(7)
    p.show(`⏺ Bash(cat log)\n  ⎿  [Request interrupted by user]\n${box()}`)
    await p.pass(10)
    expect(p.status()).toBe('awaiting')
    p.scope.stop()
  })

  // The wait an allowed box leaves is as it was: the output that follows ends it.
  it.each(['1', '\r'])('does not cover one that is allowed (%j)', async (keys) => {
    for (const relayed of [true, false]) {
      const p = await claude()
      p.open()
      await p.wait(7)
      if (relayed) await p.relay(keys, '⏺ Bash(touch notes.txt)\n  ⎿  Running…')
      else {
        p.type(keys)
        p.show('⏺ Bash(touch notes.txt)\n  ⎿  Running…')
      }
      await p.pass(5)
      expect(p.status()).toBe('awaiting')
      p.show('⏺ Bash(touch notes.txt)\n  ⎿  Done, and on to the next thing')
      await p.pass(1)
      expect(p.status()).not.toBe('awaiting')
      p.scope.stop()
    }
  })

  it('is told by the keys and the row they pick', () => {
    expect(keysRefusePermissionBox('\x1b', '')).toBe(true)
    expect(keysRefusePermissionBox('\x03', '')).toBe(true)
    expect(keysRefusePermissionBox('3', box())).toBe(true)
    expect(keysRefusePermissionBox('\r', box(undefined, 3))).toBe(true)
    for (const keys of ['1', '2', '\r', '\x1b[B', 'n']) expect(keysRefusePermissionBox(keys, box()), keys).toBe(false)
  })
})

// Copilot and Qwen announce no box: their notice is all there is, and it comes
// seconds after the box opens. Their boxes are told from the screen instead.
const FOOT = '↑/↓ to navigate · enter to select · esc to cancel'
const others: [string, (row?: number) => string, string][] = [
  ['copilot', (row = 1) => ['Do you want to run this command?', ...['Yes', "Yes, and don't ask again for touch", 'No, and tell Copilot what to do differently (Esc to stop)'].map((text, at) => `${at + 1 === row ? '❯' : ' '} ${at + 1}. ${text}`), FOOT].join('\n'), '❯ \n  shift+tab switch mode'],
  ['qwen', (row = 1) => ['Allow execution of: touch?', ...['Yes, allow once', 'Yes, allow always', 'No, suggest changes (esc)'].map((text, at) => `${at + 1 === row ? '›' : ' '} ${at + 1}. ${text}`)].join('\n'), '> \n  ? for shortcuts'],
]

describe.each(others)('a refused box of %s, which announces none', (agentKey, boxOf, gone) => {
  afterEach(() => {
    vi.useRealTimers()
    vi.clearAllMocks()
    localStorage.clear()
    keyboard.handlers.length = 0
    drawn.lines = []
  })

  async function pane() {
    vi.useFakeTimers()
    vi.setSystemTime(1_000_000)
    const mock = createMockBackend()
    mock.setResponse('terminal.create', { terminal_session_id: 'sess-1', pid: 42 })
    const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend))
    result.mount(document.createElement('div'))
    const spawning = result.spawn({ command: agentKey, agentKey, cwd: '/tmp', skipReattach: true })
    await vi.advanceTimersByTimeAsync(200)
    await spawning
    let lines = 0
    const show = (screen: string): void => {
      drawn.lines = screen.split('\n')
      mock.emit('terminal.output', { terminal_session_id: 'sess-1', data: `drawn ${lines++}: ${screen.replace(/\n/g, '\r\n')}\r\n` })
    }
    const pass = async (seconds: number): Promise<void> => {
      for (let s = 0; s < seconds; s++) {
        await vi.advanceTimersByTimeAsync(1_000)
        applyScreenWatch(result, agentKey, matchAwaitingInput(agentKey, drawn.lines.join('\n')))
      }
    }
    const type = (keys: string): void => keyboard.handlers.at(-1)?.(keys)
    return { result, scope, show, pass, type, status: (): string => result.displayStatus.value }
  }

  it('shows the box as a box', () => {
    expect(matchAwaitingInput(agentKey, boxOf())).toBe(true)
    expect(matchAwaitingInput(agentKey, gone)).toBe(false)
  })

  it('ends the wait when it is refused before its notice comes', async () => {
    const p = await pane()
    p.show(boxOf())
    await p.pass(1)
    p.type('\x1b')
    p.show(gone)
    await p.pass(2)
    p.result.markNeedsInput('permission_prompt')
    await p.pass(30)
    expect(p.status()).not.toBe('awaiting')
    p.scope.stop()
  })

  it('ends the wait when it is refused right after its notice', async () => {
    const p = await pane()
    p.show(boxOf())
    await p.pass(4)
    p.result.markNeedsInput('permission_prompt')
    await p.pass(1)
    expect(p.status()).toBe('awaiting')
    p.type('\x1b')
    p.show(gone)
    await p.pass(30)
    expect(p.status()).not.toBe('awaiting')
    p.scope.stop()
  })

  it('ends it for Enter on the No row, and for a chat', async () => {
    const p = await pane()
    p.show(boxOf(3))
    await p.pass(1)
    p.type('\r')
    p.show(gone)
    await p.pass(2)
    p.result.markNeedsInput('permission_prompt')
    await p.pass(5)
    expect(p.status()).not.toBe('awaiting')

    p.show(boxOf())
    await p.pass(1)
    const answered = drawn.lines.join('\n')
    p.show(gone)
    p.result.noteAnswerKeys('\x1b', answered)
    await p.pass(2)
    p.result.markNeedsInput('permission_prompt')
    await p.pass(5)
    expect(p.status()).not.toBe('awaiting')
    p.scope.stop()
  })

  it('leaves the next box waiting, by its notice', async () => {
    const p = await pane()
    p.show(boxOf())
    await p.pass(1)
    p.type('\x1b')
    p.show(gone)
    await p.pass(5)
    p.show(boxOf())
    await p.pass(4)
    p.result.markNeedsInput('permission_prompt')
    p.show(boxOf())
    await p.pass(30)
    expect(p.status()).toBe('awaiting')
    p.scope.stop()
  })

  // A box no pattern knows: the same rows in another language, still a menu.
  const unknownBox = agentKey === 'copilot'
    ? ['このコマンドを実行しますか？', '❯ 1. はい', '  2. はい、今後は確認しない', '  3. いいえ (Esc)', FOOT].join('\n')
    : ['是否允許執行：touch？', '› 1. 允許一次', '  2. 總是允許', '  3. 否，建議修改 (esc)'].join('\n')

  it('still waits, and takes no message, when a box it cannot tell comes after a refusal', async () => {
    const p = await pane()
    expect(matchAwaitingInput(agentKey, unknownBox)).toBe(false)
    p.show(boxOf())
    await p.pass(1)
    p.type('\x1b')
    p.show(gone)
    await p.pass(5)
    p.show(unknownBox)
    await p.pass(3)
    p.result.markNeedsInput('permission_prompt')
    await p.pass(30)
    expect(p.status()).toBe('awaiting')
    // The messaging gate holds a permission wait back; a question it lets through.
    expect(p.result.awaitingKind.value).toBe('permission')
    p.scope.stop()
  })

  it("takes the notice as late when only the agent's own numbered list is on screen", async () => {
    const p = await pane()
    p.show(boxOf())
    await p.pass(1)
    p.type('\x1b')
    p.show(`Which file should I create instead?\n1. notes.txt\n2. todo.txt\n${gone}`)
    await p.pass(2)
    p.result.markNeedsInput('permission_prompt')
    await p.pass(30)
    expect(p.status()).not.toBe('awaiting')
    p.scope.stop()
  })

  it('takes the notice as late with a numbered message of the user above the input', async () => {
    const p = await pane()
    p.show(boxOf())
    await p.pass(1)
    p.type('\x1b')
    p.show(`${agentKey === 'copilot' ? '❯' : '›'} 1. make the parser stricter\n\nok\n${gone}`)
    await p.pass(2)
    p.result.markNeedsInput('permission_prompt')
    await p.pass(30)
    expect(p.status()).not.toBe('awaiting')
    p.scope.stop()
  })

  it('lets a question asked as a numbered list through, as before', async () => {
    const p = await pane()
    p.show(`Which file should I create?\n1. notes.txt\n2. todo.txt\n${gone}`)
    p.result.markQuestion()
    await p.pass(2)
    expect(p.result.awaitingKind.value).toBe('question')
    p.scope.stop()
  })

  it('leaves a box that was allowed, and a notice with no box seen, as they were', async () => {
    const p = await pane()
    p.show(boxOf())
    await p.pass(1)
    p.type('1')
    p.show(gone)
    await p.pass(2)
    p.result.markNeedsInput('permission_prompt')
    await p.pass(2)
    expect(p.status()).toBe('awaiting')

    p.show('working')
    await p.pass(5)
    p.type('\x1b')
    p.result.markNeedsInput('permission_prompt')
    await p.pass(2)
    expect(p.status()).toBe('awaiting')
    p.scope.stop()
  })
})

// What the busy report reads to tell the backend of a pane that was answered
// and is awaiting still (lib/awaitingMenuMark): every way an answer goes in.
describe('the time keys last reached a pane', () => {
  afterEach(() => {
    vi.useRealTimers()
    vi.clearAllMocks()
    localStorage.clear()
    keyboard.handlers.length = 0
    drawn.lines = []
  })

  // The two ways keys get in. A card of the formatted view feeds xterm's
  // onData, as typing does; a chat, a phone and cli_answer_prompt all end in
  // ui.pane.sendKeys, which writes the keys and then tells the pane of them.
  const answers: [string, (p: Pane) => Promise<void> | void][] = [
    ["xterm's onData (the keyboard, a card of the formatted view)", (p) => p.type('1')],
    ['ui.pane.sendKeys (a chat, a phone, cli_answer_prompt)', (p) => p.relay('1', box())],
  ]

  it.each(answers)('moves with an answer through %s', async (_from, answer) => {
    const p = await claude()
    p.open()
    await p.wait(7)
    const before = p.result.lastAnswerKeysAt.value
    await answer(p)
    expect(p.result.lastAnswerKeysAt.value).toBeGreaterThan(before)
    expect(p.result.lastAnswerKeysAt.value).toBe(Date.now())
    p.scope.stop()
  })

  it("makes a pane a phone answered, awaiting on the next box two seconds on, one to report", async () => {
    const p = await claude()
    p.open()
    await p.wait(7)
    // What App.vue's busy report holds of the pane: told as awaiting some seconds ago.
    const seen = { mark: 'a1', at: Date.now() - 5_000 }
    const keyAt = (): number => Math.max(p.result.lastUserKeyAt.value, p.result.lastAnswerKeysAt.value)
    expect(answeredWhileAwaiting(seen, keyAt(), Date.now())).toBe(false)
    // Yes from the phone, and the next box is up: nothing was typed here.
    await p.relay('1', box('touch second.txt'))
    expect(p.result.lastUserKeyAt.value).toBe(0)
    expect(answeredWhileAwaiting(seen, keyAt(), Date.now())).toBe(false)
    await p.pass(2)
    expect(p.status()).toBe('awaiting')
    expect(answeredWhileAwaiting(seen, keyAt(), Date.now())).toBe(true)
    // Reported then: the same answer is not told of twice.
    expect(answeredWhileAwaiting({ mark: 'a1', at: Date.now() }, keyAt(), Date.now() + 60_000)).toBe(false)
    p.scope.stop()
  })

  it('does not move with what the terminal reports by itself', async () => {
    const p = await claude()
    p.open()
    await p.wait(7)
    const before = p.result.lastAnswerKeysAt.value
    p.type('\x1b[I')
    p.type('\x1b[12;40R')
    p.result.noteAnswerKeys('\x1b[O')
    expect(p.result.lastAnswerKeysAt.value).toBe(before)
    p.scope.stop()
  })
})
