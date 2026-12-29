// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { beforeEach, describe, expect, it } from 'vitest'
import { createMockBackend, flush } from './mockBackend'
import { useChannels } from '../useChannels'
import { useAgentMessaging, _resetMessagingForTest, type MessagingDeps } from '../useAgentMessaging'

// An account switch restarts a pane "in place" through rebuildPaneViaResume:
// onKill(old, { keepInList: true }) and then spawnPane({ replacePaneId: old }),
// which mints a new pane id for the same resumed session. These pin the
// renderer half of the identity handoff.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function fnBody(name: string): string {
  const at = appSource.indexOf(`async function ${name}(`)
  expect(at).toBeGreaterThan(0)
  const next = appSource.indexOf('\nasync function ', at + 10)
  const nextSync = appSource.indexOf('\nfunction ', at + 10)
  const end = Math.min(...[next, nextSync].filter((i) => i > 0))
  return appSource.slice(at, end)
}

describe('chat binding follows a switch restart', () => {
  it('paneReplaced(old, new) asks the backend to rebind the chat', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('channels.list', { ok: true, enabled: true, platforms: [] })
    mock.setResponse('channels.bindings', {
      ok: true,
      bindings: [{ pane_id: 'old-1', platform: 'telegram', account: 'a', chat_id: '-100', thread_id: '7', title: 'Podcast' }],
    })
    mock.setResponse('channels.pairing.list', { ok: true, requests: [] })
    mock.setResponse('channels.allow.list', { ok: true, entries: [] })
    const store = useChannels(mock.backend)
    await flush()
    mock.sent.length = 0
    store.paneReplaced('old-1', 'new-2')
    expect(mock.sent).toEqual([
      expect.objectContaining({ type: 'channels.rebind', payload: { from_pane_id: 'old-1', to_pane_id: 'new-2' } }),
    ])
  })

  it('the rebuild path calls paneReplaced and does not park the binding', () => {
    // spawnPane's replacement branch rebinds; onKill parks only on a real close.
    expect(appSource).toContain('useChannels(backend).paneReplaced(opts.replacePaneId, id)')
    const rebuild = fnBody('rebuildPaneViaResume')
    expect(rebuild).toContain('await onKill(paneId, { markRemoved: false, force: true, keepInList: true })')
    expect(rebuild).toContain('replacePaneId: paneId')
    expect(fnBody('onKill')).toContain('if (markRemoved && !keepInList && !successor?.binding_moved) {\n    useChannels(backend).paneClosed(')
  })
})

describe('messaging identity across a switch restart', () => {
  let m: ReturnType<typeof useAgentMessaging>
  const idle = new Set<string>()
  const deps: MessagingDeps = {
    now: () => 1_000_000,
    deliver: async () => true,
    isPaneIdle: (paneId) => idle.has(paneId),
  }

  beforeEach(() => {
    _resetMessagingForTest()
    idle.clear()
    m = useAgentMessaging()
    m.configureMessaging(deps)
    m.registerPane('boss-1', 'claude', 'Boss')
    m.registerPane('old-1', 'claude', 'Podcast')
  })

  it('the replacement keeps the name, so a name-addressed message reaches it', () => {
    // spawnPane's order for a replacement: hand over, release, claim.
    m.handOverQueue('old-1', 'new-2')
    m.unregisterPane('old-1')
    expect(m.registerPane('new-2', 'claude', 'Podcast')).toBe('Podcast')
    expect(m.paneIdOf('Podcast')).toBe('new-2')
  })

  it('a queued message moves when handOverQueue runs before any release', () => {
    expect(m.sendMessage('Boss', 'Podcast', 'record ep 13').status).toBe('queued')
    m.handOverQueue('old-1', 'new-2')
    m.unregisterPane('old-1')
    m.registerPane('new-2', 'claude', 'Podcast')
    expect(m.queuedCountFor('new-2')).toBe(1)
  })

  it('a queued message survives the rebuild order (parked across onKill, then handed over)', () => {
    expect(m.sendMessage('Boss', 'Podcast', 'record ep 13').status).toBe('queued')
    // rebuildPaneViaResume parks the queue before onKill(old) releases the pane
    m.handOverQueue('old-1', 'rebuild-hold:old-1')
    m.unregisterPane('old-1')
    // spawnPane({ replacePaneId: old }), then the parked queue goes to the replacement
    m.handOverQueue('old-1', 'new-2')
    m.unregisterPane('old-1')
    m.registerPane('new-2', 'claude', 'Podcast')
    m.handOverQueue('rebuild-hold:old-1', 'new-2')
    expect(m.queuedCountFor('new-2')).toBe(1)
  })

  it('the rebuild parks the queue across onKill and hands it to the replacement', () => {
    const rebuild = fnBody('rebuildPaneViaResume')
    const park = rebuild.indexOf('await messaging.parkWhileEnding(paneId, queueHold, async () => {')
    expect(park).toBeGreaterThan(0)
    expect(park).toBeLessThan(rebuild.indexOf('await onKill(paneId'))
    expect(rebuild).toContain('if (newId) messaging.handOverQueue(queueHold, newId)')
    // A spawn that fails hands the parked queue back to the old pane (spawnOrHandBack).
    expect(rebuild).toContain('const newId = await spawnOrHandBack((from, to) => messaging.handOverQueue(from, to), queueHold, paneId, () => spawnPane({')
  })

  it('the rebuild order really is onKill (which releases messaging) before spawnPane', () => {
    const rebuild = fnBody('rebuildPaneViaResume')
    expect(rebuild.indexOf('await onKill(paneId')).toBeGreaterThan(0)
    expect(rebuild.indexOf('await onKill(paneId')).toBeLessThan(rebuild.indexOf('() => spawnPane({'))
    expect(fnBody('onKill')).toMatch(/\n {2}unregisterPaneMessaging\(paneId\)\n/)
  })

  it('the rebuild declares the old pane id as a former id of the replacement', () => {
    const rebuild = fnBody('rebuildPaneViaResume')
    const call = rebuild.slice(rebuild.indexOf('() => spawnPane({'), rebuild.indexOf('scrollbackHandoff: scrollbackHandoff'))
    expect(call).toContain('formerPaneIds: [paneId]')
  })
})
