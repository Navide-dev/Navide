// @vitest-environment happy-dom
// "Switch CLI" under the Formatted view's input, beside the model chip: shown
// only for a pane that can switch, and a click reaches the window's dialog.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { ref } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
import RichOutputView from '../RichOutputView.vue'
import { paneInputKey, type PaneInputBridge } from '../../composables/usePaneInputBridge'
import { paneSendKey } from '../../composables/usePaneSend'

let wrapper: VueWrapper | undefined
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
})

const send = vi.fn(async (type: string) => ({
  id: '1', type, ok: true, error: null, timestamp: '',
  payload: type === 'pane.model_options'
    ? { agent_key: 'claude', model: '', effort: '', supports_model: true, efforts: [], models: [{ id: 'opus', label: 'Opus' }], listed: true }
    : { ok: true },
}))

function view(canSwitchCli: boolean | undefined) {
  const b = {
    paneId: 'p1',
    agentKey: ref('claude'),
    displayStatus: ref('idle'),
    typeKeys: vi.fn(),
    answerKeys: vi.fn(),
    typeNewline: vi.fn(),
    insertText: vi.fn(() => true),
    interrupt: vi.fn(async () => true),
    stop: vi.fn(),
    draftText: () => '',
    readScreenTail: () => '',
    readVisibleScreen: () => '',
    readStyledScreen: () => [],
    onScreenChange: () => () => {},
    cursorKeysApplication: () => false,
    fontSize: ref(13),
    saveClipboardImage: vi.fn(async () => null),
    drop: vi.fn(async () => {}),
    contextMenu: vi.fn(),
    openPath: vi.fn(),
    focusTerminal: vi.fn(),
    ...(canSwitchCli === undefined ? {} : { canSwitchCli: ref(canSwitchCli), cliLabel: ref('Claude Code'), switchCli: vi.fn() }),
  } satisfies PaneInputBridge
  wrapper = mount(RichOutputView, {
    props: { turns: [] },
    global: { plugins: [i18n], provide: { [paneInputKey as symbol]: b, [paneSendKey as symbol]: send } },
    attachTo: document.body,
  })
  return { w: wrapper, b }
}

const chip = (w: VueWrapper) => w.find('[data-testid="rich-switch-cli"]')

describe('RichOutputView – Switch CLI chip', () => {
  it('shows beside the model chip for a pane that can switch', () => {
    const { w } = view(true)
    expect(chip(w).exists()).toBe(true)
    // The CLI the pane runs, as the model chip shows the model; the label and
    // tooltip still say the button switches it.
    expect(chip(w).find('.composer-chip-label').text()).toBe('Claude Code')
    expect(chip(w).attributes('aria-label')).toBe('Switch CLI · Claude Code')
    expect(chip(w).attributes('title')).toBe('Hand this pane over to another CLI')
    expect(chip(w).element.closest('.rich-meta')).not.toBeNull()
  })

  it('is absent for a pane that cannot switch', () => {
    expect(chip(view(false).w).exists()).toBe(false)
    wrapper!.unmount()
    expect(chip(view(undefined).w).exists()).toBe(false)
  })

  it('opens the dialog once, and the click does not go on to the input', async () => {
    const { w, b } = view(true)
    await chip(w).trigger('click')
    expect(b.switchCli).toHaveBeenCalledTimes(1)
    expect(b.focusTerminal).not.toHaveBeenCalled()
  })

  it('leaves the model chip under the input as it was, on a pane that cannot switch CLIs', async () => {
    const { w } = view(undefined)
    await flushPromises()
    expect(w.find('[data-testid="rich-model-chip"]').exists()).toBe(true)
    expect(chip(w).exists()).toBe(false)
  })
})
