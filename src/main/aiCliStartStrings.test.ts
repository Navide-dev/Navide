import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { SUPPORTED_LOCALES } from './hostLocale'
import { AI_CLI_START_NEEDS_PRESS_STRINGS, AI_CLI_START_WAITS_STRINGS, aiCliStartNeedsPress, aiCliStartWaits } from './aiCliStartStrings'

const CARD = join(__dirname, '../../backend/agent_team_backend')

describe('aiCliStartWaits', () => {
  it.each(SUPPORTED_LOCALES)('names the button as the card does in %s', (locale) => {
    // The card's own words: question, meaning, warning, Start, Cancel, afterwards.
    const button = { 'zh-TW': '啟動', 'en-US': 'Start' }[locale as string] ??
      JSON.parse(readFileSync(join(CARD, `change_gate_locales/${locale}.json`), 'utf8'))._FOLDER_START['folder.start'][3]
    const line = AI_CLI_START_WAITS_STRINGS[locale] ?? ''
    if (locale === 'en-US') expect(line).toContain(`press ${button} on`)
    else expect(line.match(/[「“„«‘]\s?(.+?)\s?[」”“»’]/)?.[1]).toBe(button)
    expect(aiCliStartWaits(locale)).toBe(AI_CLI_START_WAITS_STRINGS[locale])
  })

  it('is in English for a language it has no line for', () => {
    expect(aiCliStartWaits('xx-XX')).toBe(AI_CLI_START_WAITS_STRINGS['en-US'])
  })
})

describe('aiCliStartNeedsPress', () => {
  it.each(SUPPORTED_LOCALES)('says of the key what the rest of Navide says in %s', (locale) => {
    const all = JSON.parse(readFileSync(join(__dirname, `../renderer/src/i18n/locales/${locale}.json`), 'utf8'))
    const said = JSON.stringify(all).match(/"agents-not-allowed":"([^"]+)"/)![1]!
    const line = AI_CLI_START_NEEDS_PRESS_STRINGS[locale] ?? ''
    // The Korean one is a label there and a sentence here.
    expect(line.replaceAll('’', "'")).toContain(said.replaceAll('’', "'").replace(/않음$/, '않'))
    expect(aiCliStartNeedsPress(locale)).toBe(line)
  })
})
