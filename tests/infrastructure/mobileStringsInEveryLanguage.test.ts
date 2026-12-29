// The phone apps are not built or tested with the desktop app, so this only
// reads their language files: a text added in one language alone shows English.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { isEnglishPhrase } from '../support/englishPhrase'

const ANDROID = 'apps/android/app/src/main/res'
const ANDROID_LANGUAGES = ['de', 'es', 'fr', 'ja', 'ko', 'pt-rBR', 'ru', 'vi', 'zh-rCN', 'zh-rTW']
const IOS_FILES = [
  'apps/ios/Navide/Resources/Localizable.xcstrings',
  'apps/ios/Navide/Resources/InfoPlist.xcstrings',
  'apps/ios/Shared/Widget.xcstrings'
]
const IOS_LANGUAGES = ['de', 'es', 'fr', 'ja', 'ko', 'pt-BR', 'ru', 'vi', 'zh-Hans', 'zh-Hant']

/** The product name: written once, the same in every language. */
const NAME_ONLY = new Set(['app_name'])

type Texts = Map<string, string>

function androidTexts(folder: string): Texts {
  const xml = readFileSync(resolve(ANDROID, folder, 'strings.xml'), 'utf8')
  return new Map([...xml.matchAll(/<string name="([^"]+)"[^>]*>([\s\S]*?)<\/string>/g)].map(([, key, text]) => [key!, text!]))
}

function iosTexts(file: string, language: string): Texts {
  const { strings } = JSON.parse(readFileSync(resolve(file), 'utf8')) as {
    strings: Record<string, { localizations?: Record<string, { stringUnit?: { value: string } }> }>
  }
  return new Map(Object.entries(strings).flatMap(([key, entry]) => {
    const value = entry.localizations?.[language]?.stringUnit?.value
    return value === undefined ? [] : [[key, value] as [string, string]]
  }))
}

function check(en: Texts, translated: Texts): void {
  const keys = [...en.keys()].filter((key) => !NAME_ONLY.has(key))
  expect(keys.length).toBeGreaterThan(0)
  expect(keys.filter((key) => !translated.get(key)?.trim()), 'missing').toEqual([])
  expect([...translated.keys()].filter((key) => !en.has(key)), 'not in English').toEqual([])
  expect(keys.filter((key) => isEnglishPhrase(translated.get(key)!, en.get(key)!)), 'still in English').toEqual([])
}

describe('Android texts', () => {
  const en = androidTexts('values')
  it.each(ANDROID_LANGUAGES)('are all in %s', (language) => check(en, androidTexts(`values-${language}`)))
})

describe.each(IOS_FILES)('iPhone texts in %s', (file) => {
  const en = iosTexts(file, 'en')
  it.each(IOS_LANGUAGES)('are all in %s', (language) => check(en, iosTexts(file, language)))
})
