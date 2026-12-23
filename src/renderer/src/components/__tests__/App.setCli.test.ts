// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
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
    const gate = switcher.indexOf("!snap.roleKey && snap.origin !== 'pipeline'")
    const send = switcher.indexOf('injectPane(newId, opts.kickoff')
    expect(gate, 'roleless manual gate').toBeGreaterThan(-1)
    expect(send, 'kickoff typed in').toBeGreaterThan(gate)
    // Only once: a pane with a role (or a pipeline slot) gets it from role
    // injection, so the gate leaves those out; the old CLI coming back gets none.
    expect(switcher.match(/injectPane\(newId, opts\.kickoff/g)).toHaveLength(1)
    expect(switcher.slice(switcher.lastIndexOf('if (!restored && opts.kickoff)', gate), gate)).toContain('if (!restored')
  })

  it('reports whether the handoff went in', () => {
    expect(switcher).toContain('opts.onKickoff?.(')
    expect(action).toContain('kickoffStatus')
  })

  it('keeps the slot, the name and the old id, and parks the queue across the kill', () => {
    expect(switcher).toContain('replacePaneId: paneId')
    expect(switcher).toContain('formerPaneIds: [paneId]')
    expect(switcher).toContain('customName: snap.customName')
    expect(switcher).toContain('messaging.handOverQueue(paneId, queueHold)')
    expect(switcher).toContain('messaging.handOverQueue(queueHold, newId)')
    expect(switcher.indexOf('messaging.handOverQueue(paneId, queueHold)')).toBeLessThan(switcher.indexOf('await onKill('))
  })

  it('starts the new CLI fresh with the handoff, on its own default model', () => {
    const fresh = switcher.slice(switcher.indexOf('agentKey: opts.agentKey'), switcher.indexOf('let restored'))
    expect(fresh).toContain('isResume: false')
    expect(fresh).toContain('kickoffPrompt: opts.kickoff')
    expect(fresh).toContain("model: ''")
    expect(fresh).toContain("effort: ''")
    expect(fresh).not.toContain('resumeSessionId')
  })

  it('resumes the old CLI when the new one does not start', () => {
    const back = switcher.slice(switcher.indexOf('if (!newId) {'), switcher.indexOf('restored = !!newId'))
    expect(back).toContain('messaging.handOverQueue(paneId, queueHold)')
    expect(back).toContain('agentKey: snap.agentKey')
    expect(back).toContain('buildResumeCommand(snap.agentKey, sessionId')
    expect(back).toContain('resumeSessionId: resumeCmd ? sessionId : undefined')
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
    expect(fn).toMatch(/kickoffPrompt: opts\.kickoff,\s+skipKickoffAutoName: true/)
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
  const acpRefusal = "  if (acp.owns(pane.id)) return refuse('acp-unsupported', 'an ACP pane cannot switch its CLI in place')\n"
  const acpNote = '  // An ACP pane switches the same way; its handoff comes from its ACP record (backend acp_handoff).\n'

  it('runs every other pane through the same gates and calls in the same order', () => {
    // The one line that refused an ACP pane became a comment; every other line,
    // and so every call a terminal-backed pane goes through, is as it was.
    expect(before.setCli).toContain(acpRefusal)
    expect(action).toContain(acpNote)
    expect(action.replace(acpNote, '')).toBe(before.setCli.replace(acpRefusal, ''))
  })

  it('leaves switchPaneCli exactly as it was', () => {
    // Pane favorites (0.2.58) later added lines that carry the heart over to
    // the new pane, like mute; every other line is as it was.
    const favoriteLines = [
      '    favorite: isPaneFavorite(paneId),\n',
      '      setPaneFavorite(paneId, false)\n',
      '    setPaneFavorite(paneId, false)\n    if (snap.favorite) setPaneFavorite(newId, true)\n',
      '    if (snap.favorite) persistPaneFavorite(newId, true)\n',
    ]
    let rest = switcher
    for (const line of favoriteLines) {
      expect(rest.split(line).length).toBe(2)
      rest = rest.replace(line, '')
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
