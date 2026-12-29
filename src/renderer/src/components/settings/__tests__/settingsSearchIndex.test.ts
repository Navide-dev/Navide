// @vitest-environment node
// The Settings search finds single settings through SETTINGS_ROW_INDEX. A row
// left out of it is silently unsearchable, so every <SettingRow> whose title is
// a literal message key has to be listed, and every listed key has to exist.
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { SETTINGS_ROW_INDEX } from '../settingsSearchIndex'

const root = resolve(process.cwd(), 'src/renderer/src')
const localesDir = join(root, 'i18n/locales')

// Rows whose title takes a parameter: the text on screen depends on the
// machine, so the search could not find the row by it.
const NOT_INDEXED = new Set([
  'settings.app-lock.reset-with-system',
  'settings.app-lock.forgot-manual-title',
])

function vueFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name)
    if (statSync(path).isDirectory()) return name === '__tests__' ? [] : vueFiles(path)
    return name.endsWith('.vue') ? [path] : []
  })
}

/** The literal title key of each `<SettingRow …>` tag in `source`. */
function rowTitleKeys(source: string): string[] {
  const keys: string[] = []
  for (const part of source.split('<SettingRow').slice(1)) {
    // The opening tag ends at the first `>` outside a quoted attribute value.
    const tag = part.replace(/"[^"]*"/g, (value) => value.replace(/>/g, ' '))
    const end = tag.indexOf('>')
    // A key built at run time ('settings.nav.' + scope) is not a fixed title.
    const match = /:title="\$?t\('([^']+)'\s*[,)]/.exec(part.slice(0, end))
    if (match) keys.push(match[1])
  }
  return keys
}

function lookup(messages: unknown, key: string): unknown {
  return key.split('.').reduce<unknown>((node, step) => (node as Record<string, unknown> | undefined)?.[step], messages)
}

describe('settings search index', () => {
  it('lists every settings row that has a fixed title', () => {
    const indexed = new Set(SETTINGS_ROW_INDEX.map((entry) => entry.title))
    const missing = vueFiles(root)
      .flatMap((file) => rowTitleKeys(readFileSync(file, 'utf8')).map((key) => ({ file, key })))
      .filter(({ key }) => !indexed.has(key) && !NOT_INDEXED.has(key))
    expect(missing).toEqual([])
  })

  it('covers the limit rows', () => {
    const titles = SETTINGS_ROW_INDEX.map((entry) => entry.title)
    expect(titles).toContain('settings.limits.file-tree-batch')
    expect(titles).toContain('settings.limits.arena-max')
    expect(titles).toContain('settings.limits.plugin-network-timeout')
  })

  it('names only keys that exist in every language', () => {
    for (const file of readdirSync(localesDir).filter((name) => name.endsWith('.json'))) {
      const messages = JSON.parse(readFileSync(join(localesDir, file), 'utf8'))
      for (const entry of SETTINGS_ROW_INDEX) {
        for (const key of [entry.title, entry.description, entry.section, entry.also]) {
          if (key) expect(typeof lookup(messages, key), `${file} ${key}`).toBe('string')
        }
      }
    }
  })
})
