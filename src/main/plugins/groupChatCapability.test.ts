import { describe, expect, it, vi } from 'vitest'
import capabilities from '../../../packages/plugin-contracts/src/schemas/capabilities-v1.json'
import { GROUP_CHAT_CAPABILITY_OPERATIONS, GROUP_CHAT_EVENTS } from '../../../packages/plugin-contracts/src/groupChat'
import {
  GROUP_CHAT_BRIDGE_OPERATIONS,
  GROUP_CHAT_METHODS,
  confirmGroupChatMembers,
  GroupChatCapabilityError,
  groupChatPresence,
  groupChatPublicPayload,
  groupChatResult,
  validateGroupChatOperation,
  validateGroupChatRequest,
} from './groupChatCapability'
import { GROUP_CHAT_EVENT_FIELDS, parseHostAgentEvent } from './agentsEvents'
import { PUBLIC_CAPABILITY_EVENT_ADDRESSES, publicCapabilityEntry } from './pluginCapabilityCatalog'
import {
  executionPolicyAllows,
  isPublicCapabilityEventAllowed,
  type AuthenticatedRuntimeBinding,
  type HostCapabilityContext,
} from './pluginCapabilityBroker'
import type { ManifestV2CapabilityPolicy } from './pluginPermissions'
import { BACKEND_BRIDGE_PORTS, isPlansBridgeOperation } from './plansBridge'
import { AiCliDispatchDialogGate } from './aiCliDispatch'
import type { HostConsentAnswer, HostConsentRequest } from './hostConsentCard'

type CatalogEntry = { address: string; since: string; permission: { access?: string }; params?: { properties?: Record<string, unknown>; required?: string[] }; payload?: { properties?: Record<string, unknown>; required?: string[] } }
const catalog = capabilities as unknown as { methods: CatalogEntry[]; events: CatalogEntry[] }

describe('groupChat catalog', () => {
  it('lists the 14 methods and 4 events in capabilities-v1.json under groupChat, since 1.6.0', () => {
    const methods = catalog.methods.filter((entry) => entry.address.startsWith('groupChat.'))
    expect(methods.map((entry) => entry.address)).toEqual(Object.keys(GROUP_CHAT_CAPABILITY_OPERATIONS))
    const events = catalog.events.filter((entry) => entry.address.startsWith('groupChat.'))
    expect(events.map((entry) => entry.address)).toEqual([...GROUP_CHAT_EVENTS])
    for (const entry of [...methods, ...events]) {
      expect(entry.since).toBe('1.6.0')
      expect(entry.permission.access).toBe('groupChat')
    }
    for (const entry of events) {
      const fields = Object.keys(GROUP_CHAT_EVENT_FIELDS[entry.address as (typeof GROUP_CHAT_EVENTS)[number]]).sort()
      expect(Object.keys(entry.payload?.properties ?? {}).sort()).toEqual(fields)
      expect([...(entry.payload?.required ?? [])].sort()).toEqual(fields)
    }
  })

  it('is in the Host catalog as public workspace-scoped groupChat entries', () => {
    for (const address of GROUP_CHAT_METHODS) {
      expect(publicCapabilityEntry(address)).toMatchObject({ kind: 'method', namespace: 'groupChat', scope: 'workspace' })
    }
    for (const address of GROUP_CHAT_EVENTS) {
      expect(PUBLIC_CAPABILITY_EVENT_ADDRESSES).toContain(address)
      expect(publicCapabilityEntry(address)).toMatchObject({ kind: 'event', namespace: 'groupChat', scope: 'workspace' })
    }
  })

  it('takes the request params the JSON catalog lists, and no others', () => {
    for (const entry of catalog.methods.filter((item) => item.address.startsWith('groupChat.'))) {
      expect(validateGroupChatRequest(entry.address, { ...Object.fromEntries((entry.params?.required ?? []).map((k) => [k, 'x'])), pluginId: 'acme.other' })).toBe(false)
    }
  })

  it('serves package backends every method but open', () => {
    expect(GROUP_CHAT_BRIDGE_OPERATIONS).not.toContain('open')
    expect(GROUP_CHAT_BRIDGE_OPERATIONS).toHaveLength(13)
    expect(BACKEND_BRIDGE_PORTS).toContain('group-chat')
    for (const operation of GROUP_CHAT_BRIDGE_OPERATIONS) expect(isPlansBridgeOperation('group-chat', operation)).toBe(true)
    expect(isPlansBridgeOperation('group-chat', 'open')).toBe(false)
  })
})

describe('groupChat request validation', () => {
  const ok: Array<[string, Record<string, unknown>]> = [
    ['create', { name: 'drill', members: ['p1', 'p2'] }],
    ['create', { name: 'drill', members: ['p1'], maxRounds: 0, budgetPerHour: -1, quiet: true }],
    ['get', { chatId: 'c' }],
    ['set_members', { chatId: 'c', members: ['p1'] }],
    ['delete', { chatId: 'c' }],
    ['set_private_brief', { chatId: 'c', paneId: 'p1', text: '' }],
    ['read', { chatId: 'c', afterSeq: 0, limit: 100 }],
    ['say', { chatId: 'c', text: 'hi' }],
    ['moderate_start', { chatId: 'c', topic: 't', order: ['p1', 'user'], wordLimit: 150, maxRounds: 3 }],
    ['moderate_next', { chatId: 'c' }],
    ['moderate_converge', { chatId: 'c', reason: 'enough' }],
    ['moderate_end', { chatId: 'c', conclusion: 'done' }],
    ['intervene', { chatId: 'c', text: 'stay in role', to: 'p1' }],
    ['summary', { chatId: 'c', text: 'so far' }],
    ['open', { chatId: 'c' }],
  ]
  it.each(ok)('accepts a well-formed %s', (operation, args) => {
    expect(validateGroupChatOperation(operation, args)).toBe(true)
  })

  const bad: Array<[string, unknown]> = [
    ['create', { name: '', members: ['p1'] }],
    ['create', { name: 'x'.repeat(65), members: ['p1'] }],
    ['create', { name: 'd', members: [] }],
    ['create', { name: 'd', members: ['p1', 'p1'] }],
    ['create', { name: 'd', members: Array.from({ length: 33 }, (_, i) => `p${i}`) }],
    ['create', { name: 'd', members: ['p1'], quiet: 'yes' }],
    ['create', { name: 'd', members: ['p1'], maxRounds: 1.5 }],
    ['get', { chatId: '' }],
    ['get', { chatId: 'c', pluginId: 'acme.other' }],
    ['get', null],
    ['get', ['c']],
    ['set_private_brief', { chatId: 'c', paneId: 'p1', text: 'x'.repeat(20_001) }],
    ['read', { chatId: 'c', limit: 101 }],
    ['read', { chatId: 'c', afterSeq: -1 }],
    ['say', { chatId: 'c', text: '   ' }],
    ['moderate_start', { chatId: 'c', topic: 't', order: [] }],
    ['moderate_start', { chatId: 'c', topic: 't', order: ['p1'], wordLimit: 0 }],
    ['moderate_next', { chatId: 'c', reason: 3 }],
    ['moderate_end', { chatId: 'c', conclusion: '' }],
    ['intervene', { chatId: 'c', text: 'n', to: '' }],
    ['summary', { chatId: 'c' }],
    ['rename', { chatId: 'c' }],
  ]
  it.each(bad)('refuses a malformed %s', (operation, args) => {
    expect(validateGroupChatOperation(operation, args)).toBe(false)
  })
})

describe('groupChat backend round trip', () => {
  it('names the plugin and workspace from the binding, not the request', () => {
    expect(groupChatPublicPayload('acme.rehearsal', 'Rehearsal', '/w', 'get', { chatId: 'c' })).toEqual({
      plugin_id: 'acme.rehearsal', plugin_name: 'Rehearsal', workspace_path: '/w', operation: 'get', arguments: { chatId: 'c' },
    })
  })

  it('answers with the catalog codes only', () => {
    expect(groupChatResult({ ok: true, payload: { ok: true }, error: null })).toEqual({ ok: true })
    const code = (error: { code: string; message: string }): string => {
      try {
        groupChatResult({ ok: false, payload: null, error })
      } catch (thrown) {
        expect(thrown).toBeInstanceOf(GroupChatCapabilityError)
        return (thrown as GroupChatCapabilityError).code
      }
      return 'none'
    }
    expect(code({ code: 'NOT_FOUND', message: 'no such group chat' })).toBe('NOT_FOUND')
    expect(code({ code: 'INVALID_ARGUMENT', message: 'bad' })).toBe('INVALID_ARGUMENT')
    expect(code({ code: 'BAD_REQUEST', message: 'bad' })).toBe('INVALID_ARGUMENT')
    expect(code({ code: 'UNAUTHORIZED', message: '' })).toBe('BACKEND_UNAVAILABLE')
    expect(code({ code: 'Traceback', message: '/Users/x/secret.py' })).toBe('INTERNAL_ERROR')
  })

  it('reports the plugins whose views take groupChat events, with their workspaces, once each', () => {
    const report = groupChatPresence([
      { pluginId: 'b.two', workspacePath: '/w/beta', receivesGroupChatEvents: true },
      { pluginId: 'a.one', workspacePath: '/w/beta', receivesGroupChatEvents: true },
      { pluginId: 'a.one', workspacePath: '/w/alpha', receivesGroupChatEvents: true },
      { pluginId: 'a.one', workspacePath: '/w/alpha', receivesGroupChatEvents: true },
      { pluginId: 'c.off', workspacePath: '/w/alpha', receivesGroupChatEvents: false },
      { pluginId: 'd.unbound', workspacePath: '', receivesGroupChatEvents: true },
    ])
    expect(report).toEqual({ 'a.one': ['/w/alpha', '/w/beta'], 'b.two': ['/w/beta'] })
    expect(Object.keys(report)).toEqual(['a.one', 'b.two'])
  })
})

describe('groupChat events', () => {
  const WS = '/work/alpha'
  const frame = (event: string, payload: Record<string, unknown>, extra: Record<string, unknown> = { plugin_id: 'acme.rehearsal' }) => ({
    event, workspace_path: WS, ...extra, payload,
  })

  it('parse only with the owning plugin named and exactly the pinned fields', () => {
    expect(parseHostAgentEvent(frame('groupChat.turn', { chatId: 'c', segmentId: 's', speaker: 'user', round: 1, turn: 0 }))).toEqual({
      event: 'groupChat.turn', workspacePath: WS, pluginId: 'acme.rehearsal',
      payload: { chatId: 'c', segmentId: 's', speaker: 'user', round: 1, turn: 0 },
    })
    expect(parseHostAgentEvent(frame('groupChat.message', { chatId: 'c', seq: 1, kind: 'message', senderType: 'pane', sender: 'p1' }))?.pluginId).toBe('acme.rehearsal')
    // No owner, message text, an unknown sender type or end reason: dropped.
    expect(parseHostAgentEvent(frame('groupChat.turn', { chatId: 'c', segmentId: 's', speaker: 'p', round: 1, turn: 0 }, {}))).toBeNull()
    expect(parseHostAgentEvent(frame('groupChat.message', { chatId: 'c', seq: 1, kind: 'message', senderType: 'pane', sender: 'p1', text: 'secret' }))).toBeNull()
    expect(parseHostAgentEvent(frame('groupChat.message', { chatId: 'c', seq: 1, kind: 'message', senderType: 'bot', sender: 'p1' }))).toBeNull()
    expect(parseHostAgentEvent(frame('groupChat.segmentEnded', { chatId: 'c', segmentId: 's', reason: 'other' }))).toBeNull()
    expect(parseHostAgentEvent(frame('groupChat.segmentEnded', { chatId: 'c', segmentId: 's', reason: 'plugin' }))?.event).toBe('groupChat.segmentEnded')
    // An agents.* frame must not name a plugin.
    expect(parseHostAgentEvent(frame('agents.turnEnded', { paneId: 'p1', name: 'w' }))).toBeNull()
  })

  const binding: AuthenticatedRuntimeBinding = {
    pluginId: 'acme.rehearsal', packageVersion: '1.0.0', workspaceId: 'w1', instanceId: 'i1', audience: 'view',
  }
  const policy = (system: string[], agentEvents?: string[]): ManifestV2CapabilityPolicy => ({
    kind: 'manifest-v2', system, grants: [],
    ...(agentEvents ? { agentEvents: agentEvents as ManifestV2CapabilityPolicy['agentEvents'] } : {}),
  } as unknown as ManifestV2CapabilityPolicy)
  const context = (system: string[]): HostCapabilityContext => ({
    runtimeBinding: binding, userGrant: { packageVersion: '1.0.0', system },
  } as unknown as HostCapabilityContext)
  const payload = { chatId: 'c', segmentId: 's', reason: 'converged' }
  const allowed = (p: ManifestV2CapabilityPolicy, c: HostCapabilityContext, source: AuthenticatedRuntimeBinding | undefined = binding) =>
    isPublicCapabilityEventAllowed(p, 'groupChat.conclusionRequested', payload, c, 'acme.rehearsal', source)

  it('reach a view only when declared and granted groupChat', () => {
    expect(allowed(policy(['groupChat'], ['groupChat.conclusionRequested']), context(['groupChat']))).toBe(true)
    expect(allowed(policy(['groupChat'], ['groupChat.turn']), context(['groupChat']))).toBe(false)
    expect(allowed(policy(['groupChat']), context(['groupChat']))).toBe(false)
    expect(allowed(policy(['groupChat'], ['groupChat.conclusionRequested']), context([]))).toBe(false)
    // `agents` is not `groupChat`.
    expect(allowed(policy(['agents'], ['groupChat.conclusionRequested']), context(['agents']))).toBe(false)
    expect(allowed(policy(['groupChat'], ['groupChat.conclusionRequested']), context(['groupChat']), { ...binding, workspaceId: 'w2' })).toBe(false)
    expect(isPublicCapabilityEventAllowed(policy(['groupChat'], ['groupChat.conclusionRequested']), 'groupChat.conclusionRequested',
      payload, context(['groupChat']), 'acme.rehearsal', undefined)).toBe(false)
  })

  it('needs an agent Execution Policy that names groupChat', () => {
    const agent = { kind: 'agent', id: 'call-1' } as never
    const snapshot = (mode: 'allowlist' | 'denylist' | 'full', system: string[]) =>
      ({ policy: { schemaVersion: 1, mode, system, shell: [] }, revision: 1, state: 'user' }) as never
    expect(executionPolicyAllows(agent, snapshot('allowlist', ['groupChat']), 'groupChat')).toBe(true)
    expect(executionPolicyAllows(agent, snapshot('allowlist', []), 'groupChat')).toBe(false)
    expect(executionPolicyAllows(agent, snapshot('denylist', []), 'groupChat')).toBe(false)
    expect(executionPolicyAllows(agent, snapshot('full', []), 'groupChat')).toBe(true)
  })
})

describe('groupChat members the plugin did not open', () => {
  const PANES = [
    { paneId: 'p-own', name: 'critic', agentKey: 'claude' },
    { paneId: 'p-user', name: 'lead', agentKey: 'claude' },
    { paneId: 'p-other', name: 'reviewer', agentKey: 'codex' },
  ]

  function deps(operation: string, args: Record<string, unknown>, answer: HostConsentAnswer = true) {
    const ask = vi.fn(async (_request: HostConsentRequest) => answer)
    return {
      pluginId: 'acme.rehearsal',
      pluginName: 'Rehearsal',
      workspacePath: '/w',
      operation,
      args,
      opened: (paneId: string) => paneId === 'p-own',
      chat: vi.fn(async (_chatId: string) => ({ name: 'drill', members: ['p-own', 'p-user'] }) as { name: string; members: string[] } | null),
      panes: vi.fn(async () => PANES),
      gate: new AiCliDispatchDialogGate(() => 0),
      ask,
      canDispatch: () => true,
      locale: 'en-US',
    }
  }

  async function code(promise: Promise<unknown>): Promise<string> {
    try {
      await promise
    } catch (error) {
      return (error as GroupChatCapabilityError).code
    }
    return 'resolved'
  }

  it('create with panes the plugin did not open asks once, a row per such pane', async () => {
    const d = deps('create', { name: 'drill', members: ['p-own', 'p-user', 'p-other'] })
    await confirmGroupChatMembers(d)
    expect(d.ask).toHaveBeenCalledTimes(1)
    expect(d.ask.mock.calls[0][0]).toEqual({
      kind: 'plugin.group_members',
      plugin: { id: 'acme.rehearsal', name: 'Rehearsal' },
      workspace: '/w',
      items: [
        { id: 'p-user', label: 'lead', lines: ['Claude Code', 'Group chat: drill'] },
        { id: 'p-other', label: 'reviewer', lines: ['Codex', 'Group chat: drill'] },
      ],
    })
  })

  it('setMembers asks only about the panes it adds that the plugin did not open', async () => {
    const d = deps('set_members', { chatId: 'c-1', members: ['p-own', 'p-user', 'p-other'] }, true)
    d.locale = 'zh-TW'
    await confirmGroupChatMembers(d)
    expect(d.chat).toHaveBeenCalledWith('c-1')
    expect(d.ask.mock.calls[0][0].items).toEqual([{ id: 'p-other', label: 'reviewer', lines: ['Codex', '群組對話：drill'] }])
  })

  it('declined or unanswered is USER_CANCELLED, and a second ask right after is too', async () => {
    for (const answer of [false, null] as const) {
      const d = deps('create', { name: 'drill', members: ['p-user'] }, answer)
      expect(await code(confirmGroupChatMembers(d))).toBe('USER_CANCELLED')
      expect(await code(confirmGroupChatMembers(d))).toBe('USER_CANCELLED')
      expect(d.ask).toHaveBeenCalledTimes(1)
    }
  })

  it('needs no card for panes the plugin opened itself, for removals or for other operations', async () => {
    for (const [operation, args] of [
      ['create', { name: 'drill', members: ['p-own'] }],
      ['set_members', { chatId: 'c-1', members: ['p-own'] }],
      ['set_members', { chatId: 'c-1', members: ['p-user'] }],
      ['say', { chatId: 'c-1', text: 'hi' }],
      ['set_private_brief', { chatId: 'c-1', paneId: 'p-user', text: 'x' }],
    ] as const) {
      const d = deps(operation, args)
      await confirmGroupChatMembers(d)
      expect(d.ask, operation).not.toHaveBeenCalled()
    }
  })

  it('fails closed when the members cannot be read, and still asks about an unlisted pane by its id', async () => {
    const missing = deps('set_members', { chatId: 'c-x', members: ['p-own', 'p-other'] })
    missing.chat.mockResolvedValueOnce(null)
    await confirmGroupChatMembers(missing)
    expect(missing.ask.mock.calls[0][0].items).toEqual([{ id: 'p-other', label: 'reviewer', lines: ['Codex'] }])
    const failing = deps('set_members', { chatId: 'c-1', members: ['p-user'] })
    failing.chat.mockRejectedValueOnce(new Error('timeout'))
    await confirmGroupChatMembers(failing)
    expect(failing.ask.mock.calls[0][0].items.map((item: { id: string }) => item.id)).toEqual(['p-user'])
    const unlisted = deps('create', { name: 'drill', members: ['p-gone'] })
    await confirmGroupChatMembers(unlisted)
    expect(unlisted.ask.mock.calls[0][0].items).toEqual([{ id: 'p-gone', label: 'p-gone', lines: ['Group chat: drill'] }])
  })

  it('is CAPABILITY_DENIED when the grant went away while the card was open', async () => {
    const d = deps('create', { name: 'drill', members: ['p-user'] })
    d.canDispatch = () => false
    expect(await code(confirmGroupChatMembers(d))).toBe('CAPABILITY_DENIED')
  })
})
