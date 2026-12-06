// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import { createMockBackend } from '../../composables/__tests__/mockBackend'
import ChannelChatRateRow from '../settings/ChannelChatRateRow.vue'

let wrapper: VueWrapper | undefined
let mock: ReturnType<typeof createMockBackend>

async function render(): Promise<VueWrapper> {
  wrapper = mount(ChannelChatRateRow, { props: { backend: mock.backend }, global: { plugins: [i18n] } })
  await flushPromises()
  return wrapper
}

const VALUE = '[data-testid="channels-chat-rate-value"]'
const NO_CAP = '[data-testid="channels-chat-rate-no-cap"]'

beforeEach(() => {
  i18n.global.locale.value = 'en-US'
  mock = createMockBackend('connected')
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
})

describe('ChannelChatRateRow', () => {
  it('shows no limit by default, with no number field', async () => {
    mock.setResponse('channels.get_chat_rate', { ok: true, max: null })
    const w = await render()
    expect((w.get(NO_CAP).element as HTMLInputElement).checked).toBe(true)
    expect(w.find(VALUE).exists()).toBe(false)
  })

  it('unticking no limit sends a number, and a typed number is saved', async () => {
    mock.setResponse('channels.get_chat_rate', { ok: true, max: null })
    mock.setResponse('channels.set_chat_rate', { ok: true, max: 30 })
    const w = await render()
    await w.get(NO_CAP).setValue(false)
    await flushPromises()
    expect(mock.sent.at(-1)).toMatchObject({ type: 'channels.set_chat_rate', payload: { max: 30 } })
    mock.setResponse('channels.set_chat_rate', { ok: true, max: 12 })
    await w.get(VALUE).setValue('12')
    await flushPromises()
    expect(mock.sent.at(-1)).toMatchObject({ type: 'channels.set_chat_rate', payload: { max: 12 } })
    expect((w.get(VALUE).element as HTMLInputElement).value).toBe('12')
  })

  it('does not send a number out of range', async () => {
    mock.setResponse('channels.get_chat_rate', { ok: true, max: 30 })
    const w = await render()
    const before = mock.sent.length
    await w.get(VALUE).setValue('0')
    await flushPromises()
    expect(mock.sent.length).toBe(before)
    expect((w.get(VALUE).element as HTMLInputElement).value).toBe('30')
  })

  it('is hidden on a backend that does not know the setting', async () => {
    const w = await render()
    expect(w.html()).not.toContain('channels-chat-rate')
  })
})
