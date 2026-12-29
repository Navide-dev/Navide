// @vitest-environment happy-dom
import { afterEach, describe, expect, it } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import AcpPane from '../AcpPane.vue'
import type { AcpPort } from '../../composables/useAcpSession'
import { flushSettingsOnExit, initSettingsBackend, settingsReady } from '@navide/plugin-ui/shared'
import { __resetSettingsForTest } from '@navide/plugin-ui/shared/testing'
import { ref } from 'vue'
import { setAcpEnabled } from '../../composables/useAcpPrefs'

type Reply = { ok: boolean; payload: unknown; error: { code: string; message: string; details?: Record<string, unknown> } | null }

class FakePort implements AcpPort {
  sent: Array<{ type: string; payload: Record<string, unknown> }> = []
  handlers = new Map<string, Array<(payload: unknown) => void>>()
  createReply: Promise<Reply> = Promise.resolve(ok({ session: { session_id: 's1', state: 'idle' } }))

  send<T>(type: string, payload: Record<string, unknown> = {}): Promise<{ id: string; type: string; ok: boolean; payload: T | null; error: Reply['error']; timestamp: string }> {
    this.sent.push({ type, payload })
    const reply: Promise<Reply> = type === 'acp.create' ? this.createReply
      : type === 'acp.prompt' ? Promise.resolve(ok({ status: 'sent' }))
        : type === 'acp.cancel' ? Promise.resolve(ok({ cancel_sent: true }))
          : type === 'acp.permission_answer' ? Promise.resolve(ok({ answered: true }))
            : Promise.resolve(ok({}))
    return reply.then((r) => ({ id: 'x', type: `${type}.result`, timestamp: '', ...r }) as never)
  }

  on(type: string, cb: (payload: unknown) => void): () => void {
    const list = this.handlers.get(type) ?? []
    list.push(cb)
    this.handlers.set(type, list)
    return () => this.handlers.set(type, (this.handlers.get(type) ?? []).filter((h) => h !== cb))
  }

  emit(type: string, payload: Record<string, unknown>): void {
    for (const handler of this.handlers.get(type) ?? []) handler({ session_id: 's1', pane_id: 'p1', ...payload })
  }

  count(type: string): number {
    return this.sent.filter((m) => m.type === type).length
  }
}

function ok(payload: unknown): Reply {
  return { ok: true, payload, error: null }
}

let wrapper: VueWrapper | undefined

/** What AcpPane exposes (lib/acpHost.ts AcpPaneApi plus what these tests read). */
interface PaneApi {
  spawn(opts: { cwd: string; agentKey?: string; outputLogFile?: string; command?: string[] }): Promise<void>
  kill(opts?: unknown): Promise<void>
  interrupt(): Promise<boolean>
  status: string
  displayStatus: string
  awaitingKind: string | null
  text: string
  textSeen: number
  lastActivityAt: number
  hasDraft: boolean
  permissionWaitLive(): boolean
  setStopped(stopped: boolean): void
  insertText(text: string, opts?: { submit?: boolean }): boolean
  prompt(text: string): Promise<string>
}

function mountPane(port: FakePort): { wrapper: VueWrapper; pane: PaneApi } {
  wrapper = mount(AcpPane, {
    props: { paneId: 'p1', title: 'Agent', agentKey: 'opencode', workspacePath: '/work', acpPort: port },
    global: { plugins: [i18n] },
  }) as VueWrapper
  return { wrapper, pane: wrapper.vm as unknown as PaneApi }
}

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  i18n.global.locale.value = 'en-US'
})

describe('AcpPane', () => {
  it('starts its agent over ACP with this pane, CLI and folder', async () => {
    const port = new FakePort()
    const { pane } = mountPane(port)

    await pane.spawn({ command: [], cwd: '/work', agentKey: 'opencode' })

    expect(port.sent[0]).toEqual({ type: 'acp.create', payload: { pane_id: 'p1', agent_key: 'opencode', cwd: '/work' } })
    expect(pane.status).toBe('running')
    expect(pane.displayStatus).toBe('idle')
  })

  // ACP turned on a moment ago: the backend has no ACP launch until the switch reaches it.
  it('asks for its agent only once the ACP switch just turned on has reached the backend', async () => {
    let release: () => void = () => {}
    initSettingsBackend({
      status: ref('connected'),
      getAll: async () => ({}),
      setMany: () => new Promise<void>((resolve) => { release = resolve }),
      onChanged: () => () => undefined,
    })
    try {
      await settingsReady()
      flushSettingsOnExit()
      release()
      await flushPromises()
      setAcpEnabled(true)
      const port = new FakePort()
      const { pane } = mountPane(port)
      const spawning = pane.spawn({ command: [], cwd: '/work', agentKey: 'gemini' })
      await flushPromises()
      expect(port.count('acp.create')).toBe(0)
      release()
      await spawning
      expect(port.count('acp.create')).toBe(1)
    } finally {
      setAcpEnabled(false)
      __resetSettingsForTest()
    }
  })

  // The switch cannot be sent (not connected): the pane is not held for it.
  it('still asks for its agent when the ACP switch cannot reach the backend', async () => {
    initSettingsBackend({
      status: ref('disconnected'),
      getAll: async () => ({}),
      setMany: async () => undefined,
      onChanged: () => () => undefined,
    })
    try {
      setAcpEnabled(true)
      const port = new FakePort()
      const { pane } = mountPane(port)
      await pane.spawn({ command: [], cwd: '/work', agentKey: 'gemini' })
      expect(port.count('acp.create')).toBe(1)
    } finally {
      setAcpEnabled(false)
      __resetSettingsForTest()
    }
  })

  it('waits for the user to allow the folder, and asks again when they start it after refusing', async () => {
    const port = new FakePort()
    const held = (state: string): Reply => ({ ok: false, payload: null, error: { code: 'FOLDER_NEEDS_CONFIRM', message: '', details: { path: '/work', state } } })
    port.createReply = Promise.resolve(held('waiting'))
    const { wrapper, pane } = mountPane(port)
    await pane.spawn({ cwd: '/work', agentKey: 'opencode' })
    await flushPromises()
    expect(pane.displayStatus).toBe('awaiting')
    expect(wrapper.find('[data-testid="acp-start-held"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="acp-ended"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="acp-start-again"]').exists()).toBe(false)

    ;(pane as unknown as { declineHeldStart(): void }).declineHeldStart()
    await flushPromises()
    expect(pane.displayStatus).toBe('stopped')
    await wrapper.get('[data-testid="acp-start-again"]').trigger('click')
    await flushPromises()
    const creates = port.sent.filter((m) => m.type === 'acp.create').map((m) => m.payload)
    expect(creates).toHaveLength(2)
    expect(creates[1].user_initiated).toBe(true)
    expect(creates.map((c) => c.opened_by_hand)).toEqual([undefined, true])
  })

  it('draws the conversation from acp.update and exposes it as the pane text', async () => {
    const port = new FakePort()
    const { wrapper, pane } = mountPane(port)
    await pane.spawn({ command: [], cwd: '/work' })

    port.emit('acp.update', { update: { sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: '<script>x</script> done' } } })
    await flushPromises()

    expect(pane.text).toBe('<script>x</script> done')
    expect(pane.textSeen).toBeGreaterThan(0)
    expect(pane.lastActivityAt).toBeGreaterThan(0)
    // Shown as text: the agent's output is never rendered as HTML.
    expect(wrapper.find('.acp-transcript script').exists()).toBe(false)
    expect(wrapper.find('.acp-transcript').text()).toContain('<script>x</script> done')
  })

  it('marks a refused prompt as not sent and puts its text back in the composer', async () => {
    const port = new FakePort()
    const { wrapper, pane } = mountPane(port)
    await pane.spawn({ command: [], cwd: '/work' })
    const send = port.send.bind(port)
    port.send = ((type: string, payload?: Record<string, unknown>) => (type === 'acp.prompt'
      ? Promise.resolve({ id: 'x', type, timestamp: '', ok: false, payload: null, error: { code: 'ACP_NO_SESSION', message: 'gone' } })
      : send(type, payload))) as FakePort['send']

    await wrapper.find('textarea').setValue('hello agent')
    await wrapper.find('[data-testid="acp-send"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="acp-unsent"]').text()).toBe('Not sent')
    expect((wrapper.find('textarea').element as HTMLTextAreaElement).value).toBe('hello agent')
    expect(pane.text).toBe('')
  })

  it('streams a reply into bounded parts: small chunks join one, a long reply starts more', async () => {
    const port = new FakePort()
    const { wrapper, pane } = mountPane(port)
    await pane.spawn({ command: [], cwd: '/work' })
    const chunk = (text: string): void => {
      port.emit('acp.update', { update: { sessionUpdate: 'agent_message_chunk', content: { type: 'text', text } } })
    }

    for (const piece of ['a', 'b', 'c']) chunk(piece)
    await flushPromises()
    expect(wrapper.findAll('.acp-entry[data-role="agent"] > span').map((n) => n.text())).toEqual(['abc'])

    chunk('x'.repeat(2046))
    await flushPromises()
    expect(wrapper.findAll('.acp-entry[data-role="agent"] > span')).toHaveLength(2)
    expect(pane.text).toBe(`abc${'x'.repeat(2046)}`)
  })

  it('marks a prompt whose reply was lost as not confirmed, and keeps it out of the composer', async () => {
    const port = new FakePort()
    const { wrapper, pane } = mountPane(port)
    await pane.spawn({ command: [], cwd: '/work' })
    const send = port.send.bind(port)
    port.send = ((type: string, payload?: Record<string, unknown>) => (type === 'acp.prompt'
      ? Promise.reject(new Error('request acp.prompt timeout'))
      : send(type, payload))) as FakePort['send']

    await wrapper.find('textarea').setValue('hello agent')
    await wrapper.find('[data-testid="acp-send"]').trigger('click')
    await flushPromises()

    // The backend may have it: it is neither shown as sent nor offered for a resend.
    expect(wrapper.find('[data-testid="acp-unconfirmed"]').text()).toBe('Not confirmed')
    expect((wrapper.find('textarea').element as HTMLTextAreaElement).value).toBe('')
    expect(pane.text).toBe('> hello agent')
  })

  it('marks a prompt that never left the window as not sent', async () => {
    const port = new FakePort()
    const { wrapper, pane } = mountPane(port)
    await pane.spawn({ command: [], cwd: '/work' })
    const send = port.send.bind(port)
    port.send = ((type: string, payload?: Record<string, unknown>) => (type === 'acp.prompt'
      ? Promise.reject(new Error('ws not open'))
      : send(type, payload))) as FakePort['send']

    await wrapper.find('textarea').setValue('hello agent')
    await wrapper.find('[data-testid="acp-send"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="acp-unsent"]').exists()).toBe(true)
    expect((wrapper.find('textarea').element as HTMLTextAreaElement).value).toBe('hello agent')
  })

  it('follows the bottom while text streams in only when the reader is already there', async () => {
    const port = new FakePort()
    const { wrapper, pane } = mountPane(port)
    await pane.spawn({ command: [], cwd: '/work' })
    const el = wrapper.find('.acp-transcript').element as HTMLElement
    // The content grows as the DOM does: 10px per rendered character.
    Object.defineProperty(el, 'scrollHeight', { configurable: true, get: () => 1000 + 10 * (el.textContent ?? '').length })
    Object.defineProperty(el, 'clientHeight', { configurable: true, get: () => 200 })
    const chunk = async (text: string): Promise<void> => {
      port.emit('acp.update', { update: { sessionUpdate: 'agent_message_chunk', content: { type: 'text', text } } })
      await flushPromises()
    }

    el.scrollTop = 800 // at the bottom
    await chunk('one')
    expect(el.scrollTop).toBe(1030)

    el.scrollTop = 300 // scrolled up to read
    await chunk('two')
    expect(el.scrollTop).toBe(300)
  })

  it('sends what is typed as a prompt', async () => {
    const port = new FakePort()
    const { wrapper, pane } = mountPane(port)
    await pane.spawn({ command: [], cwd: '/work' })

    await wrapper.find('textarea').setValue('hello agent')
    await wrapper.find('[data-testid="acp-send"]').trigger('click')
    await flushPromises()

    expect(port.sent.find((m) => m.type === 'acp.prompt')?.payload).toEqual({ session_id: 's1', text: 'hello agent' })
  })

  it('shows a permission request and answers it with the option the user picked', async () => {
    const port = new FakePort()
    const { wrapper, pane } = mountPane(port)
    await pane.spawn({ command: [], cwd: '/work' })
    port.emit('acp.state', { state: 'running' })
    port.emit('acp.permission', {
      request_id: 'r1',
      toolCall: { title: 'Write notes.md' },
      options: [{ optionId: 'yes', name: 'Allow once', kind: 'allow_once' }, { optionId: 'no', name: 'Reject', kind: 'reject_once' }],
    })
    await flushPromises()

    expect(pane.displayStatus).toBe('awaiting')
    expect(pane.awaitingKind).toBe('permission')
    const buttons = wrapper.findAll('[data-testid="acp-permission"] button')
    expect(buttons.map((b) => b.text())).toEqual(['Allow once', 'Reject'])
    await buttons[1].trigger('click')
    await flushPromises()

    expect(port.sent.find((m) => m.type === 'acp.permission_answer')?.payload).toEqual({ session_id: 's1', request_id: 'r1', option_id: 'no' })
    port.emit('acp.permission_closed', { request_id: 'r1' })
    await flushPromises()
    expect(pane.displayStatus).toBe('running')
  })

  it('keeps the option the user picked in the transcript once it was answered', async () => {
    const port = new FakePort()
    const { wrapper, pane } = mountPane(port)
    await pane.spawn({ command: [], cwd: '/work' })
    port.emit('acp.state', { state: 'running' })
    port.emit('acp.permission', {
      request_id: 'r1',
      toolCall: { title: 'Write notes.md' },
      options: [{ optionId: 'yes', name: 'Allow once', kind: 'allow_once' }, { optionId: 'no', name: 'Reject', kind: 'reject_once' }],
    })
    await flushPromises()
    await wrapper.findAll('[data-testid="acp-permission"] button')[0].trigger('click')
    port.emit('acp.permission_closed', { request_id: 'r1' })
    await flushPromises()

    expect(wrapper.find('[data-testid="acp-picked"]').text()).toBe(i18n.global.t('pane.acp.picked', { label: 'Allow once' }))
    expect(wrapper.find('[data-testid="acp-permission"]').exists()).toBe(false)
  })

  it('interrupts with a cancel of the turn', async () => {
    const port = new FakePort()
    const { pane } = mountPane(port)
    await pane.spawn({ command: [], cwd: '/work' })

    expect(await pane.interrupt()).toBe(true)
    expect(port.count('acp.cancel')).toBe(1)
  })

  it('risk 1: closing a pane mid-start takes effect at once, without waiting for the start', async () => {
    const port = new FakePort()
    let answerCreate: (r: Reply) => void = () => {}
    port.createReply = new Promise((resolve) => { answerCreate = resolve })
    const { pane } = mountPane(port)
    const spawning = pane.spawn({ command: [], cwd: '/work' })
    await flushPromises()
    expect(pane.displayStatus).toBe('starting')

    // The start never answers here: kill() must still resolve (acp.create may take minutes).
    await pane.kill({ force: true })

    expect(port.sent.filter((m) => m.type === 'acp.kill').map((m) => m.payload)).toEqual([{ pane_id: 'p1' }])
    expect(pane.displayStatus).toBe('exited')

    // The backend abandons the start; its refusal leaves the pane closed, not failed.
    answerCreate({ ok: false, payload: null, error: { code: 'ACP_CANCELLED', message: 'the pane was closed' } })
    await spawning
    expect(pane.displayStatus).toBe('exited')
  })

  it('risk 1: a start that still answers with a session after the close is stopped too', async () => {
    const port = new FakePort()
    let answerCreate: (r: Reply) => void = () => {}
    port.createReply = new Promise((resolve) => { answerCreate = resolve })
    const { pane } = mountPane(port)
    const spawning = pane.spawn({ command: [], cwd: '/work' })
    await flushPromises()

    await pane.kill({ force: true })
    answerCreate(ok({ session: { session_id: 's1', state: 'idle' } }))
    await spawning

    expect(port.sent.filter((m) => m.type === 'acp.kill').map((m) => m.payload)).toEqual([
      { pane_id: 'p1' }, { session_id: 's1' },
    ])
    expect(pane.displayStatus).toBe('exited')
  })

  it('risk 1: a pane closed after its agent started stops it, exactly once', async () => {
    const port = new FakePort()
    const { pane } = mountPane(port)
    await pane.spawn({ command: [], cwd: '/work' })

    await pane.kill({ force: true })

    expect(port.count('acp.kill')).toBe(1)
    expect(pane.status).toBe('exited')
  })

  it('says why a start failed, with the agent output', async () => {
    const port = new FakePort()
    port.createReply = Promise.resolve({
      ok: false, payload: null,
      error: { code: 'ACP_HANDSHAKE_FAILED', message: 'initialize: version 2', details: { stderr_tail: 'boom' } },
    })
    const { wrapper, pane } = mountPane(port)
    await pane.spawn({ command: [], cwd: '/work' })
    await flushPromises()

    expect(pane.displayStatus).toBe('error')
    expect(wrapper.find('[data-testid="acp-ended"]').text()).toContain('initialize: version 2')
    expect(wrapper.find('[data-testid="acp-ended"] pre').text()).toBe('boom')
  })

  it('reports an exit with its code and stops showing open requests', async () => {
    const port = new FakePort()
    const { pane } = mountPane(port)
    await pane.spawn({ command: [], cwd: '/work' })
    port.emit('acp.permission', { request_id: 'r1', options: [{ optionId: 'yes', name: 'Allow', kind: 'allow_once' }] })
    port.emit('acp.exit', { code: 3, stderr_tail: 'fatal' })
    await flushPromises()

    expect(pane.displayStatus).toBe('exited')
    expect(pane.permissionWaitLive()).toBe(false)
  })

  it('takes inserted text into the composer', async () => {
    const port = new FakePort()
    const { wrapper, pane } = mountPane(port)
    await pane.spawn({ command: [], cwd: '/work' })

    expect(pane.insertText('dictated')).toBe(true)
    await flushPromises()
    expect((wrapper.find('textarea').element as HTMLTextAreaElement).value).toBe('dictated')
    expect(pane.hasDraft).toBe(true)
    pane.setStopped(true)
    await flushPromises()
    expect(wrapper.find('.acp-stopped').exists()).toBe(true)
  })

  it('ignores events of another pane', async () => {
    const port = new FakePort()
    const { pane } = mountPane(port)
    await pane.spawn({ command: [], cwd: '/work' })

    for (const handler of port.handlers.get('acp.update') ?? []) {
      handler({ session_id: 'other', pane_id: 'p2', update: { sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'not mine' } } })
    }
    await flushPromises()

    expect(pane.text).toBe('')
  })

  it('passes the pane output log to the backend, which appends the transcript there', async () => {
    const port = new FakePort()
    const { pane } = mountPane(port)

    await pane.spawn({ command: [], cwd: '/work', agentKey: 'opencode', outputLogFile: '/work/.agent-team/manual/20261023/opencode-p1.log' })

    expect(port.sent[0].payload).toEqual({
      pane_id: 'p1', agent_key: 'opencode', cwd: '/work', output_log_file: '/work/.agent-team/manual/20261023/opencode-p1.log',
    })
  })

  it('hands a prompt to the agent and says how it went; with no session yet, nothing is sent', async () => {
    const port = new FakePort()
    let answerCreate: (r: Reply) => void = () => {}
    port.createReply = new Promise((resolve) => { answerCreate = resolve })
    const { pane } = mountPane(port)
    const spawning = pane.spawn({ command: [], cwd: '/work' })
    await flushPromises()

    expect(await pane.prompt('[Navide MSG] from: a\nhello')).toBe('')
    expect(port.count('acp.prompt')).toBe(0)

    answerCreate(ok({ session: { session_id: 's1', state: 'idle' } }))
    await spawning
    expect(await pane.prompt('[Navide MSG] from: a\nhello')).toBe('sent')
    expect(port.sent.find((m) => m.type === 'acp.prompt')?.payload).toEqual({ session_id: 's1', text: '[Navide MSG] from: a\nhello' })
  })

  it('asks to reopen the session of the pane it replaces, and says it was picked up', async () => {
    const port = new FakePort()
    port.createReply = Promise.resolve(ok({ session: { session_id: 's1', state: 'idle', acp_session_id: 'a-1', resumed: 'load', load_session: true } }))
    const { wrapper, pane } = mountPane(port)

    await pane.spawn({ cwd: '/work', agentKey: 'opencode', resumeFromPane: 'old-pane' } as never)
    await flushPromises()

    expect(port.sent[0].payload).toEqual({ pane_id: 'p1', agent_key: 'opencode', cwd: '/work', resume_from_pane: 'old-pane' })
    expect(wrapper.find('[data-testid="acp-resume"]').text()).toBe('Picked up the earlier conversation.')
  })

  it('says plainly when a new conversation was started instead of the earlier one', async () => {
    const port = new FakePort()
    port.createReply = Promise.resolve(ok({ session: { session_id: 's1', state: 'idle', acp_session_id: 'a-2', resumed: 'new' } }))
    const { wrapper, pane } = mountPane(port)
    await pane.spawn({ cwd: '/work', agentKey: 'opencode', resumeFromPane: 'old-pane' } as never)
    await flushPromises()
    expect(wrapper.find('[data-testid="acp-resume"]').text()).toBe("This agent can't reopen earlier conversations, so a new one was started.")

    port.createReply = Promise.resolve(ok({ session: { session_id: 's1', state: 'idle', acp_session_id: 'a-2', resumed: 'new', resume_session: true } }))
    port.emit('acp.exit', { code: 1 })
    await flushPromises()
    await wrapper.find('[data-testid="acp-reconnect"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="acp-resume"]').text()).toBe("The earlier conversation couldn't be reopened, so a new one was started.")
  })

  it('says that a switch back to it started a new conversation, once it has one', async () => {
    const port = new FakePort()
    port.createReply = Promise.resolve(ok({ session: { session_id: 's1', state: 'idle', acp_session_id: 'a-3' } }))
    const { wrapper, pane } = mountPane(port)
    await pane.spawn({ cwd: '/work', agentKey: 'gemini' } as never)
    await flushPromises()
    expect(wrapper.find('[data-testid="acp-resume"]').exists()).toBe(false) // an ordinary new pane says nothing
    await pane.spawn({ cwd: '/work', agentKey: 'gemini', handedOver: true } as never)
    await flushPromises()
    expect(wrapper.find('[data-testid="acp-resume"]').text()).toBe('This is a new conversation, with the earlier work handed over to it.')
  })

  it('reconnects a stopped agent to the same session with the same start options', async () => {
    const port = new FakePort()
    port.createReply = Promise.resolve(ok({ session: { session_id: 's1', state: 'idle', acp_session_id: 'a-1' } }))
    const { wrapper, pane } = mountPane(port)
    await pane.spawn({ cwd: '/work', agentKey: 'opencode', outputLogFile: '/work/.agent-team/x.log' })
    await flushPromises()
    expect(wrapper.find('[data-testid="acp-resume"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="acp-reconnect"]').exists()).toBe(false)

    port.emit('acp.exit', { code: 0 })
    await flushPromises()
    port.createReply = Promise.resolve(ok({ session: { session_id: 's2', state: 'idle', acp_session_id: 'a-1', resumed: 'resume' } }))
    await wrapper.find('[data-testid="acp-reconnect"]').trigger('click')
    await flushPromises()

    expect(port.count('acp.create')).toBe(2)
    expect(port.sent.filter((m) => m.type === 'acp.create')[1].payload).toEqual({
      pane_id: 'p1', agent_key: 'opencode', cwd: '/work', output_log_file: '/work/.agent-team/x.log', load_session_id: 'a-1',
    })
    expect(pane.displayStatus).toBe('idle')
    expect(wrapper.find('[data-testid="acp-resume"]').text()).toBe('Picked up the earlier conversation.')
  })

  // session/load replays the whole conversation while the pane still shows it.
  it('shows a conversation a reconnect replays once, not after what the pane already had', async () => {
    const port = new FakePort()
    port.createReply = Promise.resolve(ok({ session: { session_id: 's1', state: 'idle', acp_session_id: 'a-1' } }))
    const { wrapper, pane } = mountPane(port)
    await pane.spawn({ cwd: '/work', agentKey: 'gemini' })
    await flushPromises()
    port.emit('acp.update', { update: { sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'earlier answer' } } })
    port.emit('acp.exit', { code: 0 })
    await flushPromises()

    let answer: (reply: Reply) => void = () => {}
    port.createReply = new Promise<Reply>((resolve) => { answer = resolve })
    await wrapper.find('[data-testid="acp-reconnect"]').trigger('click')
    await flushPromises()
    port.emit('acp.update', { session_id: 's2', update: { sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'earlier answer' } } })
    answer(ok({ session: { session_id: 's2', state: 'idle', acp_session_id: 'a-1', resumed: 'load' } }))
    await flushPromises()

    expect(pane.text.split('earlier answer')).toHaveLength(2)
  })

  it('keeps what the pane had when a reconnect replays nothing', async () => {
    const port = new FakePort()
    port.createReply = Promise.resolve(ok({ session: { session_id: 's1', state: 'idle', acp_session_id: 'a-1' } }))
    const { wrapper, pane } = mountPane(port)
    await pane.spawn({ cwd: '/work', agentKey: 'opencode' })
    await flushPromises()
    port.emit('acp.update', { update: { sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'earlier answer' } } })
    port.emit('acp.exit', { code: 0 })
    await flushPromises()
    port.createReply = Promise.resolve(ok({ session: { session_id: 's2', state: 'idle', acp_session_id: 'a-1', resumed: 'resume' } }))
    await wrapper.find('[data-testid="acp-reconnect"]').trigger('click')
    await flushPromises()

    expect(pane.text.split('earlier answer')).toHaveLength(2)
  })

  it('keeps what the pane had when a reconnect only lists commands and resumes', async () => {
    const port = new FakePort()
    port.createReply = Promise.resolve(ok({ session: { session_id: 's1', state: 'idle', acp_session_id: 'a-1' } }))
    const { wrapper, pane } = mountPane(port)
    await pane.spawn({ cwd: '/work', agentKey: 'opencode' })
    await flushPromises()
    port.emit('acp.update', { update: { sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'earlier answer' } } })
    port.emit('acp.exit', { code: 0 })
    await flushPromises()

    let answer: (reply: Reply) => void = () => {}
    port.createReply = new Promise<Reply>((resolve) => { answer = resolve })
    await wrapper.find('[data-testid="acp-reconnect"]').trigger('click')
    await flushPromises()
    port.emit('acp.update', { session_id: 's2', update: { sessionUpdate: 'available_commands_update', availableCommands: [] } })
    answer(ok({ session: { session_id: 's2', state: 'idle', acp_session_id: 'a-1', resumed: 'resume' } }))
    await flushPromises()

    expect(pane.text.split('earlier answer')).toHaveLength(2)
  })

  it('says in a short sentence, without the full path, why a call was asked about or refused', async () => {
    const { useNotify } = await import('@navide/plugin-ui/foundation')
    for (const t of [...useNotify().toasts.value]) useNotify().dismissToast(t.id)
    const port = new FakePort()
    const { wrapper, pane } = mountPane(port)
    await pane.spawn({ cwd: '/work', agentKey: 'opencode' })

    port.emit('acp.permission', {
      request_id: 'r1', toolCall: { title: 'rm -rf build', kind: 'execute', rawInput: { command: 'rm -rf build' } },
      options: [{ optionId: 'yes', name: 'Allow', kind: 'allow_once' }],
      guard: { action: 'ask', reason: 'Navide Guard: recursive delete', rules: ['rm-recursive-in-workspace'] },
    })
    port.emit('acp.permission', { request_id: 'r2', toolCall: { title: 'ls' }, options: [{ optionId: 'yes', name: 'Allow' }] })
    await flushPromises()
    const reasons = wrapper.findAll('[data-testid="acp-guard-reason"]')
    expect(reasons).toHaveLength(1)
    expect(reasons[0].text()).toBe('This would delete files. Check it before you decide.')

    port.emit('acp.permission_closed', { request_id: 'r1' })
    port.emit('acp.permission_guarded', {
      action: 'deny', reason: 'Navide Guard: touches a credential store: /private/tmp/w/id_ed25519 — confirm locally',
      rules: ['credential-access'],
      toolCall: { title: 'Read /private/tmp/w/id_ed25519', kind: 'read', locations: [{ path: '/private/tmp/w/id_ed25519' }] },
    })
    await flushPromises()
    expect(wrapper.findAll('[data-testid="acp-guard-reason"]')).toHaveLength(0)
    const notice = wrapper.find('.acp-entry[data-role="notice"]').text()
    expect(notice).toBe('This would read a key or password (id_ed25519). Blocked.')
    expect(notice).not.toContain('/private/tmp')
    expect(useNotify().toasts.value.map((t) => t.message)).toEqual([
      'This would delete files. Check it before you decide.',
      'This would read a key or password (id_ed25519). Blocked.',
    ])
  })

  describe('plan, mode and file changes in the conversation', () => {
    const MODES = { currentModeId: 'default', availableModes: [{ id: 'default', name: 'Ask' }, { id: 'plan', name: 'Plan only' }] }
    const update = (port: FakePort, u: Record<string, unknown>) => port.emit('acp.update', { update: u })

    async function started(modes: unknown = MODES): Promise<{ port: FakePort; wrapper: VueWrapper }> {
      const port = new FakePort()
      port.createReply = Promise.resolve(ok({ session: { session_id: 's1', state: 'idle', modes } }))
      const { wrapper, pane } = mountPane(port)
      await pane.spawn({ command: [], cwd: '/work' })
      await flushPromises()
      return { port, wrapper }
    }

    it('shows the current mode under the input box and marks a change in the conversation', async () => {
      const { port, wrapper } = await started()
      expect(wrapper.find('[data-testid="acp-mode"]').text()).toBe('Mode: Ask')

      update(port, { sessionUpdate: 'current_mode_update', currentModeId: 'default' })
      await flushPromises()
      expect(wrapper.findAll('[data-testid="acp-mode-divider"]')).toHaveLength(0)

      update(port, { sessionUpdate: 'current_mode_update', currentModeId: 'plan' })
      await flushPromises()
      expect(wrapper.find('[data-testid="acp-mode"]').text()).toBe('Mode: Plan only')
      expect(wrapper.find('[data-testid="acp-mode-divider"]').text()).toBe('Switched to Plan only')
    })

    it('shows no mode label for an agent that offers none', async () => {
      const { wrapper } = await started(null)
      expect(wrapper.find('[data-testid="acp-mode"]').exists()).toBe(false)
    })

    it('draws the plan as one card with how far it is, updated in place', async () => {
      const { port, wrapper } = await started()
      const plan = (...statuses: string[]) => update(port, {
        sessionUpdate: 'plan', entries: statuses.map((status, i) => ({ content: `step ${i + 1}`, status })),
      })
      plan('completed', 'in_progress', 'pending', 'pending')
      await flushPromises()
      expect(wrapper.find('[data-testid="acp-plan-count"]').text()).toBe('1/4')

      plan('completed', 'completed', 'in_progress', 'pending')
      await flushPromises()
      expect(wrapper.findAll('[data-testid="acp-plan"]')).toHaveLength(1)
      expect(wrapper.find('[data-testid="acp-plan-count"]').text()).toBe('2/4')
      expect(wrapper.find('li[data-status="in_progress"]').text()).toBe('step 3')
    })

    it('shows a changed file as a row that opens onto its diff, with words instead of raw statuses', async () => {
      const { port, wrapper } = await started()
      update(port, {
        sessionUpdate: 'tool_call', toolCallId: 't1', title: 'Edit', status: 'in_progress',
        content: [{ type: 'diff', path: '/work/src/a.ts', oldText: 'a\nb\n', newText: 'a\nc\nd\n' }],
      })
      await flushPromises()
      const row = () => wrapper.find('[data-testid="acp-file"] button')
      expect(row().text()).toContain('Changing')
      expect(row().text()).toContain('src/a.ts')
      expect(row().text()).toContain('+2')
      expect(row().text()).toContain('−1')
      expect(row().text()).not.toContain('in_progress')
      expect(wrapper.find('[data-testid="acp-diff"]').exists()).toBe(false)

      await row().trigger('click')
      expect(row().attributes('aria-expanded')).toBe('true')
      expect(wrapper.findAll('.acp-diff-line').map((l) => l.attributes('data-op'))).toEqual([' ', '-', '+', '+'])

      update(port, { sessionUpdate: 'tool_call_update', toolCallId: 't1', status: 'completed' })
      await flushPromises()
      expect(row().text()).toContain('Changed')
      expect(row().find('[data-status="completed"]').attributes('aria-label')).toBe('Done')
    })

    it('loads a long diff in parts', async () => {
      const { port, wrapper } = await started()
      const newText = Array.from({ length: 450 }, (_, i) => `line ${i}`).join('\n')
      update(port, { sessionUpdate: 'tool_call', toolCallId: 't1', title: 'Write', status: 'completed', content: [{ type: 'diff', path: '/work/big.txt', newText }] })
      await flushPromises()
      await wrapper.find('[data-testid="acp-file"] button').trigger('click')
      expect(wrapper.findAll('.acp-diff-line')).toHaveLength(400)

      await wrapper.find('[data-testid="acp-diff-more"]').trigger('click')
      expect(wrapper.findAll('.acp-diff-line')).toHaveLength(450)
      expect(wrapper.find('[data-testid="acp-diff-more"]').exists()).toBe(false)
    })

    it('shows a tool call without file changes as its title and a status icon', async () => {
      const { port, wrapper } = await started()
      update(port, { sessionUpdate: 'tool_call', toolCallId: 't1', title: 'Read notes.md', status: 'completed' })
      await flushPromises()
      const entry = wrapper.find('.acp-entry[data-role="tool"]')
      expect(entry.text()).toBe('Read notes.md')
      expect(entry.find('[role="img"]').attributes('aria-label')).toBe('Done')
    })
  })
})
