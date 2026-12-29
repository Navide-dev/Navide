// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { runWithConcurrency } from '../../lib/resumeBehavior'

// Mounting App starts backend/terminal lifecycles, so — like the other
// App.*.test.ts files — this asserts against the source text.
//
// On a fresh start (a restore that opens a new conversation rather than
// resuming), the command stored in the pane record is NOT auto-run unless THIS
// machine recorded it here (the record-store check). This matters for a folder
// shipped with its own pane-record DB (started pane, kind "terminal", an
// arbitrary command, no session id): no session id → not a resume → it travels
// the fresh-start path, and with Guard on its stored command is withheld. The
// withhold logic and the record-store resolver are unit-tested in
// restore-options.test.ts; here we guard that the one restore chokepoint
// (spawnRestoredPane, which both restore sites funnel through) routes through
// them, withholds only the launch, keeps the original line in the record, and
// shows it on the pane.

const appSource = readFileSync(
  resolve(process.cwd(), 'src/renderer/src/App.vue'),
  'utf8'
)

function sliceFrom(anchor: string, len = 2000): string {
  const start = appSource.indexOf(anchor)
  expect(start).toBeGreaterThan(-1)
  return appSource.slice(start, start + len)
}

function helperBody(): string {
  const start = appSource.indexOf('async function freshStartWithholdsStoredCommand(')
  expect(start).toBeGreaterThan(-1)
  return appSource.slice(start, appSource.indexOf('\n}', start))
}

describe('fresh start withholds the pane record command', () => {
  it('decides through the gate at exactly one chokepoint', () => {
    const awaits = appSource.match(/await freshStartWithholdsStoredCommand\(/g) ?? []
    expect(awaits.length).toBe(1)
    expect(appSource).toContain('const commandDecision = opts.fallbackCommand')
    expect(appSource).toContain('const withheld = commandDecision.withheld')
  })

  it('looks the command up only for a stored custom command, sending the raw stored line', () => {
    expect(appSource).toContain(
      '() => checkStoredCommandRegistration(opts.workspacePath, saved.pane_id, saved.command ?? \'\')'
    )
  })

  it('withholds only the LAUNCH — the standard command is spawned instead', () => {
    expect(appSource).toContain("commandOverride: withheld ? '' : opts.commandOverride,")
  })

  it('keeps the original line in the record so it survives to the next restore', () => {
    expect(appSource).toContain("command: withheld ? (saved.command ?? '') : opts.fallbackCommand,")
  })

  it('persists whether this machine recorded the command, so re-recording never launders it', () => {
    expect(appSource).toContain('command_trusted: commandDecision.trusted,')
  })

  it('shows the withheld command on the pane for review', () => {
    const uses = appSource.match(/\.restoreWithheldCommand = saved\.command/g) ?? []
    expect(uses.length).toBe(1)
  })

  it('the fresh-start option is a build-time constant that follows Guard', () => {
    expect(appSource).toContain("const FRESH_START_COMMAND: RestoreOptionMode = 'follow-guard'")
  })

  it('the gate reads the three Guard facts, waits out an unsettled status, then layers the record store', () => {
    const body = helperBody()
    // A resume never pays the wait nor withholds, and is never recorded-here.
    expect(body).toContain("if (isResume) return { withheld: false, trusted: false, registration: 'registered' }")
    // Decided through the shared, fail-safe resolver, not a bare available flag.
    expect(body).toContain('resolveGuardGate(')
    expect(body).toContain('settled: guardStore.settled.value')
    expect(body).toContain('present: guardStore.available.value')
    expect(body).toContain('enabled: guardStore.enabled.value')
    expect(body).toContain('guardStore.whenSettled(')
    expect(body).toContain('GUARD_SETTLE_TIMEOUT_MS')
    expect(body).toContain('withholdStoredCommandOnFreshStart(isResume, restoreOptionActive(FRESH_START_COMMAND, gate === \'on\'))')
    // The record store only ever RELAXES the gate, and is skipped when the gate
    // would not withhold or the caller passes no lookup.
    expect(body).toContain('if (!gateWithholds || !checkRegistration)')
    expect(body).toContain(
      "return { withheld: gateWithholds, trusted: false, registration: checkRegistration ? 'registered' : 'unknown' }"
    )
    expect(body).toContain('withholdStoredCommandWithRegistry(gateWithholds, registration)')
    // Recorded-here is the positive counterpart, decided from the same lookup.
    expect(body).toContain('storedCommandIsTrusted(gateWithholds, registration)')
  })
})

describe('a restore shares one record-store lookup', () => {
  const slice = (from: string, to: string): string => {
    const start = appSource.indexOf(from)
    expect(start).toBeGreaterThan(-1)
    const end = appSource.indexOf(to, start)
    expect(end).toBeGreaterThan(start)
    return appSource.slice(start, end)
  }

  it('sends the check from one place, with the shared limit as its timeout', () => {
    expect(appSource.match(/'pane_commands\.check'/g)?.length).toBe(1)
    const body = slice('const storedCommandLookup = createStoredCommandLookup({', '\n})')
    expect(body).toContain('items: items.map(({ paneId, command }) => ({ pane_id: paneId, command }))')
    expect(body).toContain('timeoutMs: REGISTRY_CHECK_TIMEOUT_MS,')
    expect(body).toContain("return resp.ok ? resp.payload : { error: resp.error?.code ?? '' }")
  })

  it('shares one limit across each restore that starts all its panes at once', () => {
    expect(appSource).toContain('const commandWave = isDetachedWindow ? beginEagerCommandWave(resp) : null')
    expect(appSource).toContain('await restoreWorkspacePanes(resp, path, groupId).finally(() => commandWave.end())')
  })

  it('shares one limit across a cold restore and its background retries', () => {
    const body = slice('async function advanceRestoreSession(', '\n}\n')
    const begin = body.indexOf('storedCommandLookup.beginWave([...ids, ...overflow])')
    expect(begin).toBeGreaterThan(-1)
    expect(begin).toBeLessThan(body.indexOf('runWithConcurrency('))
    expect(body.lastIndexOf('commandWave.end()')).toBeGreaterThan(body.indexOf('resumeLeftBehindInBackground('))
  })

  it('gives every pane of a cold restore its turn when one throws, then throws that error on', async () => {
    const helper = slice('  const thrown: unknown[] = []', '  // Queued until the batch is done')
      .replace('const thrown: unknown[]', 'const thrown')
      .replace('(paneId: string): Promise<void>', '(paneId)')
    const turns: string[] = []
    const realize = async (id: string): Promise<string> => {
      turns.push(id)
      if (id === 'b') throw new Error('boom')
      return `new-${id}`
    }
    const newIdOf = new Map<string, string>()
    // eslint-disable-next-line no-new-func
    const { realizeAndNote, thrown } = new Function('realizeRestoredPaneSettled', 'newIdOf', 'trigger', 'decision',
      `${helper}\nreturn { realizeAndNote, thrown }`)(realize, newIdOf, 'cold', 'fresh') as {
      realizeAndNote: (id: string) => Promise<void>
      thrown: Error[]
    }
    await runWithConcurrency(['a', 'b', 'c', 'd'], 1, realizeAndNote)
    expect(turns).toEqual(['a', 'b', 'c', 'd'])
    expect([...newIdOf.keys()]).toEqual(['a', 'c', 'd'])
    expect(thrown.map((e) => e.message)).toEqual(['boom'])
    expect(slice('async function advanceRestoreSession(', '\n}\n')).toContain('if (thrown.length > 0) throw thrown[0]\n    batchDone = true')
  })
})

describe('every restore funnels through the one chokepoint', () => {
  it('spawnRestoredPane is awaited at exactly two restore callers', () => {
    const calls = appSource.match(/await spawnRestoredPane\(/g) ?? []
    expect(calls.length).toBe(2)
  })
})

describe('A3: a restore abandoned during the record-store wait does not spawn', () => {
  it('re-checks the pane and project AFTER the await and BEFORE spawnPane', () => {
    const body = sliceFrom('async function spawnRestoredPane(', 2000)
    const guard = body.indexOf(
      'if (!isLocalWorkspace(opts.workspacePath) || (opts.stillWanted && !opts.stillWanted())) return null'
    )
    const spawn = body.indexOf('const paneId = await spawnPane(')
    expect(guard).toBeGreaterThan(-1)
    expect(spawn).toBeGreaterThan(guard)
  })

  it('the cold realize path ties stillWanted to its own placeholder', () => {
    // deferredPaneStillCurrent returns null once the user closes the pane or the
    // project, so a placeholder closed mid-wait is not respawned.
    expect(appSource).toContain('stillWanted: () => !!deferredPaneStillCurrent(paneId, deferred),')
  })
})

describe('B3: the resume id-format check follows Guard at every call site', () => {
  it('the App installs a non-waiting Guard read as the buildResumeCommand default', () => {
    expect(appSource).toContain('setResumeIdFormatDefault(resumeIdFormatEnforced)')
  })

  it('the read follows RESUME_ID_FORMAT and fails safe to on while Guard is unsettled', () => {
    const body = sliceFrom('function resumeIdFormatEnforced(', 600)
    expect(body).toContain('guardGateState(')
    // 'on' or 'pending' => enforce; only a settled-off relaxes to the baseline.
    expect(body).toContain("restoreOptionActive(RESUME_ID_FORMAT, state !== 'off')")
  })
})

describe('rebuildPaneViaResume never touches an unrealized pane', () => {
  it('returns early for a pane that is not realized, before any resume work', () => {
    const body = sliceFrom('async function rebuildPaneViaResume(', 6000)
    expect(body).toContain("if (!pane?.realized) return 'missing-pane'")
    const awaitIdx = body.indexOf('await')
    if (awaitIdx >= 0) expect(body.indexOf("if (!pane?.realized)")).toBeLessThan(awaitIdx)
  })
})

describe('B1: a withheld command whose check was unreachable can be retried', () => {
  // The flow itself — re-check, ask once, reopen / keep / drop, never clear the
  // command, keep the notice on a failed reopen — is unit-tested with fakes in
  // restore-options.test.ts (runWithheldRetry). Here we guard only that App wires
  // that flow to the live pane and to the right side effects.
  const retry = (): string => sliceFrom('async function retryWithheldCommand(', 1600)

  it('delegates the flow to the unit-tested runWithheldRetry', () => {
    expect(retry()).toContain('await runWithheldRetry({')
  })

  it('re-checks against the pane CURRENT id and the command still held', () => {
    expect(retry()).toContain(
      "check: () => checkStoredCommandRegistration(pane()?.workspacePath ?? '', paneId, held() ?? '')"
    )
  })

  it('asks once before the reopen, through the localized confirm and its own string', () => {
    expect(retry()).toContain(
      "confirm: () => localizedConfirm(i18n.global.t('pane.restoreWithheld.retry-confirm'))"
    )
  })

  it('runs the stored line CLEANED with the same two strip helpers as the batch restore', () => {
    expect(retry()).toContain(
      "clean: (command) => stripPinnedSessionId(stripDeadOpencodeAutoFlag(pane()?.agentKey ?? '', command))"
    )
    // the batch restore's fresh-start cleanup uses the same two helpers.
    expect(appSource).toContain('stripDeadOpencodeAutoFlag(saved.agent, saved.command)')
    expect(appSource).toContain('stripPinnedSessionId(savedFallbackCommand)')
  })

  it('reopens on the cleaned command while registering the RAW stored line', () => {
    expect(retry()).toContain(
      'relaunch: (execCommand, recordCommand) => rebuildPaneClean(paneId, execCommand, recordCommand, { byUser: true })'
    )
  })

  it('rebuildPaneClean takes an exec override and a record command, and reports whether it reopened', () => {
    expect(appSource).toContain(
      "async function rebuildPaneClean(paneId: string, commandOverride = '', recordCommand = '', by?: { byUser?: boolean; openedByHand?: boolean; reopenReason?: string }): Promise<boolean>"
    )
  })

  it('the rebuild registers the raw record command and trust so the record is not cleared', () => {
    const body = sliceFrom('async function rebuildPaneClean(', 9000).split('\n}\n')[0]
    expect(body).toContain('...(recordCommand ? { command: recordCommand, command_trusted: true } : {}),')
    // and it signals success/failure so the retry keeps its notice on a failed reopen.
    expect(body).toContain('return true')
    expect(body).toContain('return false')
  })
})
