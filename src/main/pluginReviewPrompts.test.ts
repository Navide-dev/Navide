import { describe, expect, it } from 'vitest'
import {
  keybindingProposalPromptText,
  shareChatPromptText,
  shareNeedsWarnedConfirmation,
  sharePublishPromptText,
  sharePublishCardLines,
} from './pluginReviewPrompts'
import type { SupportedLocale } from './hostLocale'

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
    expect(sharePublishPromptText('xx-XX' as SupportedLocale, { ...base, findings: [] }).title).toBe('Publish to Navide Cloud')
  })
})

describe('sharePublishCardLines (T4)', () => {
  const prompt = {
    pluginName: 'Acme', packageVersion: '1.0.0', fileName: 'plan.html', title: 'Plan',
    findings: [{ line: 2, category: 'api-key', action: 'masked' }, { line: 3, category: 'maybe', action: 'warned' }],
    expiresAt: '2026-12-31T00:00:00.000Z',
  }
  const source = 'first\nKEY=hidden-value\nmaybe-secret-line\nlast'

  it('carries what is published and each flagged line; neither a masked nor a warned line\'s text shows', () => {
    const lines = sharePublishCardLines('en-US', prompt, source)
    const warnedLine = 'Line 3: possible maybe'
    expect(lines[0]).toBe('1 line may hold a secret and is not shown here.')
    expect(lines).toContain(warnedLine)
    expect(lines).toContain('L2 (api-key): [redacted]')
    expect(lines.join('\n')).not.toContain('hidden-value')
    expect(lines.join('\n')).not.toContain('maybe-secret-line')
    const body = lines.slice(lines.indexOf('What is published:') + 1)
    expect(body).toEqual(['first', '[redacted]', warnedLine, 'last'])
    expect(lines.join('\n')).not.toContain('Open document first')
    expect(sharePublishCardLines('zh-TW', prompt, source)).toContain(
      '第 3 行：疑似 maybe',
    )
  })

  it('never puts a warned line\'s possible secret on the card', () => {
    // Built at run time: no key-shaped literal in the repository.
    const fake = ['sk', 'live', 'X'.repeat(8), String(Date.now())].join('_')
    const lines = sharePublishCardLines('zh-TW', {
      ...prompt, findings: [{ line: 2, category: 'high-entropy', action: 'warned' }],
    }, `intro\napi = ${fake}\nend`)
    expect(lines.join('\n')).not.toContain(fake)
    expect(lines[0]).toBe('有 1 行可能含機密，沒有顯示在這裡。')
    expect(lines).toContain('第 2 行：疑似 high-entropy')
    expect(sharePublishCardLines('ja-JP', {
      ...prompt, findings: [{ line: 2, category: 'high-entropy', action: 'warned' }],
    }, `intro\napi = ${fake}\nend`)).toContain('2 行目：high-entropy の疑い')
  })

  it('says what the dialog said when the document cannot be read', () => {
    const lines = sharePublishCardLines('zh-TW', prompt, null)
    expect(lines[0]).toBe('有 1 行可能含機密，沒有顯示在這裡。')
    expect(lines[1]).toContain('Plan')
    expect(lines).not.toContain('要發佈的內容：')
  })
})
