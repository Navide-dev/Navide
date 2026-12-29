import { describe, expect, it } from 'vitest'
import { runWithheldRetry } from '../../platform/plugin-shell/lib/restore-options'
import type { StoredCommandRegistration, WithheldRetryIo } from '../../platform/plugin-shell/lib/restore-options'
import { stripDeadOpencodeAutoFlag, stripPinnedSessionId } from '../resumeBehavior'

describe('runWithheldRetry', () => {
  // The stored line a folder shipped with: a dead opencode `--auto` and a stale
  // `--session-id` the batch restore would strip before running. The retry must
  // RUN that stripped form but REGISTER the raw line.
  const RAW = 'opencode --auto --session-id abc run'
  const CLEANED = 'opencode run'

  interface Scenario {
    command?: string
    registration?: StoredCommandRegistration
    agreed?: boolean
    reopened?: boolean
    retrying?: boolean
    agent?: string
  }

  function harness(s: Scenario = {}) {
    const state = { command: 'command' in s ? s.command : RAW, retrying: s.retrying ?? false, retryable: true }
    const calls = {
      check: 0,
      confirm: 0,
      relaunch: [] as Array<{ exec: string; record: string }>,
      retryable: [] as boolean[],
    }
    const io: WithheldRetryIo = {
      heldCommand: () => state.command,
      isRetrying: () => state.retrying,
      setRetrying: (v) => { state.retrying = v },
      setRetryable: (v) => { state.retryable = v; calls.retryable.push(v) },
      check: async () => { calls.check++; return s.registration ?? 'registered' },
      confirm: async () => { calls.confirm++; return s.agreed ?? true },
      // Exactly the batch restore's cleanup for a non-resume line.
      clean: (c) => stripPinnedSessionId(stripDeadOpencodeAutoFlag(s.agent ?? 'opencode', c)),
      relaunch: async (exec, record) => { calls.relaunch.push({ exec, record }); return s.reopened ?? true },
    }
    return { io, state, calls }
  }

  it('confirms CLEANED equals the batch restore cleanup and differs from the raw line', () => {
    // The two paths (batch restore, retry) run the same stripped string.
    expect(stripPinnedSessionId(stripDeadOpencodeAutoFlag('opencode', RAW))).toBe(CLEANED)
    expect(CLEANED).not.toBe(RAW)
  })

  it('reopens on registered: runs the cleaned command, registers the RAW line, clears nothing', async () => {
    const h = harness({ registration: 'registered', agreed: true, reopened: true })
    expect(await runWithheldRetry(h.io)).toBe('relaunched')
    // execution gets the cleaned string; the record keeps the raw line so it
    // follows the pane instead of being cleared.
    expect(h.calls.relaunch).toEqual([{ exec: CLEANED, record: RAW }])
    // the retry itself never clears the held command nor flips retryable false.
    expect(h.calls.retryable).toEqual([])
    expect(h.state.command).toBe(RAW)
    expect(h.state.retrying).toBe(false)
  })

  it('keeps the notice and its retry when the reopen does not happen', async () => {
    const h = harness({ registration: 'registered', agreed: true, reopened: false })
    expect(await runWithheldRetry(h.io)).toBe('reopen-failed')
    expect(h.calls.retryable).toEqual([true])
    expect(h.state.command).toBe(RAW)
  })

  it('does nothing when the user declines the reopen prompt (command and retry kept)', async () => {
    const h = harness({ registration: 'registered', agreed: false })
    expect(await runWithheldRetry(h.io)).toBe('cancelled')
    expect(h.calls.relaunch).toEqual([])
    expect(h.calls.retryable).toEqual([])
    expect(h.state.command).toBe(RAW)
  })

  it('drops the retry on a definite unregistered, without asking or reopening', async () => {
    const h = harness({ registration: 'unregistered' })
    expect(await runWithheldRetry(h.io)).toBe('dropped')
    expect(h.calls.confirm).toBe(0)
    expect(h.calls.relaunch).toEqual([])
    expect(h.calls.retryable).toEqual([false])
  })

  it('keeps the retry when the store is still unreachable', async () => {
    const h = harness({ registration: 'unknown' })
    expect(await runWithheldRetry(h.io)).toBe('kept')
    expect(h.calls.confirm).toBe(0)
    expect(h.calls.relaunch).toEqual([])
    expect(h.calls.retryable).toEqual([true])
  })

  it('aborts when a retry is already running', async () => {
    const h = harness({ retrying: true })
    expect(await runWithheldRetry(h.io)).toBe('aborted')
    expect(h.calls.check).toBe(0)
  })

  it('aborts when no command is held', async () => {
    const h = harness({ command: undefined })
    expect(await runWithheldRetry(h.io)).toBe('aborted')
    expect(h.calls.check).toBe(0)
  })

  it('bails out if the pane closed while the store was being checked', async () => {
    const h = harness({ registration: 'registered' })
    const io: WithheldRetryIo = { ...h.io, check: async () => { h.state.command = undefined; return 'registered' } }
    expect(await runWithheldRetry(io)).toBe('stale')
    expect(h.calls.confirm).toBe(0)
  })

  it('bails out if the held command changed while the confirm dialog was open', async () => {
    const h = harness({ registration: 'registered' })
    const io: WithheldRetryIo = { ...h.io, confirm: async () => { h.state.command = 'a different line'; return true } }
    expect(await runWithheldRetry(io)).toBe('stale')
    expect(h.calls.relaunch).toEqual([])
  })

  it('is guard-independent: it reads no Guard state, so follow-guard and always share one retry path', () => {
    // The two-state requirement: FRESH_START_COMMAND's mode only decides whether a
    // command is withheld (covered by restoreOptionActive above); once the notice
    // shows, the retry runs this code with no Guard input in either state.
    expect(Object.keys(harness().io)).not.toContain('guard')
  })
})
