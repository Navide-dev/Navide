import { describe, it, expect } from 'vitest'
import { CLI_STARTUP_WINDOW_MS, shellMissedCli } from '../terminalLifecycle'

// The pane's login shell (cmd.exe on Windows) gets the last word on a CLI the
// backend's PATH did not have. Its "not found" at startup is the CLI missing;
// the same code anywhere else is not.
describe('shellMissedCli', () => {
  const probe = { reason: 'not_found', degraded: true }

  it.each([127, 9009])('reads exit %i at startup after a probe miss as the CLI missing', (code) => {
    expect(shellMissedCli({ exit_code: code, uptime_ms: 13, startup_probe: probe })).toBe(true)
  })

  it('needs the probe to have missed the CLI too', () => {
    expect(shellMissedCli({ exit_code: 127, uptime_ms: 13, startup_probe: { binary_path: '/usr/bin/claude' } })).toBe(false)
    expect(shellMissedCli({ exit_code: 127, uptime_ms: 13, startup_probe: null })).toBe(false)
  })

  it('needs the exit inside the startup window', () => {
    expect(shellMissedCli({ exit_code: 127, uptime_ms: CLI_STARTUP_WINDOW_MS, startup_probe: probe })).toBe(true)
    expect(shellMissedCli({ exit_code: 127, uptime_ms: CLI_STARTUP_WINDOW_MS + 1, startup_probe: probe })).toBe(false)
    expect(shellMissedCli({ exit_code: 127, startup_probe: probe })).toBe(false)
  })

  it('needs a shell not-found code', () => {
    expect(shellMissedCli({ exit_code: 1, uptime_ms: 13, startup_probe: probe })).toBe(false)
    expect(shellMissedCli({ exit_code: null, uptime_ms: 13, startup_probe: probe })).toBe(false)
  })
})

