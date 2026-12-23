// @vitest-environment happy-dom
// The prompt card and the input box over a real terminal composable: ticking
// two boxes of a multi-select from the card must not put "13" in the box, nor
// leave a draft that holds delivery (useTerminal answerKeys).
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { computed, ref } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
import { createMockBackend, withScope } from '../../platform/terminal/composables/__tests__/mockBackend'

const ctrl = vi.hoisted(() => ({
  applyFit: vi.fn(),
  sendResizeNow: vi.fn(),
  requestResizeRedraw: vi.fn(),
  // Uncapped by default: the real capCols is identity until a cap is set.
  setColsCap: vi.fn(),
  capCols: vi.fn((cols: number) => cols),
  attachObserver: vi.fn(),
  dispose: vi.fn(),
  ackedCols: 0,
  ackedRows: 0,
}))

vi.mock('../../platform/terminal/composables/useTerminalResize', () => ({
  createResizeController: () => ctrl,
}))

const captured = vi.hoisted(() => ({
  dataHandler: undefined as ((data: string) => void) | undefined,
  keyHandler: undefined as ((e: KeyboardEvent) => boolean) | undefined,
}))

vi.mock('@xterm/xterm', () => {
  class Terminal {
    cols = 80
    rows = 24
    options: Record<string, unknown> = {}
    unicode = { activeVersion: '6' }
    textarea: HTMLTextAreaElement | undefined
    getSelection(): string { return '' }
    get modes(): { mouseTrackingMode: string; bracketedPasteMode: boolean } {
      return { mouseTrackingMode: 'none', bracketedPasteMode: false }
    }
    buffer = {
      active: { type: 'normal', viewportY: 0, baseY: 0, cursorX: 0, cursorY: 0, getLine: () => undefined },
    }
    loadAddon(): void {}
    open(el: HTMLElement): void {
      this.textarea = document.createElement('textarea')
      el.appendChild(this.textarea)
    }
    attachCustomWheelEventHandler(): void {}
    attachCustomKeyEventHandler(handler: (e: KeyboardEvent) => boolean): void {
      captured.keyHandler = handler
    }
    registerLinkProvider(): { dispose(): void } { return { dispose(): void {} } }
    onResize(): { dispose(): void } { return { dispose(): void {} } }
    onData(cb: (data: string) => void): { dispose(): void } {
      captured.dataHandler = cb
      return { dispose(): void {} }
    }
    // As xterm's own: user input fires onData synchronously.
    input(data: string): void {
      captured.dataHandler?.(data)
    }
    write(): void {}
    writeln(): void {}
    resize(): void {}
    focus(): void {}
    select(): void {}
    clearSelection(): void {}
    hasSelection(): boolean { return false }
    onSelectionChange(_handler: () => void): { dispose: () => void } {
      return { dispose: (): void => {} }
    }
    scrollLines(): void {}
    scrollToBottom(): void {}
    dispose(): void {}
  }
  return { Terminal }
})

vi.mock('@xterm/addon-fit', () => ({
  FitAddon: class {
    fit(): void {}
    proposeDimensions(): { cols: number; rows: number } { return { cols: 80, rows: 24 } }
  },
}))

import { useTerminal } from '../../platform/terminal/composables/useTerminal'
import RichPromptCard from '../RichPromptCard.vue'
import RichComposer from '../RichComposer.vue'
import { paneInputKey, type PaneInputBridge } from '../../composables/usePaneInputBridge'

const MULTI = [
  'Which checks should run?',
  '❯ 1. [ ] Lint',
  '  2. [ ] Tests',
  '  3. [ ] Docs',
  '  4. [ ] Type something.',
].join('\n')

let wrapper: VueWrapper | undefined
beforeEach(() => vi.useFakeTimers())
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  vi.useRealTimers()
  localStorage.clear()
})

async function pane() {
  const mock = createMockBackend()
  mock.setResponse('terminal.create', { terminal_session_id: 'sess-1', pid: 42 })
  const { result: terminal, scope } = withScope(() => useTerminal('pane-1', mock.backend))
  terminal.mount(document.createElement('div'))
  await terminal.spawn({ command: 'bash', cwd: '/tmp', agentKey: 'claude' })
  const bridge = {
    paneId: 'pane-1',
    agentKey: ref('claude'),
    displayStatus: computed(() => 'awaiting'),
    typeKeys: (data: string) => terminal.typeKeys(data),
    answerKeys: (data: string) => terminal.answerKeys(data),
    typeNewline: () => {},
    insertText: () => true,
    draftText: () => terminal.draftText(),
    readScreenTail: () => MULTI,
    readVisibleScreen: () => MULTI,
    readStyledScreen: () => [],
    onScreenChange: () => () => {},
    cursorKeysApplication: () => false,
    fontSize: ref(13),
  } as unknown as PaneInputBridge
  wrapper = mount(
    {
      components: { RichPromptCard, RichComposer },
      template: '<div class="pane"><div class="rich-view"><RichPromptCard /><RichComposer /></div></div>',
    },
    { global: { plugins: [i18n], provide: { [paneInputKey as symbol]: bridge } }, attachTo: document.body }
  )
  return { w: wrapper, terminal, scope }
}

describe('prompt card answers leave the input box alone', () => {
  it('ticking two boxes puts nothing in the input box and leaves no draft', async () => {
    const { w, terminal, scope } = await pane()
    await vi.advanceTimersByTimeAsync(300)
    const options = w.findAll('[data-testid="rich-prompt-option"]')
    await options[0].trigger('click')
    await vi.advanceTimersByTimeAsync(300)
    await w.findAll('[data-testid="rich-prompt-option"]')[2].trigger('click')
    await vi.advanceTimersByTimeAsync(1500)
    await flushPromises()
    expect((w.find('[data-testid="rich-composer-input"]').element as HTMLTextAreaElement).value).toBe('')
    expect(terminal.draftText()).toBe('')
    expect(terminal.hasDraft.value).toBe(false)
    scope.stop()
  })
})
