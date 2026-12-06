// The memory pressure strings (plan mac-1129_572d9a S1/S5/S7): the status bar
// item and the three switches in Settings › Resource limits, in every language.
import { describe, expect, it } from 'vitest'
import { i18n } from '@navide/plugin-ui/foundation'

describe('memory pressure strings', () => {
  it.each(['zh-TW', 'en-US', 'ja-JP', 'zh-CN', 'ko-KR', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'vi-VN'] as const)(
    'are all present in %s',
    (locale) => {
      const t = (key: string): string => i18n.global.t(key, { available: 'A', total: 'T', swap: 'S', load: 'L' }, { locale })
      for (const key of [
        'settings.limits.resource-monitor', 'settings.limits.resource-monitor-hint',
        'settings.limits.resource-snapshot', 'settings.limits.resource-snapshot-hint',
        'settings.limits.resource-alerts', 'settings.limits.resource-alerts-hint',
        'settings.limits.disk-free', 'settings.limits.disk-free-hint', 'settings.limits.disk-free-off',
        'resource.label', 'resource.level.normal', 'resource.level.warning', 'resource.level.critical',
        'resource.title-empty',
      ]) {
        expect(t(key), `${key} missing in ${locale}`).not.toBe(key)
      }
      const title = t('resource.machine-title')
      for (const part of ['A', 'T', 'S', 'L']) expect(title).toContain(part)
    }
  )
})
