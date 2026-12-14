import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// docs/en-US/glossary.md names the Navide Marketplace in each locale's own
// words: Navide 市集, Navide 市场, Navide マーケットプレイス, Navide 마켓플레이스.
// Only the Beta locales keep the English name.
const OWN_NAME: Record<string, string> = {
  'zh-TW': 'Navide 市集',
  'zh-CN': 'Navide 市场',
  'ja-JP': 'Navide マーケットプレイス',
  'ko-KR': 'Navide 마켓플레이스'
}

// The agent plugin request dialog's strings are renamed with the dialog's own
// change (feat/mcp-plugin-consent-tg-0258); drop this once that is merged.
const RENAMED_ELSEWHERE = 'plugin-request.'

function strings(value: unknown, path = ''): Array<[string, string]> {
  if (typeof value === 'string') return [[path, value]]
  if (value && typeof value === 'object') {
    return Object.entries(value).flatMap(([key, inner]) => strings(inner, path ? `${path}.${key}` : key))
  }
  return []
}

describe('the Navide Marketplace in the CJK locales', () => {
  for (const [locale, name] of Object.entries(OWN_NAME)) {
    it(`${locale} says ${name}, not the English name`, () => {
      const file = resolve(process.cwd(), `src/renderer/src/i18n/locales/${locale}.json`)
      const english = strings(JSON.parse(readFileSync(file, 'utf8')))
        .filter(([key, text]) => !key.startsWith(RENAMED_ELSEWHERE) && text.includes('Navide Marketplace'))
        .map(([key]) => key)
      expect(english).toEqual([])
    })
  }
})
