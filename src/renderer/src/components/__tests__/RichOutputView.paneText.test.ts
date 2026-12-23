// @vitest-environment happy-dom
// Pane text (Settings ▸ Appearance) reaches the rich view as CSS custom
// properties on its root. With nothing set it adds none, so the view looks
// exactly as the theme draws it.
import { afterEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { nextTick } from 'vue'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { i18n } from '@navide/plugin-ui/foundation'
import {
  DEFAULT_CHAT_FONT_SIZE,
  DEFAULT_FONT_SIZE,
  paneText,
  setChatFontSize,
  setPaneText,
  setTerminalFontSize,
} from '@navide/terminal'
import RichOutputView from '../RichOutputView.vue'

let wrapper: VueWrapper | undefined

function root(): HTMLElement {
  wrapper = mount(RichOutputView, { props: { turns: [] }, global: { plugins: [i18n] }, attachTo: document.body })
  return wrapper.find('[data-testid="rich-view"]').element as HTMLElement
}

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  setChatFontSize(DEFAULT_CHAT_FONT_SIZE)
  setTerminalFontSize(DEFAULT_FONT_SIZE)
  for (const key of Object.keys(paneText) as (keyof typeof paneText)[]) setPaneText(key, '')
})

describe('RichOutputView pane text', () => {
  it('adds no variable and no class while every value is at its default', () => {
    const el = root()
    expect(el.getAttribute('style') ?? '').not.toContain('--pane-')
    expect([...el.classList].filter((c) => c.startsWith('pt-'))).toEqual([])
  })

  it('carries the conversation size as a scale and the code size as its own scale', async () => {
    const el = root()
    setChatFontSize(21)
    setTerminalFontSize(18)
    await nextTick()
    expect(el.style.getPropertyValue('--pane-chat-scale')).toBe('1.5')
    expect(el.style.getPropertyValue('--pane-code-scale')).toBe('1.5')
    expect(el.classList.contains('pt-chat-size')).toBe(true)
  })

  it('carries fonts and colours of both groups', async () => {
    const el = root()
    setPaneText('chatFontFamily', 'Georgia')
    setPaneText('chatColor', '#3d2f1f')
    setPaneText('chatBackground', '#fbf6ea')
    setPaneText('codeFontFamily', 'Monaco')
    setPaneText('codeColor', '#24292f')
    setPaneText('codeBackground', '#f6f8fa')
    await nextTick()
    expect(el.style.getPropertyValue('--pane-chat-font-family')).toContain('"Georgia"')
    expect(el.style.getPropertyValue('--pane-chat-color')).toBe('#3d2f1f')
    expect(el.style.getPropertyValue('--pane-chat-bg')).toBe('#fbf6ea')
    expect(el.style.getPropertyValue('--pane-code-font-family')).toContain('"Monaco"')
    expect(el.style.getPropertyValue('--pane-code-color')).toBe('#24292f')
    expect(el.style.getPropertyValue('--pane-code-bg')).toBe('#f6f8fa')
    for (const cls of ['pt-chat-font', 'pt-chat-color', 'pt-chat-bg']) expect(el.classList.contains(cls)).toBe(true)
  })

  it('keeps monospace text on the code size, with today\'s size as the fallback', () => {
    const dir = resolve(process.cwd(), 'src/renderer/src/components')
    const css = (name: string) => readFileSync(resolve(dir, name), 'utf8').split('<style')[1]
    expect(css('RichOutputView.vue')).toContain('font-size: calc(12px * var(--pane-code-scale, 1));')
    expect(css('RichTurnSteps.vue')).toContain('font-size: calc(12px * var(--pane-code-scale, 1));')
    expect(css('RichScreenCard.vue')).toContain('font-size: calc(13px * var(--pane-code-scale, 1));')
    expect(css('RichProgressCard.vue')).toContain('font-size: calc(13px * var(--pane-code-scale, 1));')
    expect(css('RichPromptCard.vue')).toContain('font-size: calc(12px * var(--pane-code-scale, 1));')
  })
})
