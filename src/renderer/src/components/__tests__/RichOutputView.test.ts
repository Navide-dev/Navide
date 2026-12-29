// @vitest-environment happy-dom
// The rich output view: turns with rendered replies, links opened outside the
// window, and a copy button per code block.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { nextTick, ref } from 'vue'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { i18n } from '@navide/plugin-ui/foundation'

// happy-dom's DOM breaks DOMPurify (renderMarkdown then fails closed to plain
// text), so the view is tested on markdownToHtml's output.
vi.mock('../../lib/richTurns', async (importOriginal) => {
  const mod = await importOriginal<typeof import('../../lib/richTurns')>()
  return { ...mod, renderMarkdown: mod.markdownToHtml }
})

import RichOutputView from '../RichOutputView.vue'
import type { RichTurn } from '../../lib/richTurns'
import { createRichTurns, richTurnsKey } from '../../composables/useRichTurns'
import { paneInputKey } from '../../composables/usePaneInputBridge'

let wrapper: VueWrapper | undefined

function view(turns: RichTurn[]): VueWrapper {
  wrapper = mount(RichOutputView, { props: { turns }, global: { plugins: [i18n] }, attachTo: document.body })
  return wrapper
}

/** The view wired to a real store whose `rich.history` answers with `send`. */
function storeView(send: (type: string, payload: Record<string, unknown>) => Promise<unknown>) {
  const store = createRichTurns({ on: (() => {}) as never, send: send as never }, { accepts: () => true })
  wrapper = mount(
    { components: { RichOutputView }, setup: () => ({ store }), template: '<RichOutputView :turns="store.turnsFor(\'p1\')" pane-id="p1" />' },
    { global: { plugins: [i18n], provide: { [richTurnsKey as symbol]: store } }, attachTo: document.body }
  )
  return { w: wrapper, store }
}

const historyPage = (start: number, n: number) => ({
  ok: true,
  payload: { ok: true, start, total: start + n, turns: Array.from({ length: n }, (_, i) => ({ index: start + i, prompt: `p${start + i}`, reply: `r${start + i}` })) },
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  vi.unstubAllGlobals()
  delete (window as { agentTeam?: unknown }).agentTeam
})

describe('RichOutputView', () => {
  it('explains what it shows when there are no turns yet', () => {
    const w = view([])
    expect(w.find('[data-testid="rich-empty"]').text()).toContain('No replies in this session yet')
  })

  it('reads the conversation back from the log as soon as it opens', async () => {
    const send = vi.fn().mockResolvedValue(historyPage(0, 2))
    const { w } = storeView(send)
    expect(send).toHaveBeenCalledWith('rich.history', { pane_id: 'p1', limit: 50 })
    await nextTick()
    expect(w.find('[data-testid="rich-loading"]').exists()).toBe(true)
    await flushPromises()
    expect(w.findAll('[data-testid="rich-prompt"]').map((p) => p.text())).toEqual(['Youp0', 'Youp1'])
    expect(w.find('[data-testid="rich-loading"]').exists()).toBe(false)
  })

  it('says why when the log cannot be read', async () => {
    const { w } = storeView(vi.fn().mockResolvedValue({ ok: true, payload: { ok: false, error: 'file-missing' } }))
    await flushPromises()
    expect(w.find('[data-testid="rich-unavailable"]').text()).toContain("log file wasn't found")
    expect(w.find('[data-testid="rich-empty"]').exists()).toBe(false)
  })

  it('reads the log again once a pane restored with --resume is up', async () => {
    const send = vi.fn()
      .mockResolvedValueOnce({ ok: true, payload: { ok: false, error: 'no-session' } })
      .mockResolvedValueOnce(historyPage(0, 1))
    const store = createRichTurns({ on: (() => {}) as never, send: send as never }, { accepts: () => true })
    const displayStatus = ref('starting')
    wrapper = mount(
      { components: { RichOutputView }, setup: () => ({ store }), template: '<RichOutputView :turns="store.turnsFor(\'p1\')" pane-id="p1" />' },
      { global: { plugins: [i18n], provide: { [richTurnsKey as symbol]: store, [paneInputKey as symbol]: { displayStatus, agentKey: ref('claude'), focusTerminal: () => {}, contextMenu: () => {}, readVisibleScreen: () => '', readScreenTail: () => '', draftText: () => '', readStyledScreen: () => [], onScreenChange: () => () => {}, cursorKeysApplication: () => false } } }, attachTo: document.body }
    )
    await flushPromises()
    expect(wrapper.find('[data-testid="rich-unavailable"]').exists()).toBe(true)
    displayStatus.value = 'running'
    await flushPromises()
    expect(send).toHaveBeenCalledTimes(2)
    expect(wrapper.findAll('[data-testid="rich-prompt"]')).toHaveLength(1)
  })

  it('reads the log again on ↻', async () => {
    const send = vi.fn().mockResolvedValueOnce(historyPage(0, 1)).mockResolvedValueOnce(historyPage(0, 2))
    const { w } = storeView(send)
    await flushPromises()
    await w.find('[data-testid="rich-reload"]').trigger('click')
    await flushPromises()
    expect(send).toHaveBeenCalledTimes(2)
    expect(w.findAll('[data-testid="rich-reply"]')).toHaveLength(2)
  })

  it('offers earlier replies only while the log holds some', async () => {
    const send = vi.fn().mockResolvedValueOnce(historyPage(50, 50)).mockResolvedValueOnce(historyPage(0, 50))
    const { w } = storeView(send)
    await flushPromises()
    await w.find('[data-testid="rich-load-older"]').trigger('click')
    await flushPromises()
    expect(send).toHaveBeenLastCalledWith('rich.history', { pane_id: 'p1', limit: 50, before: 50 })
    expect(w.findAll('[data-testid="rich-reply"]')).toHaveLength(100)
    expect(w.find('[data-testid="rich-load-older"]').exists()).toBe(false)
  })

  it.each(['zh-TW', 'en-US', 'ja-JP', 'zh-CN', 'ko-KR', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'vi-VN'] as const)(
    'has every history string in %s',
    (locale) => {
      for (const key of [
        'pane.rich.empty', 'pane.rich.loading', 'pane.rich.reload', 'pane.rich.load-older',
        'pane.rich.unavailable.no-session', 'pane.rich.unavailable.file-missing', 'pane.rich.unavailable.failed',
      ]) {
        expect(i18n.global.t(key, {}, { locale }), `${key} missing in ${locale}`).not.toBe(key)
      }
    }
  )

  it('shows the prompt as text and the reply as rendered Markdown', () => {
    const w = view([{ id: 1, prompt: '<b>hi</b>', reply: '## Result\n\n- **done**' }])
    expect(w.find('[data-testid="rich-prompt"]').text()).toContain('<b>hi</b>')
    const reply = w.find('[data-testid="rich-reply"]')
    expect(reply.find('h2').text()).toBe('Result')
    expect(reply.find('li strong').text()).toBe('done')
  })

  it('opens an http(s) link outside the window and never navigates', async () => {
    const openExternal = vi.fn().mockResolvedValue({ ok: true })
    ;(window as { agentTeam?: unknown }).agentTeam = { openExternal }
    const w = view([{ id: 1, prompt: '', reply: '[docs](https://example.com/a)' }])
    const ev = new MouseEvent('click', { bubbles: true, cancelable: true })
    w.find('a').element.dispatchEvent(ev)
    expect(ev.defaultPrevented).toBe(true)
    expect(openExternal).toHaveBeenCalledWith('https://example.com/a')
  })

  it('opens a middle-clicked link externally too, never as a new window', () => {
    const openExternal = vi.fn().mockResolvedValue({ ok: true })
    ;(window as { agentTeam?: unknown }).agentTeam = { openExternal }
    const w = view([{ id: 1, prompt: '', reply: '[docs](https://example.com/b)' }])
    const ev = new MouseEvent('auxclick', { bubbles: true, cancelable: true, button: 1 })
    w.find('a').element.dispatchEvent(ev)
    expect(ev.defaultPrevented).toBe(true)
    expect(openExternal).toHaveBeenCalledWith('https://example.com/b')
  })

  function pathView(turns: RichTurn[]) {
    const openPath = vi.fn()
    wrapper = mount(RichOutputView, {
      props: { turns },
      global: { plugins: [i18n], provide: { [paneInputKey as symbol]: { openPath, contextMenu: () => {}, focusTerminal: () => {}, agentKey: ref('claude'), displayStatus: ref('idle'), readVisibleScreen: () => '', readScreenTail: () => '', draftText: () => '', readStyledScreen: () => [], onScreenChange: () => () => {}, cursorKeysApplication: () => false } } },
      attachTo: document.body,
    })
    return { w: wrapper, openPath }
  }

  it('opens a clicked file path through the terminal\'s path flow', () => {
    const { w, openPath } = pathView([{ id: 1, prompt: '', reply: 'wrote `src/lib/a.ts:12`' }])
    const ev = new MouseEvent('click', { bubbles: true, cancelable: true })
    w.find('.rich-path').element.dispatchEvent(ev)
    expect(ev.defaultPrevented).toBe(true)
    expect(openPath).toHaveBeenCalledWith('src/lib/a.ts:12')
  })

  it('does not open a path when the press was a drag to select text', () => {
    const { w, openPath } = pathView([{ id: 1, prompt: '', reply: 'see /Users/a/out/v1/x.mp4' }])
    const el = w.find('.rich-path').element
    el.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, button: 0, clientX: 10, clientY: 10 }))
    el.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, clientX: 60, clientY: 10 }))
    expect(openPath).not.toHaveBeenCalled()
  })

  it('opens a path in a tool card without toggling the card', async () => {
    const { w, openPath } = pathView([{
      id: 1, prompt: '', reply: '',
      steps: [{ kind: 'tool_call', id: 't1', name: 'Read', input: JSON.stringify({ file_path: '/Users/a/src/b.ts' }) }],
    } as RichTurn])
    await nextTick()
    w.find('[data-testid="rich-tool-call"] .rich-path').element.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }))
    await nextTick()
    expect(openPath).toHaveBeenCalledWith('/Users/a/src/b.ts')
    expect(w.find('[data-testid="rich-tool-input"]').exists()).toBe(false)
  })

  it('says when a reply was cut', () => {
    const w = view([{ id: 1, prompt: '', reply: 'long', truncated: true }, { id: 2, prompt: '', reply: 'short' }])
    expect(w.findAll('[data-testid="rich-truncated"]')).toHaveLength(1)
  })

  it('copies a code block\'s raw text', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } })
    const w = view([{ id: 1, prompt: '', reply: '```sh\necho "a < b"\n```' }])
    await w.find('button.rich-copy').trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith('echo "a < b"')
    expect(w.find('button.rich-copy').text()).toBe('Copied')
  })

  it('opens the terminal\'s own menu on right-click, with the selected text', async () => {
    const contextMenu = vi.fn()
    const focusTerminal = vi.fn()
    wrapper = mount(RichOutputView, {
      props: { turns: [{ id: 1, prompt: 'q', reply: 'line one\n\nline two' }] },
      global: { plugins: [i18n], provide: { [paneInputKey as symbol]: { contextMenu, focusTerminal, agentKey: ref('claude'), displayStatus: ref('running'), readVisibleScreen: () => '', readScreenTail: () => '', draftText: () => '', readStyledScreen: () => [], onScreenChange: () => () => {}, cursorKeysApplication: () => false } } },
      attachTo: document.body,
    })
    const reply = wrapper.find('[data-testid="rich-reply"]').element
    const range = document.createRange()
    range.selectNodeContents(reply)
    window.getSelection()!.removeAllRanges()
    window.getSelection()!.addRange(range)
    await wrapper.find('[data-testid="rich-output"]').trigger('contextmenu')
    expect(focusTerminal).toHaveBeenCalled()
    // Copy carries what the copy event would: the whole reply, as written.
    expect(contextMenu).toHaveBeenCalledWith('line one\n\nline two')
  })

  it('opens at the anchored turn, holds it while history lands, and reports the top turn', async () => {
    const offset = vi.spyOn(HTMLElement.prototype, 'offsetTop', 'get').mockImplementation(function (this: HTMLElement) {
      return Number(this.dataset.turnId ?? 0) * 100
    })
    const height = vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(100)
    try {
      const turns = (n: number) => Array.from({ length: n }, (_, i) => ({ id: i + 1, prompt: `p${i}`, reply: `r${i}` }))
      wrapper = mount(RichOutputView, { props: { turns: turns(5), anchorTurnId: 3 }, global: { plugins: [i18n] }, attachTo: document.body })
      await nextTick()
      await nextTick()
      const el = wrapper.find('[data-testid="rich-output"]').element as HTMLElement
      expect(el.scrollTop).toBe(300)
      await wrapper.setProps({ turns: turns(6) })
      await nextTick()
      expect(el.scrollTop).toBe(300)
      expect((wrapper.vm as unknown as { topTurnId(): number | null }).topTurnId()).toBe(3)
    } finally {
      offset.mockRestore()
      height.mockRestore()
    }
  })

  describe('a panel the CLI opened under a long conversation', () => {
    const PANEL = ['Settings', '', '❯ Theme            Light', '  Output style     default', '', '↑/↓ to select · Esc to close'].join('\n')
    const REST = ['⏺ Done.', '─'.repeat(30), '> ', '─'.repeat(30)].join('\n')
    const turns = ref([{ id: 1, prompt: 'q', reply: 'r' }])

    /** The view, 200px tall and at its bottom; `grown` is the height with the card in it. */
    async function open(options: { scrolledTo?: number; written?: string; grown: number; cardTop: number }) {
      const state = { screen: REST, listeners: [] as Array<() => void> }
      const bridge = {
        paneId: 'p1', agentKey: ref('claude'), displayStatus: ref('idle'), readVisibleScreen: () => state.screen, readScreenTail: () => state.screen,
        draftText: () => '', readStyledScreen: () => state.screen.split('\n').map((t) => ({ sig: t, runs: t ? [{ text: t, style: '' }] : [] })),
        onScreenChange: (l: () => void) => { state.listeners.push(l); return () => {} }, cursorKeysApplication: () => false,
      }
      const hasCard = () => !!document.querySelector('[data-testid="rich-screen-card"]')
      vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(200)
      vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockImplementation(() => (hasCard() ? options.grown : 1000))
      vi.spyOn(HTMLElement.prototype, 'offsetTop', 'get').mockReturnValue(options.cardTop)
      turns.value = [{ id: 1, prompt: 'q', reply: 'r' }]
      wrapper = mount({ components: { RichOutputView }, setup: () => ({ turns }), template: '<div><RichOutputView :turns="turns" /></div>' },
        { global: { plugins: [i18n], provide: { [paneInputKey as symbol]: bridge } }, attachTo: document.body })
      await flushPromises()
      const el = wrapper.find('[data-testid="rich-output"]').element as HTMLElement
      el.scrollTop = options.scrolledTo ?? 800
      el.dispatchEvent(new Event('scroll'))
      if (options.written) await wrapper.find('[data-testid="rich-composer-input"]').setValue(options.written)
      ;(wrapper.find('[data-testid="rich-composer-input"]').element as HTMLElement).focus()
      const paint = async (screen: string) => {
        state.screen = screen
        state.listeners.forEach((l) => l())
        await new Promise((r) => setTimeout(r, 60))
        await flushPromises()
      }
      await paint(PANEL)
      return { el, paint, card: document.querySelector('[data-testid="rich-screen-card"]') as HTMLElement }
    }
    afterEach(() => vi.restoreAllMocks())

    it('is scrolled to when its card takes the keyboard', async () => {
      const { el, card } = await open({ grown: 1150, cardTop: 1000 })
      expect(document.activeElement).toBe(card)
      expect(el.scrollTop).toBe(950)
    })

    it('shows from its top when it is taller than the view', async () => {
      const { el } = await open({ grown: 1500, cardTop: 1000 })
      expect(el.scrollTop).toBe(992)
    })

    it('leaves someone reading further up where they are', async () => {
      const { el, card } = await open({ scrolledTo: 300, grown: 1150, cardTop: 1000 })
      expect(document.activeElement).toBe(card)
      expect(el.scrollTop).toBe(300)
    })

    it('scrolls once: a repaint of the panel does not', async () => {
      const { el, paint } = await open({ grown: 1150, cardTop: 1000 })
      el.scrollTop = 700
      await paint(PANEL.replace('Light', 'Dark'))
      expect(el.scrollTop).toBe(700)
    })

    // A card taller than the view is shown from its top, which is away from the
    // bottom: the next reply must still be followed once the card is gone.
    async function tallCardThenGone(options: { clampFiresScroll: boolean }) {
      const { el, paint } = await open({ grown: 1500, cardTop: 1000 })
      el.dispatchEvent(new Event('scroll')) // a browser reports the scroll to the card
      await paint(REST) // the panel closes: the view is 1000 tall again
      el.scrollTop = Math.min(el.scrollTop, el.scrollHeight - el.clientHeight)
      if (options.clampFiresScroll) el.dispatchEvent(new Event('scroll'))
      turns.value = [...turns.value, { id: 2, prompt: 'q2', reply: 'a new reply' }]
      await flushPromises()
      return el
    }

    it('follows the next reply after a tall card is gone (the view reports the shorter page)', async () => {
      const el = await tallCardThenGone({ clampFiresScroll: true })
      expect(el.scrollTop).toBe(1000)
    })

    it('follows the next reply after a tall card is gone, even with no scroll event when it went', async () => {
      const el = await tallCardThenGone({ clampFiresScroll: false })
      expect(el.scrollTop).toBe(1000)
    })

    it('leaves someone who read further up where they are when the next reply comes', async () => {
      const { el, paint } = await open({ scrolledTo: 300, grown: 1500, cardTop: 1000 })
      await paint(REST)
      turns.value = [...turns.value, { id: 2, prompt: 'q2', reply: 'a new reply' }]
      await flushPromises()
      expect(el.scrollTop).toBe(300)
    })

    // The panel closes and the next reply lands together: the card is still
    // there when the reply is first seen.
    it('follows a reply that lands as the tall card goes', async () => {
      const { el, paint } = await open({ grown: 1500, cardTop: 1000 })
      el.dispatchEvent(new Event('scroll'))
      turns.value = [...turns.value, { id: 2, prompt: 'q2', reply: 'a new reply' }]
      await paint(REST)
      el.scrollTop = Math.min(el.scrollTop, el.scrollHeight - el.clientHeight)
      await flushPromises()
      expect(el.scrollTop).toBe(800)
      turns.value = [...turns.value, { id: 3, prompt: 'q3', reply: 'and the next' }]
      await flushPromises()
      expect(el.scrollTop).toBe(1000)
    })

    it('follows a long reply that lands as the tall card goes', async () => {
      const { el, paint } = await open({ grown: 1500, cardTop: 1000 })
      el.dispatchEvent(new Event('scroll'))
      // The reply is 500 tall: with the card gone the page is 1500, not short
      // enough to bring the view back to its bottom by itself.
      const hasCard = () => !!document.querySelector('[data-testid="rich-screen-card"]')
      vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockImplementation(() =>
        1000 + (turns.value.length > 1 ? 500 : 0) + (hasCard() ? 500 : 0))
      turns.value = [...turns.value, { id: 2, prompt: 'q2', reply: 'a long new reply' }]
      await paint(REST)
      el.scrollTop = Math.min(el.scrollTop, el.scrollHeight - el.clientHeight)
      await flushPromises()
      expect(el.scrollHeight - el.scrollTop - el.clientHeight).toBeLessThan(24)
    })

    it('leaves someone who scrolled up while the card was open where they are once it goes', async () => {
      const { el, paint } = await open({ grown: 1500, cardTop: 1000 })
      el.scrollTop = 300
      el.dispatchEvent(new Event('scroll'))
      await paint(REST)
      turns.value = [...turns.value, { id: 2, prompt: 'q2', reply: 'a new reply' }]
      await flushPromises()
      expect(el.scrollTop).toBe(300)
    })

    it('leaves someone who just scrolled up where they are when the card goes before the scroll is reported', async () => {
      const { el, paint } = await open({ grown: 1500, cardTop: 1000 })
      el.scrollTop = 300 // the scroll event has not come yet
      await paint(REST)
      await flushPromises()
      expect(el.scrollTop).toBe(300)
    })

    // The layout moves the bottom away with no scroll event (a taller input box,
    // a prompt card, a reply read in full): the view still follows.
    it('follows the next reply after the view got shorter at the bottom', async () => {
      const { el } = await open({ grown: 1150, cardTop: 1000 })
      vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(120)
      turns.value = [...turns.value, { id: 2, prompt: 'q2', reply: 'a new reply' }]
      await flushPromises()
      expect(el.scrollTop).toBe(1150)
    })

    it('follows the next reply after what is shown grew at the bottom', async () => {
      const { el } = await open({ grown: 1150, cardTop: 1000 })
      vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockReturnValue(1400)
      turns.value = [...turns.value, { id: 2, prompt: 'q2', reply: 'a new reply' }]
      await flushPromises()
      expect(el.scrollTop).toBe(1400)
    })

    it('stays put when the card does not take the keyboard from a draft', async () => {
      const { el, card } = await open({ written: 'a draft', grown: 1150, cardTop: 1000 })
      expect(document.activeElement).not.toBe(card)
      expect(el.scrollTop).toBe(800)
    })
  })

  // happy-dom lays nothing out: the rules are read, the heights are checked in the real window.
  it('gives a prompt and the whole input box room in a short pane', () => {
    const src = readFileSync(resolve(process.cwd(), 'src/renderer/src/components/RichOutputView.vue'), 'utf8')
    expect(src).toMatch(/\.rich-dock \{[^}]*display: flex;\s*flex-direction: column;\s*max-height: 60%;/)
    expect(src).toContain('.rich-dock:has(> .rich-prompt-card) { max-height: max(60%, min(100% - 16px, 360px)); }')
    expect(src).toContain('.rich-dock > .rich-composer { flex: none; }')
  })

  it('keeps a code block\'s Copy label out of a selection', () => {
    const src = readFileSync(resolve(process.cwd(), 'src/renderer/src/components/RichOutputView.vue'), 'utf8')
    expect(src).toMatch(/\.rich-code-bar\) \{[^}]*user-select: none/)
  })

  it('copies a list with its markers and numbers, as the terminal has it', async () => {
    const md = '- alpha\n- beta\n\n1. one\n2. two'
    wrapper = mount(RichOutputView, { props: { turns: [{ id: 7, prompt: 'q', reply: md }] }, global: { plugins: [i18n] }, attachTo: document.body })
    const reply = wrapper.find('[data-testid="rich-reply"]').element
    const sel = window.getSelection()!
    const range = document.createRange()
    range.selectNodeContents(reply.querySelector('ol')!)
    sel.removeAllRanges()
    sel.addRange(range)
    const data = new Map<string, string>()
    // A new event per copy, as the browser sends: Vue stamps an event on its
    // first dispatch and drops it on a second one when that stamp is not
    // later than the listener's attach time (same millisecond as the mount).
    const copy = (): ClipboardEvent => {
      const ev = new Event('copy', { bubbles: true, cancelable: true }) as ClipboardEvent
      Object.defineProperty(ev, 'clipboardData', { value: { setData: (k: string, v: string) => data.set(k, v) } })
      reply.dispatchEvent(ev)
      return ev
    }
    expect(copy().defaultPrevented).toBe(true)
    expect(data.get('text/plain')).toBe('1. one\n2. two')
    // The whole reply: its original Markdown.
    range.selectNodeContents(reply)
    sel.removeAllRanges()
    sel.addRange(range)
    expect(copy().defaultPrevented).toBe(true)
    expect(data.get('text/plain')).toBe(md)
  })
})
