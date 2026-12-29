// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// App.vue mounts backend/terminal/onboarding lifecycles, so it is not
// practical to mount here (see App.logPreview.test.ts). The reclaim DECISION
// lives in lib/idleReclaim.ts and is unit-tested there; what this file guards
// is the wiring, where the damaging mistakes are: reclaiming that closes the
// pane for real, or that leaves it unable to come back.
const appSource = readFileSync(
  resolve(process.cwd(), 'src/renderer/src/App.vue'),
  'utf8'
)

function block(startMarker: string, endMarker: string): string {
  const start = appSource.indexOf(startMarker)
  expect(start, `${startMarker} should exist`).toBeGreaterThan(-1)
  const end = appSource.indexOf(endMarker, start + startMarker.length)
  expect(end, `${endMarker} should exist after ${startMarker}`).toBeGreaterThan(-1)
  return appSource.slice(start, end)
}

const reclaimFn = () =>
  block('async function reclaimIdlePane(', 'let _idleReclaimTimer')

describe('idle reclaim wiring', () => {
  it('shares the existing resource poller with risk UI and excludes reclaimed placeholders', () => {
    const wiring = block('const resourceUsage = useResourceUsage({', 'const resourceRows = computed')
    expect(wiring).toContain("requestCliRiskAction: (payload) => backend.send('terminal.cli_risk_action', { ...payload })")
    expect(wiring).toContain('paneCount: realizedPaneCount')
    expect(wiring).toContain('provide(cliRiskKey, resourceUsage)')
    expect(appSource).toMatch(/<TerminalPane\s+v-if="p.realized"/)
  })

  // markRemoved unspawns the backend record. A reclaim that did that would
  // survive as a real close on the next restart — the conversation would not
  // come back, which is the opposite of the deal this feature offers.
  it('keeps the backend pane record so the placeholder can resume from it', () => {
    expect(reclaimFn()).toContain('markRemoved: false')
  })

  // Without keepInList the pane is spliced out of the list and its seat, name
  // and group are gone.
  it('keeps the pane in the list, in its seat', () => {
    expect(reclaimFn()).toContain('keepInList: true')
  })

  // force kills with SIGKILL. The resume depends on the transcript the CLI is
  // still writing, so the reclaim asks it to stop rather than shooting it.
  it('ends the CLI gracefully rather than force-killing it', () => {
    expect(reclaimFn()).toContain('force: false')
  })

  // realized=false alone leaves a pane that renders as a placeholder but has no
  // metadata to realize — a dead seat the user cannot click back to life.
  it('turns the pane back into a placeholder WITH its restore metadata', () => {
    const fn = reclaimFn()
    expect(fn).toContain('realized = false')
    expect(fn).toContain('deferredRestore = {')
    expect(fn).toContain('saved,')
  })

  // Spawn history marks a removal unconditionally inside onKill, and a reclaim
  // is not a removal — the pane keeps its seat and its resume id.
  it('does not record the pane as removed in spawn history', () => {
    const fn = reclaimFn()
    expect(fn).toContain('const alreadyRemoved = !!histEntry?.removedAt')
    expect(fn).toContain('if (histEntry && !alreadyRemoved) histEntry.removedAt = undefined')
  })

  // What "focused" means is decided by focusedForReclaim, which idleReclaim's
  // own suite runs against both ids. All this file can add is that App.vue
  // hands it the two it holds — passing effectiveFocusPaneId twice, or the raw
  // ref twice, would pass that suite and still reclaim the pane on screen.
  it('hands the focus decision both ids it holds', () => {
    const fn = block('function reclaimCandidate(', 'function paneReclaimable(')
    expect(fn).toContain(
      'focused: focusedForReclaim(focusPaneId.value, effectiveFocusPaneId.value, pane.id)'
    )
  })

  // The three "someone else is holding this pane" guards are decided in
  // idleReclaim.ts and tested there. What only this file can show is that the
  // candidate asks the live subsystems at all — a guard wired to a constant
  // false passes that suite and protects nothing.
  it('asks each holding subsystem whether it still wants the pane', () => {
    const fn = block('function reclaimCandidate(', 'function paneHeldByStageRouter(')
    expect(fn).toContain('managerRouting: paneHeldByStageRouter(pane.id)')
    expect(fn).toContain('stageWatched: watchers.has(pane.id)')
    expect(fn).toContain('hasQueuedMessages: messaging.queuedCountFor(pane.id) > 0')
  })

  // The turn clocks, not the badge: a quiet turn reads idle on the badge
  // (0.2.54: h15 reclaimed mid-turn by the limit sweep).
  it('tells the guard about a turn still in flight, from the turn clocks', () => {
    const fn = block('function reclaimCandidate(', 'function paneHeldByStageRouter(')
    expect(fn).toContain('turnInFlight: paneQuietTurnInFlight(pane)')
  })

  // An ESC writes "[Request interrupted by user…]" to the transcript and fires
  // no Stop hook: without it the pane stayed in flight until its next turn end,
  // unreclaimable however short memory got.
  it('ends the quiet turn at an interrupt as well as at a turn end', () => {
    const quiet = block('function paneQuietTurnInFlight(', '\n}\n')
    expect(quiet).toContain('const trustsTurnEnd = !VENDORS_WITHOUT_TURN_END.has(pane.agentKey)')
    expect(quiet).toMatch(/quietTurnInFlight\(\{\s*trustsTurnEnd,/)
    expect(quiet).toMatch(/lastTurnEndAt: Math\.max\(paneTurnCompleteAt\.get\(pane\.id\) \?\? 0, paneTurnInterruptedAt\.get\(pane\.id\) \?\? 0\)/)
    const handler = block("} else if (ev.event_type === 'agent_active') {", 'markAgentTurnStart')
    expect(handler).toMatch(/paneLastActiveAt\.set\(ev\.pane_id, Date\.now\(\)\)[\s\S]*if \(ev\.detail === INTERRUPT_ACTIVITY_DETAIL\) \{[\s\S]*?paneTurnInterruptedAt\.set\(ev\.pane_id, paneLastActiveAt\.get\(ev\.pane_id\) \?\? Date\.now\(\)\)/)
  })

  // Both roles, because the manager is not the only pane a router scrapes —
  // it is only the one that stays idle longest.
  it('counts a router-held pane in either role', () => {
    const fn = block('function paneHeldByStageRouter(', '/** The saved record')
    expect(fn).toContain('router.managerPaneId === paneId')
    expect(fn).toContain('workerPaneId === paneId')
  })

  // The realize path rebuilds launch flags from the saved record. Model and
  // effort missing there is silent: the pane comes back on the vendor default.
  it('carries the launch flags into the placeholder record', () => {
    const fn = block('function projectPaneFromActive(', '/** Kill one idle pane')
    expect(fn).toContain('model: pane.model')
    expect(fn).toContain('effort: pane.effort')
  })

  // onKill speaks for a pane that is leaving and says so to several subsystems.
  // A reclaim is not that, so each farewell is taken back — and every one of
  // these has to be read BEFORE the kill, which is what makes them easy to lose
  // in a later edit.
  it('takes back the farewells onKill sends on the pane behalf', () => {
    const fn = reclaimFn()
    // The handle: onKill drops the persisted name, so realize would re-derive a
    // different one and every sender that knew the old name would be writing
    // into nothing.
    // Live handle first: the persisted map is capped and evicts, so it can
    // have lost the name of a pane that is still here.
    expect(fn).toContain('pane.messagingName as string | undefined) || persistedMessagingName(paneId)')
    expect(fn).toContain('registerPaneMessaging(stillThere, messagingName)')
    // The handoffs: the destination is the pane, which is still there.
    expect(fn).toContain("issueHandoffs.value.set(key, { ...current, state })")
    // Loop state is deliberately NOT restored: the fields can be copied back
    // but the watcher that drives them cannot, and a LOOP badge with nothing
    // advancing it is worse than no badge.
    expect(fn).not.toContain('stillThere.loopActive =')
  })

  it('sweeps on a timer and clears it on unmount', () => {
    expect(appSource).toContain('window.setInterval(() => { void sweepIdlePanes() }, IDLE_RECLAIM_SWEEP_MS)')
    expect(appSource).toContain('if (_idleReclaimTimer !== null) clearInterval(_idleReclaimTimer)')
  })

  // The sweep awaits a kill between candidates, so the user can focus or type
  // into the next pane while it runs — its snapshot goes stale mid-loop.
  it('re-checks each pane immediately before reclaiming it', () => {
    const sweep = block('async function sweepIdlePanes(', 'onMounted(() => {')
    expect(sweep).toContain('if (!pane || !paneReclaimable(pane, Date.now())) continue')
  })

  it('does nothing at all while the master switch is off, before any other check', () => {
    const sweep = block('async function sweepIdlePanes(', 'onMounted(() => {')
    const master = sweep.indexOf("!autoReclaimAllOn() ? 'autoReclaimIdlePanes is off'")
    expect(master).toBeGreaterThan(-1)
    expect(master).toBeLessThan(sweep.indexOf("!idleReclaimEnabled.value ? 'idleReclaim is off'"))
    // Any off reason returns before a single pane is judged.
    expect(sweep.indexOf('    return\n')).toBeLessThan(sweep.indexOf('idleSweepDue(now)'))
  })

  it('does nothing at all while the setting is off', () => {
    const sweep = block('async function sweepIdlePanes(', 'onMounted(() => {')
    expect(sweep).toContain("!idleReclaimEnabled.value ? 'idleReclaim is off'")
    expect(sweep).toContain('if (off) {')
  })

  // "Never" is a threshold the timer can never reach. The sweep stops on it
  // outright rather than measuring ages it would refuse to act on.
  it('does nothing at all while the threshold is never', () => {
    const sweep = block('async function sweepIdlePanes(', 'onMounted(() => {')
    expect(sweep).toContain("idleReclaimDisabled(idleReclaimMinutes.value) ? 'threshold is never'")
  })

  // The setting governs the timer. A user who switched off the sweep did not
  // ask to lose the button, and the button's own guards are unchanged.
  it('leaves manual reclaim outside the never check', () => {
    const fn = block('async function reclaimPanesNow(', 'onMounted(() => {')
    expect(fn).not.toContain('idleReclaimDisabled')
    expect(fn).not.toContain('idleReclaimMinutes')
    const ids = block('const reclaimableNowIds = computed<string[]>', 'const RECLAIM_ESTIMATE_BYTES_PER_CLI')
    expect(ids).not.toContain('idleReclaimDisabled')
    expect(ids).not.toContain('idleReclaimMinutes')
  })

  // A manual reclaim must not become a way around the guards — the only thing
  // pressing the button skips is the waiting.
  it('runs manual reclaim through the same guards, minus the age check', () => {
    const fn = block('async function reclaimPanesNow(', 'onMounted(() => {')
    expect(fn).toContain(': reclaimBlockedBy(reclaimCandidate(pane), RECLAIM_NOW_THRESHOLD_MS, Date.now())')
    expect(fn).toContain('? namedReclaimBlockedBy(reclaimCandidate(pane), Date.now())')
    // A blocked pane is skipped (and, when a caller collects outcomes, recorded).
    expect(fn).toMatch(/if \(blocked !== null\) \{\n[^\n]*\n\s*continue\n/)
  })

  it('offers the same candidate list to every reclaim-now control', () => {
    expect(appSource).toContain('const reclaimableNowIds = computed<string[]>')
    expect(appSource).toContain(':reclaimable-now-count="reclaimableNowIds.length"')
  })

  // The measurement shells out to footprint, whose cost scales with the pane
  // count — on a timer it would be a tax paid forever for a panel nobody has
  // open.
  // The cadence itself is useResourceUsage's (and tested there); what has to be
  // true here is that App.vue hands it the two inputs that pick the cadence —
  // the realized pane count and whether the panel is open — rather than a
  // constant that would leave the loop running over an empty machine.
  it('drives the sampling loop from the pane count and the open panel', () => {
    const fn = block('const resourceUsage = useResourceUsage({', 'const resourceRows = computed<')
    expect(fn).toContain("sendQuiet<ResourceUsageWire>('terminal.resource_usage', {})")
    expect(fn).toContain('paneCount: realizedPaneCount')
    expect(fn).toContain('panelOpen: resourcePanelOpen')
  })

  // A pane rebuilt around a new PTY gets a new pane id, and the backend still
  // reports the session it created the PTY under. The session id is the key
  // this window holds itself, so it cannot drift the same way.
  it('keys measurements by terminal session id, with pane id as the fallback', () => {
    const fn = block('const resourceRows = computed<ResourceSummaryRow[]>', 'const resourcePillText = computed(')
    expect(fn).toContain('const sessionKey = (paneRefs[p.id]?.sessionId as unknown as string) ?? \'\'')
    // The session-keyed maps never hold a bare pane id, so the fallback has to
    // read the pane-id index the composable keeps for exactly this — looking a
    // pane id up in the session map would always miss and report zero.
    expect(fn).toContain('known ? bytesByKey.get(sessionKey) : bytesByPane.get(p.id)')
    expect(fn).toContain('known ? cpuByKey.get(sessionKey) : cpuByPane.get(p.id)')
  })

  // Reclaiming from the panel re-measures rather than closing it: the point is
  // to watch the machine get its resources back.
  it('re-measures after an explicit reclaim from the panel', () => {
    const fn = block('async function onResourceReclaim(', 'function openResourceManager(')
    expect(fn).toContain('await reclaimNowAfterConfirm()')
    expect(fn).toContain('void resourceUsage.refresh()')
  })

  // The timed sweep is housekeeping the user did not ask for, so it logs rather
  // than interrupting with a toast. A reclaim the user pressed for still says so.
  it('logs the timed sweep without a toast, and reports an explicit reclaim', () => {
    const sweep = block('async function sweepIdlePanes(', '/** Panes the user could reclaim')
    expect(sweep).toContain('pipelineLog(')
    expect(sweep).not.toContain('notifyRestore.toast(')
    const onRequest = block('async function reclaimPanesNow(', 'onMounted(() => {')
    expect(onRequest).toContain('pane.terminal.idle-reclaimed')
  })
})

// The pane right-click menu is the per-pane entry point, hand-written in the
// template next to Interrupt and Reapply role. The decision it defers to is
// already covered above; what rots here is the wiring between the two.
describe('reclaim in the pane context menu', () => {
  const menuItem = () => block("$t('action.reapply-role')", "$t('action.remove')")

  it('offers a reclaim on the right-clicked pane', () => {
    expect(menuItem()).toContain("$t('action.reclaim')")
  })

  // The greyed-out state must come from the same guard the click runs, or the
  // menu offers a reclaim it then refuses. The right-clicked pane is named by
  // the user, so it uses the named guard, which lets the focused pane through.
  it('takes the greyed-out state from the named reclaim guard', () => {
    expect(menuItem()).toContain('disabled: !ctxReclaimable')
    const menu = block('const ctxReclaimable = computed', '// "Send message"')
    expect(menu).toContain('return namedReclaimable(m.paneId, Date.now())')
    expect(menu).toContain('reclaimPanesNow([paneId], true)')
  })

  // Calling reclaimPanesNow straight from the template swallows the refusal:
  // queued messages and stage watchers live in plain Maps that never invalidate
  // the candidate list, so a clickable item can still be turned down, and the
  // count comes back 0 with nothing said.
  it('reports a refused reclaim instead of looking like a no-op', () => {
    expect(menuItem()).toContain('reclaimPaneFromMenu(')
    const handler = block('async function reclaimPaneFromMenu(', '// "Send message"')
    expect(handler).toContain('resource.reclaim-blocked')
  })
})

// The project-level entry point: one row on a workspace heading's menus that
// reclaims every reclaimable CLI in THAT project. It spans two files, so what
// rots is the wiring between them — the count App publishes, the prop the menu
// reads, and the event that comes back.
describe('reclaim a whole workspace from the sidebar', () => {
  const controlPane = readFileSync(
    resolve(__dirname, '../ControlPane.vue'),
    'utf8'
  )

  it('counts reclaimable panes per workspace, not window-wide', () => {
    const counts = block('const reclaimableByWorkspace = computed', '/** "Reclaim this project')
    expect(counts).toContain('reclaimableNowIds.value')
    expect(counts).toContain('normWs(p.workspacePath)')
    expect(appSource).toContain(':reclaimable-by-workspace="reclaimableByWorkspace"')
  })

  // Reclaiming another project's panes from this heading would be the bug the
  // per-workspace rebuild count was added to fix.
  it('reclaims only the panes of the workspace that was clicked', () => {
    const handler = block('async function onReclaimWorkspacePanes(', 'onMounted(() => {')
    expect(handler).toContain('reclaimableNowIds.value.filter(')
    expect(handler).toContain('normWs(panes.value.find')
    expect(handler).toContain('reclaimPanesNow(ids)')
    // Same refusal notice the per-pane item shows: the count can go stale.
    expect(handler).toContain('resource.reclaim-blocked')
    expect(appSource).toContain('@reclaim-workspace-panes="onReclaimWorkspacePanes"')
  })

  it('offers the row in both of a heading\'s menus, greyed out at zero', () => {
    expect(controlPane).toContain("reclaimableByWorkspace?: Record<string, number>")
    expect(controlPane).toContain("(e: 'reclaim-workspace-panes', workspacePath: string): void")
    expect(controlPane).toContain("wsMenuAction('reclaim')")
    expect(controlPane).toContain("wsMoreAction('reclaim')")
    expect(controlPane).toContain('wsReclaimableCount(wsMenu.path) === 0')
    expect(controlPane).toContain('wsReclaimableCount(wsMoreMenuPath) === 0')
  })
})

describe('a pane awaiting another pane\'s reply', () => {
  it('is left out of the timed sweep; the backend keeps its own list for a round (reply_wait.py)', () => {
    const sweep = block('function idleSweepDue(', '/** Why the memory auto-reclaim keeps')
    expect(sweep).toContain('if (blocked === null && !messaging.awaitingReply(pane.id)) due.push(pane.id)')
  })
})

// Settings → Resource limits: the timed sweep honors "also reclaim the focused
// pane after N hours" (focusedReclaimBlockedBy), read from the shared limits
// composable so a change in Settings takes effect on the next sweep.
describe('the timed sweep and the focused-pane option', () => {
  it('judges panes with the focused-pane threshold from Settings', () => {
    const fn = block('function paneReclaimable(', '/** The saved record a placeholder needs')
    expect(fn).toContain('focusedReclaimBlockedBy(')
    expect(fn).toContain('focusedReclaimHours.value * 3_600_000')
  })
})

// A pane can be idle at its prompt while a command it started in the
// background is still running (a test queue, a recording). The reclaims
// nobody asked for check that first; one the user asked for does not.
describe('automatic reclaims and background work', () => {
  const autoFn = () => block('async function autoReclaimIdlePane(', '/** Kill one idle pane')

  it('asks the backend what is still running and keeps the pane when something is', () => {
    const fn = autoFn()
    expect(fn).toContain("backend.send<ReclaimProbe>('pane.reclaim_probe', {")
    expect(fn).toContain('}))?.payload ?? null')
    expect(fn).toContain('liveWorkHold(probe, tail)')
    expect(fn).toContain("code: 'reclaim.deferred'")
    expect(fn.indexOf("code: 'reclaim.deferred'")).toBeLessThan(fn.indexOf('await reclaimIdlePane(paneId)'))
  })

  it('asks about the terminal the pane shows, whichever pane id it is filed under', () => {
    expect(autoFn()).toContain('terminal_session_id: shown,')
  })

  it('keeps a pane whose terminal another pane shows too', () => {
    const fn = autoFn()
    const shared = fn.indexOf('if (shown && panes.value.some((p) => p.id !== paneId && (paneRefs[p.id]?.sessionId as unknown) === shown)) {')
    expect(shared).toBeGreaterThan(-1)
    expect(fn.slice(shared)).toMatch(/^.*\n\s*recordDiagnostic\(\{ level: 'warn', code: 'reclaim\.deferred', paneId, .*\n\s*return false\n/)
    expect(shared).toBeLessThan(fn.indexOf('await reclaimIdlePane(paneId)'))
  })

  it('records what was still alive when it does reclaim', () => {
    expect(autoFn()).toContain("code: 'reclaim.done'")
    expect(autoFn()).toContain('describeProcesses(probe.alive, probe.alive_count)')
  })

  it('is what the timed sweep, the memory auto-reclaim and a finished stage use', () => {
    expect(block('async function sweepIdlePanes(', '/** Panes the user could reclaim')).toContain("autoReclaimIdlePane(paneId, 'idle-sweep', undefined, stillBlocked)")
    expect(block('async function autoReclaimPanes(', '/** The reclaimable count per workspace')).toContain('autoReclaimIdlePane(paneId, source, held, judge)')
    expect(block('async function reclaimCompletedStagePanes(', 'let _idleReclaimTimer')).toContain("autoReclaimIdlePane(paneId, 'pipeline-stage')")
  })

  // 0.2.59 Q37: the backend says when the pane sent a message nothing answered.
  it('keeps a pane waiting on an answer, except a finished pipeline stage, one asked for from a chat, or a round while memory is short', () => {
    const fn = autoFn()
    expect(fn).toContain("const takesWaiting = source === 'pipeline-stage' || source === 'chat-reclaim' || (source === 'memory-auto-reclaim' && probe?.memory_short)")
    expect(fn).toContain('if (probe?.awaiting_reply && !takesWaiting) {')
    expect(block('async function autoReclaimPanes(', '/** The reclaimable count per workspace'))
      .toContain("const source = reason.startsWith('chat:') ? 'chat-reclaim' : 'memory-auto-reclaim'")
    expect(fn.indexOf('probe?.awaiting_reply')).toBeLessThan(fn.indexOf('await reclaimIdlePane(paneId)'))
    expect(fn).toContain("held?.('awaiting-reply')")
    expect(fn).toContain('held?.(hold)')
  })

  it('leaves a reclaim the user asked for alone', () => {
    const fn = block('async function reclaimPanesNow(', '/** How long the auto-reclaim notice')
    expect(fn).toContain('await reclaimIdlePane(paneId)')
    expect(fn).not.toContain('autoReclaimIdlePane')
  })
})

// Each window reads the switch and the threshold once at setup. A change made in
// another window (or written through the backend) reaches this one only as a
// settings broadcast; without following it, this window's sweep kept judging
// panes against the value it launched with — 30 minutes after the user picked 15.
describe('the timed sweep follows settings changed elsewhere', () => {
  const follow = () => block("const idleReclaimMinutes = makeStickyStr('agentTeam.idleReclaimMinutes'", '// Settings → Resource limits')

  it('updates the threshold from a broadcast', () => {
    const fn = follow()
    expect(fn).toContain('onSettingsChanged(')
    expect(fn).toContain("keys.includes('agentTeam.idleReclaimMinutes')")
    expect(fn).toContain("idleReclaimMinutes.value = settingsGet('agentTeam.idleReclaimMinutes', '30')")
  })

  it('updates the on/off switch from a broadcast, read as at setup', () => {
    const fn = follow()
    expect(fn).toContain("keys.includes('agentTeam.idleReclaim')")
    expect(fn).toContain("idleReclaimEnabled.value = idleReclaimSwitchOn(settingsGet<unknown>('agentTeam.idleReclaim', true))")
  })

  // ui.settings.set from a script stores JSON true; makeStickyBool read that as
  // off and the sweep returned on its second line in every reloaded window.
  it('reads the switch with idleReclaimSwitchOn, not makeStickyBool', () => {
    expect(appSource).not.toContain("makeStickyBool('agentTeam.idleReclaim'")
    expect(appSource).toContain("ref<boolean>(idleReclaimSwitchOn(settingsGet<unknown>('agentTeam.idleReclaim', true)))")
  })
})

// Every pane the sweep keeps says why in the local diagnostics ledger, once per
// change of reason — the evidence a "why was this not reclaimed" question needs.
describe('the timed sweep records why it kept a pane', () => {
  const dueFn = () => block('function idleSweepDue(', 'let _idleReclaimTimer')

  it('logs a changed reason to the ledger as reclaim.skipped', () => {
    const fn = dueFn()
    expect(fn).toContain("code: 'reclaim.skipped'")
    // n12: no reason is dropped; reclaimSkipLevel only picks warn or info.
    expect(fn).not.toContain('reclaimSkipWorthLogging')
    // M1: the level is judged first and is part of what counts as news, so
    // an info entry for a reason cannot stop the warn for it later.
    expect(fn).toContain('const level = reclaimSkipLevel(blocked, candidate.lastTouchedAt, thresholdMs, now)')
    expect(fn.indexOf('const level = reclaimSkipLevel(')).toBeLessThan(fn.indexOf('idleSweepSkips.note(pane.id, blocked, level)'))
    expect(fn).toContain('idleSweepSkips.prune(')
  })

  it('is what the sweep picks its candidates with, and clears a reclaimed pane', () => {
    const sweep = block('async function sweepIdlePanes(', '/** Panes the user could reclaim')
    expect(sweep).toContain('const due = idleSweepDue(now)')
    expect(sweep).toContain('idleSweepSkips.forget(paneId)')
  })
})

// n12: the memory auto-reclaim judged every pane silently, so a pane it passed
// over left no trace at all. Both of its judgments now say why, once per change
// of reason, like the timed sweep.
describe('the memory auto-reclaim records why it kept a pane', () => {
  it('logs the panes it leaves off the candidate list', () => {
    const fn = block("registerCommand('ui.pane.autoReclaimCandidates'", "registerCommand('ui.pane.autoReclaim',")
    expect(fn).toContain('noteAutoReclaimSkip(p, blocked, idleMinutes, now)')
  })

  // 0.2.59 Q10: the chat's reclaim answer names what was kept and why.
  it('answers with the panes it kept and why, placeholders left out', () => {
    const list = block("registerCommand('ui.pane.autoReclaimCandidates'", "registerCommand('ui.pane.autoReclaim',")
    expect(list).toContain("if (blocked !== null && blocked !== 'not-realized') {")
    expect(list).toContain('skipped.push({ paneId: p.id, name: paneNotifyLabel(p) || p.id.slice(0, 8), reason: blocked })')
    expect(list).toContain('    skipped,\n  }')
    const run = block("registerCommand('ui.pane.autoReclaim',", '// Where a pane sits')
    expect(run).toContain('return { reclaimed: names, skipped }')
    const fn = block('async function autoReclaimPanes(', '/** The reclaimable count per workspace')
    expect(fn).toContain("if (blocked !== 'not-realized') skipped.push({ paneId, name, reason: blocked })")
    expect(fn).toContain('return { names, skipped }')
  })

  it('logs a pane it judges again and keeps', () => {
    const fn = block('async function autoReclaimPanes(', '/** ')
    expect(fn).toContain('noteAutoReclaimSkip(pane, blocked, idleMinutes,')
  })

  it('logs through the shared skip log with the memory source', () => {
    const fn = block('function noteAutoReclaimSkip(', '\n}\n')
    expect(fn.indexOf('const level = reclaimSkipLevel(')).toBeLessThan(fn.indexOf('autoReclaimSkips.note(pane.id, reason, level)'))
    expect(fn).toContain("code: 'reclaim.skipped'")
    expect(fn).toContain("'memory-auto-reclaim'")
  })
})

// A switched-off sweep returns before judging any pane; say so once per switch
// to off, so "nothing was reclaimed" has a trace.
describe('the timed sweep records being switched off', () => {
  const sweep = () => block('async function sweepIdlePanes(', '/** Panes the user could reclaim')

  it('logs reclaim.sweep-off once, and re-arms when the sweep runs again', () => {
    const fn = sweep()
    expect(fn).toContain("code: 'reclaim.sweep-off'")
    expect(fn).toContain('if (!idleSweepOffLogged) recordDiagnostic(')
    expect(fn).toContain('idleSweepOffLogged = false')
  })
})

// The decision is reclaimDraftHeld (lib/idleReclaim.ts); what can go wrong in
// App.vue is what it is handed.
describe('idle reclaim — draft wiring', () => {
  const draftFn = () => block('function paneDraftHeldForReclaim(', 'function paneHeldByStageRouter(')

  it('feeds the has-draft guard from the non-expiring tracker as well as hasDraft', () => {
    const fn = block('function reclaimCandidate(', 'function paneReclaimable(')
    expect(fn).toContain('hasDraft: !!(ref?.hasDraft as unknown as boolean) || paneDraftHeldForReclaim(pane)')
  })

  // A multi-line paste ending in a newline leaves the tracker empty while the
  // box shows "[Pasted text #1 +N lines]": a Claude pane must still read it.
  // A paste goes through noteUserInput, which stamps lastUserKeyAt, so only a
  // pane nobody ever typed or pasted into may skip the read.
  it('reads the Claude input box even when nothing was tracked, once anyone typed', () => {
    const fn = draftFn()
    const read = fn.indexOf('claudeComposerText(paneVisibleScreen(pane.id))')
    expect(read).toBeGreaterThan(-1)
    const early = fn.slice(0, read).match(/if \(.*\) return false/g) ?? []
    expect(early).toEqual(['if (!draft.trim() && !lastKeyAt && !reattached) return false'])
  })

  // A reload starts every tracker empty and lastUserKeyAt at 0, so a draft the
  // user left in a reattached CLI was never read and the pane was reclaimed.
  it('reads the box of a pane the window reattached after a reload', () => {
    const fn = draftFn()
    expect(fn).toContain('const reattached = !!(ref?.reattached as unknown as boolean)')
  })

  // reclaimableNowIds and ctxReclaimWhy are computeds that build a candidate
  // for every pane; reading each Claude screen there costs on every render.
  it('skips the screen read for a pane never typed or pasted into', () => {
    const fn = draftFn()
    const skip = fn.indexOf('if (!draft.trim() && !lastKeyAt && !reattached) return false')
    expect(skip).toBeGreaterThan(-1)
    expect(skip).toBeLessThan(fn.indexOf('paneVisibleScreen('))
  })

  it('hands the decision who typed last and when the last key was', () => {
    const fn = draftFn()
    expect(fn).toContain('navideTypedLast: paneNavideTypedLast(pane.id)')
    expect(fn).toMatch(/\blastKeyAt[,:]/)
  })

  // The tracker only hears the user's own keys; an injected Enter submits
  // whatever the line held and must clear it, on both submit paths.
  it('clears the draft tracker after every injected Enter', () => {
    const fn = block('async function injectText(', '\nfunction ')
    const enters = fn.split("data: '\\r'").length - 1
    expect(enters).toBeGreaterThanOrEqual(2)
    expect(fn.split('paneLineSubmitted(paneId)').length - 1).toBeGreaterThanOrEqual(enters)
  })

  // Each candidate reads the screen; build it once per pane per round.
  it('builds each auto-reclaim candidate once', () => {
    const fn = block("registerCommand('ui.pane.autoReclaimCandidates'", "registerCommand('ui.pane.autoReclaim',")
    expect(fn.split('reclaimCandidate(').length - 1).toBe(1)
  })
})

// R2-5: a reload made every reattached pane's probe unreadable, every in-memory
// hold empty, and every quiet pane old enough at once; the first sweep then
// reclaimed seven working panes.
describe('idle reclaim after a window reload', () => {
  const autoFn = () => block('async function autoReclaimIdlePane(', 'async function reclaimIdlePane(')
  const sweep = () => block('async function sweepIdlePanes(', '/** Panes the user could reclaim')

  // A restored pane's PTY still runs under the id it had before the reload;
  // the probe must be told it on every round, not only the first.
  it('hands the probe the pane ids it was known by before the reload', () => {
    const fn = autoFn()
    expect(fn).toContain('const formerPaneIds = panes.value.find((p) => p.id === paneId)?.formerPaneIds ?? []')
    expect(fn).toContain('pane_id: paneId, former_pane_ids: formerPaneIds,')
  })

  it('names an unreadable process tree as the reason a pane was kept', () => {
    expect(autoFn()).toContain("hold === 'probe-unreadable'")
  })

  it('holds the timed sweep for one threshold after the window loads', () => {
    expect(appSource).toContain('const idleSweepLoadedAt = Date.now()')
    const fn = sweep()
    const held = fn.indexOf('idleSweepHeldAfterLoad(idleSweepLoadedAt, idleReclaimThresholdMs(idleReclaimMinutes.value), now)')
    expect(held).toBeGreaterThan(-1)
    expect(held).toBeLessThan(fn.indexOf('idleSweepDue(now)'))
  })
})

// The backend's "reclaim now" (auto_reclaim.py now_candidates / reclaim_now,
// for the phone and resource.reclaim_now) asks the window through these two
// actions; until they existed every such ask came back empty.
describe('the backend reclaim-now actions', () => {
  it('lists the panes by the window button\'s rule', () => {
    const fn = block("registerCommand('ui.pane.reclaimNowCandidates'", "registerCommand('ui.pane.reclaimNow',")
    expect(fn).toContain('reclaimableNowIds.value')
    expect(fn).toContain('paneId: p.id')
  })

  it('reclaims through the button\'s own path and answers with names', () => {
    const fn = block("registerCommand('ui.pane.reclaimNow',", '\n})\n')
    expect(fn).toContain('reclaimRequestPaneIds(args)')
    expect(fn).toContain('await reclaimPanesNow(ids, false, outcome)')
    expect(fn).toContain('reclaimed: outcome.reclaimed.map(')
  })
})

// Panes bound to a chat, or in touch with another pane, are left longer by the
// timed sweep and the live-CLI limit (lib/idleReclaim.ts heldIdleMs).
describe('panes the automatic reclaims leave longer', () => {
  const longer = 'Math.max(idleReclaimThresholdMs(idleReclaimMinutes.value), paneHeldIdleMs(pane, now))'

  it('never shortens the time the user set, in both looks of the timed sweep', () => {
    expect(block('function paneReclaimable(', '\n}\n')).toContain(longer)
    expect(block('function idleSweepDue(', '\n}\n')).toContain(`const thresholdMs = ${longer}`)
  })

  it('tells the backend which candidates are held, and keeps them on the list', () => {
    const fn = block("registerCommand('ui.pane.autoReclaimCandidates'", "registerCommand('ui.pane.autoReclaim',")
    expect(fn).toContain('held: now - candidate.lastTouchedAt < paneHeldIdleMs(p, now)')
    expect(fn).toContain('return blocked === null\n')
  })
})
