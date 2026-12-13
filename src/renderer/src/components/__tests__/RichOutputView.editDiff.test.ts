// @vitest-environment happy-dom
// Edit, MultiEdit and Write cards in the Formatted view: removed and added
// lines with a +N −N count, a switch back to the input as written, the raw
// input kept when it was cut; to-do and question headers in words; MCP names.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'

vi.mock('../../lib/richTurns', async (importOriginal) => {
  const mod = await importOriginal<typeof import('../../lib/richTurns')>()
  return { ...mod, renderMarkdown: mod.markdownToHtml }
})

import RichOutputView from '../RichOutputView.vue'
import type { RichStep, RichTurn } from '../../lib/richTurns'

let wrapper: VueWrapper | undefined
let saved: typeof i18n.global.locale.value
beforeEach(() => {
  saved = i18n.global.locale.value
  i18n.global.locale.value = 'en-US'
})
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  i18n.global.locale.value = saved
})

const json = (o: unknown) => JSON.stringify(o, null, 2)
function view(steps: RichStep[]): VueWrapper {
  const turn: RichTurn = { id: 1, prompt: 'fix it', reply: 'Done.', steps }
  wrapper = mount(RichOutputView, { props: { turns: [turn] }, global: { plugins: [i18n] }, attachTo: document.body })
  return wrapper
}
async function open(w: VueWrapper): Promise<void> {
  await w.get('[data-testid="rich-steps-summary"]').trigger('click')
}
const card = (w: VueWrapper, i = 0) => w.findAll('[data-testid="rich-tool"]')[i]

describe('RichOutputView edit cards', () => {
  it('shows an Edit as removed and added lines, and switches back to the input as written', async () => {
    const w = view([{ kind: 'tool_call', id: 'e', name: 'Edit', input: json({ file_path: '/src/a.ts', old_string: 'a\nb', new_string: 'a\nB' }) }])
    await open(w)
    expect(card(w).get('[data-testid="rich-diff-stat"]').text()).toBe('+1−1')
    expect(card(w).get('[data-testid="rich-diff-stat"]').attributes('aria-label')).toBe('1 lines added, 1 lines removed')
    await card(w).get('[data-testid="rich-tool-call"]').trigger('click')
    const rows = card(w).findAll('.rich-diff-row')
    expect(rows.map((r) => [r.attributes('data-op'), r.get('.rich-diff-text').text()])).toEqual([[' ', 'a'], ['-', 'b'], ['+', 'B']])
    expect(card(w).find('[data-step-raw="input"]').exists()).toBe(false)
    expect(card(w).get('[data-testid="rich-diff-show-diff"]').attributes('aria-pressed')).toBe('true')
    await card(w).get('[data-testid="rich-diff-show-raw"]').trigger('click')
    expect(card(w).find('[data-testid="rich-diff"]').exists()).toBe(false)
    expect(card(w).get('[data-step-raw="input"]').text()).toContain('"old_string"')
    await card(w).get('[data-testid="rich-diff-show-diff"]').trigger('click')
    expect(card(w).find('[data-testid="rich-diff"]').exists()).toBe(true)
  })

  it('splits a MultiEdit into numbered parts', async () => {
    const w = view([{ kind: 'tool_call', id: 'm', name: 'MultiEdit', input: json({ file_path: '/c.vue', edits: [{ old_string: 'x', new_string: 'y' }, { old_string: 'p', new_string: 'q' }] }) }])
    await open(w)
    await card(w).get('[data-testid="rich-tool-call"]').trigger('click')
    expect(card(w).findAll('.rich-diff-part').map((p) => p.text())).toEqual(['Change 1', 'Change 2'])
  })

  it('shows a Write as a new file, numbered, the rest on request', async () => {
    const content = Array.from({ length: 11 }, (_, i) => `line ${i + 1}`).join('\n')
    const w = view([{ kind: 'tool_call', id: 'w', name: 'Write', input: json({ file_path: '/t.ts', content }) }])
    await open(w)
    expect(card(w).get('[data-testid="rich-diff-stat"]').text()).toBe('New file · 11 lines')
    await card(w).get('[data-testid="rich-tool-call"]').trigger('click')
    expect(card(w).findAll('.rich-diff-row')).toHaveLength(8)
    expect(card(w).get('.rich-diff-num').text()).toBe('1')
    const more = card(w).get('[data-testid="rich-diff-more"]')
    expect(more.text()).toBe('Show the other 3 lines')
    await more.trigger('click')
    expect(card(w).findAll('.rich-diff-row')).toHaveLength(11)
  })

  it('keeps the input as written, with no count or switch, when it was cut short', async () => {
    const w = view([{ kind: 'tool_call', id: 'e', name: 'Edit', input: '{\n  "file_path": "/a",\n  "old_string": "ab', truncated: true }])
    await open(w)
    expect(card(w).find('[data-testid="rich-diff-stat"]').exists()).toBe(false)
    await card(w).get('[data-testid="rich-tool-call"]').trigger('click')
    expect(card(w).find('[data-testid="rich-diff"]').exists()).toBe(false)
    expect(card(w).find('[data-testid="rich-diff-show-raw"]').exists()).toBe(false)
    expect(card(w).get('[data-step-raw="input"]').text()).toContain('"old_string": "ab')
  })

  it('puts to-dos and questions into words in the header, and shows an MCP name as server · tool', async () => {
    const w = view([
      { kind: 'tool_call', id: 't', name: 'TodoWrite', input: json({ todos: [{ content: 'Check the cart', status: 'in_progress' }, { content: 'Fix shipping', status: 'pending' }] }) },
      { kind: 'tool_call', id: 'q', name: 'AskUserQuestion', input: json({ questions: [{ question: 'How to show free shipping?', header: 'Shipping', options: [] }] }) },
      { kind: 'tool_call', id: 'p', name: 'mcp__navide__plan_update_todo', input: json({ plan: 'checkout-fix', status: 'done' }) },
    ])
    await open(w)
    const summaries = w.findAll('.rich-tool-summary').map((s) => s.text())
    expect(summaries[0]).toBe('2 items: Check the cart (in progress), Fix shipping')
    expect(summaries[1]).toBe('How to show free shipping?')
    expect(w.findAll('.rich-tool-name').map((n) => n.text())).toEqual(['TodoWrite', 'AskUserQuestion', 'navide · plan_update_todo'])
  })
})
