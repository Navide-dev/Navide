import { readFileSync, readdirSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { computeDisclosure } from './pluginDisclosure'

// `groupChat`: a plugin creates group chats and moderates them. High risk,
// worded on the install card, the trust dialog, the Marketplace hint and the
// agent Execution Policy namespace list in every locale.
const LOCALES = join(process.cwd(), 'src/renderer/src/i18n/locales')
const locales = readdirSync(LOCALES).filter((name) => name.endsWith('.json')).map((name) => name.slice(0, -5)).sort()
const read = (locale: string): any => JSON.parse(readFileSync(join(LOCALES, `${locale}.json`), 'utf8'))
const KEYS = [
  ['pluginDisclosure', 'summary', 'groupChat'],
  ['settings', 'extensions', 'trust', 'capability', 'groupChat'],
  ['settings', 'extensions', 'marketplace', 'capabilityHint', 'groupChat'],
  ['settings', 'executionPolicy', 'namespace', 'groupChat'],
] as const
const at = (tree: any, path: readonly string[]): unknown => path.reduce((node, key) => node?.[key], tree)

const manifest = {
  schemaVersion: 2,
  apiVersion: '^2.0.0',
  id: 'acme.rehearsal',
  name: 'Rehearsal',
  version: '1.0.0',
  publisher: 'acme',
  marketplace: { description: 'Example package', license: 'MIT' },
  permissions: { system: ['ui', 'groupChat'] },
  contributes: { views: [{ id: 'main', kind: 'custom', location: 'window', title: 'Rehearsal', entry: 'index.html' }] },
}

describe('groupChat disclosure', () => {
  it('is a high-risk clause of its own', () => {
    const disclosure = computeDisclosure(manifest as never)
    expect(disclosure.summary.clauses).toContainEqual({ key: 'groupChat', params: {} })
    expect(disclosure.risk.reasons).toContainEqual({ key: 'system.groupChat', level: 'high' })
    expect(disclosure.risk.level).toBe('high')
  })

  it('has the approved install text in zh-TW and en-US', () => {
    expect(read('zh-TW').pluginDisclosure.summary.groupChat).toBe(
      '可以建立群組對話並擔任主持人：讀取這些群組裡的完整對話、替成員排發言順序、把說明和提醒送給群組裡的 AI。只能操作它自己建立的群組。',
    )
    expect(read('en-US').pluginDisclosure.summary.groupChat).toBe(
      'Can create group chats and moderate them: read everything said in those chats, set who speaks next, and send notes and reminders to the AIs in them. Only chats it created.',
    )
  })

  it('is worded in all 11 locales, translated', () => {
    expect(locales).toHaveLength(11)
    const english = read('en-US')
    for (const locale of locales) {
      const tree = read(locale)
      for (const path of KEYS) {
        const text = at(tree, path)
        expect(typeof text === 'string' && text.length > 0, `${locale} ${path.join('.')}`).toBe(true)
        if (locale !== 'en-US') expect(text, `${locale} ${path.join('.')}`).not.toBe(at(english, path))
      }
    }
  })

  it('puts a no-break space before a French colon', () => {
    const fr = read('fr-FR')
    for (const path of KEYS) {
      const text = at(fr, path) as string
      expect(text, path.join('.')).not.toMatch(/(^|[^ ]):/)
    }
  })
})
