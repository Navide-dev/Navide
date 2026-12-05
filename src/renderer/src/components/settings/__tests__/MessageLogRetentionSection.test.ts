// @vitest-environment happy-dom
// Settings → General → Message log: the retention lives in the backend; a
// number of days, or "keep all" (null).
import { describe, expect, it } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

import { i18n } from '@navide/plugin-ui/foundation'

import MessageLogRetentionSection from '../MessageLogRetentionSection.vue'
import { createMockBackend } from '../../../composables/__tests__/mockBackend'

async function mountSection(days: number | null = 30) {
  const mock = createMockBackend()
  mock.setResponse('agent_msg.log_settings_get', { ok: true, retention_days: days })
  const w = mount(MessageLogRetentionSection, { props: { backend: mock.backend }, global: { plugins: [i18n] } })
  await flushPromises()
  return { w, mock }
}

const daysField = '[data-testid="message-log-retention-days"]'
const keepAll = '[data-testid="message-log-retention-keep-all"]'

describe('Settings → Message log retention', () => {
  it('shows 30 days by default', async () => {
    const { w } = await mountSection()
    expect((w.get(daysField).element as HTMLInputElement).value).toBe('30')
    expect((w.get(keepAll).element as HTMLInputElement).checked).toBe(false)
  })

  it('saves a new number of days', async () => {
    const { w, mock } = await mountSection()
    mock.setResponse('agent_msg.log_settings_set', { ok: true, retention_days: 90 })
    await w.get(daysField).setValue('90')
    await flushPromises()
    expect(mock.sent.at(-1)).toMatchObject({ type: 'agent_msg.log_settings_set', payload: { retention_days: 90 } })
    expect((w.get(daysField).element as HTMLInputElement).value).toBe('90')
  })

  it('does not send an out-of-range value', async () => {
    const { w, mock } = await mountSection()
    const before = mock.sent.length
    await w.get(daysField).setValue('0')
    await flushPromises()
    expect(mock.sent.length).toBe(before)
    expect((w.get(daysField).element as HTMLInputElement).value).toBe('30')
  })

  it('"keep all" sends null and hides the days; unticking goes back to 30', async () => {
    const { w, mock } = await mountSection()
    mock.setResponse('agent_msg.log_settings_set', { ok: true, retention_days: null })
    await w.get(keepAll).setValue(true)
    await flushPromises()
    expect(mock.sent.at(-1)?.payload).toEqual({ retention_days: null })
    expect(w.find(daysField).exists()).toBe(false)
    mock.setResponse('agent_msg.log_settings_set', { ok: true, retention_days: 30 })
    await w.get(keepAll).setValue(false)
    await flushPromises()
    expect(mock.sent.at(-1)?.payload).toEqual({ retention_days: 30 })
    expect((w.get(daysField).element as HTMLInputElement).value).toBe('30')
  })

  it('shows an error when saving fails', async () => {
    const { w, mock } = await mountSection()
    mock.setResponse('agent_msg.log_settings_set', { ok: false })
    await w.get(daysField).setValue('7')
    await flushPromises()
    expect(w.find('[data-testid="message-log-retention-error"]').exists()).toBe(true)
  })
})
