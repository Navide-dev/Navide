// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import InstallTerminal from '../InstallTerminal.vue'
import { i18n } from '@navide/plugin-ui/foundation'
import { createMockBackend } from '../../composables/__tests__/mockBackend'
import { useOnboarding, type OnboardDep, type OnboardStatus } from '../../composables/useOnboarding'

// xterm needs a real canvas and layout; the component only needs a screen it
// can write to and read keystrokes from.
const xterm = vi.hoisted(() => ({
  written: [] as string[],
  onData: null as ((data: string) => void) | null,
}))

vi.mock('@xterm/xterm', () => ({
  Terminal: class {
    cols = 100
    rows = 24
    loadAddon(): void {}
    open(): void {}
    onData(cb: (data: string) => void): { dispose(): void } {
      xterm.onData = cb
      return { dispose(): void {} }
    }
    write(data: Uint8Array | string): void {
      xterm.written.push(typeof data === 'string' ? data : new TextDecoder().decode(data))
    }
    reset(): void {}
    focus(): void {}
    dispose(): void {}
  },
}))

vi.mock('@xterm/addon-fit', () => ({
  FitAddon: class {
    fit(): void {}
    dispose(): void {}
  },
}))

describe('InstallTerminal', () => {
  let wrapper: VueWrapper | undefined
  let mock: ReturnType<typeof createMockBackend>
  let onboarding: ReturnType<typeof useOnboarding>

  beforeEach(() => {
    xterm.written = []
    xterm.onData = null
    mock = createMockBackend('connected')
    onboarding = useOnboarding(mock.backend)
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
  })

  /** Start `claude update` in a PTY and mount the terminal on it. */
  async function startRun(): Promise<VueWrapper> {
    mock.setResponse('onboarding.run', { ok: true, run_id: 'run-1', command: 'claude update' })
    void onboarding.runMaintenance('claude', 'update')
    await flushPromises()
    const w = mount(InstallTerminal, {
      props: { onboarding },
      global: { plugins: [i18n] },
    })
    await flushPromises()
    return w
  }

  async function exitRun(payload: Record<string, unknown>): Promise<void> {
    mock.emit('terminal.exit', { terminal_session_id: 'run-1', ...payload })
    await flushPromises()
  }

  const statusText = (w: VueWrapper) => w.get('[data-testid="install-terminal-status"]').text()

  it('says it is running and names the command while the run is live', async () => {
    wrapper = await startRun()

    expect(statusText(wrapper)).toBe(i18n.global.t('install-terminal.running'))
    expect(wrapper.text()).toContain('claude update')
    expect(wrapper.find('[data-testid="install-terminal-close"]').exists()).toBe(false)
  })

  it('says so when typed input (a sudo password) never reached the command', async () => {
    wrapper = await startRun()
    expect(wrapper.find('[data-testid="install-terminal-input-error"]').exists()).toBe(false)
    mock.setRejection('terminal.input', 'ws not open')

    onboarding.runInput('hunter2\r')
    await flushPromises()

    expect(wrapper.get('[data-testid="install-terminal-input-error"]').text())
      .toBe(i18n.global.t('install-terminal.input-lost', { error: 'ws not open' }))
  })

  it('says so when the backend refuses typed input', async () => {
    wrapper = await startRun()
    mock.setResponse('terminal.input', { ok: false, error: 'no such terminal' })

    onboarding.runInput('y')
    await flushPromises()

    expect(wrapper.get('[data-testid="install-terminal-input-error"]').text())
      .toBe(i18n.global.t('install-terminal.input-lost', { error: 'no such terminal' }))
  })

  it('reports a clean exit', async () => {
    wrapper = await startRun()
    await exitRun({ exit_code: 0 })

    expect(statusText(wrapper)).toBe(i18n.global.t('install-terminal.done'))
    expect(wrapper.get('[data-testid="install-terminal-summary"]').classes()).toContain('is-done')
  })

  it('reports a failing exit with its code', async () => {
    wrapper = await startRun()
    await exitRun({ exit_code: 3 })

    expect(statusText(wrapper)).toBe(i18n.global.t('install-terminal.failed'))
    const summary = wrapper.get('[data-testid="install-terminal-summary"]')
    expect(summary.classes()).toContain('is-failed')
    expect(summary.text()).toContain(i18n.global.t('install-terminal.detail-code', { code: 3 }))
  })

  it('folds the output away once the run exits, behind a toggle that counts its lines', async () => {
    wrapper = await startRun()
    const screen = () => wrapper!.get('.it-screen').element as HTMLElement
    mock.emit('terminal.output', { terminal_session_id: 'run-1', data: new TextEncoder().encode('one\r\ntwo\r\n') })
    expect(screen().style.display).toBe('')

    await exitRun({ exit_code: 0 })

    expect(screen().style.display).toBe('none')
    const toggle = wrapper.get('[data-testid="install-terminal-toggle-output"]')
    expect(toggle.text()).toBe(i18n.global.t('install-terminal.show-output', 2))
    await toggle.trigger('click')
    expect(screen().style.display).toBe('')
  })

  it('shows the last output lines of a failure, and copies them with the command', async () => {
    const writeText = vi.fn(() => Promise.resolve())
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    wrapper = await startRun()
    mock.emit('terminal.output', {
      terminal_session_id: 'run-1',
      data: new TextEncoder().encode('a\r\nb\r\n\x1b[31merror: externally-managed\x1b[0m\r\nprogress 10%\rprogress 100%\r\nhint: see PEP 668\r\n'),
    })
    await exitRun({ exit_code: 1 })

    expect(wrapper.get('[data-testid="install-terminal-tail"]').text()).toBe(
      'b\nerror: externally-managed\nprogress 100%\nhint: see PEP 668')
    await wrapper.get('[data-testid="install-terminal-copy"]').trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith(expect.stringContaining('claude update'))
    expect(writeText).toHaveBeenCalledWith(expect.stringContaining('hint: see PEP 668'))
    expect(wrapper.get('[data-testid="install-terminal-copy"]').text()).toBe(i18n.global.t('install-terminal.copied'))
  })

  it('offers Retry only to a surface that handles it, and the external terminal for the command', async () => {
    const openTerminal = vi.fn(() => Promise.resolve({ ok: true }))
    ;(window as unknown as { agentTeam: unknown }).agentTeam = { openTerminal }
    wrapper = await startRun()
    await exitRun({ exit_code: 1 })
    expect(wrapper.find('[data-testid="install-terminal-retry"]').exists()).toBe(false)

    const onRetry = vi.fn()
    await wrapper.setProps({ onRetry })
    await wrapper.get('[data-testid="install-terminal-retry"]').trigger('click')
    expect(onRetry).toHaveBeenCalledOnce()

    await wrapper.get('[data-testid="install-terminal-run-external"]').trigger('click')
    await flushPromises()
    expect(openTerminal).toHaveBeenCalledWith('claude update')
  })

  describe('an install', () => {
    function grok(over: Partial<OnboardDep> = {}): OnboardDep {
      return {
        id: 'grok', label: 'Grok Build (SpaceXAI)', description: '', group: 'agent_cli',
        status: 'missing', version: '', min_version: '', optional: true, needs_terminal: false,
        can_install: true, docs_url: '', ...over,
      } as OnboardDep
    }
    function status(dep: OnboardDep): OnboardStatus {
      return {
        deps: [dep], models: [], model_catalog: [], complete: false,
        cli_health: { entries: [], findings: [], fingerprint: '', dismissed: false, needs_attention: false },
        gate: {} as OnboardStatus['gate'],
      } as OnboardStatus
    }

    async function install(after: OnboardDep): Promise<VueWrapper> {
      mock.setResponse('onboarding.status', status(grok()))
      await onboarding.refresh()
      mock.setResponse('onboarding.run', { ok: true, run_id: 'run-1', command: 'curl -fsSL https://x.ai/cli/install.sh | bash' })
      void onboarding.install(onboarding.deps.value[0])
      await flushPromises()
      const w = mount(InstallTerminal, { props: { onboarding }, global: { plugins: [i18n] } })
      await flushPromises()
      mock.setResponse('onboarding.status', status(after))
      await exitRun({ exit_code: 0 })
      return w
    }

    it.each([
      ['cancelled', true],
      ['failed', false],
    ] as const)('%s: only a real failure looks like one; the actions stay', async (_how, cancelled) => {
      const writeText = vi.fn(() => Promise.resolve())
      Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
      mock.setResponse('onboarding.status', status(grok()))
      await onboarding.refresh()
      mock.setResponse('onboarding.run', { ok: true, run_id: 'run-1', command: 'install grok' })
      void onboarding.install(onboarding.deps.value[0])
      await flushPromises()
      wrapper = mount(InstallTerminal, { props: { onboarding, onRetry: vi.fn() }, global: { plugins: [i18n] } })
      await flushPromises()
      mock.emit('terminal.output', { terminal_session_id: 'run-1', data: new TextEncoder().encode('fetching\r\n') })
      if (cancelled) await wrapper.get('[data-testid="install-terminal-cancel"]').trigger('click')
      else await exitRun({ exit_code: 1 })
      await flushPromises()

      expect(statusText(wrapper)).toBe(i18n.global.t(cancelled ? 'install-terminal.cancelled' : 'install-terminal.install-failed'))
      const summary = wrapper.get('[data-testid="install-terminal-summary"]')
      expect(summary.classes()).toContain(cancelled ? 'is-cancelled' : 'is-failed')
      expect(summary.attributes('role')).toBe(cancelled ? 'status' : 'alert')
      expect(summary.text().split('✕')).toHaveLength(cancelled ? 1 : 3)
      expect(summary.findAll('.it-steps li')).toHaveLength(1)
      expect(wrapper.find('[data-testid="install-terminal-tail"]').exists()).toBe(!cancelled)
      expect(wrapper.find('[data-testid="install-terminal-toggle-output"]').exists()).toBe(true)
      expect(wrapper.find('[data-testid="install-terminal-retry"]').exists()).toBe(true)
      await wrapper.get('[data-testid="install-terminal-copy"]').trigger('click')
      expect(writeText).toHaveBeenCalledWith(expect.stringContaining('fetching'))
    })

    it('walks from the command to the version it found', async () => {
      wrapper = await install(grok({ status: 'ok', version: '0.9.4' }))

      expect(statusText(wrapper)).toBe(i18n.global.t('install-terminal.installed'))
      const summary = wrapper.get('[data-testid="install-terminal-summary"]')
      expect(summary.text()).toContain(i18n.global.t('install-terminal.detail-version', { version: '0.9.4' }))
      const steps = summary.findAll('.it-steps li').map((li) => li.text())
      expect(steps).toHaveLength(3)
      expect(steps[0]).toContain('curl -fsSL https://x.ai/cli/install.sh | bash')
      expect(steps[1]).toContain(i18n.global.t('install-terminal.step-detect'))
      expect(steps[2]).toContain('grok 0.9.4')
    })

    it('says so when the command finished but nothing was detected', async () => {
      wrapper = await install(grok())

      expect(statusText(wrapper)).toBe(
        i18n.global.t('install-terminal.undetected', { label: 'Grok Build (SpaceXAI)' }))
      expect(wrapper.get('[data-testid="install-terminal-summary"]').classes()).toContain('is-undetected')
      expect(wrapper.findAll('.it-steps li.is-fail')).toHaveLength(1)
    })
  })

  it('offers Cancel only while running, and Cancel kills the run', async () => {
    wrapper = await startRun()
    let answerKill: () => void = () => {}
    const held = new Promise<void>((resolve) => { answerKill = resolve })
    const send = mock.backend.send
    ;(mock.backend as { send: typeof send }).send = (async (type: string, payload?: Record<string, unknown>, t?: number) => {
      const reply = await send(type, payload, t)
      if (type === 'terminal.kill') await held
      return reply
    }) as typeof send

    await wrapper.get('[data-testid="install-terminal-cancel"]').trigger('click')
    await flushPromises()

    expect(mock.sent).toContainEqual(expect.objectContaining({
      type: 'terminal.kill', payload: { terminal_session_id: 'run-1' },
    }))
    // A second press cannot send a second kill.
    expect(wrapper.get('[data-testid="install-terminal-cancel"]').attributes('disabled')).toBeDefined()

    // The reply ends the run; no exit event is needed.
    answerKill()
    await flushPromises()

    expect(statusText(wrapper)).toBe(i18n.global.t('install-terminal.cancelled'))
    expect(wrapper.find('[data-testid="install-terminal-cancel"]').exists()).toBe(false)
  })

  it('closes a finished run', async () => {
    wrapper = await startRun()
    await exitRun({ exit_code: 0 })

    await wrapper.get('[data-testid="install-terminal-close"]').trigger('click')
    await flushPromises()

    expect(onboarding.run.value).toBeNull()
    expect(wrapper.find('[data-testid="install-terminal-status"]').exists()).toBe(false)
  })

  it('offers the external terminal when the embedded one could not start', async () => {
    const openTerminal = vi.fn(() => Promise.resolve({ ok: true }))
    ;(window as unknown as { agentTeam: unknown }).agentTeam = { openTerminal }
    mock.setResponse('onboarding.run', {
      ok: false, spawn_failed: true, command: 'claude update', error: 'posix_spawn failed',
    })
    await onboarding.runMaintenance('claude', 'update')
    wrapper = mount(InstallTerminal, { props: { onboarding }, global: { plugins: [i18n] } })
    await flushPromises()

    const fallback = wrapper.get('[data-testid="install-terminal-fallback"]')
    expect(fallback.text()).toContain('claude update')
    expect(fallback.text()).toContain('posix_spawn failed')

    await wrapper.get('[data-testid="install-terminal-open-external"]').trigger('click')
    await flushPromises()

    expect(openTerminal).toHaveBeenCalledWith('claude update')
  })

  it('sends what is typed to the running command', async () => {
    wrapper = await startRun()

    xterm.onData!('hunter2\r')

    expect(mock.sent).toContainEqual(expect.objectContaining({
      type: 'terminal.input', payload: { terminal_session_id: 'run-1', data: 'hunter2\r' },
    }))
  })

  it('replays output that arrived before it mounted, then streams the rest', async () => {
    mock.setResponse('onboarding.run', { ok: true, run_id: 'run-1', command: 'claude update' })
    void onboarding.runMaintenance('claude', 'update')
    await flushPromises()
    mock.emit('terminal.output', { terminal_session_id: 'run-1', data: new TextEncoder().encode('early ') })

    wrapper = mount(InstallTerminal, { props: { onboarding }, global: { plugins: [i18n] } })
    await flushPromises()
    mock.emit('terminal.output', { terminal_session_id: 'run-1', data: new TextEncoder().encode('late') })
    // Another PTY's output is not this run's.
    mock.emit('terminal.output', { terminal_session_id: 'other', data: new TextEncoder().encode('noise') })

    expect(xterm.written.join('')).toBe('early late')
  })

  it('says a silent run is still going, and how to run it by hand', async () => {
    // Antigravity's install.ps1 downloads ~250 MB with its progress off: the
    // screen stayed black for minutes with nothing to say it was alive.
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    try {
      wrapper = await startRun()
      const quiet = () => wrapper!.find('[data-testid="install-terminal-quiet"]')
      vi.advanceTimersByTime(29_000)
      await flushPromises()
      expect(quiet().exists()).toBe(false)
      vi.advanceTimersByTime(1_000)
      await flushPromises()
      expect(quiet().text()).toContain('30')
      // Any output resets the silence.
      mock.emit('terminal.output', { terminal_session_id: 'run-1', data: new TextEncoder().encode('x') })
      await flushPromises()
      expect(quiet().exists()).toBe(false)
      vi.advanceTimersByTime(30_000)
      await flushPromises()
      expect(quiet().exists()).toBe(true)
      // A finished run is not "still going".
      await exitRun({ exit_code: 0 })
      expect(quiet().exists()).toBe(false)
    } finally {
      vi.useRealTimers()
    }
  })
})
