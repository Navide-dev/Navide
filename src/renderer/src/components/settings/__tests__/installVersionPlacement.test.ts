// Settings → Updates: Install another version sits below every update setting
// (check, download, install), not between them and the rail at the top.
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'

const source = readFileSync(join(__dirname, '..', '..', 'SettingsModal.vue'), 'utf-8')

describe('Install another version placement', () => {
  it('comes after the check, download and install groups on the Updates page', () => {
    const section = source.indexOf('<InstallVersionSection')
    expect(section).toBeGreaterThan(0)
    for (const group of ['updater.group.check', 'updater.group.download', 'updater.group.install']) {
      const at = source.indexOf(`$t('${group}')`)
      expect(at).toBeGreaterThan(0)
      expect(section).toBeGreaterThan(at)
    }
    // Still on the Updates page: before the next tab's body starts.
    const updates = source.indexOf(`v-show="activeTab === 'updates'"`)
    const nextTab = source.indexOf('v-show="activeTab ===', updates + 1)
    expect(section).toBeGreaterThan(updates)
    expect(section).toBeLessThan(nextTab)
  })
})
