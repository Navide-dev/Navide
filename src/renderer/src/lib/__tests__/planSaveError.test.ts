import { describe, expect, it } from 'vitest'
import { createI18n } from 'vue-i18n'
import { planSaveErrorText } from '../planSaveError'
import enUS from '../../i18n/locales/en-US.json'
import zhTW from '../../i18n/locales/zh-TW.json'

function translator(locale: 'en-US' | 'zh-TW') {
  const i18n = createI18n({ legacy: false, locale, messages: { 'en-US': enUS, 'zh-TW': zhTW } })
  return (key: string, params?: Record<string, unknown>) => i18n.global.t(key, params ?? {})
}

describe('planSaveErrorText', () => {
  it('words a missing Host as needing the desktop Plans plugin, not the backend English', () => {
    const text = planSaveErrorText(translator('zh-TW'), 'host_unavailable', 'Navide Host is not connected')
    expect(text).toContain('桌面版')
    expect(text).toContain('Plans')
    expect(text).not.toContain('Host is not connected')
  })

  it('has its own words for each known code', () => {
    const t = translator('en-US')
    const texts = ['host_unavailable', 'host_timeout', 'BACKEND_UNAVAILABLE', 'PLUGIN_TOOL_UNAVAILABLE']
      .map((code) => planSaveErrorText(t, code, 'raw'))
    expect(new Set(texts).size).toBe(4)
    for (const text of texts) expect(text).not.toContain('raw')
  })

  it('keeps the detail for an unknown code', () => {
    expect(planSaveErrorText(translator('en-US'), 'PLAN_FAILED', 'disk full')).toBe('The plan was not saved: disk full')
  })
})
