import { describe, it, expect, beforeEach, vi } from 'vitest'
import { ref } from 'vue'
import { useUiActionBus, handleUiInvokeRequest, type UiInvokeRequest } from '../useUiActionBus'
import { registerCommand } from '@navide/plugin-ui/shared'
import { _resetRegistry } from '@navide/plugin-ui/shared/testing'
import { recordDiagnostic, _resetDiagnostics } from '../../lib/uiDiagnostics'
import { createMockBackend, flush } from './mockBackend'

beforeEach(() => {
  _resetRegistry()
  _resetDiagnostics()
})

function baseRequest(overrides: Partial<UiInvokeRequest> = {}): UiInvokeRequest {
  return {
    request_id: 'req-1',
    workspace_path: '/ws',
    op: 'invoke',
    action: null,
    args: null,
    global: false,
    ...overrides,
  }
}

describe('useUiActionBus — ownership filtering', () => {
  it('ignores a non-global request whose workspace_path does not match this window', async () => {
    const { backend, emit, sent } = createMockBackend()
    const currentWorkspace = ref('/ws-a')
    useUiActionBus({ backend, currentWorkspace, buildSnapshot: () => ({}) })

    emit('ui.invoke.request', baseRequest({ workspace_path: '/ws-b' }))
    await flush()

    expect(sent.find((s) => s.type === 'ui.invoke.result')).toBeUndefined()
  })

  it('handles a non-global request whose workspace_path matches this window', async () => {
    const { backend, emit, sent } = createMockBackend()
    const currentWorkspace = ref('/ws-a')
    registerCommand('noop', () => 'ok')
    useUiActionBus({ backend, currentWorkspace, buildSnapshot: () => ({}) })

    emit('ui.invoke.request', baseRequest({ workspace_path: '/ws-a', action: 'noop' }))
    await flush()

    const reply = sent.find((s) => s.type === 'ui.invoke.result')
    expect(reply?.payload).toEqual({ request_id: 'req-1', ok: true, result: 'ok', error: null })
  })

  it('handles a global request regardless of workspace_path', async () => {
    const { backend, emit, sent } = createMockBackend()
    const currentWorkspace = ref('/ws-a')
    registerCommand('noop', () => 'ok')
    useUiActionBus({ backend, currentWorkspace, buildSnapshot: () => ({}) })

    emit('ui.invoke.request', baseRequest({ workspace_path: '/somewhere-else', action: 'noop', global: true }))
    await flush()

    const reply = sent.find((s) => s.type === 'ui.invoke.result')
    expect(reply?.payload).toEqual({ request_id: 'req-1', ok: true, result: 'ok', error: null })
  })

  // The backend sends `addressed` to one window alone: the one hosting the pane
  // that asked. That window must answer whatever workspace it currently has
  // open — a pane whose window had switched project could otherwise never drive
  // its own UI, and the mismatch looked exactly like a hung window.
  it('handles an addressed request regardless of workspace_path', async () => {
    const { backend, emit, sent } = createMockBackend()
    const currentWorkspace = ref('/ws-a')
    registerCommand('noop', () => 'ok')
    useUiActionBus({ backend, currentWorkspace, buildSnapshot: () => ({}) })

    emit('ui.invoke.request', baseRequest({ workspace_path: '/ws-b', action: 'noop', addressed: true }))
    await flush()

    const reply = sent.find((s) => s.type === 'ui.invoke.result')
    expect(reply?.payload).toEqual({ request_id: 'req-1', ok: true, result: 'ok', error: null })
  })

  // A window can hold several workspaces with only one showing; ownership is
  // "does this window hold it", not "is it the one on screen".
  it('answers for a workspace it holds but is not currently showing', async () => {
    const { backend, emit, sent } = createMockBackend()
    const currentWorkspace = ref('/ws-a')
    registerCommand('noop', () => 'ok')
    useUiActionBus({
      backend,
      currentWorkspace,
      buildSnapshot: () => ({}),
      ownsWorkspace: (p) => p === '/ws-a' || p === '/ws-held',
    })

    emit('ui.invoke.request', baseRequest({ workspace_path: '/ws-held', action: 'noop' }))
    await flush()

    const reply = sent.find((s) => s.type === 'ui.invoke.result')
    expect(reply?.payload).toEqual({ request_id: 'req-1', ok: true, result: 'ok', error: null })
  })

  it('stays silent for a workspace it does not hold', async () => {
    const { backend, emit, sent } = createMockBackend()
    const currentWorkspace = ref('/ws-a')
    registerCommand('noop', () => 'ok')
    useUiActionBus({
      backend,
      currentWorkspace,
      buildSnapshot: () => ({}),
      ownsWorkspace: (p) => p === '/ws-a',
    })

    emit('ui.invoke.request', baseRequest({ workspace_path: '/ws-other', action: 'noop' }))
    await flush()

    expect(sent.find((s) => s.type === 'ui.invoke.result')).toBeUndefined()
  })

  // Reaching this window is not the same as being able to act on the project
  // the request names. ui.pane.create / ui.window.openGit / ui.preview.show all
  // read the window's OWN currentWorkspace, so answering one for a workspace
  // this window merely holds spawned the agent into (and persisted it under)
  // the project on screen instead — ok:true on the wrong project.
  it('refuses an addressed workspace-scoped action naming a project it is not showing', async () => {
    const { backend, emit, sent } = createMockBackend()
    const currentWorkspace = ref('/ws-a')
    const ranAgainst: string[] = []
    registerCommand('ui.pane.create', () => {
      ranAgainst.push(currentWorkspace.value)
      return 'pane-1'
    })
    useUiActionBus({ backend, currentWorkspace, buildSnapshot: () => ({}) })

    emit('ui.invoke.request', baseRequest({
      workspace_path: '/ws-held',
      action: 'ui.pane.create',
      args: { agent: 'claude' },
      addressed: true,
    }))
    await flush()

    expect(ranAgainst).toEqual([])
    const reply = sent.find((s) => s.type === 'ui.invoke.result')
    expect(reply?.payload).toMatchObject({ request_id: 'req-1', ok: false })
    // The reply names both projects: the caller has to know which window to
    // switch, and a bare "refused" reads as a bug in the action.
    expect((reply?.payload as { error: string }).error).toContain('/ws-held')
    expect((reply?.payload as { error: string }).error).toContain('/ws-a')
  })

  // Starting a pipeline reads the window's own currentWorkspace too, and it is
  // the most expensive action to get wrong: a run spawns a pane per stage slot
  // and burns quota in whichever project the window happens to be showing.
  it('refuses an addressed pipeline action naming a project it is not showing', async () => {
    const { backend, emit, sent } = createMockBackend()
    const currentWorkspace = ref('/ws-a')
    const started: string[] = []
    registerCommand('ui.pipeline.start', () => {
      started.push(currentWorkspace.value)
      return { pipelineId: 'default' }
    })
    useUiActionBus({ backend, currentWorkspace, buildSnapshot: () => ({}) })

    emit('ui.invoke.request', baseRequest({
      workspace_path: '/ws-held',
      action: 'ui.pipeline.start',
      args: { task: 'ship it' },
      addressed: true,
    }))
    await flush()

    expect(started).toEqual([])
    const reply = sent.find((s) => s.type === 'ui.invoke.result')
    expect(reply?.payload).toMatchObject({ request_id: 'req-1', ok: false })
  })

  it.each(['ui.pipeline.start', 'ui.pipeline.restart', 'ui.pipeline.restart_from'])(
    '%s asked for over the bus is never the person at the window',
    async (action) => {
      const { backend, emit } = createMockBackend()
      const origins: unknown[] = []
      registerCommand(action, (args) => { origins.push((args as { origin?: unknown }).origin) })
      useUiActionBus({ backend, currentWorkspace: ref('/ws-a'), buildSnapshot: () => ({}) })
      const more = [
        { caller_pane_id: 'p1' }, { caller_pane_id: 'p1', args: { origin: 'user' } },
        { args: { origin: 'user' } }, { args: { origin: 'schedule' } },
      ]
      for (const one of more) {
        emit('ui.invoke.request', baseRequest({ workspace_path: '/ws-a', action, ...one }))
        await flush()
      }
      expect(origins).toEqual(['agent', 'agent', 'agent', 'schedule'])
    },
  )

  it.each(['ui.pipeline.next', 'ui.pipeline.resume', 'ui.pipeline.gate_pass', 'ui.pipeline.gate_reject'])(
    '%s is the user\'s only from a chat card, whatever its args claim',
    async (action) => {
      const { backend, emit } = createMockBackend()
      const byAgent: unknown[] = []
      registerCommand(action, (args) => { byAgent.push((args as { byAgent?: unknown }).byAgent) })
      useUiActionBus({ backend, currentWorkspace: ref('/ws-a'), buildSnapshot: () => ({}) })
      // a pane; a pane that says it is the user; a client that is no pane; a chat card's button
      for (const one of [{ caller_pane_id: 'p1', args: { byAgent: false } }, { caller_pane_id: 'p1', args: { byUser: true } }, { args: { byAgent: false } }, { args: { byUser: true } }]) {
        emit('ui.invoke.request', baseRequest({ workspace_path: '/ws-a', action, ...one }))
        await flush()
      }
      expect(byAgent).toEqual([true, true, true, false])
    },
  )

  it('a pane asked for over the bus is never the user\'s', async () => {
    const { backend, emit } = createMockBackend()
    const said: unknown[] = []
    registerCommand('ui.pane.create', (args) => { said.push(args) })
    useUiActionBus({ backend, currentWorkspace: ref('/ws-a'), buildSnapshot: () => ({}) })
    emit('ui.invoke.request', baseRequest({ workspace_path: '/ws-a', action: 'ui.pane.create', args: { agent: 'claude', byUser: true } }))
    await flush()
    expect(said).toEqual([{ agent: 'claude', byUser: false }])
  })

  // The other four pipeline controls read the window's own currentWorkspace
  // exactly as start and abort do — next advances the stage of whatever run is
  // on screen, reset kills every pane in it — so an addressed request naming a
  // project this window merely holds must be refused rather than run against
  // the one it is showing.
  it.each([
    'ui.pipeline.next',
    'ui.pipeline.resume',
    'ui.pipeline.reset',
    'ui.pipeline.restart',
  ])('refuses an addressed %s naming a project it is not showing', async (action) => {
    const { backend, emit, sent } = createMockBackend()
    const currentWorkspace = ref('/ws-a')
    const ranAgainst: string[] = []
    registerCommand(action, () => {
      ranAgainst.push(currentWorkspace.value)
      return {}
    })
    useUiActionBus({ backend, currentWorkspace, buildSnapshot: () => ({}) })

    emit('ui.invoke.request', baseRequest({
      workspace_path: '/ws-held',
      action,
      addressed: true,
    }))
    await flush()

    expect(ranAgainst).toEqual([])
    const reply = sent.find((s) => s.type === 'ui.invoke.result')
    expect(reply?.payload).toMatchObject({ request_id: 'req-1', ok: false })
  })

  // The permission-bypass toggle is window-wide — every spawn path reads it,
  // whichever project the pane belongs to — so it is deliberately NOT
  // workspace-scoped and must still answer an addressed request.
  it('runs the window-wide yolo setting for a project it is not showing', async () => {
    const { backend, emit, sent } = createMockBackend()
    const currentWorkspace = ref('/ws-a')
    const calls: string[] = []
    registerCommand('ui.settings.yolo', () => {
      calls.push(currentWorkspace.value)
      return { yolo: true }
    })
    useUiActionBus({ backend, currentWorkspace, buildSnapshot: () => ({}) })

    emit('ui.invoke.request', baseRequest({
      workspace_path: '/ws-held',
      action: 'ui.settings.yolo',
      addressed: true,
    }))
    await flush()

    expect(calls).toEqual(['/ws-a'])
    const reply = sent.find((s) => s.type === 'ui.invoke.result')
    expect(reply?.payload).toMatchObject({ request_id: 'req-1', ok: true })
  })

  it('refuses an addressed pipeline abort naming a project it is not showing', async () => {
    const { backend, emit, sent } = createMockBackend()
    const currentWorkspace = ref('/ws-a')
    const aborted: string[] = []
    registerCommand('ui.pipeline.abort', () => {
      aborted.push(currentWorkspace.value)
      return {}
    })
    useUiActionBus({ backend, currentWorkspace, buildSnapshot: () => ({}) })

    emit('ui.invoke.request', baseRequest({
      workspace_path: '/ws-held',
      action: 'ui.pipeline.abort',
      addressed: true,
    }))
    await flush()

    expect(aborted).toEqual([])
    const reply = sent.find((s) => s.type === 'ui.invoke.result')
    expect(reply?.payload).toMatchObject({ request_id: 'req-1', ok: false })
  })

  it('runs a workspace-scoped action addressed to the project it IS showing', async () => {
    const { backend, emit, sent } = createMockBackend()
    const currentWorkspace = ref('/ws-a')
    const ranAgainst: string[] = []
    registerCommand('ui.pane.create', () => {
      ranAgainst.push(currentWorkspace.value)
      return 'pane-1'
    })
    useUiActionBus({ backend, currentWorkspace, buildSnapshot: () => ({}) })

    emit('ui.invoke.request', baseRequest({
      workspace_path: '/ws-a',
      action: 'ui.pane.create',
      addressed: true,
    }))
    await flush()

    expect(ranAgainst).toEqual(['/ws-a'])
    expect(sent.find((s) => s.type === 'ui.invoke.result')?.payload).toMatchObject({ ok: true })
  })

  it('does not let a trailing slash make the shown project look like another one', async () => {
    const { backend, emit, sent } = createMockBackend()
    const currentWorkspace = ref('/ws-a')
    const ran: string[] = []
    registerCommand('ui.preview.show', () => { ran.push('x') })
    useUiActionBus({ backend, currentWorkspace, buildSnapshot: () => ({}) })

    emit('ui.invoke.request', baseRequest({
      workspace_path: '/ws-a/',
      action: 'ui.preview.show',
      addressed: true,
    }))
    await flush()

    expect(ran).toEqual(['x'])
    expect(sent.find((s) => s.type === 'ui.invoke.result')?.payload).toMatchObject({ ok: true })
  })

  // The other half of the same rule: a request that does NOT act on the shown
  // project keeps the wider ownership test, which is the whole point of
  // addressing a pane's own window.
  it('still answers a pane-keyed action for a workspace it is not showing', async () => {
    const { backend, emit, sent } = createMockBackend()
    const currentWorkspace = ref('/ws-a')
    registerCommand('ui.pane.getStatus', () => ({ status: 'idle' }))
    useUiActionBus({ backend, currentWorkspace, buildSnapshot: () => ({}) })

    emit('ui.invoke.request', baseRequest({
      workspace_path: '/ws-held',
      action: 'ui.pane.getStatus',
      args: { paneId: 'p1' },
      addressed: true,
    }))
    await flush()

    expect(sent.find((s) => s.type === 'ui.invoke.result')?.payload).toMatchObject({
      ok: true,
      result: { status: 'idle' },
    })
  })

  // Not addressed means some other window may have that project on screen, so
  // this one owes the same silence it owes any mismatch — an error reply here
  // would race the window that can actually do the work.
  it('stays silent on a broadcast workspace-scoped action for a held-but-not-shown project', async () => {
    const { backend, emit, sent } = createMockBackend()
    const currentWorkspace = ref('/ws-a')
    const ran: string[] = []
    registerCommand('ui.window.openGit', () => { ran.push('x') })
    useUiActionBus({
      backend,
      currentWorkspace,
      buildSnapshot: () => ({}),
      ownsWorkspace: (p) => p === '/ws-a' || p === '/ws-held',
    })

    emit('ui.invoke.request', baseRequest({ workspace_path: '/ws-held', action: 'ui.window.openGit' }))
    await flush()

    expect(ran).toEqual([])
    expect(sent.find((s) => s.type === 'ui.invoke.result')).toBeUndefined()
  })

  it('still ignores a mismatched request that is not addressed to it', async () => {
    const { backend, emit, sent } = createMockBackend()
    const currentWorkspace = ref('/ws-a')
    registerCommand('noop', () => 'ok')
    useUiActionBus({ backend, currentWorkspace, buildSnapshot: () => ({}) })

    emit('ui.invoke.request', baseRequest({ workspace_path: '/ws-b', action: 'noop', addressed: false }))
    await flush()

    expect(sent.find((s) => s.type === 'ui.invoke.result')).toBeUndefined()
  })
})

describe('handleUiInvokeRequest — op dispatch', () => {
  const currentWorkspace = ref('/ws')
  const deps = () => ({ currentWorkspace, buildSnapshot: vi.fn() })

  it('op "invoke" runs the registered command with args and replies with its result', async () => {
    const { backend, sent } = createMockBackend()
    const handler = vi.fn((args) => ({ received: args }))
    registerCommand('do.thing', handler)

    await handleUiInvokeRequest(
      baseRequest({ action: 'do.thing', args: { n: 1 }, workspace_path: '/ws' }),
      { backend, ...deps() },
    )

    expect(handler).toHaveBeenCalledWith({ n: 1 })
    const reply = sent[0]
    expect(reply.type).toBe('ui.invoke.result')
    expect(reply.payload).toEqual({ request_id: 'req-1', ok: true, result: { received: { n: 1 } }, error: null })
  })

  it('op "invoke" with an unknown action replies ok:false with an error string', async () => {
    const { backend, sent } = createMockBackend()
    await handleUiInvokeRequest(
      baseRequest({ action: 'no.such.command', workspace_path: '/ws' }),
      { backend, ...deps() },
    )
    expect(sent[0].payload).toMatchObject({ request_id: 'req-1', ok: false })
    expect((sent[0].payload as { error: string }).error).toContain('no.such.command')
  })

  it('op "invoke" with a null action replies ok:false without touching the registry', async () => {
    const { backend, sent } = createMockBackend()
    await handleUiInvokeRequest(
      baseRequest({ op: 'invoke', action: null, workspace_path: '/ws' }),
      { backend, ...deps() },
    )
    expect(sent[0].payload).toMatchObject({ ok: false })
  })

  it('op "invoke" whose handler throws replies ok:false with the thrown message, never rejecting', async () => {
    const { backend, sent } = createMockBackend()
    registerCommand('boom', () => {
      throw new Error('handler exploded')
    })
    await expect(
      handleUiInvokeRequest(
        baseRequest({ action: 'boom', workspace_path: '/ws' }),
        { backend, ...deps() },
      ),
    ).resolves.toBeUndefined()
    expect(sent[0].payload).toEqual({ request_id: 'req-1', ok: false, result: undefined, error: 'handler exploded' })
  })

  it('op "snapshot" calls the injected buildSnapshot and replies with its result', async () => {
    const { backend, sent } = createMockBackend()
    const buildSnapshot = vi.fn(async () => ({ workspace: '/ws', panes: [] }))
    await handleUiInvokeRequest(
      baseRequest({ op: 'snapshot', workspace_path: '/ws' }),
      { backend, currentWorkspace, buildSnapshot },
    )
    expect(buildSnapshot).toHaveBeenCalledTimes(1)
    expect(sent[0].payload).toEqual({
      request_id: 'req-1',
      ok: true,
      result: { workspace: '/ws', panes: [] },
      error: null,
    })
  })

  it('op "snapshot" whose buildSnapshot throws replies ok:false', async () => {
    const { backend, sent } = createMockBackend()
    const buildSnapshot = vi.fn(() => {
      throw new Error('snapshot failed')
    })
    await handleUiInvokeRequest(
      baseRequest({ op: 'snapshot', workspace_path: '/ws' }),
      { backend, currentWorkspace, buildSnapshot },
    )
    expect(sent[0].payload).toEqual({ request_id: 'req-1', ok: false, result: undefined, error: 'snapshot failed' })
  })

  it('op "list_actions" replies with every registered command id', async () => {
    const { backend, sent } = createMockBackend()
    registerCommand('a.one', () => {})
    registerCommand('a.two', () => {})
    await handleUiInvokeRequest(
      baseRequest({ op: 'list_actions', workspace_path: '/ws' }),
      { backend, ...deps() },
    )
    expect(sent[0].payload.ok).toBe(true)
    expect((sent[0].payload.result as string[]).sort()).toEqual(['a.one', 'a.two'])
  })

  it('an unknown op replies ok:false with an error string', async () => {
    const { backend, sent } = createMockBackend()
    await handleUiInvokeRequest(
      baseRequest({ op: 'bogus' as unknown as UiInvokeRequest['op'], workspace_path: '/ws' }),
      { backend, ...deps() },
    )
    expect(sent[0].payload).toMatchObject({ ok: false })
  })

  it('ignores a payload missing request_id or op entirely (no reply sent)', async () => {
    const { backend, sent } = createMockBackend()
    await handleUiInvokeRequest({ workspace_path: '/ws' }, { backend, ...deps() })
    await handleUiInvokeRequest(null, { backend, ...deps() })
    expect(sent).toHaveLength(0)
  })
})

describe('handleUiInvokeRequest — nobody pressed', () => {
  // A command that asks who ran it goes by its event, and an agent cannot send one.
  it('runs a command with no event, whatever the args say', async () => {
    const { backend } = createMockBackend()
    const ran = vi.fn()
    registerCommand('workbench.action.spawnAgent', ran)
    await handleUiInvokeRequest(
      baseRequest({ action: 'workbench.action.spawnAgent', args: { event: {}, byHand: true } }),
      { backend, currentWorkspace: ref('/ws'), buildSnapshot: vi.fn() })
    expect(ran.mock.calls).toEqual([[{ event: {}, byHand: true }]])
  })
})

describe('handleUiInvokeRequest — warnings from uiDiagnostics', () => {
  const currentWorkspace = ref('/ws')
  const deps = () => ({ currentWorkspace, buildSnapshot: vi.fn() })

  it('omits warnings entirely when the action recorded no diagnostics', async () => {
    const { backend, sent } = createMockBackend()
    registerCommand('noop', () => 'ok')
    await handleUiInvokeRequest(baseRequest({ action: 'noop', workspace_path: '/ws' }), { backend, ...deps() })

    expect(sent[0].payload).toEqual({ request_id: 'req-1', ok: true, result: 'ok', error: null })
    expect('warnings' in sent[0].payload).toBe(false)
  })

  it('includes warnings recorded by the command while it ran, formatted as "[code] message"', async () => {
    const { backend, sent } = createMockBackend()
    registerCommand('flaky', () => {
      recordDiagnostic({ level: 'warn', code: 'inject.resend', message: 'content not echoed — resending' })
      return 'ok'
    })
    await handleUiInvokeRequest(baseRequest({ action: 'flaky', workspace_path: '/ws' }), { backend, ...deps() })

    expect(sent[0].payload).toEqual({
      request_id: 'req-1',
      ok: true,
      result: 'ok',
      error: null,
      warnings: ['[inject.resend] content not echoed — resending']
    })
  })

  it('only reports diagnostics recorded during this action, not ones from before it started', async () => {
    const { backend, sent } = createMockBackend()
    recordDiagnostic({ level: 'error', code: 'inject.failed', message: 'stale — from an earlier action' })
    registerCommand('noop', () => 'ok')
    await handleUiInvokeRequest(baseRequest({ action: 'noop', workspace_path: '/ws' }), { backend, ...deps() })

    expect('warnings' in sent[0].payload).toBe(false)
  })
})


describe('useUiActionBus — pane-private actions (inbox)', () => {
  // ui.messaging.readIncoming / settleRead take the pane whose inbox to touch
  // from args.paneId. The backend puts the caller's own pane, from the
  // credential, in caller_pane_id; the two must agree or the action does not
  // run. Registered here as spies so the test sees whether the command ran.
  function setup(): { ran: ReturnType<typeof vi.fn>; sent: ReturnType<typeof createMockBackend>['sent']; emit: ReturnType<typeof createMockBackend>['emit'] } {
    const { backend, emit, sent } = createMockBackend()
    const ran = vi.fn(() => 'read')
    registerCommand('ui.messaging.readIncoming', ran)
    registerCommand('ui.messaging.settleRead', ran)
    useUiActionBus({ backend, currentWorkspace: ref('/ws'), buildSnapshot: () => ({}) })
    return { ran, sent, emit }
  }

  it('runs when the caller is the pane it names', async () => {
    const { ran, sent, emit } = setup()
    emit('ui.invoke.request', baseRequest({
      action: 'ui.messaging.readIncoming', args: { paneId: 'pa', limit: 5 }, caller_pane_id: 'pa', addressed: true,
    }))
    await flush()
    expect(ran).toHaveBeenCalledTimes(1)
    const reply = sent.find((s) => s.type === 'ui.invoke.result')
    expect(reply?.payload).toMatchObject({ request_id: 'req-1', ok: true, result: 'read' })
  })

  it('refuses, with the reason, when the caller names another pane', async () => {
    const { ran, sent, emit } = setup()
    for (const action of ['ui.messaging.readIncoming', 'ui.messaging.settleRead']) {
      emit('ui.invoke.request', baseRequest({
        request_id: `req-${action}`, action, args: { paneId: 'pb' }, caller_pane_id: 'pa', addressed: true,
      }))
    }
    await flush()
    expect(ran).not.toHaveBeenCalled()
    const replies = sent.filter((s) => s.type === 'ui.invoke.result')
    expect(replies).toHaveLength(2)
    for (const reply of replies) {
      expect(reply.payload).toMatchObject({ ok: false })
      expect(String((reply.payload as { error: string }).error)).toMatch(/own inbox/)
    }
  })

  it('refuses when the request carries no caller pane at all', async () => {
    // A host / external credential, or a backend build that does not send the
    // field: either way there is no pane to match, so nothing is read.
    const { ran, sent, emit } = setup()
    emit('ui.invoke.request', baseRequest({ action: 'ui.messaging.readIncoming', args: { paneId: 'pa' } }))
    emit('ui.invoke.request', baseRequest({
      request_id: 'req-2', action: 'ui.messaging.settleRead', args: { paneId: 'pa' }, caller_pane_id: '',
    }))
    await flush()
    expect(ran).not.toHaveBeenCalled()
    expect(sent.filter((s) => s.type === 'ui.invoke.result').every((s) => (s.payload as { ok: boolean }).ok === false)).toBe(true)
  })

  it('leaves every other paneId-taking action cross-pane, as before', async () => {
    // The list is explicit on purpose: focus / close / getStatus / interrupt
    // are meant to be driven from another pane.
    const { backend, emit, sent } = createMockBackend()
    const focus = vi.fn(() => 'focused')
    registerCommand('ui.pane.focus', focus)
    useUiActionBus({ backend, currentWorkspace: ref('/ws'), buildSnapshot: () => ({}) })
    emit('ui.invoke.request', baseRequest({ action: 'ui.pane.focus', args: { paneId: 'pb' }, caller_pane_id: 'pa' }))
    await flush()
    expect(focus).toHaveBeenCalledTimes(1)
    expect(sent.find((s) => s.type === 'ui.invoke.result')?.payload).toMatchObject({ ok: true, result: 'focused' })
  })
})

describe('useUiActionBus — an agent cannot close itself', () => {
  // The backend refuses these first (_self_scope_refusal); the window repeats
  // the rule with the identity the backend put on the request, so no route
  // into this window closes the caller's own pane, workspace or window.
  function setup(opts: { hostsPane?: (id: string) => boolean } = {}) {
    const { backend, emit, sent } = createMockBackend()
    const ran = vi.fn((args: unknown) => args)
    const reclaim = vi.fn((args: unknown) => ({ reclaimed: (args as { paneId: string[] }).paneId, refused: [] }))
    for (const action of ['ui.pane.close', 'ui.pane.rebuild', 'ui.workspace.close', 'ui.window.close']) registerCommand(action, ran)
    registerCommand('ui.pane.reclaim', reclaim)
    useUiActionBus({
      backend,
      currentWorkspace: ref('/ws'),
      buildSnapshot: () => ({}),
      ownsWorkspace: (p) => p.replace(/\/+$/, '') === '/ws',
      hostsPane: opts.hostsPane,
    })
    const replies = () => sent.filter((s) => s.type === 'ui.invoke.result').map((s) => s.payload as { ok: boolean; error: string | null; result: unknown })
    return { emit, ran, reclaim, replies }
  }
  const asCaller = { caller_pane_id: 'pa', caller_workspace_path: '/ws', addressed: true }

  it('refuses ui.pane.close naming the caller itself', async () => {
    const { emit, ran, replies } = setup()
    emit('ui.invoke.request', baseRequest({ action: 'ui.pane.close', args: { paneId: 'pa' }, ...asCaller }))
    await flush()
    expect(ran).not.toHaveBeenCalled()
    expect(replies()[0]).toMatchObject({ ok: false })
    expect(replies()[0].error).toMatch(/^self-close/)
  })

  it('still closes another pane', async () => {
    const { emit, ran, replies } = setup()
    emit('ui.invoke.request', baseRequest({ action: 'ui.pane.close', args: { paneId: 'pb' }, ...asCaller }))
    await flush()
    expect(ran).toHaveBeenCalledTimes(1)
    expect(replies()[0]).toMatchObject({ ok: true })
  })

  it('refuses ui.pane.rebuild naming the caller, alone or in paneIds', async () => {
    for (const args of [{ paneId: 'pa' }, { paneIds: ['pb', 'pa'] }]) {
      const { emit, ran, replies } = setup()
      emit('ui.invoke.request', baseRequest({ action: 'ui.pane.rebuild', args, ...asCaller }))
      await flush()
      expect(ran).not.toHaveBeenCalled()
      expect(replies()[0].error).toMatch(/^self-rebuild/)
    }
  })

  it('refuses ui.workspace.close on the caller\'s own workspace, trailing slash or not', async () => {
    const { emit, ran, replies } = setup()
    emit('ui.invoke.request', baseRequest({ action: 'ui.workspace.close', args: { path: '/ws/' }, ...asCaller }))
    await flush()
    expect(ran).not.toHaveBeenCalled()
    expect(replies()[0].error).toMatch(/^self-workspace-close/)
  })

  it('refuses ui.window.close in a window holding the caller\'s workspace', async () => {
    const { emit, ran, replies } = setup()
    emit('ui.invoke.request', baseRequest({ action: 'ui.window.close', args: {}, ...asCaller }))
    await flush()
    expect(ran).not.toHaveBeenCalled()
    expect(replies()[0].error).toMatch(/^self-window-close/)
  })

  it('refuses ui.window.close in a window hosting the caller pane, whatever its workspace', async () => {
    const { emit, ran, replies } = setup({ hostsPane: (id) => id === 'pa' })
    emit('ui.invoke.request', baseRequest({
      action: 'ui.window.close', args: {}, caller_pane_id: 'pa', caller_workspace_path: '/elsewhere', addressed: true,
    }))
    await flush()
    expect(ran).not.toHaveBeenCalled()
    expect(replies()[0].error).toMatch(/^self-window-close/)
  })

  it('takes the caller out of a reclaim batch and reports it refused', async () => {
    const { emit, reclaim, replies } = setup()
    emit('ui.invoke.request', baseRequest({ action: 'ui.pane.reclaim', args: { paneId: ['pa', 'pb'] }, ...asCaller }))
    await flush()
    expect(reclaim).toHaveBeenCalledWith({ paneId: ['pb'] })
    expect(replies()[0]).toMatchObject({
      ok: true,
      result: { reclaimed: ['pb'], refused: [{ paneId: 'pa', reason: 'self' }] },
    })
  })

  it('answers a reclaim of only the caller without running it', async () => {
    const { emit, reclaim, replies } = setup()
    emit('ui.invoke.request', baseRequest({ action: 'ui.pane.reclaim', args: { paneId: 'pa' }, ...asCaller }))
    await flush()
    expect(reclaim).not.toHaveBeenCalled()
    expect(replies()[0]).toMatchObject({ ok: true, result: { reclaimed: [], refused: [{ paneId: 'pa', reason: 'self' }] } })
  })

  it('leaves a host caller (no pane) unaffected', async () => {
    const { emit, ran, replies } = setup()
    emit('ui.invoke.request', baseRequest({ action: 'ui.pane.close', args: { paneId: 'pa' } }))
    await flush()
    expect(ran).toHaveBeenCalledTimes(1)
    expect(replies()[0]).toMatchObject({ ok: true })
  })
})

describe('useUiActionBus — self protection, review #534', () => {
  function setup(opts: { hostsPane?: (id: string) => boolean; focused?: string[]; slot?: string[] } = {}) {
    const { backend, emit, sent } = createMockBackend()
    const ran = vi.fn(() => 'ran')
    for (const action of [
      'workbench.action.closeWindow', 'workbench.action.closeActivePane', 'workbench.action.rebuildFocusedPane',
      'ui.workspace.close', 'ui.pipeline.abort', 'ui.pipeline.reset', 'ui.pipeline.restart', 'ui.pipeline.restart_from',
    ]) registerCommand(action, ran)
    registerCommand('ui.pane.reclaim', () => { throw new Error('boom') })
    useUiActionBus({
      backend,
      currentWorkspace: ref('/ws'),
      buildSnapshot: () => ({}),
      ownsWorkspace: (p) => p.replace(/\/+$/, '') === '/ws',
      hostsPane: opts.hostsPane,
      focusedPaneIds: () => opts.focused ?? [],
      isPipelineSlot: (id) => (opts.slot ?? []).includes(id),
    })
    const replies = () => sent.filter((s) => s.type === 'ui.invoke.result').map((s) => s.payload as { ok: boolean; error: string | null; result: unknown })
    return { emit, ran, replies }
  }
  const asCaller = { caller_pane_id: 'pa', caller_workspace_path: '/ws', addressed: true }

  it('refuses workbench.action.closeWindow in the caller\'s own window', async () => {
    const { emit, ran, replies } = setup()
    emit('ui.invoke.request', baseRequest({ action: 'workbench.action.closeWindow', ...asCaller }))
    await flush()
    expect(ran).not.toHaveBeenCalled()
    expect(replies()[0].error).toMatch(/^self-window-close/)
  })

  it('refuses workbench.action.closeWindow in a window hosting the caller even for another project', async () => {
    const { emit, ran } = setup({ hostsPane: (id) => id === 'pa' })
    emit('ui.invoke.request', baseRequest({ action: 'workbench.action.closeWindow', caller_pane_id: 'pa', caller_workspace_path: '/other' }))
    await flush()
    expect(ran).not.toHaveBeenCalled()
  })

  it('lets workbench.action.closeWindow close a window that is not the caller\'s', async () => {
    const { emit, ran } = setup()
    emit('ui.invoke.request', baseRequest({ action: 'workbench.action.closeWindow', caller_pane_id: 'pa', caller_workspace_path: '/other' }))
    await flush()
    expect(ran).toHaveBeenCalledTimes(1)
  })

  it('refuses the focused-pane commands while the focused pane is the caller', async () => {
    const { emit, ran, replies } = setup({ focused: ['pa'] })
    emit('ui.invoke.request', baseRequest({ action: 'workbench.action.closeActivePane', ...asCaller }))
    emit('ui.invoke.request', baseRequest({ request_id: 'req-2', action: 'workbench.action.rebuildFocusedPane', ...asCaller }))
    await flush()
    expect(ran).not.toHaveBeenCalled()
    expect(replies().map((r) => r.error)).toEqual([expect.stringMatching(/^self-close/), expect.stringMatching(/^self-close/)])
  })

  it('runs the focused-pane commands when another pane has focus', async () => {
    const { emit, ran } = setup({ focused: ['pb'] })
    emit('ui.invoke.request', baseRequest({ action: 'workbench.action.closeActivePane', ...asCaller }))
    await flush()
    expect(ran).toHaveBeenCalledTimes(1)
  })

  it('refuses a pipeline slot tearing down its own run', async () => {
    const { emit, ran } = setup({ slot: ['pa'] })
    for (const action of ['ui.pipeline.abort', 'ui.pipeline.reset', 'ui.pipeline.restart', 'ui.pipeline.restart_from']) {
      emit('ui.invoke.request', baseRequest({ request_id: action, action, ...asCaller }))
    }
    await flush()
    expect(ran).not.toHaveBeenCalled()
  })

  it('lets a pane that is not a slot drive the pipeline', async () => {
    const { emit, ran } = setup({ slot: ['pb'] })
    emit('ui.invoke.request', baseRequest({ action: 'ui.pipeline.abort', ...asCaller }))
    await flush()
    expect(ran).toHaveBeenCalledTimes(1)
  })

  it('refuses ui.pipeline.reset from any pane this window hosts, slot or not', async () => {
    const { emit, ran, replies } = setup({ hostsPane: (id) => id === 'pa' })
    emit('ui.invoke.request', baseRequest({ action: 'ui.pipeline.reset', ...asCaller }))
    await flush()
    expect(ran).not.toHaveBeenCalled()
    expect(replies()[0].error).toMatch(/^self-close/)
  })

  it('runs ui.pipeline.reset for a caller in another window', async () => {
    const { emit, ran } = setup({ hostsPane: () => false })
    emit('ui.invoke.request', baseRequest({ action: 'ui.pipeline.reset', caller_pane_id: 'pa', caller_workspace_path: '/other' }))
    await flush()
    expect(ran).toHaveBeenCalledTimes(1)
  })

  it('refuses a case variant of the caller\'s own workspace', async () => {
    const { emit, ran, replies } = setup()
    emit('ui.invoke.request', baseRequest({ action: 'ui.workspace.close', args: { path: '/WS/' }, ...asCaller }))
    await flush()
    expect(ran).not.toHaveBeenCalled()
    expect(replies()[0].error).toMatch(/^self-workspace-close/)
  })

  it('keeps the caller\'s refused row when the reduced reclaim batch fails', async () => {
    const { emit, replies } = setup()
    emit('ui.invoke.request', baseRequest({ action: 'ui.pane.reclaim', args: { paneId: ['pa', 'pb'] }, ...asCaller }))
    await flush()
    expect(replies()[0]).toMatchObject({ ok: false, result: { refused: [{ paneId: 'pa', reason: 'self' }] } })
  })
})

describe('useUiActionBus — announcing the workspaces a window holds', () => {
  it('announces them once setup is done, and again when they change', async () => {
    const { backend, sent } = createMockBackend()
    const held = ref<string[]>(['/ws'])
    useUiActionBus({
      backend,
      currentWorkspace: ref('/ws'),
      buildSnapshot: () => ({}),
      connectionStatus: ref('connected'),
      heldWorkspaces: () => held.value,
    })
    await flush()
    const ready = () => sent.filter((s) => s.type === 'ui.invoke.ready').map((s) => (s.payload as { workspaces?: string[] }).workspaces)
    expect(ready().at(-1)).toEqual(['/ws'])
    held.value = ['/ws', '/other']
    await flush()
    expect(ready().at(-1)).toEqual(['/ws', '/other'])
  })

  it('leaves the field out while the held list cannot be read yet', async () => {
    const { backend, sent } = createMockBackend()
    let ready = false
    useUiActionBus({
      backend,
      currentWorkspace: ref('/ws'),
      buildSnapshot: () => ({}),
      connectionStatus: ref('connected'),
      heldWorkspaces: () => { if (!ready) throw new ReferenceError('not declared yet'); return ['/ws'] },
    })
    const first = sent.find((s) => s.type === 'ui.invoke.ready')?.payload as Record<string, unknown>
    expect(first).toBeDefined()
    expect('workspaces' in first).toBe(false)
    ready = true
  })
})

describe('useUiActionBus — announcing the bus to the backend', () => {
  // The backend hands a global request (ui.workspace.open) only to a window
  // that announced it runs this bus; plugin and editor windows never answer.
  it('announces ui.invoke.ready once connected, and again on every reconnect', async () => {
    const { backend, sent, status } = createMockBackend('connecting')
    const off = useUiActionBus({
      backend, currentWorkspace: ref('/ws'), buildSnapshot: () => ({}), connectionStatus: status,
    })
    await flush()
    expect(sent.filter((s) => s.type === 'ui.invoke.ready')).toHaveLength(0)

    status.value = 'connected'
    await flush()
    status.value = 'disconnected'
    await flush()
    status.value = 'connected'
    await flush()

    expect(sent.filter((s) => s.type === 'ui.invoke.ready')).toHaveLength(2)
    off()
  })

  it('announces itself as focused when the window gains focus', async () => {
    const { backend, sent, status } = createMockBackend('connected')
    const focusTarget = new EventTarget()
    const off = useUiActionBus({
      backend, currentWorkspace: ref('/ws'), buildSnapshot: () => ({}),
      connectionStatus: status, focusTarget,
    })
    await flush()

    focusTarget.dispatchEvent(new Event('focus'))
    await flush()

    const ready = sent.filter((s) => s.type === 'ui.invoke.ready')
    expect(ready.at(-1)?.payload).toEqual({ focused: true, window_id: expect.any(String) })

    off()
    focusTarget.dispatchEvent(new Event('focus'))
    await flush()
    expect(sent.filter((s) => s.type === 'ui.invoke.ready')).toHaveLength(ready.length)
  })
})

// ui.accounts.* is reachable from MCP only, through its dedicated tools: the
// window never registers it in the command registry (so no keybinding and no
// ui_list_actions entry can reach it), and the bus hands it to the account
// actions App.vue provides, with the caller pane taken from the credential.
describe('useUiActionBus — account actions', () => {
  function setup(signIn = vi.fn(async () => ({ status: 'started', loginPaneId: 'login-1' }))) {
    const { backend, emit, sent } = createMockBackend()
    useUiActionBus({ backend, currentWorkspace: ref('/ws'), buildSnapshot: () => ({}), accountActions: { signIn } })
    return { signIn, sent, emit }
  }

  it('hands ui.accounts.signIn to the account actions with the caller pane', async () => {
    const { signIn, sent, emit } = setup()
    const args = { agentKey: 'codex', profileId: 'p-2', mode: 'isolated', reason: 'out of quota' }
    emit('ui.invoke.request', baseRequest({ action: 'ui.accounts.signIn', args, caller_pane_id: 'pa', addressed: true }))
    await flush()
    expect(signIn).toHaveBeenCalledWith(args, 'pa', expect.any(AbortSignal))
    const reply = sent.find((s) => s.type === 'ui.invoke.result')
    expect(reply?.payload).toMatchObject({ ok: true, result: { status: 'started', loginPaneId: 'login-1' } })
  })

  it('refuses a caller with no pane', async () => {
    const { signIn, sent, emit } = setup()
    emit('ui.invoke.request', baseRequest({ action: 'ui.accounts.signIn', args: {}, addressed: true }))
    await flush()
    expect(signIn).not.toHaveBeenCalled()
    const reply = sent.find((s) => s.type === 'ui.invoke.result')
    expect(reply?.payload).toMatchObject({ ok: false })
  })

  it('never runs a registered command of that name', async () => {
    const registered = vi.fn(() => 'ran')
    registerCommand('ui.accounts.signIn', registered)
    const { backend, emit, sent } = createMockBackend()
    useUiActionBus({ backend, currentWorkspace: ref('/ws'), buildSnapshot: () => ({}) })
    emit('ui.invoke.request', baseRequest({ action: 'ui.accounts.signIn', args: {}, caller_pane_id: 'pa', addressed: true }))
    await flush()
    expect(registered).not.toHaveBeenCalled()
    expect(sent.find((s) => s.type === 'ui.invoke.result')?.payload).toMatchObject({ ok: false })
  })

  it('refuses an unknown account action', async () => {
    const { signIn, sent, emit } = setup()
    emit('ui.invoke.request', baseRequest({ action: 'ui.accounts.remove', args: {}, caller_pane_id: 'pa', addressed: true }))
    await flush()
    expect(signIn).not.toHaveBeenCalled()
    expect(sent.find((s) => s.type === 'ui.invoke.result')?.payload).toMatchObject({ ok: false })
  })

  // Plan mcp_614482 P3: cli_account_switch reaches the window's switch the
  // same way, with the caller pane and the withdrawal signal.
  it('hands ui.accounts.switch to the account actions with the caller pane', async () => {
    const { backend, emit, sent } = createMockBackend()
    const signIn = vi.fn()
    const switchAccount = vi.fn(async () => ({ status: 'switched', from: 'A', to: 'B' }))
    useUiActionBus({ backend, currentWorkspace: ref('/ws'), buildSnapshot: () => ({}), accountActions: { signIn, switch: switchAccount } })
    const args = { agentKey: 'claude', profileId: 'p-2', reason: 'out of quota' }
    emit('ui.invoke.request', baseRequest({ action: 'ui.accounts.switch', args, caller_pane_id: 'pa', addressed: true }))
    await flush()
    expect(switchAccount).toHaveBeenCalledWith(args, 'pa', expect.any(AbortSignal))
    expect(signIn).not.toHaveBeenCalled()
    expect(sent.find((s) => s.type === 'ui.invoke.result')?.payload).toMatchObject({ ok: true, result: { status: 'switched' } })
  })

  it('refuses ui.accounts.switch from a caller with no pane, or with no switch action', async () => {
    const { backend, emit, sent } = createMockBackend()
    const switchAccount = vi.fn()
    useUiActionBus({ backend, currentWorkspace: ref('/ws'), buildSnapshot: () => ({}), accountActions: { signIn: vi.fn(), switch: switchAccount } })
    emit('ui.invoke.request', baseRequest({ action: 'ui.accounts.switch', args: {}, addressed: true }))
    await flush()
    expect(switchAccount).not.toHaveBeenCalled()
    expect(sent.find((s) => s.type === 'ui.invoke.result')?.payload).toMatchObject({ ok: false })

    const other = createMockBackend()
    useUiActionBus({ backend: other.backend, currentWorkspace: ref('/ws'), buildSnapshot: () => ({}), accountActions: { signIn: vi.fn() } })
    other.emit('ui.invoke.request', baseRequest({ action: 'ui.accounts.switch', args: {}, caller_pane_id: 'pa', addressed: true }))
    await flush()
    expect(other.sent.find((s) => s.type === 'ui.invoke.result')?.payload).toMatchObject({ ok: false })
  })

  // Plan telegram_904bcf: a chat's /account menu reads its rows the same way.
  it('hands ui.accounts.channelMenu to the account actions with the caller pane', async () => {
    const { backend, emit, sent } = createMockBackend()
    const channelMenu = vi.fn(() => ({ status: 'ok', rows: [] }))
    useUiActionBus({ backend, currentWorkspace: ref('/ws'), buildSnapshot: () => ({}), accountActions: { signIn: vi.fn(), channelMenu } })
    emit('ui.invoke.request', baseRequest({ action: 'ui.accounts.channelMenu', args: { agentKey: 'claude' }, caller_pane_id: 'pa', addressed: true }))
    await flush()
    expect(channelMenu).toHaveBeenCalledWith({ agentKey: 'claude' }, 'pa', expect.any(AbortSignal))
    expect(sent.find((s) => s.type === 'ui.invoke.result')?.payload).toMatchObject({ ok: true, result: { status: 'ok' } })
  })

  // Plan agent-0-2-42_3f728e: the backend switches for a chat button
  // (Telegram) with no calling pane; the request names its requester.
  it('hands a requester-named ui.accounts.switch with no pane to the switch action', async () => {
    const { backend, emit, sent } = createMockBackend()
    const signIn = vi.fn()
    const switchAccount = vi.fn(async () => ({ status: 'queued', waiting: 1 }))
    useUiActionBus({ backend, currentWorkspace: ref('/ws'), buildSnapshot: () => ({}), accountActions: { signIn, switch: switchAccount } })
    const args = { agentKey: 'claude', profileId: 'p-2', requester: { source: 'telegram', name: 'telegram:me' } }
    emit('ui.invoke.request', baseRequest({ action: 'ui.accounts.switch', args, global: true }))
    await flush()
    expect(switchAccount).toHaveBeenCalledWith(args, '', expect.any(AbortSignal))
    expect(sent.find((s) => s.type === 'ui.invoke.result')?.payload).toMatchObject({ ok: true, result: { status: 'queued' } })
  })

  it('still refuses a pane-less sign-in, requester or not', async () => {
    const { signIn, sent, emit } = setup()
    emit('ui.invoke.request', baseRequest({ action: 'ui.accounts.signIn', args: { requester: { source: 'telegram', name: 'x' } }, global: true }))
    await flush()
    expect(signIn).not.toHaveBeenCalled()
    expect(sent.find((s) => s.type === 'ui.invoke.result')?.payload).toMatchObject({ ok: false })
  })

  it('acts only on the project the window is showing', async () => {
    const { backend, emit, sent } = createMockBackend()
    const signIn = vi.fn()
    useUiActionBus({ backend, currentWorkspace: ref('/other'), buildSnapshot: () => ({}), ownsWorkspace: () => true, accountActions: { signIn } })
    emit('ui.invoke.request', baseRequest({ action: 'ui.accounts.signIn', args: {}, caller_pane_id: 'pa', addressed: true }))
    await flush()
    expect(signIn).not.toHaveBeenCalled()
    expect(sent.find((s) => s.type === 'ui.invoke.result')?.payload).toMatchObject({ ok: false })
  })
})

// Review #438 LOW-1: a sign-in confirmation outlives nothing that asked for it.
// The handler gets a signal that aborts when the backend withdraws the request
// (ui.invoke.cancel) or the window loses the backend, so the dialog closes
// instead of opening a pane nobody is waiting for.
describe('useUiActionBus — withdrawn account requests', () => {
  function setup() {
    const { backend, emit } = createMockBackend()
    const status = ref('connected')
    const signals: AbortSignal[] = []
    const signIn = vi.fn((_args: Record<string, unknown>, _caller: string, signal?: AbortSignal) => {
      signals.push(signal!)
      return new Promise(() => { /* the user has not answered */ })
    })
    useUiActionBus({ backend, currentWorkspace: ref('/ws'), buildSnapshot: () => ({}), connectionStatus: status, accountActions: { signIn } })
    emit('ui.invoke.request', baseRequest({ request_id: 'r-1', action: 'ui.accounts.signIn', args: {}, caller_pane_id: 'pa', addressed: true }))
    return { emit, status, signals }
  }

  it('aborts the handler when the backend withdraws that request', async () => {
    const { emit, signals } = setup()
    await flush()
    expect(signals[0].aborted).toBe(false)
    emit('ui.invoke.cancel', { request_id: 'other' })
    expect(signals[0].aborted).toBe(false)
    emit('ui.invoke.cancel', { request_id: 'r-1' })
    expect(signals[0].aborted).toBe(true)
  })

  it('aborts the handler when the window loses the backend', async () => {
    const { status, signals } = setup()
    await flush()
    status.value = 'reconnecting'
    await flush()
    expect(signals[0].aborted).toBe(true)
  })
})
