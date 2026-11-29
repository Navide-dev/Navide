// @vitest-environment happy-dom
// The three memory pressure switches in Settings › General (plan
// mac-1129_572d9a S1/S5/S7). The whole SettingsModal is not mountable without
// its scaffolding (see SettingsModal.idleReclaim.test.ts), so this reads the
// source for the keys the backend reads and the bundles for the strings.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { i18n } from '@navide/plugin-ui/foundation'
import {
  RESOURCE_ALERTS_SETTING_KEY,
  RESOURCE_MONITOR_SETTING_KEY,
  RESOURCE_SNAPSHOT_SETTING_KEY,
} from '../../lib/resourceLevel'

const source = readFileSync(resolve(process.cwd(), 'src/renderer/src/components/SettingsModal.vue'), 'utf8')
const backend = readFileSync(resolve(process.cwd(), 'backend/agent_team_backend/resource_monitor.py'), 'utf8')

describe('Settings › General memory pressure rows', () => {
  it('writes the keys the backend reads, each on by default', () => {
    expect(backend).toContain(`MONITOR_KEY = "${RESOURCE_MONITOR_SETTING_KEY}"`)
    expect(backend).toContain(`SNAPSHOT_KEY = "${RESOURCE_SNAPSHOT_SETTING_KEY}"`)
    expect(backend).toContain(`ALERTS_KEY = "${RESOURCE_ALERTS_SETTING_KEY}"`)
    for (const key of ['RESOURCE_MONITOR_SETTING_KEY', 'RESOURCE_SNAPSHOT_SETTING_KEY', 'RESOURCE_ALERTS_SETTING_KEY']) {
      expect(source).toContain(`settingsGet<unknown>(${key}, true) !== false`)
      expect(source).toContain(`settingsSet(${key},`)
    }
  })

  it.each(['zh-TW', 'en-US', 'ja-JP', 'zh-CN', 'ko-KR', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'vi-VN'] as const)(
    'has every string it renders in %s',
    (locale) => {
      const t = (key: string): string => i18n.global.t(key, { available: 'A', total: 'T', swap: 'S', load: 'L' }, { locale })
      for (const key of [
        'settings.general.resource-monitor', 'settings.general.resource-monitor-hint',
        'settings.general.resource-snapshot', 'settings.general.resource-snapshot-hint',
        'settings.general.resource-alerts', 'settings.general.resource-alerts-hint',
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
