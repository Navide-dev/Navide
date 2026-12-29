// @vitest-environment happy-dom
// "Ask AI" of the Debug window in a folder the user has not allowed yet (backend
// folder_start). Real terminal and port; only xterm and the backend are stand-ins.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { ref, type Ref } from 'vue'

vi.mock('../../platform/terminal/composables/useTerminalResize', () => ({
  createResizeController: () => ({
    applyFit: vi.fn(), sendResizeNow: vi.fn(), requestResizeRedraw: vi.fn(), setColsCap: vi.fn(),
    capCols: (cols: number) => cols, attachObserver: vi.fn(), dispose: vi.fn(), ackedCols: 0, ackedRows: 0,
  }),
}))
vi.mock('@xterm/xterm', () => {
  const off = { dispose(): void {} }
  class Terminal {
    cols = 80
    rows = 24
    options: Record<string, unknown> = {}
    unicode = { activeVersion: '6' }
    buffer = { active: { type: 'normal', viewportY: 0, baseY: 0, cursorX: 0, cursorY: 0, getLine: () => undefined } }
    loadAddon(): void {}
    open(): void {}
    attachCustomWheelEventHandler(): void {}
    attachCustomKeyEventHandler(): void {}
    registerLinkProvider() { return off }
    onResize() { return off }
    onData() { return off }
    onSelectionChange() { return off }
    write(): void {}
    writeln(): void {}
    resize(): void {}
    focus(): void {}
    clearSelection(): void {}
    hasSelection(): boolean { return false }
    scrollLines(): void {}
    scrollToBottom(): void {}
    dispose(): void {}
  }
  return { Terminal }
})
vi.mock('@xterm/addon-fit', () => ({
  FitAddon: class {
    fit(): void {}
    proposeDimensions() { return { cols: 80, rows: 24 } }
  },
}))

import { i18n } from '@navide/plugin-ui/foundation'
import { createHostTerminalDockPort } from '../../composables/hostSurfacePorts'
import DebugModal from '../DebugModal.vue'

const FOLDER = '/w/new'
let answer: 'waiting' | null
let onCreate: () => void
let status: Ref<string>
let creates: Record<string, unknown>[]
let inputs: string[]
let listeners: Map<string, Set<(payload: unknown) => void>>
let wrapper: VueWrapper

async function settle(ms = 300): Promise<void> {
  await flushPromises()
  await vi.advanceTimersByTimeAsync(ms)
  await flushPromises()
}
async function tell(state: string): Promise<void> {
  for (const cb of [...(listeners.get('folder_start.changed') ?? [])]) cb({ path: FOLDER, state })
  await settle()
}
// The modal is teleported to the page itself; the last tab's buttons are the AI ones.
const button = (key: string): HTMLButtonElement =>
  [...document.querySelectorAll('button')].filter((b) => b.textContent?.trim() === i18n.global.t(key)).at(-1)!
const press = async (key: string): Promise<void> => {
  button(key).click()
  await settle()
}
const note = (): string => document.querySelector('[data-testid="ai-cli-start-held"]')?.textContent ?? ''

describe('DebugModal — Ask AI in a folder the user is asked about', () => {
  beforeEach(async () => {
    vi.useFakeTimers()
    localStorage.clear()
    i18n.global.locale.value = 'en-US'
    answer = 'waiting'
    onCreate = () => {}
    status = ref('connected')
    creates = []
    inputs = []
    listeners = new Map()
    const backend = {
      status, shell: ref('/bin/zsh'), autoRestart: ref(null),
      wsUrl: ref(''), httpUrl: ref(''), pid: ref(1),
      on(type: string, cb: (payload: unknown) => void) {
        const set = listeners.get(type) ?? new Set()
        listeners.set(type, set.add(cb))
        return () => { set.delete(cb) }
      },
      async send(type: string, payload: Record<string, unknown> = {}) {
        const reply = { id: 't', type, ok: true, payload: {} as unknown, error: null as unknown, timestamp: '' }
        if (type === 'terminal.input') inputs.push(String(payload.data))
        if (type !== 'terminal.create') return reply
        creates.push(payload)
        const said = answer
        onCreate()
        if (!said) return { ...reply, payload: { terminal_session_id: `sess-${creates.length}`, pid: 7 } }
        return { ...reply, ok: false, error: { code: 'FOLDER_NEEDS_CONFIRM', message: '', details: { path: FOLDER, state: said } } }
      },
    }
    wrapper = mount(DebugModal, {
      props: { open: true, backend: backend as never, terminalPort: createHostTerminalDockPort(backend as never), workspacePath: FOLDER },
      global: { plugins: [i18n] },
    })
    await settle()
    await press('debug.tab.ai')
    await press('debug.term.start')
  })
  afterEach(() => {
    wrapper.unmount()
    vi.useRealTimers()
  })

  it('starts by itself once the user allows the folder', async () => {
    expect(creates).toHaveLength(1)
    expect(creates[0].user_initiated).toBe(true)
    expect(note()).toBe(i18n.global.t('pane.terminal.start-waiting'))
    answer = null
    await tell('approved')
    expect(creates).toHaveLength(2)
    expect(creates[1].command).toEqual(creates[0].command)
    expect(note()).toBe('')
  })

  it('leaves the log paths to the user when the CLI does not show them, until a key is pressed', async () => {
    const unsent = (): string => document.querySelector('.dbg-unsent')?.textContent ?? ''
    answer = null
    await tell('approved')
    await settle(14_000)
    expect(inputs.join('')).toContain('Backend log:')
    expect(unsent()).toBe('')
    await settle(10_000)
    expect(inputs).not.toContain('\r')
    expect(unsent()).toBe(i18n.global.t('ai-cli.left-in-box'))
    document.querySelectorAll('.dbg-term')[1].dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }))
    await settle()
    expect(unsent()).toBe('')
  })

  it('says it did not start after a no, and pressing Start asks again', async () => {
    await tell('declined')
    expect(note()).toBe(i18n.global.t('pane.terminal.start-declined'))
    await press('debug.term.start')
    expect(creates).toHaveLength(2)
    expect(creates[1].user_initiated).toBe(true)
    expect(note()).toBe(i18n.global.t('pane.terminal.start-waiting'))
  })

  it('Stop while it waits gives Start back, and a later yes starts nothing', async () => {
    await press('debug.term.stop')
    expect(note()).toBe('')
    expect(button('debug.term.start').disabled).toBe(false)
    answer = null
    await tell('approved')
    expect(creates).toHaveLength(1)
  })

  it('asks again when the backend comes back, which no longer has the card', async () => {
    status.value = 'disconnected'
    await settle()
    expect(creates).toHaveLength(1)
    answer = null
    status.value = 'connected'
    await settle()
    expect(creates).toHaveLength(2)
    expect(note()).toBe('')
  })

  it('starts when the yes comes before the answer to its own start', async () => {
    await tell('declined')
    onCreate = () => {
      onCreate = () => {}
      answer = null
      for (const cb of [...(listeners.get('folder_start.changed') ?? [])]) cb({ path: FOLDER, state: 'approved' })
    }
    await press('debug.term.start')
    expect(creates).toHaveLength(3)
    expect(note()).toBe('')
  })

  it('a window gone while it waits starts nothing later', async () => {
    wrapper.unmount()
    answer = null
    await tell('approved')
    expect(creates).toHaveLength(1)
  })
})
