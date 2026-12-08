// @vitest-environment happy-dom
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import ApiKeyPaneChip from '../accounts/ApiKeyPaneChip.vue'

const profiles = [
  { id: 'login', agentKey: 'claude', name: 'Work', createdAt: '' },
  { id: 'key', agentKey: 'claude', name: 'Test key', createdAt: '', authKind: 'api-key' as const },
]
const source = { findProfile: (id: string | null | undefined) => profiles.find((p) => p.id === id) }

function chip(profileId?: string) {
  return mount(ApiKeyPaneChip, { props: { cliProfiles: source, profileId }, global: { plugins: [i18n] } })
}

describe('ApiKeyPaneChip', () => {
  it('marks a pane running on an API key account', () => {
    expect(chip('key').get('[data-testid="api-key-pane-chip"]').text()).toBe(i18n.global.t('usage.api-key-chip'))
  })

  it('stays away from a login account, the built-in Default and an unknown pin', () => {
    for (const id of ['login', '__default__', 'gone', undefined]) {
      expect(chip(id).find('[data-testid="api-key-pane-chip"]').exists()).toBe(false)
    }
  })
})
