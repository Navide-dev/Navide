import { describe, expect, it } from 'vitest'
import {
  keybindingProposalPromptText,
  shareChatPromptText,
  shareNeedsWarnedConfirmation,
  sharePublishPromptText,
} from './pluginReviewPrompts'

const base = { pluginName: 'Acme Share', packageVersion: '1.2.0', fileName: 'feature.html', title: 'Feature', expiresAt: '2026-12-11T09:30:00.000Z' }

describe('third-party review prompts', () => {
  it('names the package, the document and every scan finding', () => {
    const text = sharePublishPromptText('en-US', {
      ...base,
      findings: [
        { line: 3, category: 'github-token', action: 'masked' },
        { line: 9, category: 'high-entropy', action: 'warned' },
      ],
    })
    expect(text.message).toContain('Acme Share 1.2.0')
    expect(text.message).toContain('"Feature" (feature.html)')
    expect(text.detail).toContain('L3 (github-token)')
    expect(text.detail).toContain('L9 (high-entropy)')
    expect(text.detail).toContain('receives the link')
    expect(text.buttons).toEqual(['Don\'t publish', 'Publish'])
    expect(text.checkboxLabel).toBeTruthy()
  })

  it('needs the checkbox only for findings it did not mask', () => {
    const masked = [{ line: 3, category: 'github-token', action: 'masked' }]
    expect(shareNeedsWarnedConfirmation(masked)).toBe(false)
    expect(sharePublishPromptText('en-US', { ...base, findings: masked }).checkboxLabel).toBeUndefined()
    expect(shareNeedsWarnedConfirmation([{ line: 1, category: 'x', action: 'warned' }])).toBe(true)
    expect(sharePublishPromptText('en-US', { ...base, findings: [] }).detail).toContain('found nothing to mask')
  })

  it('names the chat a link goes to', () => {
    expect(shareChatPromptText('en-US', { pluginName: 'Acme Share', title: 'Feature', chat: { name: 'Team', platform: 'telegram' } }).message)
      .toContain('Team (telegram)')
    expect(shareChatPromptText('zh-TW', { pluginName: 'Acme Share', title: 'Feature', chat: null }).message).toContain('你的聊天')
  })

  it('lists every proposed shortcut with its command', () => {
    const text = keybindingProposalPromptText('ja-JP', {
      pluginName: 'Acme', packageVersion: '1.0.0', additions: [{ key: 'ctrl+alt+shift+f9', command: 'acme.tools.run', title: 'Run' }],
    })
    expect(text.detail).toContain('ctrl+alt+shift+f9  →  Run (acme.tools.run)')
    expect(text.buttons).toEqual(['追加しない', '追加'])
  })

  it('names the day the link expires and offers to open the document first', () => {
    const en = sharePublishPromptText('en-US', { ...base, findings: [] })
    expect(en.detail).toContain(`until ${new Intl.DateTimeFormat('en-US', { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(base.expiresAt))}`)
    expect(en.detail).not.toContain('until it expires')
    expect(en.openLabel).toBe('Open document first')
    const zh = sharePublishPromptText('zh-TW', { ...base, findings: [] })
    expect(zh.detail).toContain(new Intl.DateTimeFormat('zh-TW', { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(base.expiresAt)))
    expect(zh.openLabel).toBe('先開啟文件')
  })

  it('falls back to English for a locale without its own table', () => {
    expect(sharePublishPromptText('de-DE', { ...base, findings: [] }).title).toBe('Publish to Navide Cloud')
  })
})
