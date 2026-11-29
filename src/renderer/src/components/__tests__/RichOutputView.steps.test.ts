// @vitest-environment happy-dom
// A turn's steps in the Formatted view: mid-turn words, tool cards with their
// output folded, errors marked, images, the full prompt, dropped steps, and
// steps growing live on the running turn.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { nextTick } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'

// happy-dom's DOM breaks DOMPurify, so the view is tested on markdownToHtml.
vi.mock('../../lib/richTurns', async (importOriginal) => {
  const mod = await importOriginal<typeof import('../../lib/richTurns')>()
  return { ...mod, renderMarkdown: mod.markdownToHtml }
})

import RichOutputView from '../RichOutputView.vue'
import { STEPS_WINDOW } from '../../lib/richSteps'
import type { RichStep, RichTurn } from '../../lib/richTurns'

let wrapper: VueWrapper | undefined
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
})

function view(turns: RichTurn[]): VueWrapper {
  wrapper = mount(RichOutputView, { props: { turns }, global: { plugins: [i18n] }, attachTo: document.body })
  return wrapper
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
  it('renders mid-turn words as markdown, then tool cards, before the reply', () => {
    const w = view([toolTurn()])
    expect(w.find('[data-testid="rich-step-text"] strong').text()).toBe('look')
    const calls = w.findAll('[data-testid="rich-tool-call"]')
    expect(calls.map((c) => c.find('.rich-tool-name').text())).toEqual(['Bash', 'Read'])
    expect(calls[0].find('.rich-tool-summary').text()).toBe('ls -la')
    const html = w.html()
    expect(html.indexOf('rich-steps')).toBeLessThan(html.indexOf('data-testid="rich-reply"'))
  })

  it('folds input and output until clicked, and marks an error', async () => {
    const w = view([toolTurn()])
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

  it('clips long output behind "show all"', async () => {
    const output = Array.from({ length: 200 }, (_, i) => `row ${i}`).join('\n')
    const w = view([{ id: 1, prompt: 'p', reply: 'r', steps: [
      { kind: 'tool_call', id: 'a', name: 'Bash', input: '{}' },
      { kind: 'tool_result', id: 'a', output, truncated: true },
    ] }])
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
    expect(w.findAll('[data-testid="rich-step-text"]')).toHaveLength(STEPS_WINDOW)
    const more = w.find('[data-testid="rich-steps-earlier"]')
    expect(more.text()).toContain('25')
    await more.trigger('click')
    expect(w.findAll('[data-testid="rich-step-text"]')).toHaveLength(STEPS_WINDOW + 25)
  })
})
