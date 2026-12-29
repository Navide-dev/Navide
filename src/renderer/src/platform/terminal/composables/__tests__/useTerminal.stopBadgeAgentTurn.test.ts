// @vitest-environment happy-dom
import { describe, it, expect, vi, afterEach } from 'vitest'
import { createMockBackend, withScope } from './mockBackend'

const captured = vi.hoisted(() => ({ dataHandler: undefined as ((d: string) => void) | undefined }))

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
      active: { type: 'normal', viewportY: 0, baseY: 0, cursorX: 0, cursorY: 0, getLine: () => undefined },
    }
    loadAddon(): void {}
    open(): void {}
    attachCustomWheelEventHandler(): void {}
    attachCustomKeyEventHandler(): void {}
    registerLinkProvider(): { dispose(): void } { return { dispose(): void {} } }
    onResize(): { dispose(): void } { return { dispose(): void {} } }
    onData(cb: (d: string) => void): { dispose(): void } {
      captured.dataHandler = cb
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
import { agentTurnActivityAt, isRecordOfEndedTurn, messagingGateStatus } from '../../../../lib/agentMessaging'

// 0.2.38 (plan d351f1 n9): after cli_interrupt or the menu's Interrupt, a turn
// the agent started on its own (Stop hook feedback, a schedule, a delivered
// message) left the STOP badge on. ui.status stayed 'stopped' next to
// cli_get_status busy:true, and Interrupt / Reapply Role / Reclaim stayed
// disabled. The badge now clears on the agent's next turn; a STOP a person
// pressed still holds the messaging gate until they type.
describe('useTerminal — STOP badge ends with the agent\'s next turn', () => {
  afterEach(() => {
    vi.useRealTimers()
    vi.clearAllMocks()
    localStorage.clear()
    captured.dataHandler = undefined
  })

  async function spawnedFake() {
    vi.useFakeTimers()
    vi.setSystemTime(1_000_000)
    const mock = createMockBackend()
    mock.setResponse('terminal.create', { terminal_session_id: 'sess-1', pid: 42 })
    mock.setResponse('terminal.interrupt', { ok: true })
    const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend))
    result.mount(document.createElement('div'))
    const spawning = result.spawn({ command: 'bash', cwd: '/tmp', skipReattach: true })
    await vi.advanceTimersByTimeAsync(200)
    await spawning
    return { result, mock, scope }
  }

  async function work(mock: ReturnType<typeof createMockBackend>, from: number, chunks: number): Promise<void> {
    for (let i = from; i < from + chunks; i++) {
      mock.emit('terminal.output', { terminal_session_id: 'sess-1', data: `line ${i}: agent output\r\n` })
      await vi.advanceTimersByTimeAsync(1_500)
    }
  }

  function gate(result: Awaited<ReturnType<typeof spawnedFake>>['result']): string | undefined {
    return messagingGateStatus(
      result.displayStatus.value, result.liveStatus.value, result.stoppedBy.value, result.stopHeldForUser.value,
    )
  }

  it('cli_interrupt, then a turn the agent starts: the badge goes back to the live status', async () => {
    const { result, mock, scope } = await spawnedFake()
    await work(mock, 0, 5)
    await result.interrupt('agent')
    await vi.advanceTimersByTimeAsync(11_000)
    expect(result.displayStatus.value).toBe('stopped')
    // The Stop hook feeds the agent its next instruction; it starts working.
    result.markAgentTurnStart(Date.now())
    await work(mock, 10, 3)
    expect(result.displayStatus.value).toBe('running')
    expect(result.stopHeldForUser.value).toBe(false)
    expect(gate(result)).toBe('running')
    scope.stop()
  })

  it('a person pressed STOP: the badge clears on the agent turn, the gate holds until they type', async () => {
    const { result, mock, scope } = await spawnedFake()
    await work(mock, 0, 5)
    await result.interrupt('user')
    await vi.advanceTimersByTimeAsync(11_000)
    result.markAgentTurnStart(Date.now())
    expect(result.displayStatus.value).not.toBe('stopped')
    // Turn over, CLI idle at its prompt: still no delivery into this pane.
    await vi.advanceTimersByTimeAsync(11_000)
    expect(result.displayStatus.value).toBe('idle')
    expect(gate(result)).toBe('stopped')
    // The person types: the hold is over.
    captured.dataHandler?.('x')
    expect(result.stopHeldForUser.value).toBe(false)
    expect(gate(result)).toBe('idle')
    scope.stop()
  })

  it('a STOP restored from disk clears on the agent turn and keeps holding the gate', async () => {
    const { result, scope } = await spawnedFake()
    await vi.advanceTimersByTimeAsync(11_000)
    result.isStopped.value = true
    result.markAgentTurnStart(Date.now())
    expect(result.displayStatus.value).not.toBe('stopped')
    expect(gate(result)).toBe('stopped')
    scope.stop()
  })

  it('ignores activity from the turn the interrupt cut off', async () => {
    const { result, mock, scope } = await spawnedFake()
    await work(mock, 0, 5)
    await result.interrupt('agent')
    // A record stamped before the interrupt, and one in its settle window.
    result.markAgentTurnStart(Date.now() - 500)
    result.markAgentTurnStart(Date.now() + 1_000)
    expect(result.displayStatus.value).toBe('stopped')
    scope.stop()
  })
})

// 0.2.38 Linux VM (candidate ff52847aa, Claude Code 2.1.286): the turn a
// delivered message starts shows up first, and with a slow model only, as the
// transcript's user record of the [Navide MSG] envelope. App.vue dropped every
// user record, so nothing cleared the badge for the whole turn.
describe('agent.activity -> STOP badge (App.vue wiring)', () => {
  afterEach(() => {
    vi.useRealTimers()
    vi.clearAllMocks()
    localStorage.clear()
    captured.dataHandler = undefined
  })

  async function stoppedPane(by: 'agent' | 'user') {
    vi.useFakeTimers()
    vi.setSystemTime(1_000_000)
    const mock = createMockBackend()
    mock.setResponse('terminal.create', { terminal_session_id: 'sess-1', pid: 42 })
    mock.setResponse('terminal.interrupt', { ok: true })
    const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend))
    result.mount(document.createElement('div'))
    const spawning = result.spawn({ command: 'bash', cwd: '/tmp', skipReattach: true })
    await vi.advanceTimersByTimeAsync(200)
    await spawning
    await result.interrupt(by)
    await vi.advanceTimersByTimeAsync(11_000)
    return { result, scope }
  }

  /** What App.vue does with one agent_active user record written at `at`. */
  function userRecord(result: Awaited<ReturnType<typeof stoppedPane>>['result'], at: number): void {
    result.markAgentTurnStart(agentTurnActivityAt(new Date(at).toISOString(), Date.now()))
  }

  it('cli_interrupt, then a delivered message: its user record clears the badge', async () => {
    const { result, scope } = await stoppedPane('agent')
    expect(result.displayStatus.value).toBe('stopped')
    userRecord(result, Date.now())
    expect(result.isStopped.value).toBe(false)
    expect(result.stopHeldForUser.value).toBe(false)
    scope.stop()
  })

  it('menu Interrupt, then a turn the agent starts: badge clears, gate still waits for a person', async () => {
    const { result, scope } = await stoppedPane('user')
    userRecord(result, Date.now())
    expect(result.isStopped.value).toBe(false)
    expect(result.stopHeldForUser.value).toBe(true)
    scope.stop()
  })

  it('the interrupt\'s own "[Request interrupted by user]" record does not clear it', async () => {
    const { result, scope } = await stoppedPane('agent')
    userRecord(result, Date.now() - 11_000 + 200)
    expect(result.isStopped.value).toBe(true)
    scope.stop()
  })
})

// 0.2.60 phone run: the next turn alone does not always lift the STOP. Its user
// record falls in the settle window, and a reply without tool calls is one more
// record, which the Stop hook outruns: read after the turn's end it is history,
// however long the turn took. A person's message going in lifts it instead.
describe('useTerminal — a person\'s message lifts an agent\'s STOP', () => {
  afterEach(() => {
    vi.useRealTimers()
    vi.clearAllMocks()
    localStorage.clear()
    captured.dataHandler = undefined
  })

  async function interrupted(by: 'agent' | 'user') {
    vi.useFakeTimers()
    vi.setSystemTime(1_000_000)
    const mock = createMockBackend()
    mock.setResponse('terminal.create', { terminal_session_id: 'sess-1', pid: 42 })
    mock.setResponse('terminal.interrupt', { ok: true })
    const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend))
    result.mount(document.createElement('div'))
    const spawning = result.spawn({ command: 'bash', cwd: '/tmp', skipReattach: true })
    await vi.advanceTimersByTimeAsync(200)
    await spawning
    mock.emit('terminal.output', { terminal_session_id: 'sess-1', data: 'line: agent output\r\n' })
    await vi.advanceTimersByTimeAsync(200)
    await result.interrupt(by)
    return { result, scope }
  }

  /** App.vue's agent_active and Stop-hook handling of a reply with no tool calls. */
  async function textOnlyTurn(result: Awaited<ReturnType<typeof interrupted>>['result'], ms: number): Promise<void> {
    result.markAgentTurnStart(Date.now()) // the message's own user record
    await vi.advanceTimersByTimeAsync(ms)
    const reply = new Date(Date.now()).toISOString()
    await vi.advanceTimersByTimeAsync(50)
    const hookEnd = Date.now()
    result.markTurnComplete()
    if (!isRecordOfEndedTurn(reply, hookEnd, { agentKey: 'claude' })) {
      result.markAgentTurnStart(agentTurnActivityAt(reply, Date.now()))
    }
  }

  it.each([1_000, 5_000, 60_000])('a turn of %i ms: stuck by its records alone, lifted by the message', async (ms) => {
    const { result, scope } = await interrupted('agent')
    await vi.advanceTimersByTimeAsync(300)
    const startedAt = Date.now()
    await textOnlyTurn(result, ms)
    expect(result.displayStatus.value).toBe('stopped')
    expect(result.liftAgentStop(startedAt)).toBe(true)
    expect(result.displayStatus.value).toBe('idle')
    expect(result.stopHeldForUser.value).toBe(false)
    scope.stop()
  })

  it('never lifts a STOP the user pressed, badge or hold', async () => {
    const { result, scope } = await interrupted('user')
    await vi.advanceTimersByTimeAsync(11_000)
    expect(result.liftAgentStop(Date.now())).toBe(false)
    expect(result.displayStatus.value).toBe('stopped')
    result.markAgentTurnStart(Date.now())
    expect(result.liftAgentStop(Date.now())).toBe(false)
    expect(result.stopHeldForUser.value).toBe(true)
    scope.stop()
  })

  it('never lifts one the user pressed over an agent\'s, nor one restored from disk', async () => {
    const { result, scope } = await interrupted('agent')
    await vi.advanceTimersByTimeAsync(300)
    await result.interrupt('user')
    await vi.advanceTimersByTimeAsync(300)
    expect(result.liftAgentStop(Date.now())).toBe(false)
    result.isStopped.value = false
    result.isStopped.value = true
    expect(result.liftAgentStop(Date.now())).toBe(false)
    expect(result.isStopped.value).toBe(true)
    scope.stop()
  })

  it('leaves a STOP that came while the message was going in', async () => {
    const { result, scope } = await interrupted('agent')
    expect(result.liftAgentStop(Date.now() - 200)).toBe(false)
    expect(result.isStopped.value).toBe(true)
    scope.stop()
  })

  it('the user presses STOP right after a lift: both stored copies echo back, and it still holds', async () => {
    const { result, scope } = await interrupted('agent')
    await vi.advanceTimersByTimeAsync(300)
    expect(result.liftAgentStop(Date.now())).toBe(true)
    await result.interrupt('user')
    // TerminalPane's setStopped, for the lift's pane.stopped and then the STOP's.
    for (const stopped of [false, true]) {
      result.isStopped.value = stopped
      if (!stopped) result.stopHeldForUser.value = false
    }
    expect(messagingGateStatus(
      result.displayStatus.value, result.liveStatus.value, result.stoppedBy.value, result.stopHeldForUser.value,
    )).toBe('stopped')
    expect(result.liftAgentStop(Date.now() + 1)).toBe(false)
    scope.stop()
  })

  it('the cut-off turn\'s tail still lifts nothing before the message, and stops nothing after it', async () => {
    const { result, scope } = await interrupted('agent')
    result.markAgentTurnStart(Date.now() + 200)
    expect(result.isStopped.value).toBe(true)
    await vi.advanceTimersByTimeAsync(300)
    expect(result.liftAgentStop(Date.now())).toBe(true)
    result.noteInterruptEvidence()
    result.markAgentTurnStart(Date.now())
    await vi.advanceTimersByTimeAsync(11_000)
    expect(result.displayStatus.value).toBe('idle')
    expect(result.stopHeldForUser.value).toBe(false)
    scope.stop()
  })
})
