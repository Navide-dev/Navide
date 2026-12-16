// @vitest-environment happy-dom
// Settings ▸ Appearance ▸ Pane text: the two size steppers drive the same
// sizes the zoom shortcuts change, and show a shortcut's change at once;
// a colour picks an override and "Follow theme" clears it; a typed font name
// is used as the font.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { nextTick } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
import {
  DEFAULT_CHAT_FONT_SIZE,
  DEFAULT_FONT_SIZE,
  chatFontSize,
  paneText,
  setChatFontSize,
  setPaneText,
  setTerminalFontSize,
  terminalFontSize,
  zoomIn,
} from '@navide/terminal'
import PaneTextSettings from '../PaneTextSettings.vue'

let wrapper: VueWrapper | undefined

function view(): VueWrapper {
  wrapper = mount(PaneTextSettings, { global: { plugins: [i18n] }, attachTo: document.body })
  return wrapper
}

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  vi.useRealTimers()
  setChatFontSize(DEFAULT_CHAT_FONT_SIZE)
  setTerminalFontSize(DEFAULT_FONT_SIZE)
  for (const key of Object.keys(paneText) as (keyof typeof paneText)[]) setPaneText(key, '')
})

describe('PaneTextSettings', () => {
  it('steps each group\'s size on its own', async () => {
    const w = view()
    await w.find('[data-testid="pane-text-chat-larger"]').trigger('click')
    expect(chatFontSize.value).toBe(DEFAULT_CHAT_FONT_SIZE + 1)
    expect(terminalFontSize.value).toBe(DEFAULT_FONT_SIZE)
    await w.find('[data-testid="pane-text-code-smaller"]').trigger('click')
    expect(terminalFontSize.value).toBe(DEFAULT_FONT_SIZE - 1)
    expect(w.find('[data-testid="pane-text-chat-size"]').text()).toBe(`${DEFAULT_CHAT_FONT_SIZE + 1} px`)
  })

  it('shows a size changed by the shortcut at once', async () => {
    const w = view()
    zoomIn()
    await nextTick()
    expect(w.find('[data-testid="pane-text-code-size"]').text()).toBe(`${DEFAULT_FONT_SIZE + 1} px`)
  })

  it('sets a colour from the picker and clears it with Follow theme', async () => {
    vi.useFakeTimers()
    const w = view()
    expect(w.find('[data-testid="pane-text-chatColor-follow"]').exists()).toBe(false)
    const input = w.find('[data-testid="pane-text-chatColor"]')
    ;(input.element as HTMLInputElement).value = '#3d2f1f'
    await input.trigger('input')
    vi.advanceTimersByTime(200)
    await nextTick()
    expect(paneText.chatColor.value).toBe('#3d2f1f')
    await w.find('[data-testid="pane-text-chatColor-follow"]').trigger('click')
    expect(paneText.chatColor.value).toBe('')
  })

  it('takes a typed font name', async () => {
    const w = view()
    const select = w.find('[data-testid="pane-text-code-font"]')
    const other = select.findAll('option').at(-1)!.element as HTMLOptionElement
    await select.setValue(other.value)
    const input = w.find('[data-testid="pane-text-code-font-input"]')
    await input.setValue('Fira Code')
    await input.trigger('keydown', { key: 'Enter' })
    expect(paneText.codeFontFamily.value).toBe('Fira Code')
    expect(w.find('[data-testid="pane-text-code-font-input"]').exists()).toBe(false)
    expect((w.find('[data-testid="pane-text-code-font"]').element as HTMLSelectElement).value).toBe('Fira Code')
  })
})
