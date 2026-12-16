// @vitest-environment happy-dom
// A turn's steps in the Formatted view: mid-turn words, tool cards with their
// output folded, errors marked, images, the full prompt, dropped steps, and
// steps growing live on the running turn.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { nextTick, ref } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'

// happy-dom's DOM breaks DOMPurify, so the view is tested on markdownToHtml.
vi.mock('../../lib/richTurns', async (importOriginal) => {
  const mod = await importOriginal<typeof import('../../lib/richTurns')>()
  return { ...mod, renderMarkdown: mod.markdownToHtml }
})

import RichOutputView from '../RichOutputView.vue'
import { STEPS_WINDOW } from '../../lib/richSteps'
import type { RichStep, RichTurn } from '../../lib/richTurns'
import { createRichTurns, richTurnsKey } from '../../composables/useRichTurns'
import { paneInputKey } from '../../composables/usePaneInputBridge'

let wrapper: VueWrapper | undefined
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
})

function view(turns: RichTurn[]): VueWrapper {
  wrapper = mount(RichOutputView, { props: { turns }, global: { plugins: [i18n] }, attachTo: document.body })
  return wrapper
}

/** A finished turn's steps fold into one line: open them. */
async function expand(w: VueWrapper, at = 0): Promise<void> {
  await w.findAll('[data-testid="rich-steps-summary"]')[at].trigger('click')
}

const toolTurn = (extra: Partial<RichTurn> = {}): RichTurn => ({
  id: 1,
  prompt: 'fix it',
  reply: 'Done.',
  steps: [
    { kind: 'text', text: 'Let me **look**.' },
    { kind: 'tool_call', id: 'a', name: 'Bash', input: '{\n  "command": "ls -la"\n}' },
    { kind: 'tool_result', id: 'a', output: 'total 0\nfile.txt' },
    { kind: 'tool_call', id: 'b', name: 'Read', input: '{"file_path":"/nope"}' },
    { kind: 'tool_result', id: 'b', output: 'File does not exist.', is_error: true },
  ],
  ...extra,
})

describe('RichOutputView steps', () => {
  it('renders mid-turn words as markdown, then tool cards, before the reply', async () => {
    const w = view([toolTurn()])
    await expand(w)
    expect(w.find('[data-testid="rich-step-text"] strong').text()).toBe('look')
    const calls = w.findAll('[data-testid="rich-tool-call"]')
    expect(calls.map((c) => c.find('.rich-tool-name').text())).toEqual(['Bash', 'Read'])
    expect(calls[0].find('.rich-tool-summary').text()).toBe('ls -la')
    const html = w.html()
    expect(html.indexOf('rich-steps')).toBeLessThan(html.indexOf('data-testid="rich-reply"'))
  })

  it('folds input and output until clicked, and marks an error', async () => {
    const w = view([toolTurn()])
    await expand(w)
    expect(w.find('[data-testid="rich-tool-input"]').exists()).toBe(false)
    expect(w.find('[data-testid="rich-tool-output"]').exists()).toBe(false)
    await w.findAll('[data-testid="rich-tool-call"]')[0].trigger('click')
    expect(w.find('[data-testid="rich-tool-input"] pre').text()).toContain('"command": "ls -la"')
    const results = w.findAll('[data-testid="rich-tool-result"]')
    expect(results[0].text()).toContain('total 0')
    await results[0].trigger('click')
    expect(w.find('[data-testid="rich-tool-output"] pre').text()).toBe('total 0\nfile.txt')
    const cards = w.findAll('[data-testid="rich-tool"]')
    expect(cards[1].classes()).toContain('is-error')
    expect(results[1].text()).toContain('Error')
  })

  it('says a result has no output, with nothing to open', async () => {
    const w = view([{ id: 1, prompt: 'p', reply: 'r', steps: [
      { kind: 'tool_call', id: 'a', name: 'manage_task', input: '{}' },
      { kind: 'tool_result', id: 'a', output: '' },
    ] }])
    await expand(w)
    const result = w.find('[data-testid="rich-tool-result"]')
    expect(result.element.tagName).toBe('DIV')
    expect(result.text()).toContain('No output')
    await result.trigger('click')
    expect(w.find('[data-testid="rich-tool-output"]').exists()).toBe(false)
  })

  it('clips long output behind "show all"', async () => {
    const output = Array.from({ length: 200 }, (_, i) => `row ${i}`).join('\n')
    const w = view([{ id: 1, prompt: 'p', reply: 'r', steps: [
      { kind: 'tool_call', id: 'a', name: 'Bash', input: '{}' },
      { kind: 'tool_result', id: 'a', output, truncated: true },
    ] }])
    await expand(w)
    await w.find('[data-testid="rich-tool-result"]').trigger('click')
    expect(w.find('[data-testid="rich-tool-output"] pre').text()).not.toContain('row 199')
    expect(w.find('[data-testid="rich-tool-output"] .rich-step-cut').exists()).toBe(false)
    await w.find('[data-testid="rich-tool-output-all"]').trigger('click')
    expect(w.find('[data-testid="rich-tool-output"] pre').text()).toContain('row 199')
    expect(w.find('[data-testid="rich-tool-output"] .rich-step-cut').exists()).toBe(true)
  })

  it('shows the full prompt, image placeholders and dropped steps', () => {
    const w = view([{
      id: 1, prompt: 'short…', promptFull: 'the whole long prompt', reply: '', stepsDropped: 4,
      steps: [{ kind: 'image', label: '[Image #1]' }],
    }])
    expect(w.find('.rich-prompt-text').text()).toBe('the whole long prompt')
    expect(w.find('[data-testid="rich-step-image"]').text()).toContain('[Image #1]')
    expect(w.find('[data-testid="rich-steps-dropped"]').text()).toContain('Earlier steps')
  })

  it('shows an attached image as a thumbnail read through the store, the label when it cannot be read', async () => {
    const send = vi.fn(async (_type: string, payload: Record<string, unknown>) =>
      payload.path === '/tmp/a.png'
        ? { ok: true, payload: { ok: true, data_url: 'data:image/png;base64,iVBO' } }
        : { ok: true, payload: { ok: false, error: 'file-missing' } })
    const store = createRichTurns({ on: (() => {}) as never, send: send as never }, { accepts: () => true })
    wrapper = mount(RichOutputView, {
      props: { turns: [{ id: 1, prompt: 'look', reply: '', steps: [
        { kind: 'image', label: '[Image #1]', path: '/tmp/a.png' },
        { kind: 'image', label: '[Image #2]', path: '/tmp/gone.png' },
        { kind: 'image', label: '[Image #3]' },
      ] }] },
      global: { plugins: [i18n], provide: { [richTurnsKey as symbol]: store } },
      attachTo: document.body,
    })
    await flushPromises()
    const images = wrapper.findAll('[data-testid="rich-step-image"]')
    expect(images.map((i) => i.find('[data-testid="rich-step-thumb"]').exists())).toEqual([true, false, false])
    expect(images[0].find('img').attributes('src')).toBe('data:image/png;base64,iVBO')
    expect(images.map((i) => i.text())).toEqual(expect.arrayContaining([expect.stringContaining('[Image #2]')]))
    expect(send).toHaveBeenCalledTimes(2)
  })

  it('shows a step\'s screenshot as a thumbnail that opens the turn\'s screens in the preview panel', async () => {
    const { usePreview } = await import('../../preview/usePreview')
    const send = vi.fn(async (_type: string, payload: Record<string, unknown>) =>
      ({ ok: true, payload: { ok: true, data_url: `data:image/png;base64,${String(payload.path).slice(-5)}` } }))
    const store = createRichTurns({ on: (() => {}) as never, send: send as never }, { accepts: () => true })
    wrapper = mount(RichOutputView, {
      props: { turns: [{ id: 1, prompt: 'look', reply: 'ok', steps: [
        { kind: 'tool_call', id: 'a', name: 'browser_open', input: '{"url":"http://localhost/checkout"}' },
        { kind: 'tool_result', id: 'a', output: 'opened' },
        { kind: 'tool_call', id: 'b', name: 'browser_screenshot', input: '{}' },
        { kind: 'tool_result', id: 'b', output: '[Image]', image: '/c/1.png' },
        { kind: 'tool_call', id: 'c', name: 'Bash', input: '{"command":"ego-browser shot"}', image: '/c/2.png' },
        { kind: 'tool_result', id: 'c', output: 'ok' },
      ] } as RichTurn] },
      global: { plugins: [i18n], provide: { [richTurnsKey as symbol]: store } },
      attachTo: document.body,
    })
    await flushPromises()
    await wrapper.find('[data-testid="rich-steps-summary"]').trigger('click')
    await flushPromises()
    // The last browser step is a card with a large picture; earlier ones keep the thumbnail.
    const thumbs = wrapper.findAll('[data-testid="rich-tool-thumb"]')
    expect(thumbs).toHaveLength(1)
    expect(thumbs[0].attributes('src')).toBe('data:image/png;base64,1.png')
    const card = wrapper.find('[data-testid="rich-browser-card"]')
    expect(card.find('img').attributes('src')).toBe('data:image/png;base64,2.png')
    await card.find('[data-testid="rich-browser-card-open"]').trigger('click')
    const shown = usePreview().current.value
    expect(shown?.kind).toBe('image')
    if (shown?.kind !== 'image') return
    expect(shown.index).toBe(1)
    expect(shown.items.map((i) => i.caption)).toEqual(['browser_screenshot · {}', 'Bash · ego-browser shot'])
    // The click opens the preview, not the call's input.
    expect(wrapper.findAll('[data-testid="rich-tool-input"]')).toHaveLength(0)
    usePreview().reset()
  })

  it('shows what the pane\'s browser shows now on the latest browser step with no screenshot, only while it is on screen', async () => {
    vi.useFakeTimers()
    let seen: (entries: Array<{ isIntersecting: boolean }>) => void = () => {}
    vi.stubGlobal('IntersectionObserver', class {
      constructor(cb: typeof seen) { seen = cb }
      observe(): void {}
      disconnect(): void {}
    })
    const paneBrowserShot = vi.fn(async () => ({ dataUrl: 'data:image/jpeg;base64,live' }))
    const before = window.agentTeam
    ;(window as unknown as { agentTeam: unknown }).agentTeam = { ...before, paneBrowserShot }
    let onScreen = true
    const bridge = {
      paneId: 'p1', agentKey: ref('claude'), displayStatus: ref('running'),
      readVisibleScreen: () => '', readScreenTail: () => '', readStyledScreen: () => [],
      onScreenChange: () => () => {}, cursorKeysApplication: () => false, fontSize: ref(13), draftText: () => '',
      onScreen: () => onScreen,
    }
    try {
      wrapper = mount(RichOutputView, {
        props: { turns: [{ id: 1, prompt: 'go', reply: '', steps: [
          { kind: 'tool_call', id: 'a', name: 'mcp__navide__browser_act', input: '{"action":"type"}' },
        ] }] },
        global: { plugins: [i18n], provide: { [paneInputKey as symbol]: bridge } },
        attachTo: document.body,
      })
      await flushPromises()
      expect(paneBrowserShot).not.toHaveBeenCalled()
      seen([{ isIntersecting: true }])
      await flushPromises()
      expect(paneBrowserShot).toHaveBeenCalledWith('p1')
      expect(wrapper.find('[data-testid="rich-browser-card"] img').attributes('src')).toBe('data:image/jpeg;base64,live')
      await vi.advanceTimersByTimeAsync(2000)
      expect(paneBrowserShot).toHaveBeenCalledTimes(2)
      // Paged out or scrolled away: no more captures.
      onScreen = false
      await vi.advanceTimersByTimeAsync(2000)
      expect(paneBrowserShot).toHaveBeenCalledTimes(2)
      onScreen = true
      seen([{ isIntersecting: false }])
      await vi.advanceTimersByTimeAsync(6000)
      expect(paneBrowserShot).toHaveBeenCalledTimes(2)
    } finally {
      ;(window as unknown as { agentTeam: unknown }).agentTeam = before
      vi.unstubAllGlobals()
      vi.useRealTimers()
    }
  })

  it('opens a browser step in the browser panel, kept in step with the turn, with stop for the pane', async () => {
    const { usePreview } = await import('../../preview/usePreview')
    const send = vi.fn(async (_type: string, payload: Record<string, unknown>) =>
      ({ ok: true, payload: { ok: true, data_url: `data:image/png;base64,${String(payload.path).slice(-5)}` } }))
    const store = createRichTurns({ on: (() => {}) as never, send: send as never }, { accepts: () => true })
    const stop = vi.fn()
    const bridge = {
      paneId: 'p1', agentKey: ref('claude'), displayStatus: ref('running'),
      readVisibleScreen: () => '', readScreenTail: () => '', readStyledScreen: () => [],
      onScreenChange: () => () => {}, cursorKeysApplication: () => false, fontSize: ref(13), draftText: () => '',
      stop,
    }
    const turn = (reply: string) => ({ id: 1, prompt: 'look', reply, steps: [
      { kind: 'tool_call', id: 'b', name: 'mcp__navide__browser_screenshot', input: '{}' },
      { kind: 'tool_result', id: 'b', output: '[Image]', image: '/c/1.png' },
    ] }) as RichTurn
    wrapper = mount(RichOutputView, {
      props: { turns: [turn('')] },
      global: { plugins: [i18n], provide: { [richTurnsKey as symbol]: store, [paneInputKey as symbol]: bridge } },
      attachTo: document.body,
    })
    await flushPromises()
    await wrapper.find('[data-testid="rich-browser-card-open"]').trigger('click')
    const shown = usePreview().current.value
    expect(shown?.kind).toBe('browser')
    if (shown?.kind !== 'browser') return
    expect(shown).toMatchObject({ paneId: 'p1', index: 0, live: true })
    shown.stop?.()
    expect(stop).toHaveBeenCalled()
    await wrapper.setProps({ turns: [turn('done')] })
    await flushPromises()
    expect(usePreview().current.value).toMatchObject({ kind: 'browser', live: false })
    usePreview().reset()
  })

  it('shows a running command\'s latest output from the screen under its step, and nothing it cannot tell apart', async () => {
    let screen = ['⏺ Bash(pnpm test)', '  ⎿  ✓ a.test.ts', '     ✓ b.test.ts', '', '✻ Testing… (3s · esc to interrupt)'].join('\n')
    const listeners: Array<() => void> = []
    const bridge = {
      paneId: 'p1', agentKey: ref('claude'), displayStatus: ref('running'),
      readVisibleScreen: () => screen, readScreenTail: () => screen, readStyledScreen: () => [],
      onScreenChange: (l: () => void) => { listeners.push(l); return () => listeners.splice(listeners.indexOf(l), 1) },
      cursorKeysApplication: () => false, fontSize: ref(13), draftText: () => '',
    }
    wrapper = mount(RichOutputView, {
      props: { turns: [{ id: 1, prompt: 'go', reply: '', steps: [{ kind: 'tool_call', id: 'a', name: 'Bash', input: '{"command":"pnpm test"}' }] }] },
      global: { plugins: [i18n], provide: { [paneInputKey as symbol]: bridge } },
      attachTo: document.body,
    })
    await nextTick()
    expect(wrapper.find('[data-testid="rich-tool-live"]').text()).toContain('✓ b.test.ts')
    screen = '✻ Thinking… (4s · esc to interrupt)'
    listeners.forEach((l) => l())
    await new Promise((r) => requestAnimationFrame(() => r(null)))
    await nextTick()
    expect(wrapper.find('[data-testid="rich-tool-live"]').exists()).toBe(false)
  })

  it('lets a running command be taken over: its rows as a card with the keyboard, keys and hint keys to the CLI, given back on a click elsewhere', async () => {
    const lines = ['older output', '⏺ Bash(pnpm test)', '  ⎿  ✓ a.test.ts', '', '✻ Testing… (3s · esc to interrupt)', '  ⎿  ctrl+b to run in background']
    const styled = lines.map((text) => ({ runs: [{ text, style: '' }] }))
    const typeKeys = vi.fn()
    const bridge = {
      paneId: 'p1', agentKey: ref('claude'), displayStatus: ref('running'),
      readVisibleScreen: () => lines.join('\n'), readScreenTail: () => lines.join('\n'), readStyledScreen: () => styled,
      onScreenChange: () => () => {}, cursorKeysApplication: () => false, fontSize: ref(13), draftText: () => '',
      typeKeys, typeNewline: vi.fn(), insertText: vi.fn(),
    }
    wrapper = mount(RichOutputView, {
      props: { turns: [{ id: 1, prompt: 'go', reply: '', steps: [{ kind: 'tool_call', id: 'a', name: 'Bash', input: '{"command":"pnpm test"}' }] }] },
      global: { plugins: [i18n], provide: { [paneInputKey as symbol]: bridge } },
      attachTo: document.body,
    })
    await nextTick()
    const take = wrapper.find('[data-testid="rich-tool-take"]')
    expect(take.text()).toBe(i18n.global.t('pane.rich.steps.take-over'))
    await take.trigger('click')
    await nextTick()
    await nextTick()
    const card = wrapper.find('[data-testid="rich-screen-card"]')
    expect(card.exists()).toBe(true)
    expect(wrapper.find('[data-testid="rich-tool-live"]').exists()).toBe(false)
    expect(document.activeElement).toBe(card.element)
    // Only the command's rows, from the row that shows it.
    expect(card.findAll('[data-testid="rich-screen-row"]')[0].text()).toContain('Bash(pnpm test)')
    expect(card.text()).not.toContain('older output')
    expect(wrapper.find('[data-testid="rich-tool-take"]').text()).toBe(i18n.global.t('pane.rich.steps.give-back'))
    await card.trigger('keydown', { key: 'y' })
    expect(typeKeys).toHaveBeenLastCalledWith('y')
    await wrapper.find('[data-testid="rich-take-key-esc"]').trigger('click')
    expect(typeKeys).toHaveBeenLastCalledWith('\x1b')
    await wrapper.find('[data-testid="rich-take-key-ctrl-b"]').trigger('click')
    expect(typeKeys).toHaveBeenLastCalledWith('\x02')
    await wrapper.find('[data-testid="rich-take-key-ctrl-c"]').trigger('click')
    expect(typeKeys).toHaveBeenLastCalledWith('\x03')
    // Focus leaving for something else gives it back.
    const other = document.createElement('button')
    document.body.appendChild(other)
    vi.spyOn(document, 'hasFocus').mockReturnValue(true)
    other.focus()
    await new Promise((r) => setTimeout(r, 0))
    await nextTick()
    expect(wrapper.find('[data-testid="rich-screen-card"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="rich-tool-take"]').text()).toBe(i18n.global.t('pane.rich.steps.take-over'))
    other.remove()
  })

  it('takes a running command over on a click in its output, showing what is typed with the cursor', async () => {
    const rule = '─'.repeat(30)
    const lines = ['⏺ Bash(pnpm test)', '  ⎿  ✓ a.test.ts', '', rule, '> y', rule]
    const styled = lines.map((text) => ({ runs: text ? [{ text, style: '' }] : [] }))
    const bridge = {
      paneId: 'p1', agentKey: ref('claude'), displayStatus: ref('running'),
      readVisibleScreen: () => lines.join('\n'), readScreenTail: () => lines.join('\n'), readStyledScreen: () => styled,
      onScreenChange: () => () => {}, cursorKeysApplication: () => false, fontSize: ref(13), draftText: () => '',
      typeKeys: vi.fn(), typeNewline: vi.fn(), insertText: vi.fn(), cursorCell: () => ({ row: 4, col: 3 }),
    }
    wrapper = mount(RichOutputView, {
      props: { turns: [{ id: 1, prompt: 'go', reply: '', steps: [{ kind: 'tool_call', id: 'a', name: 'Bash', input: '{"command":"pnpm test"}' }] }] },
      global: { plugins: [i18n], provide: { [paneInputKey as symbol]: bridge } },
      attachTo: document.body,
    })
    await nextTick()
    await wrapper.find('[data-testid="rich-tool-live"]').trigger('click')
    await nextTick()
    await nextTick()
    const card = wrapper.find('[data-testid="rich-screen-card"]')
    expect(card.exists()).toBe(true)
    const rows = card.findAll('[data-testid="rich-screen-row"]')
    expect(rows[rows.length - 1].text()).toBe('> y')
    expect(card.find('[data-testid="rich-screen-cursor"]').exists()).toBe(true)
  })

  it('offers no take over once the command is done', async () => {
    const w = view([{ id: 1, prompt: 'go', reply: 'ok', steps: [
      { kind: 'tool_call', id: 'a', name: 'Bash', input: '{"command":"pnpm test"}' },
      { kind: 'tool_result', id: 'a', output: 'passed' },
    ] }])
    expect(w.find('[data-testid="rich-tool-take"]').exists()).toBe(false)
  })

  it('shows what the agent was thinking as one line, the whole on a click, and says when the log keeps it encrypted', async () => {
    const w = view([{ id: 1, prompt: 'go', reply: '', steps: [
      { kind: 'thinking', text: '**Reading the cart**\n\nThen the tests.' },
      { kind: 'thinking', text: '', redacted: true },
      { kind: 'text', text: 'Checking.' },
    ] } as RichTurn])
    const rows = w.findAll('[data-testid="rich-step-thinking"]')
    expect(rows).toHaveLength(2)
    expect(rows[0].text()).toContain('Reading the cart')
    expect(rows[0].text()).not.toContain('Then the tests.')
    await rows[0].find('[data-testid="rich-step-thinking-toggle"]').trigger('click')
    expect(w.findAll('[data-testid="rich-step-thinking"]')[0].find('strong').text()).toBe('Reading the cart')
    expect(w.findAll('[data-testid="rich-step-thinking"]')[0].text()).toContain('Then the tests.')
    expect(rows[1].find('[data-testid="rich-step-thinking-toggle"]').exists()).toBe(false)
    expect(rows[1].text()).toContain(i18n.global.t('pane.rich.steps.thinking-redacted'))
  })

  it('reads a cut output whole on request and shows it all', async () => {
    const whole = 'x'.repeat(120_000)
    const send = vi.fn().mockResolvedValue({ ok: true, payload: { ok: true, reply: whole, offset: 0, total: whole.length } })
    const store = createRichTurns({ on: (() => {}) as never, send: send as never }, { accepts: () => true })
    const bridge = { paneId: 'p1', agentKey: ref('claude'), displayStatus: ref('idle'), readVisibleScreen: () => '', readScreenTail: () => '',
      readStyledScreen: () => [], onScreenChange: () => () => {}, cursorKeysApplication: () => false, fontSize: ref(13), draftText: () => '' }
    const turn = { id: 1, seq: 4, prompt: 'go', reply: 'done', steps: [
      { kind: 'tool_call', id: 'a', name: 'Bash', input: '{"command":"make"}' },
      { kind: 'tool_result', id: 'a', output: 'short', truncated: true },
    ] } as RichTurn
    wrapper = mount(RichOutputView, {
      props: { turns: [turn] },
      global: { plugins: [i18n], provide: { [richTurnsKey as symbol]: store, [paneInputKey as symbol]: bridge } },
      attachTo: document.body,
    })
    await expand(wrapper)
    await wrapper.find('[data-testid="rich-tool-result"]').trigger('click')
    await wrapper.find('[data-testid="rich-tool-output-whole"]').trigger('click')
    await flushPromises()
    expect(send.mock.calls[0][1]).toMatchObject({ full: true, index: 4, tool_id: 'a' })
    expect(wrapper.find('[data-testid="rich-tool-output-full"]').text().length).toBe(whole.length)
    // In pieces, each laid out only when in view.
    expect(wrapper.findAll('.rich-tool-piece').length).toBe(3)
  })

  it('grows steps live on the running turn and marks a call with no output yet', async () => {
    const w = view([{ id: 1, prompt: 'go', reply: '', steps: [{ kind: 'tool_call', id: 'a', name: 'Bash', input: '{}' }] }])
    expect(w.find('[data-testid="rich-tool-running"]').exists()).toBe(true)
    await w.setProps({ turns: [{ id: 1, prompt: 'go', reply: '', steps: [
      { kind: 'tool_call', id: 'a', name: 'Bash', input: '{}' },
      { kind: 'tool_result', id: 'a', output: 'ok' },
      { kind: 'tool_call', id: 'b', name: 'Edit', input: '{}' },
    ] }] })
    expect(w.findAll('[data-testid="rich-tool"]')).toHaveLength(2)
    expect(w.findAll('[data-testid="rich-tool-running"]')).toHaveLength(1)
    await w.setProps({ turns: [{ id: 1, prompt: 'go', reply: 'fin', steps: [
      { kind: 'tool_call', id: 'a', name: 'Bash', input: '{}' },
      { kind: 'tool_result', id: 'a', output: 'ok' },
    ] }] })
    expect(w.find('[data-testid="rich-tool-running"]').exists()).toBe(false)
  })

  it('keeps the view at the bottom as steps come in', async () => {
    const w = view([{ id: 1, prompt: 'go', reply: '', steps: [] }])
    const el = w.find('[data-testid="rich-output"]').element as HTMLElement
    let height = 1000
    Object.defineProperty(el, 'scrollHeight', { get: () => height, configurable: true })
    height = 5000
    await w.setProps({ turns: [{ id: 1, prompt: 'go', reply: '', steps: [{ kind: 'text', text: 'more' }] }] })
    await nextTick()
    expect(el.scrollTop).toBe(5000)
  })

  it('renders only the latest steps of a long turn until asked', async () => {
    const steps: RichStep[] = Array.from({ length: STEPS_WINDOW + 25 }, (_, i) => ({ kind: 'text', text: `s${i}` }))
    const w = view([{ id: 1, prompt: 'p', reply: 'r', steps }])
    await expand(w)
    expect(w.findAll('[data-testid="rich-step-text"]')).toHaveLength(STEPS_WINDOW)
    const more = w.find('[data-testid="rich-steps-earlier"]')
    expect(more.text()).toContain('25')
    await more.trigger('click')
    expect(w.findAll('[data-testid="rich-step-text"]')).toHaveLength(STEPS_WINDOW + 25)
  })

  it("copies steps as written: a step's Markdown, a tool's input and output, no labels", async () => {
    const w = view([toolTurn()])
    await expand(w)
    await w.findAll('[data-testid="rich-tool-call"]')[0].trigger('click')
    await w.findAll('[data-testid="rich-tool-result"]')[0].trigger('click')
    const copy = (node: Node): string | undefined => {
      const sel = window.getSelection()!
      const range = document.createRange()
      range.selectNodeContents(node)
      sel.removeAllRanges()
      sel.addRange(range)
      const data = new Map<string, string>()
      const ev = new Event('copy', { bubbles: true, cancelable: true }) as ClipboardEvent
      Object.defineProperty(ev, 'clipboardData', { value: { setData: (k: string, v: string) => data.set(k, v) } })
      ;(node as HTMLElement).dispatchEvent(ev)
      return data.get('text/plain')
    }
    expect(copy(w.find('[data-testid="rich-step-text"]').element)).toBe('Let me **look**.')
    expect(copy(w.find('[data-testid="rich-tool-input"]').element)).toBe('{\n  "command": "ls -la"\n}')
    expect(copy(w.find('[data-testid="rich-tool-output"]').element)).toBe('total 0\nfile.txt')
    expect(copy(w.findAll('[data-testid="rich-tool"]')[0].element)).toBe('Bash\n{\n  "command": "ls -la"\n}\ntotal 0\nfile.txt')
    // The whole turn: the reply stays the reply, steps keep their own text.
    const all = copy(w.find('.rich-turn').element)!
    expect(all).toContain('Let me **look**.')
    expect(all).toContain('Done.')
    expect(all).not.toMatch(/Input|Output|Error/)
  })

  it("holds the anchored turn in place while the latest turn's steps grow", async () => {
    const offset = vi.spyOn(HTMLElement.prototype, 'offsetTop', 'get').mockImplementation(function (this: HTMLElement) {
      return Number(this.dataset.turnId ?? 0) * 100
    })
    try {
      const turns = (n: number): RichTurn[] => [
        { id: 1, prompt: 'a', reply: 'ra' },
        { id: 2, prompt: 'b', reply: 'rb' },
        { id: 3, prompt: 'c', reply: '', steps: Array.from({ length: n }, (_, i) => ({ kind: 'text' as const, text: `s${i}` })) },
      ]
      wrapper = mount(RichOutputView, { props: { turns: turns(1), anchorTurnId: 2 }, global: { plugins: [i18n] }, attachTo: document.body })
      await nextTick()
      await nextTick()
      const el = wrapper.find('[data-testid="rich-output"]').element as HTMLElement
      expect(el.scrollTop).toBe(200)
      await wrapper.setProps({ turns: turns(5) })
      await nextTick()
      expect(el.scrollTop).toBe(200)
    } finally {
      offset.mockRestore()
    }
  })

  it('folds a finished turn into one line that counts its steps, errors left out in the open', async () => {
    const w = view([toolTurn()])
    const summary = w.find('[data-testid="rich-steps-summary"]')
    expect(summary.find('.rich-steps-summary-text').text()).toBe('3 steps · Read 1 file · Ran 1 command')
    expect(summary.attributes('aria-expanded')).toBe('false')
    // Only the failed call is shown, its card as it was.
    const cards = w.findAll('[data-testid="rich-tool"]')
    expect(cards).toHaveLength(1)
    expect(cards[0].classes()).toContain('is-error')
    expect(w.find('[data-testid="rich-step-text"]').exists()).toBe(false)
    await summary.trigger('click')
    expect(summary.attributes('aria-expanded')).toBe('true')
    expect(w.findAll('[data-testid="rich-tool"]').map((c) => c.find('.rich-tool-name').text())).toEqual(['Bash', 'Read'])
    expect(w.find('[data-testid="rich-step-text"]').exists()).toBe(true)
    await summary.trigger('click')
    expect(w.findAll('[data-testid="rich-tool"]')).toHaveLength(1)
  })

  it('leaves out of the line what the turn did none of', () => {
    const w = view([{ id: 1, prompt: 'p', reply: 'r', steps: [
      { kind: 'tool_call', id: 'a', name: 'Edit', input: '{"file_path":"/a"}' },
      { kind: 'tool_call', id: 'b', name: 'Edit', input: '{"file_path":"/b"}' },
      { kind: 'tool_call', id: 'c', name: 'Grep', input: '{"pattern":"x"}' },
    ] }])
    expect(w.find('[data-testid="rich-steps-summary"] .rich-steps-summary-text').text()).toBe('3 steps · Changed 2 files')
  })

  it('shows the running turn step by step, and folds it once it ends', async () => {
    const steps: RichStep[] = [
      { kind: 'tool_call', id: 'a', name: 'Bash', input: '{"command":"ls"}' },
      { kind: 'tool_result', id: 'a', output: 'ok' },
    ]
    const w = view([{ id: 1, prompt: 'go', reply: '', steps }])
    expect(w.find('[data-testid="rich-steps-summary"]').exists()).toBe(false)
    expect(w.findAll('[data-testid="rich-tool"]')).toHaveLength(1)
    await w.setProps({ turns: [{ id: 1, prompt: 'go', reply: 'fin', steps }] })
    expect(w.find('[data-testid="rich-steps-summary"] .rich-steps-summary-text').text()).toBe('1 step · Ran 1 command')
    expect(w.find('[data-testid="rich-tool"]').exists()).toBe(false)
  })

  it('folds an earlier turn that never got its reply', () => {
    const w = view([
      { id: 1, prompt: 'a', reply: '', steps: [{ kind: 'text', text: 'cut off' }] },
      { id: 2, prompt: 'b', reply: '', steps: [{ kind: 'text', text: 'running' }] },
    ])
    expect(w.findAll('[data-testid="rich-steps-summary"]')).toHaveLength(1)
    expect(w.findAll('[data-testid="rich-step-text"]').map((s) => s.text())).toEqual(['running'])
  })
})
