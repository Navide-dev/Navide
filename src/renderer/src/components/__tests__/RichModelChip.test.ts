// @vitest-environment happy-dom
// The model chip under the input box: shows the pane's model, switches it
// through pane.set_model (cli_set_model's path) only while the pane is idle,
// and takes a typed name where the CLI has no model list.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { nextTick, ref } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
import RichModelChip from '../RichModelChip.vue'
import { paneInputKey, type PaneInputBridge } from '../../composables/usePaneInputBridge'
import { paneSendKey } from '../../composables/usePaneSend'

let wrapper: VueWrapper | undefined
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
})

const CLAUDE = {
  agent_key: 'claude', model: 'sonnet', effort: '', supports_model: true, efforts: ['low', 'high'],
  models: [{ id: 'opus', label: 'Opus' }, { id: 'sonnet', label: 'Sonnet' }], listed: true,
}
const GOOSE = {
  agent_key: 'goose', model: 'gpt-x', effort: '', supports_model: true, efforts: [],
  models: [{ id: 'gpt-x', label: 'gpt-x' }, { id: 'gpt-y', label: 'gpt-y' }], listed: false,
}

function mountChip(options: Record<string, unknown>, status = 'idle', answer: Record<string, unknown> = { ok: true }) {
  const displayStatus = ref(status)
  const send = vi.fn(async (type: string) => ({
    id: '1', type, ok: true, error: null, timestamp: '',
    payload: type === 'pane.model_options' ? options : answer,
  }))
  const bridge = { paneId: 'p1', agentKey: ref(String(options.agent_key)), displayStatus } as unknown as PaneInputBridge
  wrapper = mount(RichModelChip, {
    global: { plugins: [i18n], stubs: { teleport: true }, provide: { [paneInputKey as symbol]: bridge, [paneSendKey as symbol]: send } },
    attachTo: document.body,
  })
  return { w: wrapper, send, displayStatus }
}

const chip = (w: VueWrapper) => w.find('[data-testid="rich-model-chip"]')

describe('RichModelChip', () => {
  it('checks the Default row of a claude pane opened on no model', async () => {
    const { w } = mountChip({ ...CLAUDE, model: '' })
    await flushPromises()
    expect(chip(w).text()).toContain('Default model')
    await chip(w).trigger('click')
    expect(w.findAll('[data-testid="rich-model-item"]')[0].attributes('aria-checked')).toBe('true')
  })

  it('names the current model and switches to a picked one with the chosen effort', async () => {
    const { w, send } = mountChip(CLAUDE)
    await flushPromises()
    expect(send).toHaveBeenCalledWith('pane.model_options', { pane_id: 'p1' })
    expect(chip(w).text()).toContain('Sonnet')
    await chip(w).trigger('click')
    expect(chip(w).attributes('aria-expanded')).toBe('true')
    const items = w.findAll('[data-testid="rich-model-item"]')
    expect(items.map((i) => i.text())).toEqual(['Default model', 'Opus', '✓Sonnet'])
    await w.findAll('[data-testid="rich-model-effort"]')[2].trigger('click')
    await items[1].trigger('click')
    await flushPromises()
    expect(send).toHaveBeenCalledWith('pane.set_model', { pane_id: 'p1', model: 'opus', effort: 'high' }, 60_000)
    expect(w.find('[data-testid="rich-model-menu"]').exists()).toBe(false)
    expect(w.find('[data-testid="rich-model-input"]').exists()).toBe(false)
  })

  it('is greyed out while the CLI works', async () => {
    const { w, displayStatus } = mountChip(CLAUDE, 'running')
    await flushPromises()
    expect(chip(w).attributes('disabled')).toBeDefined()
    displayStatus.value = 'idle'
    await nextTick()
    expect(chip(w).attributes('disabled')).toBeUndefined()
  })

  it('offers the models used and a typed name for a CLI with no list', async () => {
    const { w, send } = mountChip(GOOSE)
    await flushPromises()
    await chip(w).trigger('click')
    expect(w.findAll('[data-testid="rich-model-item"]').map((i) => i.text())).toEqual(['✓gpt-x', 'gpt-y'])
    expect(w.find('[data-testid="rich-model-effort"]').exists()).toBe(false)
    await w.find('[data-testid="rich-model-input"]').setValue('  my-model ')
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(send).toHaveBeenCalledWith('pane.set_model', { pane_id: 'p1', model: 'my-model', effort: '' }, 60_000)
  })

  it('says why a switch did not go in', async () => {
    const { w } = mountChip(CLAUDE, 'idle', { ok: false, error_code: 'pane-busy' })
    await flushPromises()
    await chip(w).trigger('click')
    await w.findAll('[data-testid="rich-model-item"]')[1].trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="rich-model-error"]').text()).not.toBe('')
  })

  it('only names the model of a CLI that cannot switch, and hides when it knows none', async () => {
    const fixed = mountChip({ ...GOOSE, supports_model: false })
    await flushPromises()
    expect(chip(fixed.w).element.tagName).toBe('SPAN')
    fixed.w.unmount()
    const none = mountChip({ ...GOOSE, supports_model: false, model: '' })
    await flushPromises()
    expect(none.w.find('[data-testid="rich-model"]').exists()).toBe(false)
  })
})

describe('RichModelChip – where its menu opens', () => {
  // A narrow pane at the window's right edge: the chip sits near the edge and
  // the menu (up to 320px wide) must stay on screen, its rows clickable.
  const MENU_MAX = 320
  function openAt(inTitleBar: boolean, rect: { left: number; right: number; top: number; bottom: number }) {
    vi.stubGlobal('innerWidth', 1280)
    vi.stubGlobal('innerHeight', 860)
    const send = vi.fn(async (type: string) => ({
      id: '1', type, ok: true, error: null, timestamp: '',
      payload: type === 'pane.model_options' ? CLAUDE : { ok: true },
    }))
    const bridge = { paneId: 'p1', agentKey: ref('claude'), displayStatus: ref('idle') } as unknown as PaneInputBridge
    wrapper = mount(RichModelChip, {
      props: { inTitleBar },
      global: { plugins: [i18n], stubs: { teleport: true }, provide: { [paneInputKey as symbol]: bridge, [paneSendKey as symbol]: send } },
      attachTo: document.body,
    })
    return { w: wrapper, rect }
  }
  async function menuStyle(inTitleBar: boolean, rect: { left: number; right: number; top: number; bottom: number }) {
    const { w } = openAt(inTitleBar, rect)
    await flushPromises()
    const root = w.find(inTitleBar ? '[data-testid="pane-model"]' : '[data-testid="rich-model"]').element as HTMLElement
    root.getBoundingClientRect = () => ({ ...rect, width: rect.right - rect.left, height: rect.bottom - rect.top, x: rect.left, y: rect.top, toJSON: () => ({}) })
    await w.find(inTitleBar ? '[data-testid="pane-model-chip"]' : '[data-testid="rich-model-chip"]').trigger('click')
    return (w.find('[data-testid="rich-model-menu"]').element as HTMLElement).style
  }
  /** The farthest right the menu can reach, from where it is anchored. */
  const rightEdge = (s: CSSStyleDeclaration) => (s.right ? 1280 - parseFloat(s.right) : parseFloat(s.left) + MENU_MAX)

  afterEach(() => vi.unstubAllGlobals())

  it('stays inside the window for a title-bar chip near its right edge, aligned to the chip', async () => {
    const s = await menuStyle(true, { left: 1150, right: 1230, top: 92, bottom: 112 })
    expect(rightEdge(s)).toBeLessThanOrEqual(1280)
    expect(s.right).toBe('50px')
    expect(s.top).toBe('116px')
  })

  it('still opens rightwards from a title-bar chip with room to its right', async () => {
    const s = await menuStyle(true, { left: 500, right: 580, top: 92, bottom: 112 })
    expect(s.left).toBe('500px')
    expect(s.top).toBe('116px')
  })

  it('leaves the chip under the input as it was: above the chip, from its left edge', async () => {
    const s = await menuStyle(false, { left: 403, right: 486, top: 785, bottom: 807 })
    expect(s.left).toBe('403px')
    expect(s.bottom).toBe('79px')
  })
})
