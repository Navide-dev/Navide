// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import ts from 'typescript'
import { describe, expect, it, vi } from 'vitest'
import { useAgentMessaging, _resetMessagingForTest } from '../../composables/useAgentMessaging'
import { spawnOrHandBack } from '../../lib/paneRevival'
import { rolelessPaneAwaitsKickoff } from '../../lib/spawnKickoff'

// Reads the source like the other App.*.test.ts files: mounting App starts
// its backend and terminal lifecycles. The handoff itself is tested in
// backend/tests/test_cli_handoff.py and test_pane_cli_switch.py.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function block(start: string, end: string): string {
  const at = appSource.indexOf(start)
  expect(at, start).toBeGreaterThan(-1)
  return appSource.slice(at, appSource.indexOf(end, at))
}

const action = block("registerCommand('ui.pane.setCli'", '\n})\n')
const switcher = block('async function switchPaneCli(', '\n}\n')

describe('ui.pane.setCli: the gate', () => {
  it('refuses what cannot switch before anything is stopped', () => {
    for (const code of ['unknown-cli', 'pane-not-open', 'login-pane-input-refused', 'not-agent-pane',
      'remote-unsupported', 'pane-busy']) {
      expect(action).toContain(`refuse('${code}'`)
    }
    expect(action.indexOf("refuse('pane-busy'")).toBeLessThan(action.indexOf('switchPaneCli('))
  })

  it('refuses while a message is going into the pane, so it is not lost with the old CLI', () => {
    expect(action).toContain("messaging.isDelivering(pane.id) ? 'delivering'")
  })

  it('holds queued messages for the whole switch', () => {
    expect(action).toContain('modelSwitchingPanes.add(pane.id)')
    expect(action).toContain('modelSwitchingPanes.delete(pane.id)')
  })

  it('answers with the replacement pane id, or the failure and whether the old CLI came back', () => {
    expect(action).toContain('onReplaced: (id) => { paneId = id }')
    expect(action).toContain('return { ok: true, paneId, ...(kickoffStatus ? { kickoffStatus } : {}) }')
    expect(action).toContain('{ restored: result.restored }')
  })
})

describe('switchPaneCli: the same pane on another CLI', () => {
  it('types the handoff into a roleless manual pane itself, once (2026-12-09 VM #17)', () => {
    // Nothing else sends a roleless manual pane its kickoff: role injection
    // stops before the kickoff step unless the pane is a pipeline slot.
    expect(rolelessPaneAwaitsKickoff({ origin: 'manual', kickoffStatus: 'pending' })).toBe(false)
    expect(rolelessPaneAwaitsKickoff({ origin: 'pipeline', kickoffStatus: 'pending' })).toBe(true)
    // 0.2.60: a pane switched to a CLI that runs as an ACP pane gets its handoff typed too (queueAcpHandoff).
    const gate = switcher.indexOf("(!snap.roleKey || !!opts.acp) && snap.origin !== 'pipeline'")
    const send = switcher.indexOf('followSwitchHandoff(switchedId, cameFrom, startedAt)')
    expect(gate, 'roleless manual gate').toBeGreaterThan(-1)
    expect(send, 'kickoff typed in').toBeGreaterThan(gate)
    // Only once: a pane with a role (or a pipeline slot) gets it from role
    // injection, so the gate leaves those out; the old CLI coming back gets none.
    expect(switcher.match(/followSwitchHandoff\(/g)).toHaveLength(1)
    expect(switcher).toContain('!restored && typesHandoff && replacement ? followSwitchHandoff(')
    // Ahead of the queue it is handed.
    expect(send).toBeLessThan(switcher.indexOf('messaging.handOverQueue(queueHold, switchedId)'))
  })

  it('reports whether the handoff went in', () => {
    expect(switcher).toContain('opts.onKickoff?.(')
    expect(action).toContain('kickoffStatus')
  })

  it('keeps the slot, the name and the old id, and parks the queue across the kill', () => {
    expect(switcher).toContain('replacePaneId: paneId')
    expect(switcher).toContain('formerPaneIds: [paneId, ')
    expect(switcher).toContain('customName: snap.customName')
    expect(switcher).toContain('messaging.handOverQueue(queueHold, switchedId)')
    expect(switcher).toMatch(/await messaging\.parkWhileEnding\(paneId, queueHold, async \(\) => \{\s+await onKill\(/)
  })

  it('starts the new CLI fresh with the handoff, on its own default model', () => {
    const fresh = switcher.slice(switcher.indexOf('agentKey: opts.agentKey'), switcher.indexOf('let restored'))
    // Without `resume` (going back to the CLI the pane came from) there is no command.
    expect(switcher).toContain("const newCmd = opts.resume ? resumeCommand(opts.resume) : ''")
    expect(fresh).toContain('isResume: !!newCmd')
    expect(fresh).toContain('kickoffPrompt: typesHandoff ? undefined : opts.kickoff')
    expect(fresh).toContain("model: opts.resume?.model ?? ''")
    expect(fresh).toContain("effort: opts.resume?.effort ?? ''")
    expect(fresh).toContain('resumeSessionId: newCmd ? opts.resume?.sessionId : undefined')
  })

  it('resumes the old CLI when the new one does not start', () => {
    const back = switcher.slice(switcher.indexOf('let restored = false'), switcher.indexOf('restored = !!newId'))
    expect(back).toContain('messaging.handOverQueue(paneId, queueHold)')
    expect(back).toContain('agentKey: snap.agentKey')
    expect(back).toContain('const resumeCmd = resumeCommand(cameFrom)')
    expect(back).toContain('resumeSessionId: resumeCmd ? sessionId : undefined')
  })

  it('goes on with a switch still open wherever a pane comes back under a new id', () => {
    expect(block('function rekeyLineage(', '\n}\n')).toContain('  resumeOpenSwitch(oldId, newId)\n')
    // Settled before the pane is stopped, so that the pane put in its place does not go on with it.
    expect(switcher.indexOf('openSwitches.delete(paneId)')).toBeLessThan(switcher.indexOf('await onKill('))
    // A folder refused is no failure of the queue while the pane goes back.
    expect(appSource).toContain('startDeclined: (paneId) => startDeclined(paneId) && !openSwitches.has(paneId),')
  })

  it('sends no session marker of its own to a pane whose handoff is still to come', () => {
    // Codex and Antigravity: both would be typed the moment the folder is allowed.
    const restore = block('async function performRealizeRestoredPane(', '\n}\n')
    const guard = '!openSwitches.has(fresh.id)'
    expect(restore.indexOf(guard)).toBeGreaterThan(-1)
    expect(restore.indexOf(guard)).toBeLessThan(restore.indexOf('void sendSessionMarkerBootstrap(fresh'))
    expect(appSource).toContain("!pane.roleKey && !pane.kickoffPrompt &&\n        !openSwitches.has(pane.id)")
  })

  it('knows of a restore at once that is still going on, until its order is back', () => {
    const restore = block('async function restoreWorkspacePanes(', '\n}\n')
    const [begins, waits, ends] = ['eagerRestoreIds.add(', 'await Promise.all(toRestore.map(', 'eagerRestoreIds.delete('].map((s) => restore.indexOf(s))
    expect(begins).toBeGreaterThan(-1)
    expect(waits).toBeGreaterThan(begins)
    expect(ends).toBeGreaterThan(restore.indexOf('sortByIdOrder(panes.value, restoredPaneIds', waits))
  })

  it('records the switch so schedules follow it', () => {
    expect(switcher).toContain("sendQuiet<ProjectPayload>('manual_pane.spawn'")
    expect(switcher).toContain('succession: !restored')
    expect(switcher).toContain('agent: restored ? snap.agentKey : opts.agentKey')
  })

  it('offers Switch CLI on the pane menu for a running CLI pane, opening the dialog', () => {
    const item = appSource.slice(appSource.indexOf('data-testid="ctx-switch-cli"') - 200, appSource.indexOf('data-testid="ctx-switch-cli"') + 300)
    expect(item).toContain('v-if="ctxCanSwitchCli"')
    expect(item).toContain('cliSwitchPaneId = paneCtxMenu!.paneId')
    // The per-pane check lives in lib/paneCanSwitchCli (tested there); the menu asks it.
    const gate = appSource.slice(appSource.indexOf('const ctxCanSwitchCli'), appSource.indexOf('const ctxCanSwitchCli') + 400)
    expect(gate).toContain('paneCanSwitchCli(pane)')
    expect(appSource).toContain("import { paneCanSwitchCli } from './lib/paneCanSwitchCli'")
    expect(appSource).toMatch(/<PaneCliSwitchDialog\s+v-if="cliSwitchPane"/)
  })

  it('offers it on the pane itself too: the title bar and Formatted chips open the same dialog', () => {
    const at = appSource.indexOf('<TerminalPane\n')
    const pane = appSource.slice(at, appSource.indexOf('/>', appSource.indexOf('@pty-lost=', at)))
    expect(pane).toContain(':switch-cli="paneCanSwitchCli(p) ? () => { cliSwitchPaneId = p.id } : undefined"')
  })

  it('keeps the pane name: its own names are carried and the handoff never titles the pane', () => {
    const start = appSource.indexOf('async function switchPaneCli(')
    const fn = appSource.slice(start, appSource.indexOf('\n}\n', start))
    expect(fn).toContain('customName: snap.customName')
    expect(fn).toContain('autoName: snap.autoName')
    // A pane only called by its CLI's name takes the new CLI's name (not the old one's).
    expect(fn).not.toContain('preferredMessagingName')
    expect(fn).toMatch(/kickoffPrompt: typesHandoff \? undefined : opts\.kickoff,\s+skipKickoffAutoName: true/)
    expect(appSource).toContain('if (opts.kickoffPrompt && !opts.skipKickoffAutoName) {')
  })
})


describe('ui.pane.setCli: an ACP pane switches too (0.2.56 F), nothing else changes', () => {
  // The window's code as it was before ACP panes could switch (27772a586).
  const before = JSON.parse(readFileSync(resolve(process.cwd(),
    'src/renderer/src/components/__tests__/fixtures/setCli-before-acp.json'), 'utf8')) as {
    setCli: string
    switchPaneCli: string
  }
  const handoffChanges = (JSON.parse(readFileSync(resolve(process.cwd(),
    'src/renderer/src/components/__tests__/fixtures/setCli-handoff-changes.json'), 'utf8')) as {
    changes: { why: string; now: string; then: string }[]
  }).changes
  const acpRefusal = "  if (acp.owns(pane.id)) return refuse('acp-unsupported', 'an ACP pane cannot switch its CLI in place')\n"
  const acpNote = '  // An ACP pane switches the same way; its handoff comes from its ACP record (backend acp_handoff).\n'

  it('runs every other pane through the same gates and calls in the same order', () => {
    // The one line that refused an ACP pane became a comment; every other line,
    // and so every call a terminal-backed pane goes through, is as it was.
    expect(before.setCli).toContain(acpRefusal)
    expect(action).toContain(acpNote)
    // 12-25 later added who asked for the switch: two places, taken out here.
    let rest = action.replace(acpNote, '')
    // 0.2.60: going back off a CLI that has not taken the handoff (its own test in
    // App.switchHandoff.behavior.test.ts), a handoff still queued when neither CLI started,
    // and no switch over a sign-in or payment dialog. A question in words no longer refuses one.
    const inWords = ' && !paneAsksInWords(pane.id)'
    expect(rest).toContain(`displayStatus === 'awaiting'${inWords} ? 'awaiting'\n`)
    rest = rest.replace(inWords, '')
    const goBack = rest.slice(rest.indexOf('  if (a.back) {\n'), rest.indexOf('  const hold = '))
    const dialog = "\n      // A sign-in or payment dialog the badge reads as idle: the restart would take it away.\n      "
    expect(rest).toContain(`'delivering'${dialog}: messagingHoldKey(pane.id) ?? (userDialogShown(pane.id) ? 'user-dialog' : null)\n`)
    rest = rest.replace(dialog, ' ').replace(" ?? (userDialogShown(pane.id) ? 'user-dialog' : null)", '')
    const answeredBy = rest.slice(rest.indexOf('  // The backend waits 60 s'), rest.indexOf("  if (!a.paneId) throw"))
    const queued = rest.slice(rest.indexOf('    if (result?.handoffQueued) {\n'), rest.indexOf('    if (result) {\n'))
    // To a CLI that only runs as an ACP pane: back, checked against the open switch; or when the backend says so.
    for (const [now, then] of [
      ['  // A CLI that only runs as an ACP pane: the way back is checked below; else the\n  // backend says `acp`, for a pane that ran it.\n'
        + "  const known = a.acp ? acpOnlyAgentSpec(agentKey, 'acp', acpEnabled.value) : paneAgentSpec(agentKey)\n", ''],
      ['(!a.back && !known)', '!paneAgentSpec(agentKey)'],
      ['; acp?: boolean', ''],
      ['      ...(a.acp ? { acp: true } : {}),\n', ''],
    ]) {
      expect(rest.split(now).length).toBe(2)
      rest = rest.replace(now, then)
    }
    // ... and whether the chat that asked reads the outcome in its answer.
    for (const added of ['; byUser?: boolean', '      byUser: a.byUser,\n', '; back?: boolean', '; chatsTold?: boolean', '      answeredBy,\n', answeredBy, goBack, queued]) {
      expect(rest.split(added).length).toBe(2)
      rest = rest.replace(added, '')
    }
    expect(rest).toBe(before.setCli.replace(acpRefusal, ''))
  })

  it('leaves switchPaneCli exactly as it was', () => {
    // Pane favorites (0.2.58) later added lines that carry the heart over to
    // the new pane, like mute, 12-25 whether the user asked for the switch (an
    // agent's does not open on the API key chosen for new panes), which its
    // record says too, and what comes in while the old CLI ends is kept (0.2.60,
    // queueChanges); every other line is as it was.
    const favoriteLines = [
      '    favorite: isPaneFavorite(paneId),\n',
      '      setPaneFavorite(paneId, false)\n',
      '    setPaneFavorite(paneId, false)\n    if (snap.favorite) setPaneFavorite(newId, true)\n',
      '    if (snap.favorite) persistPaneFavorite(newId, true)\n',
      '    byUser?: boolean\n',
      "    reopenedFrom: opts.byUser ? undefined : '', // no new pane; see SpawnInternal\n",
      "    reopenReason: 'cli-switch',\n",
      '        ...(replacement?.reopenedUnpressed ? { reopened_unpressed: true } : {}),\n',
    ]
    // 0.2.60: a pane whose conversation was copied to another login is moved to the
    // copy first, and one going back to its old CLI keeps the badge.
    const copiedLines = [
      '  if (pane.accountCopiedFrom) await newerLeftBehind(pane)\n',
      '    if (restored && replacement) replacement.sessionDriftNotice = pane.sessionDriftNotice\n',
    ]
    let rest = switcher
    // 0.2.60: the old CLI put back says so, and so gets no API key it did not run on,
    // also when the user asked for the switch (backend: test_entries_to_an_api_key.py).
    for (const line of [
      "        // Put back: never on an API key it did not run on, whoever asked.\n"
        + "        ...(opts.resume ? { reopenedFrom: opts.resume.profileId ?? '', reopenReason: 'cli-switch-back' } : {}),\n",
      "        // They asked for the other CLI, not for this one on the key for new panes.\n"
        + "        reopenedFrom: snap.profileId ?? '',\n        reopenReason: 'cli-switch-back',\n",
    ]) {
      expect(rest.split(line).length).toBe(2)
      rest = rest.replace(line, '')
    }
    // 0.2.60: a chat that reads the outcome in its answer is not told of it by the window as well.
    for (const [now, then] of [['    answeredBy?: number\n', ''], ['cameFrom, true, opts.answeredBy)', 'cameFrom, true)']]) {
      expect(rest.split(now).length).toBe(2)
      rest = rest.replace(now, then)
    }
    // 0.2.60: an ACP pane goes back as one, on its own session (App.switchHandoff.behavior.test.ts).
    const acpBack: [now: string, then: string][] = [
      ['  // Read before the pane is closed: its session is forgotten with it. The id an ACP\n'
        + "  // pane was launched with is no conversation of its CLI's.\n"
        + '  const acpSession = acp.owns(paneId) ? acp.sessionOf(paneId) : undefined\n', ''],
      ["const sessionId = acpSession === undefined ? paneResumeSessionId(pane) : ''\n", 'const sessionId = paneResumeSessionId(pane)\n'],
      [', ...(acpSession === undefined ? {} : { acpSession }),\n', ',\n'],
      ['  const spawnOn = (acpId: string | undefined, spawn: SpawnInternal): Promise<string | null> =>\n'
        + '    acpId === undefined ? spawnPane(spawn) : spawnAcpBack(spawn, acpId)\n', ''],
      ["() => spawnOn(opts.acp ? '' : opts.resume?.acpSession, {\n", '() => spawnPane({\n'],
      ['() => spawnOn(cameFrom.acpSession, {\n', '() => spawnPane({\n'],
      // ... and is switched to that CLI again, with a handoff.
      ['    /** The CLI runs as an ACP pane. */\n    acp?: boolean\n', ''],
      ['  // An ACP pane has no role injection: its handoff goes there with the role prompt (queueAcpHandoff).\n', ''],
      ['(!snap.roleKey || !!opts.acp)', '!snap.roleKey'],
      ['!withdrawAcpHandoff(paneId) || (!!opts.resume?.handoff && handoffMayBeIn(pane))', '!!opts.resume?.handoff && handoffMayBeIn(pane)'],
      ['        ...(opts.acp ? { handedOver: true } : {}),\n', ''],
      ["else if (restored && opts.resume?.handoff && replacement && acp.owns(switchedId)) {\n      // An ACP pane's as it went in the first time: after its role prompt, without the marker.\n      void queueAcpHandoff(() => panes.value.find((p) => p.id === switchedId), opts.resume.handoff)\n    } ", ''],
      ['(cameFrom.acpSession || resumeCommand(cameFrom))', 'resumeCommand(cameFrom)'],
      ['      // An ACP pane has no record (onAcpSpawn): it would come back as a terminal pane.\n'
        + '      if (acp.owns(switchedId)) {\n'
        + "        await sendQuiet<ProjectPayload>('manual_pane.unspawn', { workspace_path: snap.workspacePath, pane_id: switchedId, session_id: '' })\n"
        + '      }\n', ''],
    ]
    for (const [now, then] of acpBack) {
      expect(rest.split(now).length).toBe(2)
      rest = rest.replace(now, () => then)
    }
    // 0.2.60: the handoff and the way back (App.switchHandoff.behavior.test.ts). Taken
    // out first, each once: a change to switchPaneCli that is not listed there fails here.
    for (const { why, now, then } of handoffChanges) {
      expect(rest.split(now).length, why).toBe(2)
      rest = rest.replace(now, () => then)
    }
    for (const line of [...favoriteLines, ...copiedLines]) {
      expect(rest.split(line).length).toBe(2)
      rest = rest.replace(line, '')
    }
    const queueChanges: [now: string, then: string][] = [
      // What was written in the removed pane's Formatted box goes to the Messages panel.
      ['      keepBoxDraft(pane)\n', ''],
      // The queue is parked as the old CLI ends, no longer before.
      ['    paneOrderSwaps.begin(paneId, snap.workspacePath)\n',
        '    messaging.handOverQueue(paneId, queueHold)\n    paneOrderSwaps.begin(paneId, snap.workspacePath)\n'],
      ['    await messaging.parkWhileEnding(paneId, queueHold, async () => {\n'
        + '      await onKill(paneId, { markRemoved: false, force: true, keepInList: true })\n    })\n',
      '    await onKill(paneId, { markRemoved: false, force: true, keepInList: true })\n'],
      // Neither CLI started: the messages of the removed pane fail.
      ["      messaging.unregisterPane(paneId, { key: 'delivery-failed' })\n", ''],
    ]
    for (const [now, then] of queueChanges) {
      expect(rest.split(now).length).toBe(2)
      rest = rest.replace(now, then)
    }
    expect(rest).toBe(before.switchPaneCli)
  })

  it('no longer refuses an ACP pane, but still waits for it to be idle', () => {
    expect(action).not.toContain("refuse('acp-unsupported'")
    // messagingHoldKey answers for an ACP pane from its own state.
    expect(action).toContain('messagingHoldKey(pane.id)')
    expect(appSource).toContain('if (acp.owns(paneId)) return acp.holdKey(paneId)')
  })
})

describe('switchPaneCli: neither CLI starts', () => {
  it('fails the messages of the pane that is gone, and tells their sender', async () => {
    _resetMessagingForTest()
    const m = useAgentMessaging()
    m.configureMessaging({ now: () => 1_000_000, deliver: async () => true, isPaneIdle: (id) => id !== 'old' })
    m.registerPane('boss', 'claude', 'boss')
    m.registerPane('old', 'claude', 'target')
    const sent = [m.sendMessage('boss', 'target', 'waiting')]
    const panes = { value: [{ id: 'old', realized: true, agentKey: 'claude', workspacePath: '/ws' }] }
    const spawnPane = vi.fn(async () => null)
    const switchedPaneGone = vi.fn()
    const scope: Record<string, unknown> = {
      panes, spawnPane, spawnOrHandBack,
      keepBoxDraft: vi.fn(),
      messaging: m,
      acp: { owns: () => false }, // a terminal pane
      withdrawAcpHandoff: () => false, // no handoff to an ACP pane waits
      paneResumeSessionId: () => 'sid',
      acquirePaneRebuildLock: () => () => {},
      rebuildingPanes: new Set<string>(),
      isPaneMuted: () => false,
      isPaneFavorite: () => false,
      setPaneMuted: vi.fn(),
      setPaneFavorite: vi.fn(),
      minimizedPanes: { value: new Set<string>() },
      openSwitches: { delete: vi.fn() },
      switchedPaneGone,
      accountFollow: { remove: vi.fn() },
      paneOrderSwaps: { begin: vi.fn(), end: () => null, cancel: vi.fn() },
      agentSpecs: [],
      skipFlagFor: () => '',
      buildResumeCommand: () => 'claude --resume sid',
      onKill: async (paneId: string) => {
        sent.push(m.sendMessage('boss', 'target', 'while ending'))
        m.unregisterPane(paneId)
      },
    }
    const js = ts.transpileModule(`${switcher}\n}`, {
      compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None },
    }).outputText
    const run = new Function(...Object.keys(scope), `${js}\nreturn switchPaneCli`)(...Object.values(scope)) as
      (paneId: string, opts: { agentKey: string; kickoff: string }) => Promise<unknown>
    expect(await run('old', { agentKey: 'codex', kickoff: 'go' })).toEqual({ failure: 'spawn-failed', restored: false })
    expect(spawnPane).toHaveBeenCalledTimes(2)
    expect(panes.value).toEqual([])
    expect(switchedPaneGone).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ id: 'old' }), expect.objectContaining({ agentKey: 'claude', sessionId: 'sid' }))
    expect(sent.map((x) => [x.status, x.reason?.key])).toEqual([['failed', 'delivery-failed'], ['failed', 'delivery-failed']])
    expect(m.messages.value.filter((x) => x.kind === 'notice' && x.to === 'boss')).toHaveLength(2)
  })
})
