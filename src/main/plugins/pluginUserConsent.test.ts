import { afterEach, describe, expect, it } from 'vitest'
import { mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import { GIT_ACCOUNT_USE_CONSENT_FILE, GitAccountUseConsentStore, pluginUserConsentText } from './pluginUserConsent'

const roots: string[] = []
afterEach(() => {
  for (const root of roots.splice(0)) rmSync(root, { recursive: true, force: true })
})

describe('GitAccountUseConsentStore', () => {
  it('remembers one account per plugin and forgets a plugin on uninstall', () => {
    const root = mkdtempSync(join(tmpdir(), 'navide-consent-'))
    roots.push(root)
    const store = new GitAccountUseConsentStore(root)
    expect(store.has('acme.git', 'acct-1')).toBe(false)
    store.add('acme.git', 'acct-1')
    store.add('acme.git', 'acct-2')
    store.add('other.git', 'acct-1')
    expect(store.has('acme.git', 'acct-1')).toBe(true)
    expect(store.has('acme.gitx', 'acct-1')).toBe(false)
    store.removePlugin('acme.git')
    expect(store.has('acme.git', 'acct-1')).toBe(false)
    expect(store.has('acme.git', 'acct-2')).toBe(false)
    expect(new GitAccountUseConsentStore(root).has('other.git', 'acct-1')).toBe(true)
    expect(readFileSync(join(root, GIT_ACCOUNT_USE_CONSENT_FILE), 'utf8')).not.toMatch(/token/i)
  })
})

describe('pluginUserConsentText', () => {
  const account = { pluginId: 'acme.git', pluginName: 'Acme Git', label: 'Work', host: 'github.com', username: 'alice' }

  it('names the plugin and the account, offers deny first, in each Host language', () => {
    for (const locale of ['en-US', 'zh-TW', 'ja-JP']) {
      const text = pluginUserConsentText({ kind: 'gitAccountUse', ...account, workspacePath: '/repo' }, locale)
      expect(text.message).toContain('Acme Git (acme.git)')
      expect(text.message).toContain('Work (alice@github.com)')
      expect(text.detail).toContain('/repo')
      expect(text.buttons).toHaveLength(2)
    }
    expect(pluginUserConsentText({ kind: 'gitAccountAdd', ...account }, 'zh-TW').buttons).toEqual(['不允許', '允許'])
  })

  it('names the issue and the target for an agent hand-off', () => {
    const text = pluginUserConsentText(
      { kind: 'spawnForIssue', pluginId: 'acme.git', pluginName: 'Acme Git', issue: '#7 "Bug"', target: 'Claude' },
      'en-US',
    )
    expect(text.message).toBe('Allow Acme Git (acme.git) to open a Claude pane for #7 "Bug"?')
  })
})
