// @vitest-environment happy-dom
// The model chip under the input box: shows the pane's model, switches it
// through pane.set_model (cli_set_model's path); a pick made while the pane
// is busy waits for the turn to end and can be cancelled from the menu. It
// takes a typed name where the CLI has no model list.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { nextTick, ref } from 'vue'
import { i18n, isTruncated } from '@navide/plugin-ui/foundation'
import RichModelChip from '../RichModelChip.vue'
import { paneInputKey, type PaneInputBridge } from '../../composables/usePaneInputBridge'
import { paneSendKey } from '../../composables/usePaneSend'
import { applyModelQueueEvent, setQueuedModel } from '../../lib/paneModelQueue'

let wrapper: VueWrapper | undefined
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  setQueuedModel('p1', null)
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
    expect(send).toHaveBeenCalledWith('pane.set_model', { pane_id: 'p1', model: 'opus', effort: 'high', when_idle: true }, 60_000)
    expect(w.find('[data-testid="rich-model-menu"]').exists()).toBe(false)
    expect(w.find('[data-testid="rich-model-input"]').exists()).toBe(false)
  })

  it('stays usable while the CLI works and says the pick waits for this turn to end', async () => {
    const { w, send, displayStatus } = mountChip(CLAUDE, 'running', { ok: true, queued: true })
    await flushPromises()
    expect(chip(w).attributes('disabled')).toBeUndefined()
    await chip(w).trigger('click')
    expect(w.find('[data-testid="rich-model-busy"]').text()).toBe(i18n.global.t('pane.rich.model.wait'))
    await w.findAll('[data-testid="rich-model-item"]')[1].trigger('click')
    await flushPromises()
    expect(send).toHaveBeenCalledWith('pane.set_model', { pane_id: 'p1', model: 'opus', effort: '', when_idle: true }, 60_000)
    expect(w.find('[data-testid="rich-model-error"]').exists()).toBe(false)
    displayStatus.value = 'idle'
    await nextTick()
    await chip(w).trigger('click')
    expect(w.find('[data-testid="rich-model-busy"]').exists()).toBe(false)
  })

  it('shows the switch waiting for this turn on the chip and in the menu, and cancels it', async () => {
    const { w, send } = mountChip({ ...CLAUDE, queued: { pane_id: 'p1', model: 'opus', label: 'Opus', origin: 'window' } }, 'running')
    await flushPromises()
    expect(chip(w).text()).toContain('⏳ Opus')
    expect(chip(w).attributes('title')).toBe(i18n.global.t('pane.rich.model.queued-title', { model: 'Opus' }))
    await chip(w).trigger('click')
    const items = w.findAll('[data-testid="rich-model-item"]')
    expect(items.map((i) => i.text())).toEqual([
      'Default model', `⏳Opus${i18n.global.t('pane.rich.model.queued-row')}`, '✓Sonnet',
    ])
    await w.find('[data-testid="rich-model-cancel-queued"]').trigger('click')
    await flushPromises()
    expect(send).toHaveBeenCalledWith('pane.cancel_model_switch', { pane_id: 'p1' })
  })

  it('follows the pane.model_queue events: queued from elsewhere, then made', async () => {
    const { w } = mountChip(CLAUDE, 'running')
    await flushPromises()
    applyModelQueueEvent({ pane_id: 'p1', model: 'opus', label: 'Opus', effort: 'high', origin: 'chat', state: 'queued' })
    await nextTick()
    expect(chip(w).text()).toContain('⏳ Opus · high')
    applyModelQueueEvent({ pane_id: 'p1', model: 'opus', state: 'switched' })
    await nextTick()
    expect(chip(w).text()).not.toContain('⏳')
    expect(w.find('[data-testid="rich-model-cancel-queued"]').exists()).toBe(false)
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
    expect(send).toHaveBeenCalledWith('pane.set_model', { pane_id: 'p1', model: 'my-model', effort: '', when_idle: true }, 60_000)
  })

  it('heads the rows "Available models" when the CLI lists its own, still taking a typed name', async () => {
    const { w } = mountChip({
      ...GOOSE, agent_key: 'muse', model: '', offered: true,
      models: [{ id: 'muse-spark-1.3', label: 'muse-spark-1.3' }, { id: 'muse-ember-1.1', label: 'muse-ember-1.1' }],
    })
    await flushPromises()
    await chip(w).trigger('click')
    expect(w.find('.rich-model-head').text()).toBe('Available models')
    expect(w.findAll('[data-testid="rich-model-item"]').map((i) => i.text())).toEqual(['muse-spark-1.3', 'muse-ember-1.1'])
    expect(w.find('[data-testid="rich-model-input"]').exists()).toBe(true)
  })

  it('keeps "Models used in this workspace" for a CLI with no list of its own', async () => {
    const { w } = mountChip(GOOSE)
    await flushPromises()
    await chip(w).trigger('click')
    expect(w.find('.rich-model-head').text()).toBe('Models used in this workspace')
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

describe('RichModelChip – the name it shows', () => {
  // The backend names the model as the chat's /model does (model_menu.model_label).
  const NAMED = {
    ...CLAUDE, model: 'opus', effort: 'high', label: 'Opus 5.5', current: 'claude-opus-5-5',
    models: [
      { id: 'default', label: 'Default (recommended)' },
      { id: 'claude-opus-5-5', label: 'Opus 5.5' },
      { id: 'claude-sonnet-5-5', label: 'Sonnet 5.5' },
    ],
  }
  function mountIn(inTitleBar: boolean, options: Record<string, unknown>) {
    const send = vi.fn(async (type: string) => ({
      id: '1', type, ok: true, error: null, timestamp: '',
      payload: type === 'pane.model_options' ? options : { ok: true },
    }))
    const bridge = { paneId: 'p1', agentKey: ref('claude'), displayStatus: ref('idle') } as unknown as PaneInputBridge
    wrapper = mount(RichModelChip, {
      props: { inTitleBar },
      global: { plugins: [i18n], stubs: { teleport: true }, provide: { [paneInputKey as symbol]: bridge, [paneSendKey as symbol]: send } },
      attachTo: document.body,
    })
    return { w: wrapper, send }
  }
  const titleChip = (w: VueWrapper) => w.find('[data-testid="pane-model-chip"]')

  it('names the model in the title bar as the chat /model does, not "Switch model"', async () => {
    const { w } = mountIn(true, NAMED)
    await flushPromises()
    expect(titleChip(w).find('.composer-chip-label').text()).toBe('Opus 5.5 · high')
    expect(titleChip(w).attributes('title')).toBe('Switch model')
  })

  it('names the same model under the input, and lists the rows word for word', async () => {
    const { w } = mountIn(false, NAMED)
    await flushPromises()
    expect(chip(w).find('.composer-chip-label').text()).toBe('Opus 5.5 · high')
    await chip(w).trigger('click')
    expect(w.findAll('[data-testid="rich-model-item"]').map((i) => i.text()))
      .toEqual(['Default (recommended)', '✓Opus 5.5', 'Sonnet 5.5'])
  })

  it('names the model the default is, or just the default when it is not known yet', async () => {
    const known = mountIn(true, { ...NAMED, model: '', effort: '', label: '', default_label: 'Opus 5.5', current: 'default' })
    await flushPromises()
    expect(titleChip(known.w).find('.composer-chip-label').text()).toBe('Default (Opus 5.5)')
    known.w.unmount()
    const unknown = mountIn(true, { ...NAMED, model: '', effort: '', label: '', default_label: '', current: 'default' })
    await flushPromises()
    expect(titleChip(unknown.w).find('.composer-chip-label').text()).toBe('Default model')
  })

  it('opening the menu types nothing into the pane', async () => {
    const { w, send } = mountIn(true, NAMED)
    await flushPromises()
    await titleChip(w).trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="rich-model-menu"]').exists()).toBe(true)
    expect(send.mock.calls.map((c) => c[0])).toEqual(['pane.model_options'])
  })

  it('cuts a long name short in a narrow pane instead of widening the title bar', async () => {
    const { w } = mountIn(true, { ...NAMED, label: 'Opus 5.5 (1M context, extended thinking)' })
    await flushPromises()
    expect(w.find('[data-testid="pane-model"]').classes()).toContain('in-title-bar')
    const label = titleChip(w).find('.composer-chip-label')
    expect(label.text()).toBe('Opus 5.5 (1M context, extended thinking) · high')
    // v-truncate on the clipping box: cut off, the full name shows on hover.
    const el = label.element as HTMLElement
    expect(el.hasAttribute('data-truncate')).toBe(true)
    Object.defineProperty(el, 'scrollWidth', { configurable: true, value: 400 })
    Object.defineProperty(el, 'clientWidth', { configurable: true, value: 120 })
    expect(isTruncated(el)).toBe(true)
  })
})

describe('RichModelChip – a switch that restarts the pane', () => {
  // pane.model_options `restarts`: the CLI cannot switch in place (not claude or codex).
  const QWEN = {
    agent_key: 'qwen', model: 'qwen3-coder', effort: '', supports_model: true, efforts: [],
    models: [{ id: 'qwen3-coder', label: 'qwen3-coder' }], listed: false, restarts: true,
  }
  const note = (w: VueWrapper) => w.find('[data-testid="rich-model-restart-note"]')

  it('says so in the menu of a CLI that restarts', async () => {
    const { w } = mountChip(QWEN)
    await flushPromises()
    await chip(w).trigger('click')
    expect(note(w).text()).toBe('Changing the model restarts the pane; the conversation continues.')
  })

  it('says nothing of the kind for claude, which switches in place', async () => {
    const { w } = mountChip({ ...CLAUDE, restarts: false })
    await flushPromises()
    await chip(w).trigger('click')
    expect(note(w).exists()).toBe(false)
  })

  it('says it once when a new effort would restart the pane too', async () => {
    const { w } = mountChip({ ...QWEN, efforts: ['low', 'high'] })
    await flushPromises()
    await chip(w).trigger('click')
    await w.findAll('[data-testid="rich-model-effort"]')[2].trigger('click')
    expect(w.findAll('.rich-model-note').length).toBe(1)
    expect(note(w).exists()).toBe(true)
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
