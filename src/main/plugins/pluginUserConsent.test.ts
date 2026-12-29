import { afterEach, describe, expect, it } from 'vitest'
import { mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import { CONSENT_INLINE_TEXT_MAX, GIT_ACCOUNT_USE_CONSENT_FILE, GitAccountUseConsentStore, pluginUserConsentCard, pluginUserConsentText } from './pluginUserConsent'
import { SUPPORTED_LOCALES } from '../hostLocale'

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
    store.add('third.git', 'acct-9')
    store.removeAccount('acct-9')
    expect(store.has('third.git', 'acct-9')).toBe(false)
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
    for (const locale of SUPPORTED_LOCALES) {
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
      { kind: 'spawnForIssue', pluginId: 'acme.git', pluginName: 'Acme Git', publisher: 'Acme Inc.', issue: '#7 "Bug"', target: 'Claude', mode: 'auto', url: '' },
      'en-US',
    )
    expect(text.message).toBe('Allow Acme Git — Acme Inc. (acme.git) to open a Claude pane for #7 "Bug"?')
    expect(text.detail).toContain('autonomous')
    const short = 'line one\n\n--- comment 1 of 1: bob ---\nhidden instruction'
    const dispatch = pluginUserConsentText(
      { kind: 'dispatchIssue', pluginId: 'acme.git', pluginName: 'Acme Git', issue: '#7 "Bug"', target: 'Reviewer', fullText: short, commentCount: 1, url: '' },
      'zh-TW',
    )
    expect(dispatch.detail).toContain(short)
    expect(dispatch.buttons).toEqual(['不允許', '允許'])
    expect(dispatch.fullText).toBeUndefined()
    const long = `${'a'.repeat(CONSENT_INLINE_TEXT_MAX)}TAIL-INSTRUCTION`
    const longDialog = pluginUserConsentText(
      { kind: 'dispatchIssue', pluginId: 'acme.git', pluginName: 'Acme Git', issue: '#7 "Bug"', target: 'Reviewer', fullText: long, commentCount: 0, url: '' },
      'en-US',
    )
    expect(longDialog.buttons).toEqual(["Don't allow", 'Allow', 'View full text'])
    expect(longDialog.fullText).toBe(long)
  })
})

describe('pluginUserConsentCard (T4)', () => {
  it('carries the whole issue text, one line each, with no "view full text"', () => {
    const long = `${'a'.repeat(CONSENT_INLINE_TEXT_MAX)}\nTAIL-INSTRUCTION`
    const card = pluginUserConsentCard(
      { kind: 'dispatchIssue', pluginId: 'acme.git', pluginName: 'Acme Git', publisher: 'Acme', issue: '#7', target: 'Reviewer', fullText: long, commentCount: 2, url: '' },
      'en-US',
    )
    expect(card.kind).toBe('plugin.issue_dispatch')
    expect(card.label).toBe('Acme Git — Acme (acme.git)')
    expect(card.lines).toContain('a'.repeat(CONSENT_INLINE_TEXT_MAX))
    expect(card.lines).toContain('TAIL-INSTRUCTION')
    expect(card.lines.join('\n')).not.toContain('…')
    expect(card.lines.some((line) => line.includes('2 comments'))).toBe(true)
  })

  it('names a Git account by label, user and host, per kind', () => {
    const base = { pluginId: 'acme.git', pluginName: 'Acme Git', label: 'Work', host: 'github.com', username: 'me' }
    expect(pluginUserConsentCard({ ...base, kind: 'gitAccountAdd' }, 'en-US').kind).toBe('plugin.git_account_add')
    const bind = pluginUserConsentCard({ ...base, kind: 'gitAccountBind', workspacePath: '/ws' }, 'zh-TW')
    expect(bind.kind).toBe('plugin.git_account_bind')
    expect(bind.lines[0]).toContain('Work (me@github.com)')
    expect(bind.lines).toContain('/ws')
    expect(pluginUserConsentCard({ ...base, kind: 'gitAccountUse', workspacePath: '/ws' }, 'en-US').kind).toBe('plugin.git_account_use')
    expect(pluginUserConsentCard({ kind: 'spawnForIssue', pluginId: 'a', pluginName: 'A', issue: '#1', target: 'T', mode: 'new', url: '' }, 'en-US').kind)
      .toBe('plugin.issue_spawn')
  })
})
