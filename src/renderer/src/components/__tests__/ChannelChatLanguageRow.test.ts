// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { AVAILABLE_UI_LOCALES, i18n } from '@navide/plugin-ui/foundation'
import { createMockBackend } from '../../composables/__tests__/mockBackend'
import ChannelChatLanguageRow from '../settings/ChannelChatLanguageRow.vue'

let wrapper: VueWrapper | undefined
let mock: ReturnType<typeof createMockBackend>

async function render(): Promise<VueWrapper> {
  wrapper = mount(ChannelChatLanguageRow, { props: { backend: mock.backend }, global: { plugins: [i18n] } })
  await flushPromises()
  return wrapper
}

const SELECT = '[data-testid="channels-chat-language"]'

beforeEach(() => {
  i18n.global.locale.value = 'en-US'
  mock = createMockBackend('connected')
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
})

describe('ChannelChatLanguageRow', () => {
  it('starts on "same as App", naming the App language, then every App language', async () => {
    mock.setResponse('channels.get_chat_language', { ok: true, language: null })
    const w = await render()
    const select = w.get(SELECT).element as HTMLSelectElement
    expect(select.value).toBe('')
    const options = [...select.options]
    expect(options[0].value).toBe('')
    expect(options[0].text.trim()).toBe('Same as App (English)')
    expect(options.slice(1).map((o) => o.value)).toEqual([...AVAILABLE_UI_LOCALES])
    expect(options.find((o) => o.value === 'ko-KR')?.text.trim()).toMatch(/\(Beta\)$/)
    expect(options.find((o) => o.value === 'zh-TW')?.text.trim()).not.toMatch(/Beta/)
  })

  it('saves a chosen language, and "same as App" saves none', async () => {
    mock.setResponse('channels.get_chat_language', { ok: true, language: null })
    mock.setResponse('channels.set_chat_language', { ok: true, language: 'zh-TW' })
    const w = await render()
    await w.get(SELECT).setValue('zh-TW')
    await flushPromises()
    expect(mock.sent.at(-1)).toMatchObject({ type: 'channels.set_chat_language', payload: { language: 'zh-TW' } })
    mock.setResponse('channels.set_chat_language', { ok: true, language: null })
    await w.get(SELECT).setValue('')
    await flushPromises()
    expect(mock.sent.at(-1)).toMatchObject({ type: 'channels.set_chat_language', payload: { language: null } })
  })

  it('shows the saved language', async () => {
    mock.setResponse('channels.get_chat_language', { ok: true, language: 'ja-JP' })
    const w = await render()
    expect((w.get(SELECT).element as HTMLSelectElement).value).toBe('ja-JP')
  })

  it('is hidden on a backend that does not know the setting', async () => {
    const w = await render()
    expect(w.html()).not.toContain('channels-chat-language')
  })
})
