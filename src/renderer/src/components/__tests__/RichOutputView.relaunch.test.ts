// @vitest-environment happy-dom
// A turn the last quit of Navide cut off: once the pane is resumed, the
// Formatted view marks that turn with the time it was resumed and offers the
// title bar's Continue; after it is sent the mark says so and the next turn
// lands below.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { ref } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'

vi.mock('../../lib/richTurns', async (importOriginal) => {
  const mod = await importOriginal<typeof import('../../lib/richTurns')>()
  return { ...mod, renderMarkdown: mod.markdownToHtml }
})

import RichOutputView from '../RichOutputView.vue'
import { paneInputKey, type PaneInputBridge } from '../../composables/usePaneInputBridge'
import type { RichTurn } from '../../lib/richTurns'

let wrapper: VueWrapper | undefined
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
})

const RESUMED_AT = Date.parse('2026-12-07T10:15:00Z')

function bridge(mark: { resumedAt: number; continued: boolean } | null, available: boolean) {
  const relaunchInterrupted = ref(mark)
  const continueAvailable = ref(available)
  const b = {
    paneId: 'p1',
    agentKey: ref('claude'),
    displayStatus: ref('idle'),
    typeKeys: vi.fn(),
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
    relaunchInterrupted,
    continueAvailable,
    continueResume: vi.fn(),
  } satisfies PaneInputBridge
  return { b, relaunchInterrupted, continueAvailable }
}

function view(turns: RichTurn[], mark: { resumedAt: number; continued: boolean } | null, available = true) {
  const parts = bridge(mark, available)
  wrapper = mount(RichOutputView, {
    props: { turns },
    global: { plugins: [i18n], provide: { [paneInputKey as symbol]: parts.b } },
    attachTo: document.body,
  })
  return { w: wrapper, ...parts }
}

const before = (id: number): RichTurn => ({ id, prompt: `p${id}`, reply: '', startedAt: '2026-12-07T10:00:00Z' })
const after = (id: number): RichTurn => ({ id, prompt: 'continue', reply: '', startedAt: '2026-12-07T10:20:00Z' })
const resumedTime = new Date(RESUMED_AT).toLocaleTimeString(i18n.global.locale.value, { hour: '2-digit', minute: '2-digit' })

describe('RichOutputView relaunch mark', () => {
  it('marks nothing on a pane the quit did not cut off', () => {
    const { w } = view([before(1)], null)
    expect(w.find('[data-testid="rich-relaunch"]').exists()).toBe(false)
  })

  it('marks the cut-off turn at its end with the resume time, and Continue sends the continue', async () => {
    const { w, b } = view([{ ...before(1), reply: 'done' }, before(2)], { resumedAt: RESUMED_AT, continued: false })
    const marks = w.findAll('[data-testid="rich-relaunch"]')
    expect(marks).toHaveLength(1)
    expect(marks[0].element.closest('[data-turn-id]')?.getAttribute('data-turn-id')).toBe('2')
    expect(marks[0].text()).toContain('This turn was interrupted when Navide reopened')
    expect(marks[0].text()).toContain(resumedTime)
    await w.find('[data-testid="rich-relaunch-continue"]').trigger('click')
    expect(b.continueResume).toHaveBeenCalledTimes(1)
  })

  it('says it continued once the continue is sent, and stays on the cut-off turn', async () => {
    const { w, relaunchInterrupted, continueAvailable } = view([before(1)], { resumedAt: RESUMED_AT, continued: false })
    relaunchInterrupted.value = { resumedAt: RESUMED_AT, continued: true }
    continueAvailable.value = false
    await w.setProps({ turns: [before(1), after(2)] })
    const mark = w.find('[data-testid="rich-relaunch"]')
    expect(mark.element.closest('[data-turn-id]')?.getAttribute('data-turn-id')).toBe('1')
    expect(w.find('[data-testid="rich-relaunch-continue"]').exists()).toBe(false)
    expect(w.find('[data-testid="rich-relaunch-continued"]').text()).toBe('Continued')
  })

  it('writes the time the way the app language does', async () => {
    const prevLocale = i18n.global.locale.value
    i18n.global.locale.value = 'zh-TW'
    try {
      const { w } = view([before(1)], { resumedAt: RESUMED_AT, continued: false })
      const time = new Date(RESUMED_AT).toLocaleTimeString('zh-TW', { hour: '2-digit', minute: '2-digit' })
      expect(w.find('.rich-relaunch-time').text()).toBe(`${time} 接回`)
    } finally {
      i18n.global.locale.value = prevLocale
    }
  })

  it('keeps the mark without a button once Continue is no longer on offer', () => {
    const { w } = view([before(1)], { resumedAt: RESUMED_AT, continued: false }, false)
    expect(w.find('[data-testid="rich-relaunch"]').exists()).toBe(true)
    expect(w.find('[data-testid="rich-relaunch-continue"]').exists()).toBe(false)
    expect(w.find('[data-testid="rich-relaunch-continued"]').exists()).toBe(false)
  })
})
