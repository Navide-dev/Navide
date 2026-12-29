// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { mount } from '@vue/test-utils'
import ts from 'typescript'
import { describe, expect, it, vi } from 'vitest'
import NewerConversationCard from '../NewerConversationCard.vue'
import NewerConversationsBar from '../NewerConversationsBar.vue'
import RestoredPanePlaceholder from '../RestoredPanePlaceholder.vue'
import type { ConversationBadge, NewerCardMode, NewerCardState } from '../../lib/newerConversations'
import { createPaidMenuGuard } from '../../lib/paidMenuGuard'
import { consumedDeliveryInFlight, messagingGateStatus, quietTurnInFlight } from '../../lib/agentMessaging'
import { screenShowsLimitMenu, screenShowsUserDialog } from '../../lib/claudeLimitMenu'
import { _resetMessagingForTest, useAgentMessaging } from '../../composables/useAgentMessaging'
import { useNewerConversations } from '../../composables/useNewerConversations'

const global = { mocks: { $t: (key: string) => key } }

function card(mode: NewerCardMode, newer: string[], over: Partial<NewerCardState> = {}): NewerCardState {
  const row = (session_id: string, hour: number) => ({ session_id, last_at: `2026-12-25T${String(hour).padStart(2, '0')}:00:00Z` })
  return {
    entry: { pane_id: 'p', current: row('old', 2), newer: newer.map((id, i) => row(id, 20 - i)) },
    mode, askedOn: 'old', texts: { a: 'all done' }, busy: false, error: '', heldBy: '', ...over,
  }
}
const at = (state: NewerCardState, running = true) =>
  mount(NewerConversationCard, { props: { paneId: 'p', card: state, running }, global })

describe('NewerConversationsBar', () => {
  const bar = (count: number, canTakeAll: boolean, left = false) =>
    mount(NewerConversationsBar, { props: { count, canTakeAll, left, busy: false }, global })

  it('offers all at once from two panes on, when some have just one to go on in', async () => {
    const w = bar(3, true)
    expect(w.text()).toBe('pane.newer.barpane.newer.take-allpane.newer.look-each')
    await w.get('[data-testid="newer-take-all"]').trigger('click')
    await w.get('[data-testid="newer-look"]').trigger('click')
    expect(w.emitted('take-all')).toHaveLength(1)
    expect(w.emitted('look')).toHaveLength(1)
    expect(bar(1, true).text()).toBe('pane.newer.barpane.newer.look')
  })

  it('says what is left to choose after that', () => {
    expect(bar(2, false, true).text()).toBe('pane.newer.bar-leftpane.newer.look-each')
    expect(bar(2, true, true).text()).toContain('pane.newer.take-all') // new ones came
  })
})

describe('NewerConversationCard', () => {
  it('offers one newer conversation, with its last sentence', async () => {
    const w = at(card('offer', ['a']))
    expect(w.text()).toContain('pane.newer.title')
    expect(w.text()).toContain('all done')
    await w.get('[data-testid="newer-continue"]').trigger('click')
    await w.get('[data-testid="newer-keep"]').trigger('click')
    expect(w.emitted('choose')).toEqual([['a']])
    expect(w.emitted('keep')).toHaveLength(1)
  })

  it('picks nothing for the user: the button waits for a choice', async () => {
    const w = at(card('pick', ['a']))
    const use = w.get('[data-testid="newer-use"]')
    expect(w.findAll('input:checked')).toHaveLength(0)
    expect(use.attributes('disabled')).toBeDefined()
    await w.findAll('input')[0].setValue() // latest first
    expect(use.attributes('disabled')).toBeUndefined()
    await use.trigger('click')
    expect(w.emitted('choose')).toEqual([['a']])
  })

  it('goes from several to the list, and lists more than five on request', async () => {
    const w = at(card('several', ['a', 'b', 'c', 'd', 'e', 'f']))
    expect(w.findAll('input')).toHaveLength(0)
    await w.get('[data-testid="newer-pick"]').trigger('click')
    const listed = () => w.findAll('input').map((input) => input.attributes('value'))
    expect(listed()).toEqual(['a', 'b', 'c', 'd', 'old']) // the pane's own always in sight
    await w.get('.newer-more').trigger('click')
    expect(listed()).toEqual(['a', 'b', 'c', 'd', 'e', 'f', 'old'])
    expect(w.emitted('more')).toHaveLength(1)
  })

  it('opens the list when the menu asks for it over an open card', async () => {
    const w = at(card('offer', ['a']))
    expect(w.findAll('input')).toHaveLength(0)
    await w.setProps({ card: card('pick', ['a', 'b']) })
    expect(w.findAll('input')).toHaveLength(3)
  })

  it('says it waits for the pane only where a CLI is running', () => {
    expect(at(card('pick', ['a'])).text()).toContain('pane.newer.when-free')
    expect(at(card('pick', ['a']), false).text()).not.toContain('pane.newer.when-free')
  })

  it('says so when there is nothing to switch to, and shows a refusal', () => {
    const none = at(card('none', []))
    expect(none.text()).toContain('pane.newer.none')
    expect(none.find('.nv-btn').exists()).toBe(false)
    expect(at(card('offer', ['a'], { error: 'held' })).get('[role="alert"]').text()).toBe('pane.newer.error-held')
  })
})

describe('a placeholder with other conversations', () => {
  const placeholder = (badge: ConversationBadge | null, state: NewerCardState | null) =>
    mount(RestoredPanePlaceholder, {
      props: {
        paneId: 'p', title: 'Planning',
        conversation: { badge, card: state, running: false, switchTo() {}, choose() {}, keep() {}, more() {}, close() {} },
      },
      global,
    })

  it('shows one badge at a time', () => {
    const texts = (badge: ConversationBadge | null) => placeholder(badge, null).findAll('.interrupted-mark').map((b) => b.text())
    expect(texts('newer')).toEqual(['pane.newer.title'])
    expect(texts('chosen')).toEqual(['pane.newer.chosen-badge'])
    expect(texts(null)).toEqual([])
  })

  it('asks when the badge is clicked, without opening the pane', async () => {
    const w = placeholder('newer', null)
    const badge = w.get('.interrupted-mark')
    expect(badge.attributes('title')).toBe('pane.newer.badge-tooltip')
    await badge.trigger('click')
    expect(w.emitted('session-drift')).toHaveLength(1)
    expect(w.emitted('activate')).toBeUndefined()
  })

  it('still opens by a click beside the card, never by one on it', async () => {
    const w = placeholder('newer', card('offer', ['a']))
    await w.get('[data-testid="newer-card"]').trigger('click')
    expect(w.emitted('activate')).toBeUndefined()
    await w.trigger('click')
    await w.get('.resume-prompt').trigger('click')
    expect(w.emitted('activate')).toHaveLength(2)
  })

  it('waits for an answer on its way before it opens', async () => {
    const w = placeholder('newer', card('offer', ['a'], { busy: true }))
    await w.trigger('click')
    await w.get('.resume-prompt').trigger('click')
    expect(w.emitted('activate')).toBeUndefined()
  })

  it('takes the card away while the pane opens', async () => {
    const w = placeholder('newer', card('offer', ['a']))
    await w.setProps({ realizing: true })
    expect(w.find('[data-testid="newer-card"]').exists()).toBe(false)
  })
})

// App is read as source, like the other App.*.test.ts files.
describe('App', () => {
  const app = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8').replace(/\r\n/g, '\n')
  const block = (start: string, end = '\n}\n'): string => {
    const from = app.indexOf(start)
    expect(from, start).toBeGreaterThan(-1)
    return app.slice(from, app.indexOf(end, from))
  }

  it('answers a chat for the pane it names, by the id the pane has afterwards', async () => {
    const source = `const run = ${block("async (args) => {\n  const a = (args ?? {}) as { paneId: string; currentSessionId",'\n})\n')}\n}`
    const js = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText
    const press = async (over: { listed?: boolean; found?: boolean; badge?: boolean; result?: string } = {}) => {
      const panes = { value: [{ id: 'p', session: 'old', workspacePath: '/ws', sessionDriftNotice: over.badge ?? true, formerPaneIds: ['before'] }] }
      const newerSessions = new Set(over.listed === false ? [] : ['old'])
      const answerFromChat = vi.fn(async () => {
        if (!over.result) Object.assign(panes.value[0], { id: 'p3', session: 'a', formerPaneIds: ['p2'] })
        return over.result ?? 'moved'
      })
      const scope = {
        panes, newerSessions,
        newerConversations: { answerFromChat },
        findNewerSessions: vi.fn(async () => { if (over.found) newerSessions.add('old') }),
        paneResumeSessionId: (p: { session: string }) => p.session,
        unknownPaneIdError: () => new Error('unknown'),
      }
      const run = new Function(...Object.keys(scope), `${js}\nreturn run`)(...Object.values(scope)) as (args: unknown) => Promise<unknown>
      return { scope, answerFromChat, run }
    }
    const args = { paneId: 'p', currentSessionId: 'old', newerSessionId: 'a', keep: false }

    const moved = await press()
    expect(await moved.run(args)).toEqual({ result: 'moved', paneId: 'p3' })
    expect(moved.answerFromChat).toHaveBeenCalledExactlyOnceWith('p', 'old', 'a', false)
    expect(moved.scope.findNewerSessions).not.toHaveBeenCalled()
    expect(await (await press({ result: 'waiting' })).run({ ...args, paneId: 'before' })).toEqual({ result: 'waiting', paneId: 'p' })
    // Not looked for yet in this window: looked for once, then answered.
    const late = await press({ listed: false, found: true, badge: false, result: 'kept' })
    expect(await late.run({ ...args, keep: true })).toEqual({ result: 'kept', paneId: 'p' })
    expect(late.scope.findNewerSessions).toHaveBeenCalledExactlyOnceWith('/ws')
    // Badged, but the list did not come: the button may be pressed again.
    const down = await press({ listed: false })
    expect(await down.run(args)).toEqual({ result: 'failed', paneId: 'p' })
    expect(down.answerFromChat).not.toHaveBeenCalled()
    await expect((await press()).run({ ...args, paneId: 'gone' })).rejects.toThrow('unknown')
  })

  it('moves a pane by itself only when nothing would be interrupted', () => {
    // The real function, with what it reads replaced.
    const js = ts.transpileModule(`${block('function paneRestartLosesNothing(')}\n}`, { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText
    const free = (status: string, over: { loop?: boolean; hold?: string; draft?: boolean; background?: boolean } = {}): boolean => {
      const scope = {
        panes: { value: [{ id: 'p', realized: true, loopActive: over.loop }] },
        paneRefs: { p: { displayStatus: status } },
        messagingHoldKey: () => over.hold ?? null,
        paneDraftHeldForReclaim: () => !!over.draft,
        paneBackgroundRunning: () => !!over.background,
        paneHasBackgroundTasks: () => false, userDialogShown: () => false,
        messagingGateStatus, paneQuietTurnInFlight: () => false, paneTurnActiveAt: new Map(),
      }
      return new Function(...Object.keys(scope), `${js}\nreturn paneRestartLosesNothing('p')`)(...Object.values(scope)) as boolean
    }
    expect(free('idle')).toBe(true)
    expect(free('exited')).toBe(true)
    for (const status of ['running', 'starting', 'awaiting']) expect(free(status), status).toBe(false)
    for (const over of [{ loop: true }, { hold: 'typing' }, { draft: true }, { background: true }]) expect(free('idle', over), JSON.stringify(over)).toBe(false)

    const wiring = block('const newerConversations = useNewerConversations({', '\n})\n')
    expect(wiring).toContain('stillFree: () => paneRestartLosesNothing(paneId)')
    expect(wiring).not.toContain('forceWhenRunning')
  })

  describe('from the badge to the message that waited', () => {
    /** One pane left behind on "old", its real gate for messages, and the real card. */
    function left(state = { free: true }) {
      const pane = {
        id: 'p', agentKey: 'claude', workspacePath: '/ws', realized: true,
        pinnedSessionId: 'old', sessionDriftNotice: true as boolean, chosenSessionId: undefined as string | undefined,
      }
      const newer = new Map([['old', card('offer', ['a']).entry]])
      const js = ts.transpileModule(['waitsForSessionChoice', 'deliveryHoldKey'].map((name) => `${block(`function ${name}(`)}\n}`).join('\n'), { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText
      const scope = {
        panes: { value: [pane] }, paneResumeSessionId: (p: typeof pane) => p.pinnedSessionId, newerSessions: newer, newerLooked: new Set(['/ws']),
        messagingHoldKey: () => null, switchPendingHolds: new Set(), hasQueuedModel: () => false,
        acpHandoffRefused: () => false, // no ACP pane here
        paidMenuOnScreen: () => false, paidGuard: createPaidMenuGuard({ agentKey: () => 'claude', screens: () => [''], onLeft: () => {} }), paneScreenAgentKey: () => 'claude', paneRefs: {}, AWAITING_SCREEN_LINES: 25, userDialogShown: () => false, limitMenuShown: () => false, paneVisibleScreen: () => '',
        readStartupPrompt: () => null, screenShowsResumeMenu: () => false, screenShowsLoginStep: () => false,
      }
      const hold = new Function(...Object.keys(scope), `${js}\nreturn deliveryHoldKey`)(...Object.values(scope)) as (id: string) => string | null
      const api = useNewerConversations({
        pane: (id) => id === 'p' ? { id, ended: false, name: 'Planning', workspacePath: '/ws', sessionId: pane.pinnedSessionId, realized: true, chosenSessionId: pane.chosenSessionId } : null,
        paneIds: () => ['p'],
        newer,
        send: async <T>() => ({ ok: true, restart_needed: true }) as T,
        setChosen: (_id, sessionId) => { pane.chosenSessionId = sessionId },
        settle: () => { pane.sessionDriftNotice = false },
        free: () => state.free,
        restart: async (_id, sessionId) => { Object.assign(pane, { pinnedSessionId: sessionId, chosenSessionId: undefined }); return undefined },
        open: async () => true, holder: () => '', notify: () => {},
      })
      return { pane, api, hold, state }
    }

    it('a click on the badge opens the card', async () => {
      const { api } = left()
      const w = mount(RestoredPanePlaceholder, {
        props: {
          paneId: 'p', title: 'Planning',
          conversation: { badge: 'newer', card: null, running: false, switchTo() {}, choose() {}, keep() {}, more() {}, close() {} },
          onSessionDrift: () => void api.open('p'),
        },
        global,
      })
      expect(w.find('[data-testid="newer-card"]').exists()).toBe(false)
      await w.get('.interrupted-mark').trigger('click')
      expect(api.cards.get('p')).toMatchObject({ mode: 'offer' })
      await w.setProps({ conversation: { ...w.props('conversation')!, card: api.cards.get('p')! } })
      expect(w.find('[data-testid="newer-continue"]').exists()).toBe(true)
      // The open pane and the placeholder both.
      expect(app.split('@session-drift="openNewerCard(p.id)"')).toHaveLength(3)
      expect(app).toContain('const openNewerCard = newerConversations.open')
    })

    it('what waited goes out once the pane is on the picked conversation, not before', async () => {
      const { pane, api, hold, state } = left({ free: false })
      _resetMessagingForTest()
      const heardOn: string[] = []
      const m = useAgentMessaging()
      m.configureMessaging({
        now: () => Date.now(), isPaneIdle: (id) => id !== 'p' || hold(id) === null, idleHoldKey: (id) => (id === 'p' ? hold(id) : null),
        // The sender is told at once that it waits: that one goes to its own pane.
        deliver: async (id) => { if (id === 'p') heardOn.push(pane.pinnedSessionId); return true },
      })
      m.registerPane('q', 'claude', 'sender')
      m.registerPane('p', 'claude', 'planning')
      m.sendMessage('sender', 'planning', 'please review')
      const settled = async () => { m.pump(); await new Promise((done) => setTimeout(done, 0)) }
      await settled()
      expect(heardOn).toEqual([])
      await api.open('p')
      await api.choose('p', 'a')
      await settled()
      expect(heardOn).toEqual([]) // picked, not moved: the pane is at work
      state.free = true
      api.tick()
      await settled()
      await settled()
      expect(heardOn).toEqual(['a'])
      _resetMessagingForTest()
    })
  })

  describe('waits for what the badge reads as idle', () => {
    // An idle badge and no hold on messages; the real functions tell the rest.
    const names = ['paneRestartLosesNothing', 'terminalTwins', 'panesOnCli', 'paneHasBackgroundTasks', 'paneQuietTurnInFlight', 'userDialogShown']
    const js = ts.transpileModule(names.map((name) => `${block(`function ${name}(`)}\n}`).join('\n'), { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText
    const free = (over: { tasks?: boolean; turnAt?: number; turnEndAt?: number; screen?: string; ref?: Record<string, unknown> } = {}): boolean => {
      const scope = {
        messagingGateStatus,
        panes: { value: [{ id: 'p', realized: true, agentKey: 'claude' }] },
        paneRefs: { p: { displayStatus: 'idle', ...over.ref, hasTrackedBackgroundTasks: () => !!over.tasks, readScreenTail: () => over.screen ?? '' } },
        messagingHoldKey: () => null, paneDraftHeldForReclaim: () => false,
        paneBackgroundRunning: () => false, // it stops counting work that printed nothing for 30 minutes
        paneIsDead: () => false, VENDORS_WITHOUT_TURN_END: new Set(), quietTurnInFlight, consumedDeliveryInFlight,
        paneLastActiveAt: new Map(), paneConsumedDelivery: new Map(), paneLoggedTurnEndAt: new Map(), paneTurnInterruptedAt: new Map(),
        paneTurnActiveAt: new Map([['p', over.turnAt ?? 0]]), paneTurnCompleteAt: new Map([['p', over.turnEndAt ?? 0]]),
        paneScreenAgentKey: () => 'claude', switchAsksQuestion: () => false, paneVisibleScreen: () => over.screen ?? '',
        screenShowsUserDialog, screenShowsLimitMenu, AWAITING_SCREEN_LINES: 25,
      }
      return new Function(...Object.keys(scope), `${js}\nreturn paneRestartLosesNothing('p')`)(...Object.values(scope)) as boolean
    }

    it('background work quiet for over 30 minutes', () => {
      expect(free()).toBe(true)
      expect(free({ tasks: true })).toBe(false)
    })

    it('a turn that has printed nothing for ten minutes, until it ends', () => {
      const turnAt = Date.now() - 600_000
      expect(free({ turnAt })).toBe(false)
      expect(free({ turnAt, turnEndAt: turnAt + 1 })).toBe(true)
    })

    it('a sign-in or payment dialog, until it is closed', () => {
      expect(free({ screen: ' Select login method:\n ❯ 1. Claude account\n   2. Console account\n' })).toBe(false)
      expect(free({ screen: ' Add credits\n Enter to confirm · Esc to cancel\n' })).toBe(false)
      expect(free({ screen: ' All done.\n' })).toBe(true)
    })

    it('goes on after a stop by another agent, never after one by the user', () => {
      const stopped = (by: string | null, liveStatus = 'idle') => ({ ref: { displayStatus: 'stopped', liveStatus, stoppedBy: by } })
      expect(free(stopped('agent'))).toBe(true)
      expect(free(stopped('user'))).toBe(false)
      expect(free(stopped(null))).toBe(false)
      expect(free({ ref: { displayStatus: 'idle', liveStatus: 'idle', stoppedBy: 'user', stopHeldForUser: true } })).toBe(false)
      // The stop did not land: the agent is still at work, printing or not.
      expect(free(stopped('agent', 'running'))).toBe(false)
      expect(free({ ...stopped('agent'), turnAt: Date.now() - 600_000 })).toBe(false)
    })
  })

  it('goes to a waiting pane from the line over the panes without opening its CLI', () => {
    expect(app.indexOf('<NewerConversationsBar')).toBeGreaterThan(app.indexOf('</StageTabBar>'))
    const look = block('function lookAtNextNewer(')
    expect(look).toContain('selectPane(id, { userInitiated: false, scrollIntoView: true })')
    expect(look).not.toContain('restorePane(')
  })

  it('takes any restart of the pane to the picked conversation', () => {
    expect(block('async function rebuildPaneViaResume(')).toContain('if (pane.chosenSessionId && !opts?.sessionId) opts = { ...opts, sessionId: freePickedSession(pane) }')
  })

  it('shows the card after a pane was reopened, unless the user always starts new', () => {
    expect(block('async function rebuildPaneViaResume(')).toContain('if (!fresh && !opts?.suppressBusyToast) void offerNewerAfterReopen(newId)')
    expect(block('async function performRealizeRestoredPane(')).toContain('if (isResume && !opts?.liveReattach && !aggregateReconnect) void offerNewerAfterReopen(newId)')
    expect(block('async function offerNewerAfterReopen(')).toContain('!newerConversationsAsked()')
    expect(block('function newerConversationsAsked(')).toContain("!== 'never'")
  })
})
