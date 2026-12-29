// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { i18n } from './foundation'
import SafeAiCliPanel from './SafeAiCliPanel.vue'
import {
  createAiCliSessionController,
  type AiCliPluginContext,
  type AiCliSessionController,
  type SafeAiCliPanelHandle,
} from './index'
import { seedSettings, settingsGet } from './shared'
import { __resetSettingsForTest } from './shared/testing'

const { terminals, terminalOptions, terminalProviders, FakeTerminal } = vi.hoisted(() => {
  const terminals: Array<{
    cols: number
    rows: number
    writes: string[]
    screen: string[]
    buffer: { active: { baseY: number } }
    modes: { bracketedPasteMode: boolean }
    focused: boolean
    emitData(data: string): void
    keyHandler?: (event: KeyboardEvent) => boolean
    wheelHandler?: (event: WheelEvent) => boolean
  }> = []
  const terminalOptions: unknown[] = []
  const terminalProviders: unknown[] = []
  class FakeTerminal {
    cols = 80
    rows = 24
    writes: string[] = []
    focused = false
    private dataListener: ((data: string) => void) | null = null
    options: Record<string, unknown>
    unicode = { activeVersion: '6' }
    modes = { bracketedPasteMode: false, mouseTrackingMode: 'none', applicationCursorKeys: false }
    screen: string[] = []
    buffer = { active: { type: 'normal', cursorX: 0, cursorY: 0, baseY: 0, getLine: (row: number) => {
      const line = this.screen[row]
      return line === undefined ? null : { translateToString: () => line }
    } } }
    textarea: HTMLTextAreaElement | null = null
    keyHandler: ((event: KeyboardEvent) => boolean) | undefined = undefined
    wheelHandler: ((event: WheelEvent) => boolean) | undefined = undefined
    constructor(options: Record<string, unknown>) { this.options = options; terminalOptions.push(options); terminals.push(this) }
    loadAddon(addon: { activate?: (terminal: FakeTerminal) => void }) { addon.activate?.(this) }
    open() {}
    write(data: string, callback?: () => void) { this.writes.push(data); callback?.() }
    focus() { this.focused = true }
    onData(listener: (data: string) => void) {
      this.dataListener = listener
      return { dispose: vi.fn() }
    }
    attachCustomWheelEventHandler(handler: (event: WheelEvent) => boolean) { this.wheelHandler = handler }
    attachCustomKeyEventHandler(handler: (event: KeyboardEvent) => boolean) { this.keyHandler = handler }
    registerLinkProvider(provider: unknown) { terminalProviders.push(provider); return { dispose: vi.fn() } }
    onSelectionChange(_listener: () => void) { return { dispose: vi.fn() } }
    resize(cols: number, rows: number) { this.cols = cols; this.rows = rows }
    emitData(data: string) { this.dataListener?.(data) }
    dispose() {}
  }
  return { terminals, terminalOptions, terminalProviders, FakeTerminal }
})

vi.mock('@xterm/xterm', () => ({ Terminal: FakeTerminal }))
vi.mock('@xterm/addon-fit', () => ({
  FitAddon: class {
    activate() {}
    fit() {}
    dispose() {}
  },
}))
vi.mock('@xterm/addon-unicode11', () => ({ Unicode11Addon: class { activate() {} } }))
vi.mock('@xterm/addon-serialize', () => ({ SerializeAddon: class { activate() {}; serialize() { return '' } } }))
vi.mock('@xterm/xterm/css/xterm.css', () => ({}))

class FakeResizeObserver {
  observe() {}
  disconnect() {}
}

beforeEach(() => {
  terminals.length = 0
  terminalOptions.length = 0
  terminalProviders.length = 0
  vi.stubGlobal('ResizeObserver', FakeResizeObserver)
  __resetSettingsForTest()
})

function makeController(agent = 'claude'): AiCliSessionController & { emitOutput(data: string): void; emitExit(): void } {
  let sessionId: string | null = null
  let output: ((data: string) => void) | null = null
  let exit: (() => void) | null = null
  return {
    get sessionId() { return sessionId },
    get profileId() { return sessionId ? agent : null },
    listProfiles: vi.fn(async () => [
      { id: 'claude', label: 'Claude Code' },
      { id: 'codex', label: 'Codex' },
    ]),
    resume: vi.fn(async () => null),
    start: vi.fn(async () => { sessionId = 'session-1'; return sessionId }),
    // A CLI draws what is pasted in its box, and empties it on Enter.
    send: vi.fn(async (data: string) => {
      const terminal = terminals.at(-1)
      const pasted = /^\u001b\[200~([\s\S]*)\u001b\[201~$/.exec(data)?.[1]
      if (terminal && (pasted !== undefined || data === '\r')) terminal.screen = [...`› ${pasted ?? ''}`.replaceAll('\n', '\n  ').split('\n'), '', '  ? for shortcuts']
    }),
    resize: vi.fn(async () => undefined),
    interrupt: vi.fn(async () => undefined),
    stop: vi.fn(async () => { sessionId = null }),
    cancelStart: vi.fn(async () => undefined),
    dispose: vi.fn(),
    onOutput(listener) { output = listener; return () => { output = null } },
    onExit(listener) { exit = listener; return () => { exit = null } },
    emitOutput(data) { output?.(data) },
    emitExit() { sessionId = null; exit?.() },
  }
}

describe('SafeAiCliPanel', () => {
  it('keeps the legacy terminal defaults and opts into the persisted terminal view settings', async () => {
    const legacy = makeController()
    const legacyWrapper = mount(SafeAiCliPanel, { props: { controller: legacy }, global: { plugins: [i18n] } })
    await flushPromises()
    expect(terminalOptions[0]).toMatchObject({ scrollback: 5_000, convertEol: true })
    legacyWrapper.unmount()

    const persisted = makeController()
    const terminalView = { read: vi.fn(async () => ({ fontSize: 14, lastSize: null, snapshot: null })), save: vi.fn(async () => undefined), setFontSize: vi.fn(async () => undefined) }
    mount(SafeAiCliPanel, { props: { controller: persisted, terminalView }, global: { plugins: [i18n] } })
    await flushPromises()
    expect(terminalOptions[1]).toMatchObject({ scrollback: 10_000, fontSize: 14, convertEol: false })
    expect(terminalView.read).toHaveBeenCalledOnce()
  })

  it('registers terminal links only when the panel receives the opt-in picker and URL resources', async () => {
    const gitController = makeController()
    const gitWrapper = mount(SafeAiCliPanel, { props: { controller: gitController }, global: { plugins: [i18n] } })
    await flushPromises()
    expect(terminalProviders).toHaveLength(0)
    gitWrapper.unmount()

    const plansController = makeController()
    const plansResources = {
      listMentionTargets: vi.fn(async () => []),
      saveClipboardImage: vi.fn(async () => null),
      showContextMenu: vi.fn(async () => undefined),
      reportSelection: vi.fn(async () => undefined),
      openPlan: vi.fn(async (_path: string) => undefined),
    }
    const plansWrapper = mount(SafeAiCliPanel, {
      props: { controller: plansController, terminalResources: plansResources },
      global: { plugins: [i18n] },
    })
    await flushPromises()
    expect(terminalProviders).toHaveLength(0)
    plansWrapper.unmount()

    const miniIdeController = makeController()
    const miniIdeResources = {
      ...plansResources,
      openFilePicker: vi.fn(async () => undefined),
      openExternal: vi.fn(async (_url: string) => undefined),
    }
    const miniIdeWrapper = mount(SafeAiCliPanel, {
      props: { controller: miniIdeController, terminalResources: miniIdeResources },
      global: { plugins: [i18n] },
    })
    await flushPromises()
    expect(terminalProviders).toHaveLength(1)
    miniIdeWrapper.unmount()
  })

  it('refreshes link hover at the stationary pointer when Cmd changes', async () => {
    const controller = makeController()
    const resources = {
      listMentionTargets: vi.fn(async () => []),
      saveClipboardImage: vi.fn(async () => null),
      showContextMenu: vi.fn(async () => undefined),
      reportSelection: vi.fn(async () => undefined),
      openFilePicker: vi.fn(async () => undefined),
      openExternal: vi.fn(async (_url: string) => undefined),
    }
    const wrapper = mount(SafeAiCliPanel, {
      props: { controller, terminalResources: resources },
      global: { plugins: [i18n] },
    })
    await flushPromises()

    const host = wrapper.get('.navide-safe-ai-cli__terminal').element
    const mousemoves: MouseEvent[] = []
    host.addEventListener('mousemove', event => { mousemoves.push(event as MouseEvent) })
    host.dispatchEvent(new MouseEvent('mousemove', { bubbles: true, clientX: 37, clientY: 19 }))
    mousemoves.length = 0

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Meta' }))
    expect(mousemoves).toHaveLength(1)
    expect(mousemoves[0]).toMatchObject({ clientX: 37, clientY: 19, metaKey: true })

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Meta' }))
    expect(mousemoves).toHaveLength(1)

    window.dispatchEvent(new KeyboardEvent('keyup', { key: 'Meta' }))
    expect(mousemoves).toHaveLength(2)
    expect(mousemoves[1]).toMatchObject({ clientX: 37, clientY: 19, metaKey: false })
    wrapper.unmount()
  })

  it('replays saved output before resume and distinguishes live resume from a fresh start', async () => {
    const order: string[] = []
    const liveController = makeController()
    Object.defineProperty(liveController, 'sessionId', { configurable: true, get: () => 'live-session' })
    vi.mocked(liveController.resume).mockImplementation(async () => { order.push('resume'); return { sessionId: 'live-session', profileId: 'claude' } })
    const liveView = { read: vi.fn(async () => { order.push('read'); return { fontSize: 12, lastSize: null, snapshot: 'saved' } }), save: vi.fn(async () => undefined), setFontSize: vi.fn(async () => undefined) }
    const liveWrapper = mount(SafeAiCliPanel, { props: { controller: liveController, terminalView: liveView }, global: { plugins: [i18n] } })
    await flushPromises()
    expect(order).toEqual(['read', 'resume'])
    expect(terminals[0]?.writes).toContain('saved')
    expect(terminals[0]?.writes).not.toContain(expect.stringContaining('2004l'))
    expect(terminals[0]?.writes).not.toContain(expect.stringContaining('reconnected'))
    liveWrapper.unmount()

    const freshController = makeController()
    const freshView = { read: vi.fn(async () => ({ fontSize: 12, lastSize: null, snapshot: 'saved' })), save: vi.fn(async () => undefined), setFontSize: vi.fn(async () => undefined) }
    const resources = { listMentionTargets: vi.fn(async () => []), saveClipboardImage: vi.fn(async () => null), showContextMenu: vi.fn(async () => undefined), reportSelection: vi.fn(async () => undefined) }
    const freshWrapper = mount(SafeAiCliPanel, { props: { controller: freshController, terminalView: freshView, terminalResources: resources }, global: { plugins: [i18n] } })
    await flushPromises()
    expect(typeof terminals[1]?.keyHandler).toBe('function')
    expect(typeof terminals[1]?.wheelHandler).toBe('function')
    await (freshWrapper.vm as unknown as SafeAiCliPanelHandle).start()
    expect(terminals[1]?.writes).toContain('saved')
    expect(terminals[1]?.writes.some(write => write.includes('2004l'))).toBe(true)
    expect(terminals[1]?.writes.some(write => write.includes('reconnected'))).toBe(true)
    freshWrapper.unmount()
  })
  it('starts collapsed and checks for a tuple-owned detached session', async () => {
    const controller = makeController()
    const wrapper = mount(SafeAiCliPanel, { props: { controller }, global: { plugins: [i18n] } })
    await flushPromises()

    expect(wrapper.classes()).toContain('is-collapsed')
    expect(controller.listProfiles).toHaveBeenCalledOnce()
    expect(controller.resume).toHaveBeenCalledWith(80, 24)
    expect(controller.start).not.toHaveBeenCalled()
  })

  it('ignores terminal input until the Host-owned session is running', async () => {
    const controller = makeController()
    mount(SafeAiCliPanel, { props: { controller }, global: { plugins: [i18n] } })

    terminals[0]?.emitData('not-running')
    await flushPromises()

    expect(controller.send).not.toHaveBeenCalled()
  })

  it('pastes raw text only and never starts or submits a prompt', async () => {
    const controller = makeController()
    const wrapper = mount(SafeAiCliPanel, { props: { controller }, global: { plugins: [i18n] } })
    const handle = wrapper.vm as unknown as SafeAiCliPanelHandle

    await expect(handle.pasteText('idle paste')).resolves.toBe(false)
    expect(controller.start).not.toHaveBeenCalled()
    expect(controller.send).not.toHaveBeenCalled()

    await handle.start()
    vi.mocked(controller.send).mockClear()
    await expect(handle.pasteText('raw pasted text')).resolves.toBe(true)
    await flushPromises()

    expect(controller.start).toHaveBeenCalledOnce()
    expect(controller.send).toHaveBeenCalledOnce()
    expect(controller.send).toHaveBeenCalledWith('raw pasted text')
    expect(controller.send).not.toHaveBeenCalledWith(expect.stringContaining('\u001b[200~'))
    expect(controller.send).not.toHaveBeenCalledWith('\r')
  })

  it('renders PTY output in xterm and forwards terminal input serially', async () => {
    const controller = makeController()
    const wrapper = mount(SafeAiCliPanel, { props: { controller }, global: { plugins: [i18n] } })
    const handle = wrapper.vm as unknown as SafeAiCliPanelHandle
    await handle.start()
    controller.emitOutput('\u001b[32mready\u001b[0m')
    terminals[0]?.emitData('a')
    terminals[0]?.emitData('b')
    await flushPromises()

    expect(terminals[0]?.writes).toEqual(['\u001b[32mready\u001b[0m'])
    expect(controller.send).toHaveBeenNthCalledWith(1, 'a')
    expect(controller.send).toHaveBeenNthCalledWith(2, 'b')
  })

  it('continues forwarding terminal input after one send fails', async () => {
    const controller = makeController()
    vi.mocked(controller.send).mockRejectedValueOnce(new Error('send failed'))
    const wrapper = mount(SafeAiCliPanel, { props: { controller }, global: { plugins: [i18n] } })
    const handle = wrapper.vm as unknown as SafeAiCliPanelHandle
    await handle.start()

    terminals[0]?.emitData('first')
    terminals[0]?.emitData('second')
    await flushPromises()

    expect(controller.send).toHaveBeenNthCalledWith(1, 'first')
    expect(controller.send).toHaveBeenNthCalledWith(2, 'second')
  })

  it('starts, focuses, and submits a bracketed prompt through its public handle', async () => {
    vi.useFakeTimers()
    const controller = makeController()
    const wrapper = mount(SafeAiCliPanel, { props: { controller }, global: { plugins: [i18n] } })
    const handle = wrapper.vm as unknown as SafeAiCliPanelHandle

    const submitted = handle.submitPrompt('resolve this')
    await vi.advanceTimersByTimeAsync(4_000)
    await expect(submitted).resolves.toBe(true)

    expect(controller.start).toHaveBeenCalledOnce()
    expect(controller.send).toHaveBeenNthCalledWith(1, '\u001b[200~resolve this\u001b[201~')
    expect(controller.send).toHaveBeenNthCalledWith(2, '\r')
    expect(terminals[0]?.focused).toBe(true)
    vi.useRealTimers()
  })

  it('keeps the press from the click on, however long the panel takes to be ready', async () => {
    const order: string[] = []
    let ready = (): void => undefined
    const capabilities = {
      invoke: vi.fn(async (address: string) => {
        order.push(address)
        if (address === 'aiCli.listProfiles') {
          await new Promise<void>((resolve) => { ready = resolve })
          return { profiles: [{ id: 'claude', label: 'Claude Code' }] }
        }
        return address === 'aiCli.startSession' ? { sessionId: 'session-1' } : null
      }),
      holdUserGesture: vi.fn((address: string) => {
        order.push(`hold ${address}`)
        return () => { order.push('let go') }
      }),
    }
    const controller = createAiCliSessionController({
      capabilities: capabilities as unknown as AiCliPluginContext['capabilities'],
      events: { subscribe: () => ({ dispose: vi.fn() }) },
    })
    const wrapper = mount(SafeAiCliPanel, { props: { controller }, global: { plugins: [i18n] } })
    await flushPromises()
    const started = (wrapper.vm as unknown as SafeAiCliPanelHandle).start()
    expect(order).toEqual(['aiCli.listProfiles', 'hold aiCli.startSession'])
    ready()
    await started
    await flushPromises()
    const [held, asked, over] = ['hold aiCli.startSession', 'aiCli.startSession', 'let go'].map((what) => order.indexOf(what))
    expect(held! < asked! && asked! < over!).toBe(true)
  })

  it('does not build or inject fresh context when a detached session resumes', async () => {
    const controller = makeController()
    vi.mocked(controller.resume).mockResolvedValue({ sessionId: 'resumed-session', profileId: 'codex' })
    Object.defineProperty(controller, 'sessionId', { configurable: true, get: () => 'resumed-session' })
    const buildContext = vi.fn(() => 'must not be injected')
    const wrapper = mount(SafeAiCliPanel, {
      props: { controller, buildContext },
      global: { plugins: [i18n] },
    })
    await flushPromises()

    const handle = wrapper.vm as unknown as SafeAiCliPanelHandle
    expect(handle.status).toBe('running')
    await handle.start()

    expect(controller.start).not.toHaveBeenCalled()
    expect(buildContext).not.toHaveBeenCalled()
    expect(controller.send).not.toHaveBeenCalled()
  })

  it('opens and focuses the terminal through its public handle', async () => {
    const controller = makeController()
    const wrapper = mount(SafeAiCliPanel, { props: { controller }, global: { plugins: [i18n] } })
    const handle = wrapper.vm as unknown as SafeAiCliPanelHandle

    expect(handle.status).toBe('idle')
    expect(wrapper.classes()).toContain('is-collapsed')
    handle.focus()
    await flushPromises()

    expect(wrapper.classes()).not.toContain('is-collapsed')
    expect(terminals[0]?.focused).toBe(true)
  })

  it('uses a custom width key and default without reading Git panel width', async () => {
    seedSettings({ 'git-ai-panel-width': 420 })
    const controller = makeController()
    const wrapper = mount(SafeAiCliPanel, {
      props: { controller, widthKey: 'plans-ai-panel-width', defaultWidth: 480 },
      global: { plugins: [i18n] },
    })
    await wrapper.get('.navide-safe-ai-cli__toggle').trigger('click')

    expect(wrapper.attributes('style')).toContain('width: 480px')
    expect(wrapper.attributes('style')).not.toContain('420px')
  })

  it('cancels a pending start only when allowCancelStart is enabled', async () => {
    let resolveDefaultStart!: (sessionId: string) => void
    const defaultController = makeController()
    vi.mocked(defaultController.start).mockImplementation(() => new Promise(resolve => { resolveDefaultStart = resolve }))
    const defaultWrapper = mount(SafeAiCliPanel, {
      props: { controller: defaultController },
      global: { plugins: [i18n] },
    })
    const defaultHandle = defaultWrapper.vm as unknown as SafeAiCliPanelHandle
    const defaultStart = defaultHandle.start()
    await flushPromises()
    expect(defaultHandle.status).toBe('starting')
    expect(defaultWrapper.findAll('button')[0]?.attributes('disabled')).toBeDefined()
    await defaultHandle.stop()
    expect(defaultController.cancelStart).not.toHaveBeenCalled()
    resolveDefaultStart('default-session')
    await defaultStart

    let resolveOptInStart!: (sessionId: string) => void
    const optInController = makeController()
    vi.mocked(optInController.start).mockImplementation(() => new Promise(resolve => { resolveOptInStart = resolve }))
    const optInWrapper = mount(SafeAiCliPanel, {
      props: { controller: optInController, allowCancelStart: true },
      global: { plugins: [i18n] },
    })
    const optInHandle = optInWrapper.vm as unknown as SafeAiCliPanelHandle
    const optInStart = optInHandle.start()
    await flushPromises()
    expect(optInHandle.status).toBe('starting')
    expect(optInWrapper.findAll('button')[0]?.attributes('disabled')).toBeUndefined()
    await optInWrapper.findAll('button')[0]!.trigger('click')
    expect(optInController.cancelStart).toHaveBeenCalledOnce()
    resolveOptInStart('opt-in-session')
    await optInStart
  })

  it('persists profile and width and injects fresh Git context with unattended mode', async () => {
    vi.useFakeTimers()
    seedSettings({
      'git-ai-panel-width': 420,
      'git-ai-panel-width.agent': 'codex',
      'agentTeam.yolo': '1',
    })
    const controller = makeController()
    const wrapper = mount(SafeAiCliPanel, {
      props: { controller, buildContext: () => 'Git context' },
      global: { plugins: [i18n] },
    })
    await flushPromises()

    await wrapper.get('.navide-safe-ai-cli__toggle').trigger('click')
    expect((wrapper.get('select').element as HTMLSelectElement).value).toBe('codex')
    expect(wrapper.attributes('style')).toContain('width: 420px')

    await wrapper.get('select').setValue('claude')
    const start = (wrapper.vm as unknown as SafeAiCliPanelHandle).start()
    await vi.advanceTimersByTimeAsync(4_000)
    await start

    expect(controller.start).toHaveBeenCalledWith('claude', 80, 24, { yolo: true })
    expect(controller.send).toHaveBeenNthCalledWith(1, '\u001b[200~Git context\u001b[201~')
    expect(controller.send).toHaveBeenNthCalledWith(2, '\r')
    expect(settingsGet('git-ai-panel-width.agent', '')).toBe('claude')
    vi.useRealTimers()
  })

  it('restores and persists an opt-in profile preference through its adapter', async () => {
    seedSettings({ 'git-ai-panel-width.agent': 'claude' })
    const read = vi.fn(async () => 'codex')
    const write = vi.fn(async (_profileId: string) => undefined)
    const controller = makeController()
    const wrapper = mount(SafeAiCliPanel, {
      props: { controller, profilePreference: { read, write } },
      global: { plugins: [i18n] },
    })
    await flushPromises()

    expect(read).toHaveBeenCalledOnce()
    expect((wrapper.get('select').element as HTMLSelectElement).value).toBe('codex')
    await wrapper.get('select').setValue('claude')
    expect(write).toHaveBeenCalledWith('claude')
    expect(settingsGet('git-ai-panel-width.agent', '')).toBe('claude')
  })

  it('stops a real controller session with the required force contract', async () => {
    const invoke = vi.fn(async (address: string) => {
      if (address === 'aiCli.listProfiles') return { profiles: [{ id: 'claude', label: 'Claude Code' }] }
      if (address === 'aiCli.resumeSession') return null
      if (address === 'aiCli.startSession') return { sessionId: 'session-1' }
      if (address === 'aiCli.stopSession') return {}
      return {}
    })
    const capabilities: AiCliPluginContext['capabilities'] = {
      invoke: invoke as unknown as AiCliPluginContext['capabilities']['invoke'],
    }
    const controller = createAiCliSessionController({
      capabilities,
      events: { subscribe: () => ({ dispose: vi.fn() }) },
    })
    const wrapper = mount(SafeAiCliPanel, { props: { controller }, global: { plugins: [i18n] } })
    await flushPromises()

    const handle = wrapper.vm as unknown as SafeAiCliPanelHandle
    await handle.start()
    await handle.stop()

    expect(invoke).toHaveBeenCalledWith('aiCli.stopSession', {
      sessionId: 'session-1',
      force: true,
    })
    expect(controller.sessionId).toBeNull()
  })

  describe('while a menu that can charge is up', () => {
    // The panel looks for the text for seconds: ten times as fast here.
    const realTimeout = globalThis.setTimeout
    beforeEach(() => {
      vi.spyOn(globalThis, 'setTimeout').mockImplementation(((run: () => void, ms = 0) => realTimeout(run, ms / 10)) as typeof setTimeout)
    })
    afterEach(() => { vi.mocked(globalThis.setTimeout).mockRestore() })
    const MENU = ['What now?', '❯ 1. Wait', '  2. Buy more credits', 'Enter to confirm · Esc to cancel']
    const mounted = async (buildContext?: () => string, agent?: string) => {
      const controller = makeController(agent)
      const wrapper = mount(SafeAiCliPanel, {
        props: { controller, open: true, injectQuietMs: 0, ...(buildContext ? { buildContext } : {}) },
        global: { plugins: [i18n] },
      })
      await flushPromises()
      const terminal = terminals.at(-1)!
      terminal.modes.bracketedPasteMode = true
      return { controller, wrapper, panel: wrapper.vm as unknown as SafeAiCliPanelHandle, terminal }
    }

    it('neither a prompt nor an injected context goes in, and the panel says so', async () => {
      const { controller, wrapper, panel, terminal } = await mounted(() => 'context')
      terminal.screen = MENU
      await panel.start()
      expect(panel.status).toBe('running')
      await expect(panel.submitPrompt('do it')).resolves.toBe(false)
      await panel.injectNow()
      expect(controller.send).not.toHaveBeenCalled()
      expect(wrapper.find('[role="alert"]').text()).toBe(i18n.global.t('ai-cli.send-failed'))
    })

    it.each<[string, (panel: SafeAiCliPanelHandle) => Promise<unknown>]>([
      ['on start', (panel) => panel.start()],
      ['of a prompt', (panel) => panel.submitPrompt('do it')],
      ['of an injected context', (panel) => panel.injectNow()],
    ])('the Enter %s is held when the menu came up after the text', async (name, send) => {
      const { controller, panel, terminal } = await mounted(name === 'of a prompt' ? undefined : () => 'context')
      if (name === 'of an injected context') {
        await panel.start()
        vi.mocked(controller.send).mockClear()
      }
      vi.mocked(controller.send).mockImplementationOnce(async () => { terminal.screen = MENU })
      await send(panel)
      expect(controller.send).toHaveBeenCalledOnce()
      expect(controller.send).not.toHaveBeenCalledWith('\r')
    })

    it('nothing is sent once the panel is gone', async () => {
      const { controller, wrapper, panel } = await mounted()
      await panel.start()
      vi.mocked(controller.send).mockImplementationOnce(async () => { wrapper.unmount() })
      await expect(panel.submitPrompt('do it')).resolves.toBe(false)
      expect(controller.send).toHaveBeenCalledOnce()
    })

    it('a prompt with such words of its own is sent', async () => {
      const { controller, panel, terminal } = await mounted()
      vi.mocked(controller.send).mockImplementationOnce(async () => { terminal.screen = ['> Upgrade vue', '  and test it'] })
      await expect(panel.submitPrompt('Upgrade vue\nand test it')).resolves.toBe(true)
      expect(controller.send).toHaveBeenLastCalledWith('\r')
    })

    const CODEX = (box: string) => ['• I updated the billing module.', '', `› ${box}`, '', '  ? for shortcuts']

    it.each<[string, (panel: SafeAiCliPanelHandle) => Promise<unknown>]>([
      ['on start', (panel) => panel.start()],
      ['of a prompt', (panel) => panel.submitPrompt('context')],
      ['of an injected context', (panel) => panel.injectNow()],
    ])('the text %s and its Enter go into an input box under a reply with such words', async (name, send) => {
      const { controller, panel, terminal } = await mounted(name === 'of a prompt' ? undefined : () => 'context')
      if (name === 'of an injected context') await panel.start()
      vi.mocked(controller.send).mockClear()
      terminal.screen = CODEX('Ask Codex to do anything')
      vi.mocked(controller.send).mockImplementationOnce(async () => { terminal.screen = CODEX('[Pasted Content 1234 chars]') })
      await send(panel)
      expect(vi.mocked(controller.send).mock.calls.flat()).toEqual(['\u001b[200~context\u001b[201~', '\r'])
    })

    it.each([
      ['still in the box is not put in again', '[Pasted Content 1234 chars]', ['\r']],
      ['gone from the box is put in again', 'Ask Codex to do anything', ['\u001b[200~a long prompt\u001b[201~', '\r']],
    ])('a prompt whose Enter was held, %s', async (_name, box, sent) => {
      const { controller, panel, terminal } = await mounted()
      terminal.screen = CODEX('Ask Codex to do anything')
      vi.mocked(controller.send).mockImplementationOnce(async () => { terminal.screen = MENU })
      await expect(panel.submitPrompt('a long prompt')).resolves.toBe(false)
      vi.mocked(controller.send).mockClear()
      terminal.screen = CODEX(box)
      if (sent.length > 1) vi.mocked(controller.send).mockImplementationOnce(async () => { terminal.screen = CODEX('a long prompt') })
      await expect(panel.submitPrompt('a long prompt')).resolves.toBe(true)
      expect(vi.mocked(controller.send).mock.calls.flat()).toEqual(sent)
    })

    it('a prompt sent twice goes in twice, the first still on screen', async () => {
      const { controller, panel, terminal } = await mounted(undefined, 'codex')
      terminal.screen = CODEX('Ask Codex to do anything')
      vi.mocked(controller.send).mockImplementation(async () => { terminal.screen = CODEX('go on') })
      await expect(panel.submitPrompt('go on')).resolves.toBe(true)
      await expect(panel.submitPrompt('go on')).resolves.toBe(true)
      const pasted = '\u001b[200~go on\u001b[201~'
      expect(vi.mocked(controller.send).mock.calls.flat()).toEqual([pasted, '\r', pasted, '\r'])
    })

    it('every kind of line break in a prompt goes in as one', async () => {
      const { controller, panel } = await mounted(undefined, 'codex')
      await panel.submitPrompt('one\r\ntwo\rthree\nfour')
      expect(controller.send).toHaveBeenNthCalledWith(1, '\u001b[200~one\ntwo\nthree\nfour\u001b[201~')
    })

    it('a pasted text that was in the box before is not taken for the new one', async () => {
      const { controller, wrapper, panel, terminal } = await mounted()
      terminal.screen = ['────────', '❯ [Pasted text #1 +5 lines]', '────────', '  ? for shortcuts']
      vi.mocked(controller.send).mockImplementation(async () => {})
      await expect(panel.submitPrompt('a long prompt')).resolves.toBe(false)
      expect(vi.mocked(controller.send).mock.calls.flat()).toEqual(['\u001b[200~a long prompt\u001b[201~'])
      expect(wrapper.find('[role="alert"]').text()).toBe(i18n.global.t('ai-cli.left-in-box'))
    })

    it('the Enter waits for a slow CLI to draw the text', async () => {
      const { controller, panel, terminal } = await mounted()
      terminal.screen = CODEX('Ask Codex to do anything')
      vi.mocked(controller.send).mockImplementationOnce(async () => { setTimeout(() => { terminal.screen = CODEX('do it') }, 5_000) })
      await expect(panel.submitPrompt('do it')).resolves.toBe(true)
      expect(controller.send).toHaveBeenLastCalledWith('\r')
    })

    it.each(['claude', 'codex'].flatMap((agent) => [
      ['a dot for a cursor', agent, ['Turn on extra usage?', '● Yes', '○ No']],
      ['rows apart', agent, ['Turn on extra usage?', '', '❯ Yes', '', '  No']],
      ['notices under it', agent, ['Turn on extra usage?', '> Yes', '  No', ...Array(12).fill('a notice')]],
    ] as [string, string, string[]][]))('the Enter is held on a menu that is hard to tell: %s, in %s', async (_name, agent, menu) => {
      const { controller, panel, terminal } = await mounted(undefined, agent)
      vi.mocked(controller.send).mockImplementationOnce(async () => { terminal.screen = menu })
      await expect(panel.submitPrompt('Yes, please fix it')).resolves.toBe(false)
      expect(controller.send).toHaveBeenCalledOnce()
    })

    it.each([
      ['rows apart', ['Turn on extra usage?', '', '❯ Yes', '', '  No']],
      ['notices under it', ['Turn on extra usage?', '> Yes', '  No', ...Array(14).fill('a notice')]],
    ])('nothing goes into a menu that is hard to tell: %s', async (_name, menu) => {
      const { controller, panel, terminal } = await mounted()
      terminal.screen = menu
      await expect(panel.submitPrompt('Yes, please fix it')).resolves.toBe(false)
      expect(controller.send).not.toHaveBeenCalled()
    })

    it('nothing goes into a menu a low panel shows only the end of', async () => {
      const { controller, panel, terminal } = await mounted()
      await panel.start()
      terminal.screen = ['Turn on extra usage?', '❯ Yes', '  No', '', 'Enter to confirm · Esc to cancel', '']
      terminal.rows = 3
      terminal.buffer.active.baseY = 3
      await expect(panel.submitPrompt('do it')).resolves.toBe(false)
      expect(controller.send).not.toHaveBeenCalled()
    })

    it('no Enter follows a text the CLI does not show', async () => {
      const { controller, panel } = await mounted()
      vi.mocked(controller.send).mockImplementationOnce(async () => undefined)
      await expect(panel.submitPrompt('do it')).resolves.toBe(false)
      expect(controller.send).toHaveBeenCalledOnce()
    })

    // Not samples: how these CLIs draw a text of several lines is not on record.
    it.each([
      ['a summary in its own words', ['› ▤ 12 lines', '', '  ? for shortcuts']],
      ['no mark and no text', ['Ask anything', '', '  ? for shortcuts']],
    ])('a CLI whose screens are not on record is sent to at once, whatever it draws: %s', async (_name, drawn) => {
      const { controller, panel, terminal } = await mounted(undefined, 'grok')
      terminal.screen = CODEX('')
      vi.mocked(controller.send).mockImplementation(async () => { terminal.screen = drawn })
      for (const text of ['one\ntwo', 'three\nfour']) await expect(panel.submitPrompt(text)).resolves.toBe(true)
      expect(vi.mocked(controller.send).mock.calls.flat()).toEqual(['\u001b[200~one\ntwo\u001b[201~', '\r', '\u001b[200~three\nfour\u001b[201~', '\r'])
    })

    it.each([
      ['a menu that can charge', MENU], ['words of paying', ['Your plan is used up. Extra usage is billed.', '', '› ▤ 12 lines', '']],
    ])('not when %s came up after the text, and the next one waits', async (_name, drawn) => {
      const { controller, wrapper, panel, terminal } = await mounted(undefined, 'grok')
      terminal.screen = CODEX('')
      vi.mocked(controller.send).mockImplementationOnce(async () => { terminal.screen = drawn })
      await expect(panel.submitPrompt('one\ntwo')).resolves.toBe(false)
      expect(wrapper.text()).toContain(i18n.global.t('ai-cli.left-in-box'))
      terminal.screen = CODEX('▤ 12 lines')
      await expect(panel.submitPrompt('another one')).resolves.toBe(false)
      expect(controller.send).toHaveBeenCalledOnce()
    })

    it.each([['grok', true], ['claude', false]])('after an Enter that could not be sent, the next text goes in to %s: %s', async (agent, goes) => {
      const { controller, panel, terminal } = await mounted(undefined, agent)
      terminal.screen = CODEX('')
      vi.mocked(controller.send)
        .mockImplementationOnce(async () => { terminal.screen = CODEX('one') })
        .mockImplementationOnce(async () => { throw new Error('gone') })
      await expect(panel.submitPrompt('one')).resolves.toBe(false)
      await expect(panel.submitPrompt('two')).resolves.toBe(goes)
    })

    it.each([
      ['on a screen about paying', ['● I updated the billing page.', '', '› '], 'one two'],
      ['on any other', ['● Done.', '', '› '], 'one\ntwo'],
    ])('line breaks for a CLI that takes no paste, %s', async (_name, screen, sent) => {
      const { controller, panel, terminal } = await mounted()
      terminal.modes.bracketedPasteMode = false
      terminal.screen = screen
      await expect(panel.submitPrompt('one\ntwo')).resolves.toBe(true)
      expect(vi.mocked(controller.send).mock.calls.flat()).toEqual([`\u001b[200~${sent}\u001b[201~`, '\r'])
    })

    it('a text cannot end its own paste', async () => {
      const { controller, panel } = await mounted()
      await expect(panel.submitPrompt('one\u001b[201~\r\ntwo\u0003\u001b[200~\u001b[20\u001b[201~1~\u009b201~')).resolves.toBe(true)
      expect(vi.mocked(controller.send).mock.calls.flat()).toEqual(['\u001b[200~one\ntwo[201~\u001b[201~', '\r'])
    })

    it('two texts sent at once go in one after the other', async () => {
      const { controller, panel } = await mounted()
      const first = panel.submitPrompt('first')
      await new Promise((resolve) => setTimeout(resolve, 150))
      await expect(Promise.all([first, panel.submitPrompt('second')])).resolves.toEqual([true, true])
      expect(vi.mocked(controller.send).mock.calls.flat()).toEqual(['\u001b[200~first\u001b[201~', '\r', '\u001b[200~second\u001b[201~', '\r'])
    })

    it('a text that is held lets the next one go in', async () => {
      const { controller, panel, terminal } = await mounted()
      terminal.screen = CODEX('')
      vi.mocked(controller.send).mockImplementationOnce(async () => undefined)
      await panel.start()
      const first = panel.submitPrompt('first')
      await expect(Promise.all([first, panel.submitPrompt('second')])).resolves.toEqual([false, true])
    })

    it('the Enter is held on a menu whose rows are in the text', async () => {
      const { controller, panel, terminal } = await mounted()
      vi.mocked(controller.send).mockImplementationOnce(async () => { terminal.screen = MENU })
      const text = 'What now? 1. Wait 2. Buy more credits. Press Enter to confirm · Esc to cancel'
      await expect(panel.submitPrompt(text)).resolves.toBe(false)
      vi.mocked(controller.send).mockClear()
      await expect(panel.submitPrompt(text)).resolves.toBe(false)
      expect(controller.send).not.toHaveBeenCalled()
    })

    it('a context held on start is not put in again for the line break it ends in', async () => {
      const { controller, panel, terminal } = await mounted(() => 'context\n')
      terminal.screen = CODEX('')
      vi.mocked(controller.send).mockImplementationOnce(async () => { terminal.screen = MENU })
      await panel.start()
      vi.mocked(controller.send).mockClear()
      terminal.screen = CODEX('context')
      await panel.injectNow()
      expect(vi.mocked(controller.send).mock.calls.flat()).toEqual(['\r'])
    })

    it('a row that had the words all along is not the prompt, sent again too', async () => {
      const { controller, panel, terminal } = await mounted()
      terminal.screen = ['It is billed on its own.', 'See the docs.', 'It can be turned off.', 'It is off now.', '', '❯ Continue']
      for (let round = 0; round < 2; round++) await expect(panel.submitPrompt('Continue')).resolves.toBe(false)
      expect(vi.mocked(controller.send).mock.calls.flat()).not.toContain('\r')
    })

    it('a text still in the box keeps the next one out of it', async () => {
      const { controller, panel, terminal } = await mounted()
      terminal.screen = CODEX('Ask Codex to do anything')
      vi.mocked(controller.send).mockImplementationOnce(async () => { terminal.screen = MENU })
      await expect(panel.submitPrompt('the first one')).resolves.toBe(false)
      vi.mocked(controller.send).mockClear()
      for (const box of ['the first one', '[Pasted Content 1234 chars]']) {
        terminal.screen = CODEX(box)
        await expect(panel.submitPrompt('another one')).resolves.toBe(false)
      }
      expect(controller.send).not.toHaveBeenCalled()
      terminal.screen = CODEX('Ask Codex to do anything')
      await expect(panel.submitPrompt('another one')).resolves.toBe(true)
      expect(vi.mocked(controller.send).mock.calls.flat()).toEqual(['\u001b[200~another one\u001b[201~', '\r'])
    })

    it.each([
      ['words of its own', '▤ 12 lines'],
      ['its end only', 'then write down what you changed, file by file'],
    ])('a text drawn as %s keeps the next one out until the user sends it', async (_name, box) => {
      const { controller, wrapper, panel, terminal } = await mounted()
      terminal.screen = CODEX('Ask Codex to do anything')
      vi.mocked(controller.send).mockImplementationOnce(async () => { terminal.screen = ['Buy more credits?', ...CODEX(box)] })
      await expect(panel.submitPrompt('Fix the page.\nRun its tests,\nthen write down what you changed, file by file')).resolves.toBe(false)
      terminal.screen = CODEX(box)
      vi.mocked(controller.send).mockClear()
      await expect(panel.submitPrompt('another one')).resolves.toBe(false)
      expect(controller.send).not.toHaveBeenCalled()
      expect(wrapper.text()).toContain(i18n.global.t('ai-cli.left-in-box'))
      terminal.emitData('\r')
      await flushPromises()
      terminal.screen = CODEX('Explain this code')
      await expect(panel.submitPrompt('another one')).resolves.toBe(true)
      expect(vi.mocked(controller.send).mock.calls.flat()).toEqual(['\r', '\u001b[200~another one\u001b[201~', '\r'])
    })

    it('the Enter the user pressed on one text says nothing of the next', async () => {
      const { controller, panel, terminal } = await mounted()
      const draws = (box: string) => async () => { terminal.screen = ['Buy more credits?', ...CODEX(box)] }
      terminal.screen = CODEX('')
      vi.mocked(controller.send).mockImplementationOnce(draws('▤ 12 lines'))
      await expect(panel.submitPrompt('one\ntwo')).resolves.toBe(false)
      terminal.screen = CODEX('▤ 12 lines')
      terminal.emitData('\r')
      await flushPromises()
      terminal.screen = CODEX('')
      vi.mocked(controller.send).mockImplementationOnce(draws('▤ 29 lines'))
      await expect(panel.submitPrompt('three\nfour')).resolves.toBe(false)
      vi.mocked(controller.send).mockClear()
      terminal.screen = CODEX('▤ 30 lines')
      await expect(panel.submitPrompt('five')).resolves.toBe(false)
      expect(controller.send).not.toHaveBeenCalled()
    })

    it('a CLI started again has nothing of the last one in its box', async () => {
      const { controller, wrapper, panel, terminal } = await mounted()
      terminal.screen = CODEX('')
      vi.mocked(controller.send).mockImplementationOnce(async () => { terminal.screen = MENU })
      await expect(panel.submitPrompt('do it')).resolves.toBe(false)
      await panel.stop()
      await panel.start()
      terminal.screen = MENU
      await expect(panel.submitPrompt('another')).resolves.toBe(false)
      expect(wrapper.find('[role="alert"]').text()).toBe(i18n.global.t('ai-cli.send-failed'))
    })

    it('nothing is sent when the panel goes while its screen is drawn', async () => {
      const { controller, wrapper, panel, terminal } = await mounted()
      await panel.start()
      vi.mocked(controller.send).mockClear()
      const drawn = terminal as unknown as { write: (data: string, callback?: () => void) => void }
      drawn.write = (_data, callback) => {
        drawn.write = (_again, done) => done?.()
        wrapper.unmount()
        callback?.()
      }
      await expect(panel.submitPrompt('do it')).resolves.toBe(false)
      expect(controller.send).not.toHaveBeenCalled()
    })

    it('a text whose Enter cannot be sent is said to be in the box', async () => {
      const { controller, wrapper, panel, terminal } = await mounted()
      terminal.screen = CODEX('')
      vi.mocked(controller.send)
        .mockImplementationOnce(async () => { terminal.screen = CODEX('do it') })
        .mockImplementationOnce(async () => { throw new Error('gone') })
      await expect(panel.submitPrompt('do it')).resolves.toBe(false)
      expect(wrapper.text()).toContain(i18n.global.t('ai-cli.left-in-box'))
      expect(wrapper.text()).not.toContain('gone')
    })

    it('the panel says a text can still be in the box, until it is sent', async () => {
      const { controller, wrapper, panel, terminal } = await mounted()
      terminal.screen = CODEX('')
      vi.mocked(controller.send).mockImplementationOnce(async () => { terminal.screen = MENU })
      await expect(panel.submitPrompt('do it')).resolves.toBe(false)
      const left = i18n.global.t('ai-cli.left-in-box')
      expect(left).not.toBe(i18n.global.t('ai-cli.send-failed'))
      expect(wrapper.findAll('[role="alert"]').map((alert) => alert.text())).toEqual([left])
      await expect(panel.submitPrompt('another')).resolves.toBe(false)
      expect(wrapper.findAll('[role="alert"]').map((alert) => alert.text())).toEqual([left])
      terminal.screen = CODEX('do it')
      await expect(panel.submitPrompt('do it')).resolves.toBe(true)
      expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    })

    it('a CLI that cannot be reached is told as such', async () => {
      const { controller, wrapper, panel } = await mounted()
      vi.mocked(controller.send).mockRejectedValueOnce('gone')
      await expect(panel.submitPrompt('do it')).resolves.toBe(false)
      expect(wrapper.find('[role="alert"]').text()).toBe(i18n.global.t('ai-cli.send-failed'))
    })

    it('the same prompt sent twice goes in twice', async () => {
      const { controller, panel, terminal } = await mounted()
      terminal.screen = CODEX('')
      await panel.submitPrompt('again')
      await panel.submitPrompt('again')
      expect(vi.mocked(controller.send).mock.calls.flat().filter((data) => data !== '\r')).toHaveLength(2)
    })

    it("the user's own keys go in", async () => {
      const { controller, panel, terminal } = await mounted()
      await panel.start()
      terminal.screen = MENU
      terminal.emitData('\r')
      await flushPromises()
      expect(controller.send).toHaveBeenCalledWith('\r')
    })
  })

  it('does not clear terminal scrollback during resize', async () => {
    const controller = makeController()
    const wrapper = mount(SafeAiCliPanel, { props: { controller }, global: { plugins: [i18n] } })
    const handle = wrapper.vm as unknown as SafeAiCliPanelHandle
    await wrapper.get('.navide-safe-ai-cli__toggle').trigger('click')
    await handle.start()
    await flushPromises()

    expect(controller.resize).toHaveBeenCalled()
    expect('clear' in (terminals[0] ?? {})).toBe(false)
  })
})
