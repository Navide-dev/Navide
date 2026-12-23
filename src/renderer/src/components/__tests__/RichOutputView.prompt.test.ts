// @vitest-environment happy-dom
// A long prompt in the Formatted view shows its first four lines until asked:
// whether it folds is decided by its drawn height, so one long line that wraps
// folds too; the button counts the prompt's own lines.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { nextTick } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'

vi.mock('../../lib/richTurns', async (importOriginal) => {
  const mod = await importOriginal<typeof import('../../lib/richTurns')>()
  return { ...mod, renderMarkdown: mod.markdownToHtml }
})

import RichOutputView from '../RichOutputView.vue'
import type { RichTurn } from '../../lib/richTurns'

let wrapper: VueWrapper | undefined
const spies: { mockRestore(): void }[] = []
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  spies.splice(0).forEach((s) => s.mockRestore())
})

/** Lays the prompt text out at `drawn` px tall inside a box four lines (80px) high. */
function layout(drawn: number): void {
  const isPrompt = (el: HTMLElement) => el.classList.contains('rich-prompt-text')
  spies.push(
    vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockImplementation(function (this: HTMLElement) {
      return isPrompt(this) ? drawn : 0
    }),
    vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockImplementation(function (this: HTMLElement) {
      return isPrompt(this) ? Math.min(drawn, 80) : 0
    })
  )
}

async function view(turns: RichTurn[]): Promise<VueWrapper> {
  wrapper = mount(RichOutputView, { props: { turns }, global: { plugins: [i18n] }, attachTo: document.body })
  await nextTick()
  await nextTick()
  return wrapper
}

const lines = (n: number) => Array.from({ length: n }, (_, i) => `line ${i + 1}`).join('\n')

describe('RichOutputView prompt', () => {
  it('leaves a prompt that fits in four lines as it is', async () => {
    layout(60)
    const w = await view([{ id: 1, prompt: lines(3), reply: 'r' }])
    expect(w.find('[data-testid="rich-prompt-toggle"]').exists()).toBe(false)
    expect(w.find('.rich-prompt-text').classes()).not.toContain('is-folded')
  })

  it('folds a taller prompt behind "show all", with its line count, and folds it back', async () => {
    layout(300)
    const w = await view([{ id: 1, prompt: lines(15), reply: 'r' }])
    const text = w.find('.rich-prompt-text')
    const toggle = w.find('[data-testid="rich-prompt-toggle"]')
    expect(text.classes()).toContain('is-folded')
    expect(toggle.text()).toBe('Show all (15 lines)')
    expect(toggle.attributes('aria-expanded')).toBe('false')
    await toggle.trigger('click')
    expect(text.classes()).not.toContain('is-folded')
    expect(toggle.text()).toBe('Show less')
    expect(toggle.attributes('aria-expanded')).toBe('true')
    await toggle.trigger('click')
    expect(text.classes()).toContain('is-folded')
  })

  it('folds one long line that wraps, with no line count', async () => {
    layout(200)
    const w = await view([{ id: 1, prompt: 'word '.repeat(400), reply: 'r' }])
    expect(w.find('.rich-prompt-text').classes()).toContain('is-folded')
    expect(w.find('[data-testid="rich-prompt-toggle"]').text()).toBe('Show all')
  })

  it('counts the lines of the full prompt when the log carries one', async () => {
    layout(300)
    const w = await view([{ id: 1, prompt: 'short…', promptFull: lines(9), reply: 'r' }])
    expect(w.find('[data-testid="rich-prompt-toggle"]').text()).toBe('Show all (9 lines)')
  })
})
