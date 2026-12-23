// @vitest-environment happy-dom
// Full reply: a reply cut at RICH_TURN_MAX_CHARS is read back whole from the
// CLI's log by itself (`rich.history` full, in segments), rendered a piece at
// a time, and copied whole; the button is there when that read failed.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'

vi.mock('../../lib/richTurns', async (importOriginal) => {
  const mod = await importOriginal<typeof import('../../lib/richTurns')>()
  return { ...mod, renderMarkdown: mod.markdownToHtml }
})

import RichOutputView from '../RichOutputView.vue'
import { RICH_TURN_MAX_CHARS, splitMarkdownChunks } from '../../lib/richTurns'
import { createRichTurns, richTurnsKey, RICH_FULL_REPLIES_KEPT } from '../../composables/useRichTurns'

let wrapper: VueWrapper | undefined

const para = (n: number) => `paragraph ${n} ` + 'w'.repeat(5_000)
/** About 150K characters of Markdown: well past the cut. */
const FULL = Array.from({ length: 30 }, (_, i) => para(i)).join('\n\n')
const CUT = FULL.slice(0, RICH_TURN_MAX_CHARS)

function setup(send: (type: string, payload: Record<string, unknown>) => Promise<unknown>) {
  const store = createRichTurns({ on: (() => {}) as never, send: send as never }, { accepts: () => true })
  wrapper = mount(
    { components: { RichOutputView }, setup: () => ({ store }), template: '<RichOutputView :turns="store.turnsFor(\'p1\')" pane-id="p1" />' },
    { global: { plugins: [i18n], provide: { [richTurnsKey as symbol]: store } }, attachTo: document.body }
  )
  return { w: wrapper, store }
}

const page = {
  ok: true,
  payload: { ok: true, start: 0, total: 1, turns: [{ index: 0, prompt: 'write a lot', reply: CUT, truncated: true, started_at: 't0' }] },
}

/** Every animation frame runs at once, so progressive rendering finishes. */
function runFrames(): void {
  vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => setTimeout(() => cb(0), 0) as unknown as number)
  vi.stubGlobal('cancelAnimationFrame', (id: number) => clearTimeout(id))
}

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('RichOutputView – full reply', () => {
  it('reads the cut turn whole by itself, segment by segment, and shows all of it', async () => {
    runFrames()
    const half = Math.ceil(FULL.length / 2)
    const send = vi.fn(async (_type: string, payload: Record<string, unknown>) => {
      if (!payload.full) return page
      const at = payload.offset as number
      return { ok: true, payload: { ok: true, index: 0, reply: FULL.slice(at, at + half), offset: at, total: FULL.length } }
    })
    const { w } = setup(send)
    await flushPromises()
    expect(send).toHaveBeenCalledTimes(3)
    expect(send).toHaveBeenNthCalledWith(2, 'rich.history', { pane_id: 'p1', full: true, offset: 0, index: 0, started_at: 't0', prompt: 'write a lot' })
    expect(send).toHaveBeenNthCalledWith(3, 'rich.history', { pane_id: 'p1', full: true, offset: half, index: 0, started_at: 't0', prompt: 'write a lot' })
    await vi.waitFor(() => expect(w.find('[data-testid="rich-full-progress"]').exists()).toBe(false))
    const full = w.get('[data-testid="rich-full-reply"]')
    expect(full.findAll('.rich-full-piece')).toHaveLength(splitMarkdownChunks(FULL).length)
    expect(full.text()).toContain('paragraph 29')
    expect(w.find('[data-testid="rich-truncated"]').exists()).toBe(false)
    expect(w.find('[data-testid="rich-reply"]').exists()).toBe(false)
  })

  it('renders a piece per frame rather than all at once', async () => {
    let frames: FrameRequestCallback[] = []
    vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => frames.push(cb))
    vi.stubGlobal('cancelAnimationFrame', () => {})
    // Each piece takes past the frame budget.
    let now = 0
    vi.spyOn(performance, 'now').mockImplementation(() => (now += 10))
    const send = vi.fn(async (_t: string, p: Record<string, unknown>) =>
      p.full ? { ok: true, payload: { ok: true, index: 0, reply: FULL } } : page
    )
    const { w } = setup(send)
    await flushPromises()
    const pieces = () => w.findAll('.rich-full-piece').length
    expect(pieces()).toBe(1)
    expect(w.get('[data-testid="rich-full-progress"]').text()).toContain(`1/${splitMarkdownChunks(FULL).length}`)
    const next = frames
    frames = []
    next.forEach((cb) => cb(0))
    await flushPromises()
    expect(pieces()).toBe(2)
  })

  it('copies the whole reply, not the part rendered or the cut copy', async () => {
    runFrames()
    const send = vi.fn(async (_t: string, p: Record<string, unknown>) =>
      p.full ? { ok: true, payload: { ok: true, index: 0, reply: FULL } } : page
    )
    const { w } = setup(send)
    await flushPromises()
    const section = w.get('[data-turn-id]').element
    const range = document.createRange()
    range.selectNodeContents(section)
    window.getSelection()!.removeAllRanges()
    window.getSelection()!.addRange(range)
    const setData = vi.fn()
    const ev = new Event('copy', { bubbles: true, cancelable: true }) as ClipboardEvent
    Object.defineProperty(ev, 'clipboardData', { value: { setData } })
    w.get('[data-testid="rich-output"]').element.dispatchEvent(ev)
    expect(setData).toHaveBeenCalledWith('text/plain', `write a lot\n\n${FULL}`)
  })

  it('says when the full text cannot be read, and lets it be asked again', async () => {
    const send = vi.fn(async (_t: string, p: Record<string, unknown>) =>
      p.full ? { ok: true, payload: { ok: false, error: 'turn-missing' } } : page
    )
    const { w } = setup(send)
    await flushPromises()
    expect(send).toHaveBeenCalledTimes(2)
    expect(w.get('[data-testid="rich-truncated"]').text()).toContain("Couldn't load the full reply")
    expect(w.get('[data-testid="rich-truncated"]').text()).not.toContain('Terminal')
    await w.get('[data-testid="rich-show-full"]').trigger('click')
    expect(send).toHaveBeenCalledTimes(3)
  })

  it('offers no button for a cut turn the log cannot be searched for', () => {
    const store = createRichTurns({ on: (() => {}) as never, send: vi.fn() as never }, { accepts: () => true })
    wrapper = mount(RichOutputView, {
      props: { turns: [{ id: 1, prompt: '', reply: 'long', truncated: true }], paneId: 'p1' },
      global: { plugins: [i18n], provide: { [richTurnsKey as symbol]: store } },
    })
    expect(wrapper.find('[data-testid="rich-show-full"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="rich-truncated"]').text()).toContain('showing the first 100,000 characters')
    expect(wrapper.get('[data-testid="rich-truncated"]').text()).not.toContain('Terminal')
  })
})

describe('createRichTurns – full reply', () => {
  it(`keeps only the last ${RICH_FULL_REPLIES_KEPT} full replies, and none past forget`, async () => {
    const send = vi.fn(async (_t: string, p: Record<string, unknown>) => ({ ok: true, payload: { ok: true, index: p.index, reply: `full ${p.index}` } }))
    const store = createRichTurns({ on: (() => {}) as never, send: send as never }, { accepts: () => true })
    const turn = (id: number) => ({ id, prompt: 'p', reply: 'cut', truncated: true, seq: id })
    for (const id of [1, 2, 3]) await store.loadFull('p1', turn(id))
    expect(store.fullReplyFor(1)).toBeNull()
    expect(store.fullReplyFor(3)).toMatchObject({ status: 'ready', text: 'full 3' })
    store.forget('p1')
    expect(store.fullReplyFor(3)).toBeNull()
  })

  it('never asks for a sign-in pane or for a reply that was not cut', async () => {
    const send = vi.fn()
    const store = createRichTurns({ on: (() => {}) as never, send: send as never }, { accepts: (id) => id !== 'login' })
    await store.loadFull('login', { id: 1, prompt: 'p', reply: 'x', truncated: true, seq: 0 })
    await store.loadFull('p1', { id: 2, prompt: 'p', reply: 'x', seq: 0 })
    expect(send).not.toHaveBeenCalled()
  })
})

describe('splitMarkdownChunks', () => {
  it('cuts on blank lines outside code fences, and loses nothing', () => {
    const fence = '```\n' + Array.from({ length: 50 }, () => 'code line\n\n').join('') + '```'
    const src = ['a'.repeat(30), fence, 'b'.repeat(45), 'c'.repeat(45)].join('\n\n')
    const chunks = splitMarkdownChunks(src, 40)
    expect(chunks.join('\n')).toBe(src)
    expect(chunks.some((c) => c.includes('```') && c.split('```').length === 3)).toBe(true)
    for (const c of chunks) expect((c.match(/```/g) ?? []).length % 2).toBe(0)
    expect(chunks.length).toBeGreaterThan(2)
  })
})
