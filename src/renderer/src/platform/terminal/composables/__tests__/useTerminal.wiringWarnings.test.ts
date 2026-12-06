// @vitest-environment happy-dom
import { describe, it, expect, vi, afterEach } from 'vitest'
import { createMockBackend, withScope } from './mockBackend'
import { resetTerminalCrashLoop, terminalCrashKey } from '../../lib/terminalLifecycle'

// Issue #109: a pane the backend could not wire to navide's MCP (Windows
// without symlink privilege) looked healthy while every navide tool was
// missing. The create ack now carries `wiring_warnings`, and the composable
// prints each one into the pane — the only place the user was already looking.
// The startup-probe line itself goes to diagnostics only.
//
// xterm won't boot in happy-dom, so it's mocked; the mock records writeln().

const writes = vi.hoisted(() => [] as string[])

const ctrl = vi.hoisted(() => ({
  applyFit: vi.fn(),
  sendResizeNow: vi.fn(),
  requestResizeRedraw: vi.fn(),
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
    onData(): { dispose(): void } { return { dispose(): void {} } }
    write(): void {}
    writeln(data?: string): void { if (typeof data === 'string') writes.push(data) }
    resize(): void {}
    focus(): void {}
    select(): void {}
    clearSelection(): void {}
    hasSelection(): boolean { return false }
    onSelectionChange(): { dispose: () => void } { return { dispose: (): void => {} } }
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

describe('useTerminal — wiring warnings from the create ack', () => {
  afterEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    writes.length = 0
  })

  async function spawned(payload: Record<string, unknown>) {
    const mock = createMockBackend()
    mock.setResponse('terminal.create', { terminal_session_id: 'sess-1', pid: 42, ...payload })
    const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend))
    result.mount(document.createElement('div'))
    await result.spawn({ command: 'agy', cwd: '/tmp' })
    return { result, scope, mock }
  }

  it('prints every warning into the pane', async () => {
    const { result, scope } = await spawned({
      startup_probe: { binary_path: '/usr/bin/agy' },
      wiring_warnings: ['navide MCP not wired: symbolic links are not available'],
    })
    expect(result.status.value).toBe('running')
    expect(writes.some((line) => line.includes('[mcp] navide MCP not wired: symbolic links'))).toBe(true)
    scope.stop()
  })

  it('keeps every startup-probe line out of the pane and in diagnostics', async () => {
    const { result, scope, mock } = await spawned({
      startup_probe: { binary_path: '/usr/bin/claude', version: '2.9.0', duration_ms: 29, warning: 'version mismatch' },
    })
    expect(result.status.value).toBe('running')
    expect(writes.some((line) => line.includes('[startup probe]'))).toBe(false)
    const diags = mock.sent.filter((r) => r.type === 'client.diagnostic').map((r) => String(r.payload.message))
    expect(diags.some((m) => m.includes('/usr/bin/claude v2.9.0, 29ms'))).toBe(true)
    expect(diags.some((m) => m.includes('version mismatch'))).toBe(true)
    scope.stop()
  })

  it('reports a binary that is not the official CLI to the host, not the pane', async () => {
    const onUnofficialCli = vi.fn()
    const mock = createMockBackend()
    mock.setResponse('terminal.create', {
      terminal_session_id: 'sess-1',
      pid: 42,
      startup_probe: { binary_path: '/usr/bin/grok', warning: 'grok does not identify as Grok Build' },
    })
    const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend, { onUnofficialCli }))
    result.mount(document.createElement('div'))
    await result.spawn({ command: 'grok', cwd: '/tmp' })
    expect(onUnofficialCli).toHaveBeenCalledTimes(1)
    expect(writes.some((line) => line.includes('does not identify'))).toBe(false)
    scope.stop()
  })

  it('does not report an official CLI', async () => {
    const onUnofficialCli = vi.fn()
    const mock = createMockBackend()
    mock.setResponse('terminal.create', { terminal_session_id: 'sess-1', pid: 42, startup_probe: { binary_path: '/usr/bin/grok' } })
    const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend, { onUnofficialCli }))
    result.mount(document.createElement('div'))
    await result.spawn({ command: 'grok', cwd: '/tmp' })
    expect(onUnofficialCli).not.toHaveBeenCalled()
    scope.stop()
  })

  it('prints nothing extra when the ack carries no warnings', async () => {
    const { scope } = await spawned({})
    expect(writes.some((line) => line.includes('[mcp]'))).toBe(false)
    expect(writes.some((line) => line.includes('has not been tested'))).toBe(false)
    scope.stop()
  })

  it('keeps the untested-version note out of the pane and in diagnostics (version drift)', async () => {
    const note = 'Claude Code 2.1.304 is newer than the last version Navide verified (2.1.278); '
      + 'it should work, but this version has not been tested'
    const { result, scope, mock } = await spawned({
      startup_probe: { binary_path: '/usr/bin/claude', version: '2.1.304', untested_version: note },
    })
    expect(result.status.value).toBe('running')
    expect(writes.some((line) => line.includes('has not been tested'))).toBe(false)
    expect(mock.sent.some((r) => r.type === 'client.diagnostic' && String(r.payload.message).includes(note))).toBe(true)
    scope.stop()
  })
  // 12-05 Windows report: under load an installed claude.cmd was reported as
  // "startup probe failed: executable not found (claude)". The [error] line
  // stays in the pane — the spawn did fail — but in the user's words, chosen
  // by the backend's reason; the backend's wording goes to diagnostics.
  async function failedSpawn(reason: string, describeStartupFailure?: (reason: string) => string | undefined) {
    const mock = createMockBackend()
    mock.setResponse('terminal.create', null, {
      ok: false,
      error: { code: 'error', message: 'Claude Code startup check did not finish: the system is busy', details: { reason, binary_path: '' } },
    })
    const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend, { describeStartupFailure }))
    result.mount(document.createElement('div'))
    await result.spawn({ command: 'claude', cwd: '/tmp' })
    return { result, scope, mock }
  }

  it('writes a startup failure in the words the host gives for its reason', async () => {
    const words = vi.fn((reason: string) => (reason === 'busy' ? 'The system is busy; try again' : undefined))
    const { result, scope, mock } = await failedSpawn('busy', words)
    expect(words).toHaveBeenCalledWith('busy', { reason: 'busy', binary_path: '' })
    expect(result.status.value).toBe('error')
    expect(result.error.value).toBe('The system is busy; try again')
    expect(writes.some((line) => line.includes('The system is busy; try again') && !line.includes('[error]'))).toBe(true)
    expect(writes.some((line) => line.includes('startup check did not finish'))).toBe(false)
    const diags = mock.sent.filter((r) => r.type === 'client.diagnostic').map((r) => String(r.payload.message))
    expect(diags.some((m) => m.includes('startup check did not finish'))).toBe(true)
    scope.stop()
  })

  it('keeps the backend message for a reason the host has no words for', async () => {
    const { result, scope } = await failedSpawn('nonzero_exit', () => undefined)
    expect(result.error.value).toBe('Claude Code startup check did not finish: the system is busy')
    scope.stop()
  })
  // 12-05 release 0.2.54 re-check 3: with claude gone from every PATH, the
  // pane's login shell exited 127 13ms after spawn and the pane said only
  // "[error] Process died 13ms after spawn (exit code 127)" in English.
  it('describes a CLI that died right after spawn in the host\'s words', async () => {
    const words = vi.fn((reason: string, details: Record<string, unknown>) => `exited ${reason} ${details.exit_code}`)
    const mock = createMockBackend()
    mock.setResponse('terminal.create', null, {
      ok: false,
      error: {
        code: 'CLI_PROBE_FAILED',
        message: 'Process died 13ms after spawn (exit code 1)',
        details: { reason: 'exit', exit_code: 1, uptime_ms: 13, signal: null, binary_path: '' },
      },
    })
    const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend, { describeStartupFailure: words }))
    result.mount(document.createElement('div'))
    await result.spawn({ command: 'claude', cwd: '/tmp' })
    expect(result.error.value).toBe('exited exit 1')
    expect(writes.some((line) => line.includes('Process died'))).toBe(false)
    const diags = mock.sent.filter((r) => r.type === 'client.diagnostic').map((r) => String(r.payload.message))
    expect(diags.some((m) => m.includes('Process died 13ms after spawn'))).toBe(true)
    scope.stop()
  })

  async function exitedAfterAck(exit: Record<string, unknown>, agentKey = 'claude') {
    const words = vi.fn((reason: string) => `words for ${reason}`)
    // Every case spawns the same command: earlier fast exits must not count
    // toward this one's crash loop.
    resetTerminalCrashLoop(terminalCrashKey({ agentKey, cwd: '/tmp', command: 'claude' }))
    const mock = createMockBackend()
    mock.setResponse('terminal.create', { terminal_session_id: 'sess-1', pid: 42 })
    const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend, { describeStartupFailure: words }))
    result.mount(document.createElement('div'))
    await result.spawn({ command: 'claude', cwd: '/tmp', agentKey })
    mock.emit('terminal.exit', { terminal_session_id: 'sess-1', reason: 'exit', signal: null, ...exit })
    return { result, scope, mock, words }
  }

  const shellMiss = { reason: 'not_found', degraded: true, binary_path: '' }

  it.each([
    ['a login shell (macOS, Linux)', 127],
    ['cmd.exe (Windows)', 9009],
  ])('reads a not-found exit from %s at startup as the CLI missing', async (_shell, code) => {
    const { result, scope, words, mock } = await exitedAfterAck({ exit_code: code, uptime_ms: 2500, startup_probe: shellMiss })
    expect(words).toHaveBeenCalledWith('not_found', expect.objectContaining({ exit_code: code }))
    expect(result.status.value).toBe('exited')
    expect(writes.some((line) => line.includes('words for not_found') && !line.includes('[session]'))).toBe(true)
    const diags = mock.sent.filter((r) => r.type === 'client.diagnostic').map((r) => String(r.payload.message))
    expect(diags.some((m) => m.includes(`exited with code ${code}`))).toBe(true)
    scope.stop()
  })

  it('does not read a 127 long after startup as the CLI missing', async () => {
    const { scope, words } = await exitedAfterAck({ exit_code: 127, uptime_ms: 600_000, startup_probe: shellMiss })
    expect(words).not.toHaveBeenCalled()
    expect(writes.some((line) => line.includes('exited with code 127'))).toBe(true)
    scope.stop()
  })

  it('leaves a plain terminal pane\'s 127 alone: that is a mistyped command', async () => {
    const { scope, words } = await exitedAfterAck({ exit_code: 127, uptime_ms: 500, startup_probe: null }, 'terminal')
    expect(words).not.toHaveBeenCalled()
    scope.stop()
  })

  it('does not read a fast 127 of a CLI the probe found as missing: a wrapper missed a name', async () => {
    const { scope, words } = await exitedAfterAck({
      exit_code: 127, uptime_ms: 500, startup_probe: { binary_path: '/usr/bin/claude' },
    })
    expect(words).not.toHaveBeenCalledWith('not_found', expect.anything())
    expect(words).toHaveBeenCalledWith('exited', expect.objectContaining({ exit_code: 127 }))
    scope.stop()
  })

  // 12-05 release 0.2.54 re-check 4: a fake CLI exited 3 31ms after create
  // succeeded and the pane printed "[session] Process exited with code 3 31ms
  // after spawn — /private/tmp/…/bin/claude" in English, binary path and all.
  const found = { binary_path: '/private/tmp/fake/bin/claude' }

  it.each([
    ['exit 3', { exit_code: 3, uptime_ms: 31 }],
    ['a signal', { exit_code: null, signal: 'SIGKILL', uptime_ms: 31 }],
  ])('tells %s inside the startup window in the host\'s words, raw line to diagnostics', async (_label, exit) => {
    const { scope, words, mock } = await exitedAfterAck({ ...exit, startup_probe: found })
    expect(words).toHaveBeenCalledWith('exited', expect.objectContaining(exit))
    expect(writes.some((line) => line.includes('words for exited'))).toBe(true)
    expect(writes.some((line) => line.includes('[session]') || line.includes(found.binary_path))).toBe(false)
    const diags = mock.sent.filter((r) => r.type === 'client.diagnostic').map((r) => String(r.payload.message))
    expect(diags.some((m) => m.includes('Process') && m.includes(found.binary_path))).toBe(true)
    scope.stop()
  })

  it.each([
    ['exit 3 past the startup window', { exit_code: 3, uptime_ms: 10_001 }, 'claude', 'exited with code 3'],
    ['a clean exit 0', { exit_code: 0, uptime_ms: 31 }, 'claude', 'exited with code 0'],
    ['a plain terminal pane\'s exit 3', { exit_code: 3, uptime_ms: 31 }, 'terminal', 'exited with code 3'],
  ])('keeps the [session] line for %s', async (_label, exit, agentKey, raw) => {
    const { scope, words } = await exitedAfterAck({ ...exit, startup_probe: found }, agentKey)
    expect(words).not.toHaveBeenCalled()
    expect(writes.some((line) => line.includes('[session]') && line.includes(raw))).toBe(true)
    scope.stop()
  })

  it('keeps the binary path of a described create failure off the screen', async () => {
    const mock = createMockBackend()
    mock.setResponse('terminal.create', null, {
      ok: false,
      error: {
        code: 'CLI_PROBE_FAILED',
        message: 'Process died 13ms after spawn (exit code 3)',
        details: { reason: 'exit', exit_code: 3, uptime_ms: 13, signal: null, binary_path: found.binary_path },
      },
    })
    const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend, { describeStartupFailure: () => 'exited at once' }))
    result.mount(document.createElement('div'))
    await result.spawn({ command: 'claude', cwd: '/tmp' })
    expect(writes.some((line) => line.includes('exited at once') && !line.includes('[error]'))).toBe(true)
    expect(writes.some((line) => line.includes('[binary]') || line.includes(found.binary_path))).toBe(false)
    const diags = mock.sent.filter((r) => r.type === 'client.diagnostic').map((r) => String(r.payload.message))
    expect(diags.some((m) => m.includes(found.binary_path))).toBe(true)
    scope.stop()
  })
})
