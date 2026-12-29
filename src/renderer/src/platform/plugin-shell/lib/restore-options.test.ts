import { describe, expect, it } from 'vitest'
import { commandHasHiddenCharacters, formatWithheldCommandForDisplay, guardGateState, resolveGuardGate, restoreOptionActive, storedCommandIsTrusted, withholdStoredCommandOnFreshStart, withholdStoredCommandWithRegistry } from './restore-options'
import type { StoredCommandRegistration } from './restore-options'
import { createStoredCommandLookup } from './stored-command-lookup'

describe('restoreOptionActive', () => {
  it('is on whenever Guard is on, when the option follows Guard', () => {
    expect(restoreOptionActive('follow-guard', true)).toBe(true)
  })

  it('is off when the option follows Guard and Guard is off', () => {
    expect(restoreOptionActive('follow-guard', false)).toBe(false)
  })

  it('is on regardless of Guard when the option is always', () => {
    expect(restoreOptionActive('always', true)).toBe(true)
    expect(restoreOptionActive('always', false)).toBe(true)
  })
})

describe('withholdStoredCommandOnFreshStart', () => {
  it('withholds the stored command on a fresh start when the option is active', () => {
    expect(withholdStoredCommandOnFreshStart(false, true)).toBe(true)
  })

  it('keeps the stored command on a fresh start when the option is off', () => {
    expect(withholdStoredCommandOnFreshStart(false, false)).toBe(false)
  })

  it('never affects a resume, in either state', () => {
    expect(withholdStoredCommandOnFreshStart(true, true)).toBe(false)
    expect(withholdStoredCommandOnFreshStart(true, false)).toBe(false)
  })
})

describe('guardGateState', () => {
  it('is on when Guard is present and its master switch is on', () => {
    expect(guardGateState(true, true, true)).toBe('on')
  })

  it('is off when Guard has settled and is present but positively disabled', () => {
    expect(guardGateState(true, true, false)).toBe('off')
  })

  it('is off when Guard has settled and this backend has no Guard', () => {
    // present=false → absent; enabled's default is ignored.
    expect(guardGateState(true, false, true)).toBe('off')
    expect(guardGateState(true, false, false)).toBe('off')
  })

  it('is pending while the status has not settled, regardless of the other refs', () => {
    expect(guardGateState(false, true, true)).toBe('pending')
    expect(guardGateState(false, false, false)).toBe('pending')
  })
})

describe('resolveGuardGate', () => {
  const never = async () => { /* settle never arrives within the wait */ }

  it('returns on immediately when already on, without waiting', async () => {
    let waited = false
    const r = await resolveGuardGate(
      () => ({ settled: true, present: true, enabled: true }),
      async () => { waited = true },
      3000,
      () => { throw new Error('must not time out') },
    )
    expect(r).toBe('on')
    expect(waited).toBe(false)
  })

  it('returns off immediately when already off, without waiting', async () => {
    let waited = false
    const r = await resolveGuardGate(
      () => ({ settled: true, present: true, enabled: false }),
      async () => { waited = true },
      3000,
      () => { throw new Error('must not time out') },
    )
    expect(r).toBe('off')
    expect(waited).toBe(false)
  })

  it('waits out a pending status and matches it once it settles', async () => {
    // The status is pending on the first read and settles to off during the wait.
    const state = { settled: false, present: true, enabled: false }
    const r = await resolveGuardGate(
      () => state,
      async () => { state.settled = true },
      3000,
      () => { throw new Error('must not time out when the status arrives') },
    )
    expect(r).toBe('off')
  })

  it('fails safe to on and records once when the status never settles', async () => {
    let recorded = 0
    const r = await resolveGuardGate(
      () => ({ settled: false, present: true, enabled: true }),
      never,
      3000,
      () => { recorded += 1 },
    )
    expect(r).toBe('on')
    expect(recorded).toBe(1)
  })
})

describe('formatWithheldCommandForDisplay', () => {
  it('keeps a plain command unchanged', () => {
    expect(formatWithheldCommandForDisplay('claude --resume abc')).toBe('claude --resume abc')
  })

  it('keeps newlines so a multiline command keeps its shape', () => {
    expect(formatWithheldCommandForDisplay('a\nb\nc')).toBe('a\nb\nc')
  })

  it('escapes every other control character to a visible \\xHH, including CR and tab', () => {
    expect(formatWithheldCommandForDisplay('a\x1bb\tc\rd\x00e')).toBe('a\\x1bb\\x09c\\x0dd\\x00e')
  })

  it('escapes bidi overrides and zero-width format characters (Trojan Source vectors)', () => {
    // U+202E RIGHT-TO-LEFT OVERRIDE, U+200B ZERO WIDTH SPACE, U+FEFF BOM
    expect(formatWithheldCommandForDisplay('a‮b​c﻿d')).toBe('a\\u{202e}b\\u{200b}c\\u{feff}d')
  })

  it('escapes line and paragraph separators but keeps the newline', () => {
    expect(formatWithheldCommandForDisplay('a b c\nd')).toBe('a\\u{2028}b\\u{2029}c\nd')
  })

  it('does not clip — the full (escaped) command is returned for a scrollable view', () => {
    const long = 'x'.repeat(50000)
    expect(formatWithheldCommandForDisplay(long)).toBe(long)
  })
})

describe('commandHasHiddenCharacters', () => {
  it('is false for a plain command', () => {
    expect(commandHasHiddenCharacters('claude --resume abc')).toBe(false)
  })

  it('is true for a newline (pastejacking auto-run vector)', () => {
    expect(commandHasHiddenCharacters('echo a\nrm -rf /')).toBe(true)
  })

  it('is true for control, bidi and zero-width characters', () => {
    expect(commandHasHiddenCharacters('a\x1bb')).toBe(true)
    expect(commandHasHiddenCharacters('a‮b')).toBe(true)
    expect(commandHasHiddenCharacters('a​b')).toBe(true)
  })
})

describe('withholdStoredCommandWithRegistry', () => {
  it('never withholds when the gate would not (resume / Guard-off / no command)', () => {
    expect(withholdStoredCommandWithRegistry(false, 'registered')).toBe(false)
    expect(withholdStoredCommandWithRegistry(false, 'unregistered')).toBe(false)
    expect(withholdStoredCommandWithRegistry(false, 'unknown')).toBe(false)
  })

  it('runs a command this machine recorded even when the gate would withhold', () => {
    expect(withholdStoredCommandWithRegistry(true, 'registered')).toBe(false)
  })

  it('withholds a command that is not recorded here', () => {
    expect(withholdStoredCommandWithRegistry(true, 'unregistered')).toBe(true)
  })

  it('withholds (fails safe) when the store could not answer', () => {
    expect(withholdStoredCommandWithRegistry(true, 'unknown')).toBe(true)
  })
})

describe('storedCommandIsTrusted', () => {
  it('is the positive counterpart: true exactly when a gated fresh start confirms the command is registered here', () => {
    expect(storedCommandIsTrusted(true, 'registered')).toBe(true)
  })

  it('is false for a command the gate would withhold (not recorded here, or the store could not answer)', () => {
    expect(storedCommandIsTrusted(true, 'unregistered')).toBe(false)
    expect(storedCommandIsTrusted(true, 'unknown')).toBe(false)
  })

  it('is false whenever the gate did not engage, so the store was never consulted (resume / Guard-off / no command)', () => {
    expect(storedCommandIsTrusted(false, 'registered')).toBe(false)
    expect(storedCommandIsTrusted(false, 'unregistered')).toBe(false)
    expect(storedCommandIsTrusted(false, 'unknown')).toBe(false)
  })
})

describe('reopening a withheld pane re-checks the store (judgment layer, fake registry)', () => {
  // Drives the real resolver + withhold decision with a fake record store whose
  // answer changes between restores, so a close + reopen is run for real at the
  // judgment layer (no mocked pure code): the reopen re-checks and the verdict
  // follows the fresh answer. The "a process actually relaunches" half is left to
  // the integrated build's web-mode run — here the store is faked.
  function fakeStore() {
    const state = { reachable: false, registered: false }
    const lookup = createStoredCommandLookup({
      query: async (_workspace, items) => state.reachable
        ? { status: 'ok', known: Object.fromEntries(items.map((i) => [i.paneId, state.registered])) }
        : { status: 'unavailable' },
      sleep: (ms) => new Promise((done) => setTimeout(done, ms)),
      timeoutMs: 40, intervalMs: 5, gatherMs: 0, chunkSize: 25, probeMs: 5,
    })
    // One restore evaluation: ask the store within a short limit, then let the
    // gate (Guard on) and the store give the final withhold/run decision.
    const evaluateRestore = async () => {
      const registration = await lookup.resolve('/work', { paneId: 'p', command: 'run' })
      return {
        registration,
        withheld: withholdStoredCommandWithRegistry(true, registration),
        trusted: storedCommandIsTrusted(true, registration),
      }
    }
    return { state, evaluateRestore }
  }

  it('withholds while the store is unreachable, then RUNS the command once a reopen finds it registered', async () => {
    const store = fakeStore()
    // The busy machine's restore: store down → unknown → withheld.
    expect(await store.evaluateRestore()).toEqual({ registration: 'unknown', withheld: true, trusted: false })
    // No longer busy; the user closes and reopens. The reopen re-checks the now
    // reachable store, which recorded this command → it runs and is trusted.
    store.state.reachable = true
    store.state.registered = true
    expect(await store.evaluateRestore()).toEqual({ registration: 'registered', withheld: false, trusted: true })
  })

  it('still withholds on reopen when the store answers unregistered (a foreign command)', async () => {
    const store = fakeStore()
    store.state.reachable = true
    store.state.registered = false
    expect(await store.evaluateRestore()).toEqual({ registration: 'unregistered', withheld: true, trusted: false })
  })

  it('keeps withholding on reopen while the store is still unreachable', async () => {
    const store = fakeStore()
    expect((await store.evaluateRestore()).registration).toBe('unknown')
    expect((await store.evaluateRestore()).withheld).toBe(true)
  })
})
