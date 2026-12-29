import { describe, expect, it } from 'vitest'
import {
  autoReclaimBlockedBy,
  heldIdleMs,
  createReclaimSkipLog,
  idleReclaimSwitchOn,
  reclaimSkipLevel,
  describeReclaimSkip,
  describeProcesses,
  liveWorkHold,
  idleSweepHeldAfterLoad,
  screenShowsLiveShells,
  type ReclaimProbe,
  IDLE_RECLAIM_DEFAULT_MINUTES,
  IDLE_RECLAIM_MIN_MINUTES,
  IDLE_RECLAIM_NEVER,
  focusedForReclaim,
  focusedReclaimBlockedBy,
  idleReclaimDisabled,
  idleReclaimThresholdMs,
  namedReclaimBlockedBy,
  forcedReclaimBlockedBy,
  chatForcedReclaimBlockedBy,
  reclaimBlockedBy,
  stageReclaimBlockedBy,
  reclaimDraftHeld,
  RECLAIM_NOW_THRESHOLD_MS,
  type ReclaimCandidate,
} from '../idleReclaim'

const NOW = 1_700_000_000_000
const THRESHOLD = 3 * 60 * 60_000

/** A pane that has done nothing for four hours and blocks on nothing. */
function idleForHours(over: Partial<ReclaimCandidate> = {}): ReclaimCandidate {
  return {
    realized: true,
    restoring: false,
    focused: false,
    resumeSessionId: 'sess-1',
    rebuilding: false,
    loopActive: false,
    preparationStatus: 'ready',
    injectionStatus: 'done',
    spawnReportPending: false,
    hasRef: true,
    displayStatus: 'idle',
    hasDraft: false,
    lastTouchedAt: NOW - 4 * 60 * 60_000,
    managerRouting: false,
    globalManagerRouting: false,
    stageWatched: false,
    hasQueuedMessages: false,
    turnInFlight: false,
    ...over,
  }
}

describe('a quiet turn is not idle (0.2.54 VM run: h15 reclaimed mid-FLONG)', () => {
  // The badge read idle after 10 s without output while the turn's API request
  // was still out; the limit sweep took the pane and the turn was lost.
  const quietTurn = { displayStatus: 'idle', turnInFlight: true, lastTouchedAt: NOW - 20 * 60_000 }

  it('is kept by the automatic reclaim however long it has been quiet', () => {
    expect(autoReclaimBlockedBy(idleForHours(quietTurn), 1, NOW)).toBe('mid-turn')
  })

  it('is kept by reclaim now and a reclaim aimed at it by name', () => {
    expect(reclaimBlockedBy(idleForHours(quietTurn), RECLAIM_NOW_THRESHOLD_MS, NOW)).toBe('mid-turn')
    expect(namedReclaimBlockedBy(idleForHours(quietTurn), NOW)).toBe('mid-turn')
  })

  it('leaves a pane whose turn end arrived reclaimable', () => {
    expect(autoReclaimBlockedBy(idleForHours({ ...quietTurn, turnInFlight: false }), 1, NOW)).toBeNull()
  })
})

describe('reclaimBlockedBy', () => {
  it('reclaims a pane nobody has touched for longer than the threshold', () => {
    expect(reclaimBlockedBy(idleForHours(), THRESHOLD, NOW)).toBeNull()
  })

  it('leaves a pane alone until the threshold is actually past', () => {
    const recent = idleForHours({ lastTouchedAt: NOW - 60_000 })
    expect(reclaimBlockedBy(recent, THRESHOLD, NOW)).toBe('too-recent')
  })

  // Reading a long answer is using the pane, and it produces neither output nor
  // keystrokes — exactly the profile the timing check calls idle.
  it('never reclaims the focused pane, however old its last signal', () => {
    const focused = idleForHours({ focused: true, lastTouchedAt: NOW - 99 * 60 * 60_000 })
    expect(reclaimBlockedBy(focused, THRESHOLD, NOW)).toBe('focused')
  })

  // A pane holding a question open is idle by every timing measure and is the
  // single worst one to take away: the user comes back to answer it.
  it('never reclaims a pane awaiting the user', () => {
    expect(reclaimBlockedBy(idleForHours({ displayStatus: 'awaiting' }), THRESHOLD, NOW))
      .toBe('not-idle')
  })

  it('never reclaims a pane whose CLI is still working', () => {
    expect(reclaimBlockedBy(idleForHours({ displayStatus: 'running' }), THRESHOLD, NOW))
      .toBe('not-idle')
  })

  // The draft lives only in the CLI's input line. Killing the process is the
  // one way to lose it for good.
  it('never reclaims a pane with unsent text in its input', () => {
    expect(reclaimBlockedBy(idleForHours({ hasDraft: true }), THRESHOLD, NOW)).toBe('has-draft')
  })

  // Without a resume id the conversation cannot be brought back, so reclaiming
  // would be a permanent close the user never asked for.
  it('never reclaims a pane that cannot be resumed', () => {
    expect(reclaimBlockedBy(idleForHours({ resumeSessionId: '' }), THRESHOLD, NOW))
      .toBe('no-resume-id')
  })

  it('never reclaims a pane with no signal to age', () => {
    expect(reclaimBlockedBy(idleForHours({ lastTouchedAt: 0 }), THRESHOLD, NOW))
      .toBe('never-touched')
  })

  it.each([
    ['not-realized', { realized: false }],
    ['restoring', { restoring: true }],
    ['rebuilding', { rebuilding: true }],
    ['loop-active', { loopActive: true }],
    ['preparing', { preparationStatus: 'starting' }],
    ['injecting', { injectionStatus: 'pending' }],
    ['spawn-report-pending', { spawnReportPending: true }],
    ['no-ref', { hasRef: false }],
  ] as const)('never reclaims a pane that is %s', (reason, over) => {
    expect(reclaimBlockedBy(idleForHours(over), THRESHOLD, NOW)).toBe(reason)
  })

  // 12-18: a pane whose create failed sat in error and was refused as
  // "preparing" ("still starting up") for nine hours. Its CLI is not starting;
  // it ended, and the refusal has to say so.
  it.each([
    ['an error badge', { displayStatus: 'error', preparationStatus: 'failed' }],
    ['an error badge, prep never settled', { displayStatus: 'error', preparationStatus: 'starting' }],
    ['an exited badge', { displayStatus: 'exited' }],
    ['a failed preparation', { preparationStatus: 'failed' }],
  ] as const)('refuses a pane whose CLI ended (%s) as ended, not preparing', (_label, over) => {
    expect(reclaimBlockedBy(idleForHours(over), THRESHOLD, NOW)).toBe('ended')
  })
})

// Every guard above these reads the pane's own state. These three read who else
// is holding it — the case a pane cannot know about itself, and the reason all
// three were missing: each of these panes is genuinely, measurably idle.
describe('reclaimBlockedBy — held by another subsystem', () => {
  it('never reclaims a pane a stage router is reading', () => {
    // A manager waiting on its workers is idle for exactly as long as they
    // take. Reclaiming it deletes the ref the router scrapes, and the router
    // reads '' from a stale cursor from then on, reporting nothing wrong.
    const manager = idleForHours({ managerRouting: true })
    expect(reclaimBlockedBy(manager, THRESHOLD, NOW)).toBe('manager-routing')
  })

  it('never reclaims the cross-stage global Manager pane', () => {
    // The global Manager sits in stage 01, so the stage router that held it is
    // disposed when that stage ends, and in manager mode it has no watcher —
    // both existing guards go false while every worker's ASK/REPORT is still
    // routed through it. A stage 02 that runs past the reclaim threshold turned
    // it into a placeholder, and globalManagerPaneId() (which requires
    // `realized`) then returned null, so the router bailed silently.
    const globalManager = idleForHours({
      managerRouting: false,
      stageWatched: false,
      globalManagerRouting: true,
    })
    expect(reclaimBlockedBy(globalManager, THRESHOLD, NOW)).toBe('global-manager-routing')
  })

  it('releases the global Manager once its router is no longer live', () => {
    // The flag tracks the RUNNING router, not "was ever a Manager", so a
    // completed or aborted run does not leave the pane unreclaimable forever
    // (the mistake resumeContinueAvailable made).
    expect(reclaimBlockedBy(idleForHours({ globalManagerRouting: false }), THRESHOLD, NOW)).toBeNull()
  })

  it('never reclaims a pane a stage watcher is polling', () => {
    // Nothing rebuilds the watcher: realize skips role injection, which is
    // where watchers are started. The stage would wait forever on a slot that
    // can no longer report its own completion.
    const watched = idleForHours({ stageWatched: true })
    expect(reclaimBlockedBy(watched, THRESHOLD, NOW)).toBe('stage-watched')
  })

  it('never reclaims a pane with messages still queued for it', () => {
    // The queue is failed as 'pane-closed' and every sender is told so. The
    // pane did not close, and nothing re-queues on the way back.
    const owed = idleForHours({ hasQueuedMessages: true })
    expect(reclaimBlockedBy(owed, THRESHOLD, NOW)).toBe('has-queued-messages')
  })

  it('reports the holder rather than the idleness, however long it has been', () => {
    // These are not "not idle yet" — they are "not yours to take". A caller
    // logging the reason should name who was holding it, not the clock.
    const ancient = idleForHours({
      stageWatched: true,
      lastTouchedAt: NOW - 99 * 60 * 60_000,
    })
    expect(reclaimBlockedBy(ancient, THRESHOLD, NOW)).toBe('stage-watched')
  })

  it('still refuses them when the user presses reclaim now', () => {
    // Pressing the button answers the waiting question, not the ownership one.
    for (const held of [
      { managerRouting: true },
      { stageWatched: true },
      { hasQueuedMessages: true },
    ]) {
      expect(
        reclaimBlockedBy(idleForHours(held), RECLAIM_NOW_THRESHOLD_MS, NOW)
      ).not.toBeNull()
    }
  })
})

// Which pane the `focused` guard is actually about. App.vue holds two ids for
// it and used to feed the guard only the first, which is how a pane on screen
// could be reclaimed while the user was reading it.
describe('focusedForReclaim', () => {
  it('is the pane the request names', () => {
    expect(focusedForReclaim('pane-a', 'pane-a', 'pane-a')).toBe(true)
  })

  it('is the pane on screen when nothing was requested', () => {
    // The case that made the sweep visible: focusPaneId is null on a fresh
    // window, and resolveFocusedPane puts the first visible pane on the stage.
    expect(focusedForReclaim(null, 'pane-a', 'pane-a')).toBe(true)
  })

  it('is the pane on screen when the request points somewhere else', () => {
    // A minimized or out-of-workspace request is replaced, and the substitute
    // is what the user is looking at.
    expect(focusedForReclaim('pane-minimized', 'pane-a', 'pane-a')).toBe(true)
  })

  it('still covers a request the resolver had to substitute for', () => {
    // The docked pane keeps its protection: the user put it there deliberately
    // and the reclaim would be just as much of a surprise on the way back.
    expect(focusedForReclaim('pane-minimized', 'pane-a', 'pane-minimized')).toBe(true)
  })

  it('is no other pane', () => {
    expect(focusedForReclaim('pane-a', 'pane-a', 'pane-b')).toBe(false)
    expect(focusedForReclaim(null, null, 'pane-b')).toBe(false)
  })

  it('blocks the reclaim it feeds', () => {
    // The two halves joined up: what this answers is the `focused` field, and
    // a true there is what refuses an otherwise perfectly reclaimable pane.
    const onScreen = idleForHours({
      focused: focusedForReclaim(null, 'pane-a', 'pane-a'),
    })
    expect(reclaimBlockedBy(onScreen, THRESHOLD, NOW)).toBe('focused')

    const offScreen = idleForHours({
      focused: focusedForReclaim(null, 'pane-a', 'pane-b'),
    })
    expect(reclaimBlockedBy(offScreen, THRESHOLD, NOW)).toBeNull()
  })
})

// Pressing "reclaim now" answers the question the timer exists to answer, so
// the age check is the only guard it skips. Everything else still refuses.
describe('manual reclaim (RECLAIM_NOW_THRESHOLD_MS)', () => {
  it('reclaims a pane that just went idle', () => {
    const justIdle = idleForHours({ lastTouchedAt: NOW - 1_000 })
    expect(reclaimBlockedBy(justIdle, RECLAIM_NOW_THRESHOLD_MS, NOW)).toBeNull()
  })

  it.each([
    ['focused', { focused: true }],
    ['not-idle', { displayStatus: 'awaiting' }],
    ['has-draft', { hasDraft: true }],
    ['no-resume-id', { resumeSessionId: '' }],
    ['never-touched', { lastTouchedAt: 0 }],
    ['loop-active', { loopActive: true }],
  ] as const)('still refuses a pane that is %s', (reason, over) => {
    const pane = idleForHours({ lastTouchedAt: NOW - 1_000, ...over })
    expect(reclaimBlockedBy(pane, RECLAIM_NOW_THRESHOLD_MS, NOW)).toBe(reason)
  })
})

// Reclaiming panes the user picked out one by one: focus no longer refuses,
// because picking the pane is the asking. Everything else still does.
describe('namedReclaimBlockedBy', () => {
  it('reclaims the focused pane', () => {
    const pane = idleForHours({ lastTouchedAt: NOW - 1_000, focused: true })
    expect(namedReclaimBlockedBy(pane, NOW)).toBeNull()
  })

  it.each([
    ['not-idle', { displayStatus: 'awaiting' }],
    ['has-draft', { hasDraft: true }],
    ['no-resume-id', { resumeSessionId: '' }],
    ['loop-active', { loopActive: true }],
    ['has-queued-messages', { hasQueuedMessages: true }],
  ] as const)('still refuses a focused pane that is %s', (reason, over) => {
    const pane = idleForHours({ lastTouchedAt: NOW - 1_000, focused: true, ...over })
    expect(namedReclaimBlockedBy(pane, NOW)).toBe(reason)
  })
})

// The backend closing a stopped webhook run's pane still on a prompt nobody
// answered (0.2.54 Linux VM, f2ceec56f a2): what keeps a pane in use no longer
// counts; what keeps its record resumable still does.
describe('forcedReclaimBlockedBy', () => {
  it.each([
    ['awaiting', { displayStatus: 'awaiting' }],
    ['stopped', { displayStatus: 'stopped' }],
    ['focused', { focused: true }],
    ['mid-turn', { turnInFlight: true }],
    ['holding a draft', { hasDraft: true }],
  ] as const)('reclaims a pane that is %s', (_label, over) => {
    expect(forcedReclaimBlockedBy(idleForHours({ lastTouchedAt: NOW - 1_000, ...over }), NOW)).toBeNull()
  })

  it.each([
    ['no-resume-id', { resumeSessionId: '' }],
    ['rebuilding', { rebuilding: true }],
    ['not-realized', { realized: false }],
    ['has-queued-messages', { hasQueuedMessages: true }],
    ['stage-watched', { stageWatched: true }],
  ] as const)('still refuses a pane that is %s', (reason, over) => {
    expect(forcedReclaimBlockedBy(idleForHours({ displayStatus: 'awaiting', ...over }), NOW)).toBe(reason)
  })
})

// A chat's "Reclaim anyway" (12-17: a pane on Claude Code's resume menu could
// be neither brought back nor reclaimed from the chat): only being on a menu
// or on screen gives way.
describe('chatForcedReclaimBlockedBy', () => {
  it.each([
    ['on a menu', { displayStatus: 'awaiting' }],
    ['on screen', { focused: true }],
    ['on a menu and on screen', { displayStatus: 'awaiting', focused: true }],
  ] as const)('reclaims a pane that is %s', (_label, over) => {
    expect(chatForcedReclaimBlockedBy(idleForHours({ lastTouchedAt: NOW - 1_000, ...over }), NOW)).toBeNull()
  })

  it.each([
    ['not-idle', { displayStatus: 'running' }],
    ['mid-turn', { displayStatus: 'awaiting', turnInFlight: true }],
    ['has-draft', { focused: true, hasDraft: true }],
    ['has-queued-messages', { displayStatus: 'awaiting', hasQueuedMessages: true }],
    ['rebuilding', { displayStatus: 'awaiting', rebuilding: true }],
    ['stage-watched', { displayStatus: 'awaiting', stageWatched: true }],
    ['no-resume-id', { displayStatus: 'awaiting', resumeSessionId: '' }],
  ] as const)('still refuses a pane that is %s', (reason, over) => {
    expect(chatForcedReclaimBlockedBy(idleForHours(over), NOW)).toBe(reason)
  })
})

describe('idleReclaimThresholdMs', () => {
  it('reads the stored minutes', () => {
    expect(idleReclaimThresholdMs('60')).toBe(60 * 60_000)
  })

  // A stored value below the floor would turn the sweep into "reclaim as soon
  // as the user stops typing", which is the failure this setting must not have.
  it('clamps an unreasonably small value up to the floor', () => {
    expect(idleReclaimThresholdMs('1')).toBe(IDLE_RECLAIM_MIN_MINUTES * 60_000)
    expect(idleReclaimThresholdMs('0')).toBe(IDLE_RECLAIM_MIN_MINUTES * 60_000)
  })

  it('falls back to the default when the stored value is not a number', () => {
    expect(idleReclaimThresholdMs('')).toBe(IDLE_RECLAIM_DEFAULT_MINUTES * 60_000)
    expect(idleReclaimThresholdMs('later')).toBe(IDLE_RECLAIM_DEFAULT_MINUTES * 60_000)
  })
})

// "Never" has to be a word rather than a number, because every number here is
// a duration the floor clamps — '0' means fifteen minutes, not off.
describe('never', () => {
  it('recognises the sentinel, and nothing else', () => {
    expect(idleReclaimDisabled(IDLE_RECLAIM_NEVER)).toBe(true)
    expect(idleReclaimDisabled('Never')).toBe(true)
    expect(idleReclaimDisabled(' never ')).toBe(true)
    for (const stored of ['15', '30', '60', '180', '480', '0', '', 'later']) {
      expect(idleReclaimDisabled(stored), stored).toBe(false)
    }
  })

  // The sweep checks idleReclaimDisabled and returns before it measures ages.
  // This is the backstop for a caller that does not: an unreachable threshold
  // reclaims nothing, where the old non-numeric fallback would have reclaimed
  // on the 30-minute default the user just switched off.
  it('answers with a threshold no pane can ever reach', () => {
    expect(idleReclaimThresholdMs(IDLE_RECLAIM_NEVER)).toBe(Number.POSITIVE_INFINITY)
  })

  it('refuses a pane idle for a century as too recent', () => {
    const ancient = idleForHours({ lastTouchedAt: NOW - 100 * 365 * 24 * 60 * 60_000 })
    expect(reclaimBlockedBy(ancient, idleReclaimThresholdMs(IDLE_RECLAIM_NEVER), NOW))
      .toBe('too-recent')
  })

  // The setting is about the timer. Pressing "reclaim now" is the user asking
  // by name, and never was never an answer to that question.
  it('leaves manual reclaim working', () => {
    const justIdle = idleForHours({ lastTouchedAt: NOW - 1_000 })
    expect(reclaimBlockedBy(justIdle, RECLAIM_NOW_THRESHOLD_MS, NOW)).toBeNull()
  })
})

// Settings → Resource limits: "also reclaim the focused pane after N hours".
// Each workspace window keeps one pane focused, so with the guard above that
// pane is never reclaimed however long it sits — commander panes stayed up for
// 12+ hours. The option is off by default (today's behavior), and when on it
// lifts only the focus guard: every other reason still holds.
describe('focusedReclaimBlockedBy', () => {
  const HOUR = 60 * 60_000

  it('keeps the focused pane when the option is off', () => {
    const pane = idleForHours({ focused: true, lastTouchedAt: NOW - 99 * HOUR })
    expect(focusedReclaimBlockedBy(pane, THRESHOLD, 0, NOW)).toBe('focused')
  })

  it('reclaims a focused pane untouched for longer than the option', () => {
    const pane = idleForHours({ focused: true, lastTouchedAt: NOW - 4 * HOUR })
    expect(focusedReclaimBlockedBy(pane, THRESHOLD, 2 * HOUR, NOW)).toBeNull()
  })

  it('keeps a focused pane touched more recently than the option', () => {
    const pane = idleForHours({ focused: true, lastTouchedAt: NOW - 1 * HOUR })
    expect(focusedReclaimBlockedBy(pane, THRESHOLD, 2 * HOUR, NOW)).toBe('focused')
  })

  it('still refuses for every other reason', () => {
    const awaiting = idleForHours({ focused: true, displayStatus: 'awaiting', lastTouchedAt: NOW - 9 * HOUR })
    expect(focusedReclaimBlockedBy(awaiting, THRESHOLD, 2 * HOUR, NOW)).toBe('not-idle')
    const draft = idleForHours({ focused: true, hasDraft: true, lastTouchedAt: NOW - 9 * HOUR })
    expect(focusedReclaimBlockedBy(draft, THRESHOLD, 2 * HOUR, NOW)).toBe('has-draft')
  })

  it('treats no signal at all as not old', () => {
    const pane = idleForHours({ focused: true, lastTouchedAt: 0 })
    expect(focusedReclaimBlockedBy(pane, THRESHOLD, 2 * HOUR, NOW)).toBe('focused')
  })

  it('leaves unfocused panes to the normal rule', () => {
    const pane = idleForHours({ lastTouchedAt: NOW - 3 * HOUR })
    expect(focusedReclaimBlockedBy(pane, THRESHOLD, 0, NOW)).toBe(reclaimBlockedBy(pane, THRESHOLD, NOW))
  })
})

// 0.2.60: a newer conversation goes on without the pane.
describe('a pane a newer conversation went on without', () => {
  const pane = idleForHours({ sessionDrifted: true })

  it('is kept by the three reclaims nobody asked for', () => {
    expect(focusedReclaimBlockedBy(pane, THRESHOLD, 0, NOW)).toBe('session-drifted')
    expect(autoReclaimBlockedBy(pane, 10, NOW)).toBe('session-drifted')
    expect(stageReclaimBlockedBy(pane, NOW)).toBe('session-drifted')
    expect(stageReclaimBlockedBy(idleForHours(), NOW)).toBeNull()
    // A stage's pane is judged as before otherwise.
    expect(stageReclaimBlockedBy(idleForHours({ focused: true, sessionDrifted: true }), NOW)).toBe('focused')
  })

  it('goes when the user, a tool or a chat asks for it', () => {
    expect(reclaimBlockedBy(pane, RECLAIM_NOW_THRESHOLD_MS, NOW)).toBeNull()
    expect(namedReclaimBlockedBy(pane, NOW)).toBeNull()
    expect(forcedReclaimBlockedBy(pane, NOW)).toBeNull()
    expect(chatForcedReclaimBlockedBy(pane, NOW)).toBeNull()
  })
})

// Memory auto-reclaim (plan mac-1129_572d9a, S2): the backend decides when, the
// window decides which. Every pane the user may still be using is kept, each
// for its own reason, however long it has been quiet.
describe('autoReclaimBlockedBy', () => {
  const TEN = 10

  it('takes a pane that is idle, done and quiet for longer than idleMinutes', () => {
    expect(autoReclaimBlockedBy(idleForHours(), TEN, NOW)).toBeNull()
  })

  it.each([
    ['working', { displayStatus: 'running' }, 'not-idle'],
    ['waiting on the user to answer', { displayStatus: 'awaiting' }, 'not-idle'],
    ['running a loop', { loopActive: true }, 'loop-active'],
    ['focused', { focused: true }, 'focused'],
    ['holding unsent input', { hasDraft: true }, 'has-draft'],
    ['holding queued messages', { hasQueuedMessages: true }, 'has-queued-messages'],
    ['still owing its parent a report', { spawnReportPending: true }, 'spawn-report-pending'],
    ['watched by a pipeline stage', { stageWatched: true }, 'stage-watched'],
    ['not resumable', { resumeSessionId: '' }, 'no-resume-id'],
    ['already a card', { realized: false }, 'not-realized'],
  ] as const)('keeps a pane %s', (_what, over, reason) => {
    expect(autoReclaimBlockedBy(idleForHours(over), TEN, NOW)).toBe(reason)
  })

  it('keeps a pane touched within idleMinutes', () => {
    const recent = idleForHours({ lastTouchedAt: NOW - 9 * 60_000 })
    expect(autoReclaimBlockedBy(recent, TEN, NOW)).toBe('too-recent')
    expect(autoReclaimBlockedBy(recent, 5, NOW)).toBeNull()
  })

  it('never treats a junk idleMinutes as zero', () => {
    const recent = idleForHours({ lastTouchedAt: NOW - 30_000 })
    expect(autoReclaimBlockedBy(recent, 0, NOW)).toBe('too-recent')
    expect(autoReclaimBlockedBy(recent, Number.NaN, NOW)).toBe('too-recent')
  })
})

describe('background work keeps a pane from the automatic reclaims', () => {
  const probe = (work: number, ok = true): ReclaimProbe => ({
    probe_ok: ok,
    work: Array.from({ length: Math.min(work, 10) }, (_, i) => ({ pid: 100 + i, command: `node job${i}.js` })),
    alive: [],
    work_count: work,
    alive_count: work,
  })

  it('waits while the process tree shows work, whatever the screen says', () => {
    expect(liveWorkHold(probe(1), '')).toBe('live-children')
  })

  it('goes ahead when the tree shows none, even with a stale shell line on screen', () => {
    expect(liveWorkHold(probe(0), 'Baked for 3m 52s · done 2:17 · shell still running')).toBeNull()
  })

  it('falls back to the screen only when the tree could not be read', () => {
    expect(liveWorkHold(probe(0, false), 'Baked for 3m 52s · shell still running')).toBe('screen-shells')
    expect(liveWorkHold(null, '  ⏵⏵ bypass permissions on · 2 shells')).toBe('screen-shells')
  })

  // An unreadable tree is not an empty one (reclaim_guard.py): a reload left
  // every reattached pane unreadable, and reading that as "nothing running"
  // reclaimed seven working panes at once — their detached workers with them.
  // The backend found no live session under the pane's ids: its CLI has ended.
  it('goes ahead when the pane has no session left', () => {
    expect(liveWorkHold({ ...probe(0), no_session: true }, '> ')).toBeNull()
  })

  it('keeps the pane when the tree could not be read, whatever the screen says', () => {
    expect(liveWorkHold(probe(0, false), '> ')).toBe('probe-unreadable')
    expect(liveWorkHold(null, '> ')).toBe('probe-unreadable')
    expect(liveWorkHold(null, '')).toBe('probe-unreadable')
  })

  it('recognises the shell hints the CLI prints', () => {
    expect(screenShowsLiveShells('1 shell')).toBe(true)
    expect(screenShowsLiveShells('3 background shells')).toBe(true)
    expect(screenShowsLiveShells('shells still running')).toBe(true)
    expect(screenShowsLiveShells('open a shell here')).toBe(false)
  })

  it('names the processes and how many more there are', () => {
    expect(describeProcesses(probe(12).work, 12)).toMatch(/^100 node job0\.js; .*\(\+2 more\)$/)
    expect(describeProcesses([], 0)).toBe('none')
  })
})

// The timed sweep runs every 60s; a pane kept for the same reason must not add
// a ledger entry each round, only when the reason changes.
describe('createReclaimSkipLog', () => {
  it('reports a reason once, and again only when it changes', () => {
    const log = createReclaimSkipLog()
    expect(log.note('a', 'focused')).toBe(true)
    expect(log.note('a', 'focused')).toBe(false)
    expect(log.note('a', 'focused')).toBe(false)
    expect(log.note('a', 'too-recent')).toBe(true)
    expect(log.note('a', 'too-recent')).toBe(false)
    expect(log.note('b', 'too-recent')).toBe(true)
  })

  // A busy pane flips between not-idle and too-recent every turn; now that both
  // are recorded, that flip must not add two entries per turn.
  it('takes not-idle and too-recent as one reason, a pane in use', () => {
    const log = createReclaimSkipLog()
    expect(log.note('a', 'not-idle')).toBe(true)
    expect(log.note('a', 'too-recent')).toBe(false)
    expect(log.note('a', 'not-idle')).toBe(false)
    expect(log.note('a', 'has-draft')).toBe(true)
    expect(log.note('a', 'too-recent')).toBe(true)
  })

  // Review M1: a commander pane kept for focus at 5 minutes idle wrote an info
  // breadcrumb, and that entry took the slot, so at 12 hours idle — the case
  // n12 is about — the warn never reached the ledger.
  it('writes the same reason again once it moves from info to warn', () => {
    const log = createReclaimSkipLog()
    expect(log.note('a', 'focused', 'info')).toBe(true)
    expect(log.note('a', 'focused', 'info')).toBe(false)
    expect(log.note('a', 'focused', 'warn')).toBe(true)
    expect(log.note('a', 'focused', 'warn')).toBe(false)
  })

  it('forgets a reclaimed pane and prunes closed ones', () => {
    const log = createReclaimSkipLog()
    log.note('a', 'focused')
    log.note('b', 'focused')
    log.forget('a')
    expect(log.note('a', 'focused')).toBe(true)
    log.prune(new Set(['a']))
    expect(log.note('b', 'focused')).toBe(true)
    expect(log.note('a', 'focused')).toBe(false)
  })
})

describe('describeReclaimSkip', () => {
  it('names the pane, the reason, the idle minutes and the threshold', () => {
    const now = 100 * 60_000
    expect(describeReclaimSkip('rB', 'focused', now - 42 * 60_000 - 5_000, 15 * 60_000, now))
      .toBe('idle-sweep: kept rB — focused; idle 42 min, threshold 15 min')
    expect(describeReclaimSkip('rB', 'never-touched', 0, 30 * 60_000, now))
      .toBe('idle-sweep: kept rB — never-touched; idle never touched, threshold 30 min')
  })

  it('names the reclaim that kept it', () => {
    const now = 100 * 60_000
    expect(describeReclaimSkip('rB', 'no-resume-id', now - 3 * 60_000, 30 * 60_000, now, 'memory-auto-reclaim'))
      .toBe('memory-auto-reclaim: kept rB — no-resume-id; idle 3 min, threshold 30 min')
  })
})

// The Settings toggle stores '1'/'0'; ui.settings.set from a script or an agent
// stores JSON. Both must mean the same thing, and a missing value means on.
describe('idleReclaimSwitchOn', () => {
  it('reads JSON true and the toggle\'s "1" alike as on, and missing as on', () => {
    expect(idleReclaimSwitchOn(true)).toBe(true)
    expect(idleReclaimSwitchOn('1')).toBe(true)
    expect(idleReclaimSwitchOn(null)).toBe(true)
    expect(idleReclaimSwitchOn(undefined)).toBe(true)
  })

  it('reads every spelling of off as off', () => {
    for (const off of [false, 0, '0', 'false']) expect(idleReclaimSwitchOn(off)).toBe(false)
  })
})

describe('a threshold stored as a JSON number', () => {
  it('is read, not thrown on', () => {
    expect(idleReclaimThresholdMs(15 as unknown as string)).toBe(15 * 60_000)
    expect(idleReclaimDisabled(15 as unknown as string)).toBe(false)
  })
})

// Every kept pane leaves a trace (0-2-54_155c0b n12: a pane kept for being in
// use, or kept before its threshold, left nothing, so "why was it not
// reclaimed" could not be answered). Only the level differs: a pane quiet past
// the threshold yet still kept goes to the ledger (warn); a pane in use, or one
// not yet due, is a breadcrumb (info) in the window's own buffer.
describe('reclaimSkipLevel', () => {
  const now = 100 * 60_000
  const threshold = 15 * 60_000

  it('sends a pane past the threshold, or never touched, kept for another reason to the ledger', () => {
    expect(reclaimSkipLevel('focused', now - 20 * 60_000, threshold, now)).toBe('warn')
    expect(reclaimSkipLevel('has-queued-messages', now - threshold, threshold, now)).toBe('warn')
    expect(reclaimSkipLevel('never-touched', 0, threshold, now)).toBe('warn')
  })

  it('still records a pane in use, or not yet due, as a breadcrumb', () => {
    expect(reclaimSkipLevel('too-recent', now - 5 * 60_000, threshold, now)).toBe('info')
    expect(reclaimSkipLevel('not-idle', now - 40 * 60_000, threshold, now)).toBe('info')
    expect(reclaimSkipLevel('focused', now - 5 * 60_000, threshold, now)).toBe('info')
    expect(reclaimSkipLevel('no-resume-id', now - 5 * 60_000, threshold, now)).toBe('info')
  })
})

describe('reclaimDraftHeld — unsent text kept however long ago it was typed', () => {
  // VM 0.2.55 D11: "draft not sent" typed at 01:47, reclaimed at 02:03:51.
  // The delivery gate's hasDraft stops counting a minute after the last key,
  // and the sweep only acts 15+ minutes after it, so the old guard never held.
  const HOUR = 60 * 60_000
  const held = (over: Partial<Parameters<typeof reclaimDraftHeld>[0]>): boolean =>
    reclaimDraftHeld({ draft: '', box: null, navideTypedLast: false, lastKeyAt: NOW - 20 * 60_000, now: NOW, ...over })

  it('holds a tracked draft the input box still shows', () => {
    expect(held({ draft: 'draft not sent', box: 'draft not sent' })).toBe(true)
  })

  it('holds a collapsed paste of the user even with nothing tracked', () => {
    // A multi-line paste ending in a newline leaves the tracker empty and the
    // box showing only the placeholder.
    expect(held({ draft: '', box: '[Pasted text #1 +12 lines]' })).toBe(true)
  })

  it('does not hold a collapsed paste Navide typed', () => {
    expect(held({ draft: '', box: '[Pasted text #1 +12 lines]', navideTypedLast: true })).toBe(false)
  })

  it('does not hold an empty box, whatever was tracked', () => {
    expect(held({ draft: '', box: '' })).toBe(false)
    expect(held({ draft: 'draft not sent', box: '' })).toBe(false)
  })

  it.each([
    ['words around a collapsed paste', 'look at this and fix it', 'look at [Pasted text #1 +12 lines] and fix it'],
    ['words around a paste, nothing tracked', '', 'look at [Pasted text #1 +12 lines]'],
    ['a paste a narrow pane clips', '', 'look at [Pasted text #1 +1'],
    ['an image alone', '', '[Image #1]'],
    ['a line edited in the middle', 'draft not sent', 'draft surely not se nt'],
  ])('holds %s, just typed or long ago', (_what, draft, box) => {
    for (const ago of [30_000, 20 * 60_000, 5 * HOUR]) {
      expect(held({ draft, box, lastKeyAt: NOW - ago })).toBe(true)
    }
    const pane = idleForHours({ hasDraft: held({ draft, box }) })
    expect(reclaimBlockedBy(pane, THRESHOLD, NOW)).toBe('has-draft')
  })

  type Runs = [text: string, style: string][]
  const SUGGESTION: Runs = [['❯ ', ''], ['r', 'color:#000'], ['un the tests', 'opacity:0.5']]
  const LINE: Runs = [['─'.repeat(20), '']]
  const drawn = (...rows: Runs[]) => () => [LINE, ...rows].map((runs) => ({ runs: runs.map(([text, style]) => ({ text, style })) }))

  it('after a reload, holds a line typed before it but not a suggestion of the CLI', () => {
    const after = (...rows: Runs[]) => held({ box: 'run the tests', lastKeyAt: 0, reattached: true, styledRows: drawn(...rows) })
    expect(after([['❯ run the tests', '']])).toBe(true)
    expect(after(SUGGESTION)).toBe(false)
    // Its first line left blank.
    expect(after([['❯ ', '']], [['  run the tests', '']])).toBe(true)
    // What is under the box is not in it.
    expect(after(SUGGESTION, LINE, [['  ? for shortcuts', '']])).toBe(false)
    // Its last line is a lone ">", which is no prompt.
    expect(after([['❯ run the tests', '']], [['  >', '']], LINE)).toBe(true)
  })

  it('does not take a suggestion of the CLI for a tracked line it no longer reads as', () => {
    const now = (draft: string, ...rows: Runs[]) => held({ draft, box: 'run the tests', styledRows: drawn(...rows) })
    // Answers to menus pile up in the tracker, and nothing clears them.
    expect(now('yyy', SUGGESTION)).toBe(false)
    expect(now('run all the tests', [['❯ run the tests', '']])).toBe(true)
    expect(held({ draft: 'run all the tests', box: 'run the tests', styledRows: () => [] })).toBe(true) // the rows cannot be read
  })

  it('does not hold a line the CLI put back that nobody typed here', () => {
    expect(held({ draft: '', box: 'something else entirely' })).toBe(false)
    expect(held({ draft: 'y', box: 'something else entirely' })).toBe(false)
  })

  it('holds a tracked draft when no input box can be read (other CLIs)', () => {
    expect(held({ draft: 'draft not sent', box: null })).toBe(true)
  })

  it('stops holding an unverifiable draft four hours after the last key', () => {
    expect(held({ draft: 'draft not sent', box: null, lastKeyAt: NOW - 4 * HOUR + 60_000 })).toBe(true)
    expect(held({ draft: 'draft not sent', box: null, lastKeyAt: NOW - 4 * HOUR })).toBe(false)
    expect(held({ draft: 'draft not sent', box: null, lastKeyAt: 0 })).toBe(false)
  })

  it('keeps holding it for a reclaim that gives old drafts no limit', () => {
    const old = { lastKeyAt: NOW - 90 * HOUR, keepOld: true }
    expect(held({ draft: 'draft not sent', box: null, ...old })).toBe(true)
    // The box still decides where it can be read, and an answer is no draft.
    expect(held({ draft: 'draft not sent', box: '', ...old })).toBe(false)
    expect(held({ draft: 'y', box: null, ...old })).toBe(false)
  })

  it('does not hold a single-key answer the CLI consumed', () => {
    expect(held({ draft: '1', box: null })).toBe(false)
    expect(held({ draft: 'y', box: '' })).toBe(false)
  })

  it('holds a two-character CJK draft', () => {
    expect(held({ draft: '好的', box: null })).toBe(true)
    expect(held({ draft: '好的', box: '好的' })).toBe(true)
  })

  it('keeps a pane idle past the threshold when its draft is still in the box', () => {
    const pane = idleForHours({ hasDraft: held({ draft: 'draft not sent', box: 'draft not sent' }) })
    expect(reclaimBlockedBy(pane, THRESHOLD, NOW)).toBe('has-draft')
    expect(namedReclaimBlockedBy(pane, NOW)).toBe('has-draft')
  })
})

// A reload empties everything the window held in memory about its panes — who
// is mid-turn, who typed what — and dates each reattached pane from its PTY's
// silence, so every pane quiet for the threshold looked reclaimable on the
// first round. The timed sweep waits one threshold from the window's load.
describe('the timed sweep after the window loads', () => {
  const LOADED = NOW - 60_000

  it('holds for one threshold after the load', () => {
    expect(idleSweepHeldAfterLoad(LOADED, THRESHOLD, LOADED)).toBe(true)
    expect(idleSweepHeldAfterLoad(LOADED, THRESHOLD, LOADED + 60_000)).toBe(true)
    expect(idleSweepHeldAfterLoad(LOADED, THRESHOLD, LOADED + THRESHOLD - 1)).toBe(true)
  })

  it('runs once a threshold has passed', () => {
    expect(idleSweepHeldAfterLoad(LOADED, THRESHOLD, LOADED + THRESHOLD)).toBe(false)
  })
})

describe('heldIdleMs: panes an automatic reclaim leaves longer', () => {
  const MIN = 60_000

  it('gives a chat-bound pane an hour and one that just talked to a pane half an hour', () => {
    expect(heldIdleMs(true, null, NOW)).toBe(60 * MIN)
    expect(heldIdleMs(true, NOW - MIN, NOW)).toBe(60 * MIN)
    expect(heldIdleMs(false, NOW - 29 * MIN, NOW)).toBe(30 * MIN)
  })

  it('leaves everything else to the time the user set', () => {
    expect(heldIdleMs(false, null, NOW)).toBe(0)
    expect(heldIdleMs(false, NOW - 30 * MIN, NOW)).toBe(0)
  })
})
