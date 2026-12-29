/** Shared switch for the restore options added in 0.2.60. Each option is a
 * build-time constant in two states: it either follows Guard's master switch,
 * or it is always on. There is deliberately no user setting, settings screen or
 * config file for these — the constant is edited and the build ships it. Unit
 * tests pass the effective boolean to the code under test, so neither the
 * constant nor Guard is read in a test.
 *
 * Each option's own constant lives next to the code it governs; only this type
 * and the helpers are shared, so there is one switch point. */
export type RestoreOptionMode = 'follow-guard' | 'always'

/** Whether an option is in effect, from its mode and whether Guard's master
 * switch is on. `always` does not consult Guard; `follow-guard` mirrors it. */
export function restoreOptionActive(mode: RestoreOptionMode, guardOn: boolean): boolean {
  return mode === 'always' || guardOn
}

/** Guard's state as a `follow-guard` gate sees it, from three facts Guard
 * reports: whether its status has settled at least once, whether a Guard is
 * present on this backend, and whether its master switch is on.
 *
 * - `on`: Guard is present and its master switch is on — protect.
 * - `off`: Guard has settled and is either absent on this backend or present
 *   and positively off — behave as before (do not protect). These are the only
 *   states a `follow-guard` protection stays inactive for.
 * - `pending`: Guard's status has not settled yet, so its state is not known.
 *   The caller must not decide on this: it waits for the status, and only if it
 *   never arrives falls back (fail safe) to protecting. `pending` is NOT `off`,
 *   so a restore racing ahead of the first status never silently stops
 *   protecting. */
export type GuardGateState = 'on' | 'off' | 'pending'

export function guardGateState(settled: boolean, present: boolean, enabled: boolean): GuardGateState {
  if (!settled) return 'pending'
  if (!present) return 'off'
  return enabled ? 'on' : 'off'
}

/** Resolve a `follow-guard` gate to on/off, waiting out a `pending` status up to
 * `timeoutMs`. Dependencies are injected so this is pure and testable: `read`
 * returns the current (settled, present, enabled) triple, `waitForSettle`
 * resolves once Guard settles or the timeout elapses, and `onTimeout` records
 * the one case that differs from before — a status that never arrived, where
 * the gate fails safe to `on`. A resume never reaches here (the caller skips
 * it), so the wait only ever delays a fresh start during the brief startup
 * window before Guard answers; once settled the first read returns immediately. */
export async function resolveGuardGate(
  read: () => { settled: boolean; present: boolean; enabled: boolean },
  waitForSettle: (timeoutMs: number) => Promise<void>,
  timeoutMs: number,
  onTimeout: () => void,
): Promise<'on' | 'off'> {
  const current = (): GuardGateState => {
    const s = read()
    return guardGateState(s.settled, s.present, s.enabled)
  }
  let state = current()
  if (state === 'pending') {
    await waitForSettle(timeoutMs)
    state = current()
    if (state === 'pending') {
      onTimeout()
      return 'on'
    }
  }
  return state
}

/** On a fresh start — a restore that is NOT resuming a prior session — the pane
 * record's stored command is the user's own custom launch line, not a line
 * Navide composed. When the fresh-start option is active that stored command is
 * not auto-run: the launch rebuilds the standard command from the current
 * settings instead, and the custom line is offered for the user to run by hand.
 * Returns true when the stored command must be withheld. A resume is never
 * affected — it carries its own rebuilt resume command. */
export function withholdStoredCommandOnFreshStart(isResume: boolean, optionActive: boolean): boolean {
  return !isResume && optionActive
}

/** Render a withheld command for DISPLAY only — never to run. The stored line
 * may carry characters that are invisible or that reorder what the eye reads
 * (bidi overrides, zero-width joiners — the Trojan-Source / pastejacking
 * vectors), so every Unicode control (Cc, incl. tabs and escapes), format (Cf,
 * incl. bidi and zero-width) and line/paragraph separator (Zl/Zp) character is
 * turned into a visible `\xHH` / `\u{…}` escape. Only the newline (U+000A) is
 * kept, so a multiline command keeps its shape under `white-space: pre-wrap`.
 * The result is NOT clipped — it is shown in a scrollable box, so nothing is
 * silently hidden. The copy affordance copies the original command, not this
 * rendering, and warns when the original carries any such character
 * (see commandHasHiddenCharacters). */
export function formatWithheldCommandForDisplay(command: string): string {
  return command.replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu, (ch) => {
    if (ch === '\n') return ch
    const code = ch.codePointAt(0) ?? 0
    return code <= 0xff ? '\\x' + code.toString(16).padStart(2, '0') : '\\u{' + code.toString(16) + '}'
  })
}

/** Whether a command carries any control, format or line/paragraph separator
 * character — newline included — that would be invisible, reorder the display,
 * or auto-execute if the original were pasted into a terminal. The copy
 * affordance warns the user when this is true. */
export function commandHasHiddenCharacters(command: string): boolean {
  return /[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/u.test(command)
}

/** Whether THIS machine is the one that recorded a pane's stored launch command.
 * The record store is keyed per record so a command that travelled in with a
 * folder (never recorded here) is told apart from one this machine set up.
 *  - `registered`: this machine recorded the command here — run it as before.
 *  - `unregistered`: no record here matches — it came in with the folder, or a
 *    copy of the folder no longer matches — withhold and show it instead.
 *  - `unknown`: the store could not answer (its migration is not finished, the
 *    backend was unreachable or timed out, or the reply left this pane out) —
 *    withhold and show, failing safe. */
export type StoredCommandRegistration = 'registered' | 'unregistered' | 'unknown'

/** Final decision for a pane's stored custom launch command on a fresh start,
 * layering the record store's answer on top of the Guard/fresh-start gate.
 *
 * `gateWithholds` is the gate's own verdict (resume never withholds; a Guard-off
 * fresh start never withholds; a pane with no stored command never withholds).
 * Only when the gate would withhold is the store consulted, and a command this
 * machine recorded here is still run — the store only ever RELAXES the gate for
 * a known command, never withholds one the gate would have run. */
export function withholdStoredCommandWithRegistry(
  gateWithholds: boolean,
  registration: StoredCommandRegistration,
): boolean {
  if (!gateWithholds) return false
  return registration !== 'registered'
}

/** Whether a pane's stored custom launch command is one THIS machine recorded
 * here, so the launch may mark it as recorded-here when it persists the record.
 * True ONLY when the gate engaged (so the store was actually consulted) AND the
 * store positively confirmed the command is registered here. A resume, a
 * Guard-off start, a command the gate would withhold (unregistered or unknown),
 * or a command never looked up is never reported as recorded-here — the launch
 * then leaves the record's standing to the backend's own source lookup. This is
 * the positive counterpart of withholdStoredCommandWithRegistry: a command is
 * reported recorded-here exactly when it is NOT withheld for a gated fresh
 * start. */
export function storedCommandIsTrusted(
  gateWithholds: boolean,
  registration: StoredCommandRegistration,
): boolean {
  return gateWithholds && registration === 'registered'
}

/** What a withheld-command retry did, so the caller and tests can tell the three
 * outcomes apart. */
export type WithheldRetryResult =
  | 'aborted' // no command held, or a retry already running
  | 'stale' // the pane closed, was dismissed, or re-held a different command mid-flight
  | 'kept' // store still unreachable (`unknown`) — the retry stays
  | 'dropped' // store says `unregistered` — a definite no; the retry is removed
  | 'cancelled' // the store confirmed it, but the user declined the reopen prompt
  | 'relaunched' // reopened on the stored command
  | 'reopen-failed' // the reopen did not happen (locked / not realized / spawn failed)

/** Side effects the withheld-command retry needs, injected so the whole flow
 * runs under test with fakes instead of a mounted component. `heldCommand` is
 * re-read after every await (it returns undefined once the pane is gone or the
 * notice dismissed), so a pane that closes or changes mid-flight aborts without
 * being touched. `clean` strips the stored line for EXECUTION the way the batch
 * restore does; `relaunch(exec, record)` reopens the pane on `exec` while
 * REGISTERING the raw `record`, and returns whether a pane actually reopened. */
export interface WithheldRetryIo {
  heldCommand: () => string | undefined
  isRetrying: () => boolean
  setRetrying: (value: boolean) => void
  setRetryable: (value: boolean) => void
  check: () => Promise<StoredCommandRegistration>
  confirm: () => Promise<boolean>
  clean: (command: string) => string
  relaunch: (execCommand: string, recordCommand: string) => Promise<boolean>
}

/** The withheld-command retry. The pane is already open on the standard command;
 * the notice offered a retry because the record-store lookup came back `unknown`.
 * Re-check the store against the command still held: `unregistered` is a definite
 * no (drop the retry, keep copy/dismiss); `unknown` keeps the retry; only
 * `registered` reopens — and because reopening ENDS the running pane, it asks once
 * first. On reopen the stored line runs CLEANED (a dead opencode `--auto` / stale
 * `--session-id` stripped, matching the batch restore) while the RAW line is the
 * record command, so the record follows the pane instead of being cleared, and a
 * later check — which normalises both sides — still matches. The held command is
 * never cleared here: a success replaces the pane (new id, no notice); a cancel or
 * a failed reopen leaves the notice so the user can try again. Guard state is not
 * read — the retry behaves the same whether the gate follows Guard or is always
 * on. */
export async function runWithheldRetry(io: WithheldRetryIo): Promise<WithheldRetryResult> {
  const command = io.heldCommand()
  if (!command || io.isRetrying()) return 'aborted'
  io.setRetrying(true)
  try {
    const registration = await io.check()
    // The pane may have closed, been dismissed, or re-held a different command.
    if (io.heldCommand() !== command) return 'stale'
    if (registration !== 'registered') {
      io.setRetryable(registration === 'unknown')
      return registration === 'unknown' ? 'kept' : 'dropped'
    }
    if (!(await io.confirm())) return 'cancelled'
    if (io.heldCommand() !== command) return 'stale'
    if (await io.relaunch(io.clean(command), command)) return 'relaunched'
    // Nothing reopened: keep the notice and its retry for another attempt.
    if (io.heldCommand() === command) io.setRetryable(true)
    return 'reopen-failed'
  } finally {
    io.setRetrying(false)
  }
}
