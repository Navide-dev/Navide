// @vitest-environment happy-dom
// The AI panel of the editor, plan and pipeline windows in a folder the user has
// not allowed yet (backend folder_start): the panel waits, starts by itself once
// they allow it, and can be started again after a no. Real terminal and port;
// only xterm and the backend are stand-ins.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { ref } from 'vue'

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
import AiCliDock from '../../platform/plugin-shell/components/AiCliDock.vue'

const FOLDER = '/w/new'
let answer: 'waiting' | 'declined' | null
let creates: Record<string, unknown>[]
let listeners: Map<string, Set<(payload: unknown) => void>>
let wrapper: VueWrapper
let restore: { agentKey: string; sessionId: string } | null

function open(): void {
  const backend = {
    status: ref('connected'),
    shell: ref('/bin/zsh'),
    autoRestart: ref(null),
    on(type: string, cb: (payload: unknown) => void) {
      const set = listeners.get(type) ?? new Set()
      listeners.set(type, set.add(cb))
      return () => { set.delete(cb) }
    },
    async send(type: string, payload: Record<string, unknown> = {}) {
      const reply = { id: 't', type, ok: true, payload: null as unknown, error: null as unknown, timestamp: '' }
      if (type !== 'terminal.create') return reply
      creates.push(payload)
      if (!answer) return { ...reply, payload: { terminal_session_id: `sess-${creates.length}`, pid: 7 } }
      return { ...reply, ok: false, error: { code: 'FOLDER_NEEDS_CONFIRM', message: '', details: { path: FOLDER, state: answer } } }
    },
  }
  const terminalPort = {
    ...createHostTerminalDockPort(backend as never),
    readDockRestore: async () => restore,
    dockSurfaceRetired: async () => false,
  }
  wrapper = mount(AiCliDock, {
    props: { widthKey: 'w', workspacePath: FOLDER, terminalPort, paneId: 'ab12cd34-dock', origin: 'test', open: true, paidMenuOnScreen: () => false, leftInBox: { mayHold: () => false, takesEnter: () => false } },
    global: { plugins: [i18n] },
  })
}

async function settle(ms = 300): Promise<void> {
  await flushPromises()
  await vi.advanceTimersByTimeAsync(ms)
  await flushPromises()
}
async function tell(state: string, path = FOLDER): Promise<void> {
  for (const cb of [...(listeners.get('folder_start.changed') ?? [])]) cb({ path, state })
  await settle()
}
const press = async (selector: string): Promise<void> => {
  await wrapper.find(selector).trigger('click')
  await settle()
}
const note = () => (wrapper.find('[data-testid="ai-cli-start-held"]').exists()
  ? wrapper.find('[data-testid="ai-cli-start-held"]').text() : '')
const START = '.ai-cli-btn.primary'
const STOP = '.ai-cli-btn.danger'

describe('AiCliDock — a folder the user is asked about', () => {
  beforeEach(async () => {
    vi.useFakeTimers()
    localStorage.clear()
    i18n.global.locale.value = 'en-US'
    answer = 'waiting'
    creates = []
    listeners = new Map()
    restore = null
    open()
    await settle()
  })
  afterEach(() => {
    wrapper.unmount()
    vi.useRealTimers()
  })

  it('starts by itself once the user allows the folder', async () => {
    await press(START)
    expect(creates).toHaveLength(1)
    expect(creates[0].user_initiated).toBe(true)
    expect(note()).toBe(i18n.global.t('pane.terminal.start-waiting'))
    expect(wrapper.emitted('spawned')).toBeUndefined()
    await tell('approved', '/w/another')
    expect(creates).toHaveLength(1)
    answer = null
    await tell('approved')
    expect(creates).toHaveLength(2)
    expect(creates[1].command).toEqual(creates[0].command)
    expect(note()).toBe('')
    expect(wrapper.emitted('spawned')).toHaveLength(1)
    expect(wrapper.find(STOP).exists()).toBe(true)
  })

  it('says it did not start after a no, and pressing Start asks again', async () => {
    await press(START)
    await tell('declined')
    expect(note()).toBe(i18n.global.t('pane.terminal.start-declined'))
    expect(creates).toHaveLength(1)
    await press(START)
    expect(creates).toHaveLength(2)
    expect(creates[1].user_initiated).toBe(true)
    expect(note()).toBe(i18n.global.t('pane.terminal.start-waiting'))
  })

  it('Stop while it waits gives Start back, and a later yes starts nothing', async () => {
    await press(START)
    await press(STOP)
    expect(note()).toBe('')
    expect(wrapper.find(START).attributes('disabled')).toBeUndefined()
    answer = null
    await tell('approved')
    expect(creates).toHaveLength(1)
  })

  it('a window closed while it waits starts nothing later', async () => {
    await press(START)
    wrapper.unmount()
    answer = null
    await tell('approved')
    expect(creates).toHaveLength(1)
    expect(listeners.get('folder_start.changed')?.size).toBe(0)
  })

  it('asks again for a card that ran out', async () => {
    await press(START)
    await tell('lapsed')
    expect(creates).toHaveLength(2)
    expect(note()).toBe(i18n.global.t('pane.terminal.start-waiting'))
  })

  it('starts by itself once Guard is off', async () => {
    await press(START)
    answer = null
    await tell('guard-off', '')
    expect(creates).toHaveLength(2)
    expect(note()).toBe('')
  })

  it('stays off after a no, also once Guard is off', async () => {
    await press(START)
    await tell('declined')
    answer = null
    await tell('guard-off', '')
    expect(creates).toHaveLength(1)
    expect(note()).toBe(i18n.global.t('pane.terminal.start-declined'))
  })

  it('a start refused just after Guard went off is tried once more only', async () => {
    await tell('guard-off', '')
    await press(START)
    expect(creates).toHaveLength(2)
    expect(note()).toBe(i18n.global.t('pane.terminal.start-waiting'))
    await settle(11_000)
    expect(creates).toHaveLength(2)
  })

  it('a conversation it takes up again by itself waits too, and says no person asked', async () => {
    wrapper.unmount()
    restore = { agentKey: 'claude', sessionId: '11111111-2222-4333-8444-555555555555' }
    open()
    await settle()
    expect(creates).toHaveLength(1)
    expect(creates[0].user_initiated).toBe(false)
    expect(note()).toBe(i18n.global.t('pane.terminal.start-waiting'))
    answer = null
    await tell('approved')
    expect(creates).toHaveLength(2)
    expect(creates[1].command).toEqual(creates[0].command)
    expect(JSON.stringify(creates[1].command)).toContain(restore.sessionId)
  })
})
