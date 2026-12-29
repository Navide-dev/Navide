// Menus and dialogs the main process shows keep their texts in tables by
// language, next to the code that shows them. HostStringTable requires only
// three languages, so a missing one compiles and the reader gets English.
import { readdirSync, readFileSync } from 'node:fs'
import { join, relative, resolve } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'
import { isEnglishPhrase } from '../../tests/support/englishPhrase'
import { SUPPORTED_LOCALES } from './hostLocale'

const ROOT = resolve('src/main')

/** Texts that stay English in every language, as "file: key", with the reason. */
const KEPT_ENGLISH: Record<string, string> = {
  'menuStrings.ts: developers.build-for-navide': 'the name of a programme'
}

interface Table {
  file: string
  line: number
  locales: Map<string, ts.Expression>
}

function unwrap(node: ts.Expression): ts.Expression {
  while (ts.isAsExpression(node) || ts.isSatisfiesExpression(node) || ts.isParenthesizedExpression(node)) node = node.expression
  return node
}

function propertyName(name: ts.PropertyName): string {
  return ts.isIdentifier(name) || ts.isStringLiteralLike(name) || ts.isNumericLiteral(name) ? name.text : name.getText()
}

/** Every object literal keyed by en-US and at least one other language. */
function tablesIn(file: string, code: string): Table[] {
  const source = ts.createSourceFile(file, code, ts.ScriptTarget.Latest, true)
  const found: Table[] = []
  const visit = (node: ts.Node): void => {
    if (ts.isObjectLiteralExpression(node)) {
      const locales = new Map<string, ts.Expression>()
      for (const property of node.properties) {
        if (!ts.isPropertyAssignment(property)) continue
        const name = propertyName(property.name)
        if ((SUPPORTED_LOCALES as readonly string[]).includes(name)) locales.set(name, unwrap(property.initializer))
      }
      if (locales.has('en-US') && locales.size > 1) {
        found.push({ file, line: source.getLineAndCharacterOfPosition(node.getStart()).line + 1, locales })
      }
    }
    ts.forEachChild(node, visit)
  }
  visit(source)
  return found
}

/** The entries of one language: nested keys and list positions as one path. */
function entries(node: ts.Expression, path = '', out = new Map<string, ts.Node>()): Map<string, ts.Node> {
  const under = (key: string | number): string => (path ? `${path}.${key}` : String(key))
  if (ts.isObjectLiteralExpression(node)) {
    for (const property of node.properties) {
      if (ts.isPropertyAssignment(property)) entries(unwrap(property.initializer), under(propertyName(property.name)), out)
      else out.set(under(property.name ? propertyName(property.name) : property.getText()), property)
    }
  } else if (ts.isArrayLiteralExpression(node)) {
    node.elements.forEach((element, index) => entries(unwrap(element), under(index), out))
  } else {
    out.set(path, node)
  }
  return out
}

/** Every text an entry can show; a value put into a template reads as a space. */
function textsOf(node: ts.Node, out: string[] = []): string[] {
  if (ts.isStringLiteralLike(node)) out.push(node.text)
  if (ts.isTemplateExpression(node)) {
    out.push([node.head.text, ...node.templateSpans.map((span) => span.literal.text)].join(' '))
  }
  ts.forEachChild(node, (child) => { textsOf(child, out) })
  return out
}

const at = (table: Table): string => `${table.file}:${table.line}`

function missingLanguages(table: Table): string[] {
  return SUPPORTED_LOCALES.filter((locale) => !table.locales.has(locale)).map((locale) => `${at(table)} ${locale}`)
}

/** Entries a language has and another lacks. An en-US entry that only names a
 *  shared table (legal: LEGAL_LABELS) stands for whatever is under that key. */
function differingEntries(table: Table): string[] {
  const en = entries(table.locales.get('en-US')!)
  const elsewhere = [...en].filter(([, node]) => ts.isIdentifier(node)).map(([key]) => key)
  const shared = (key: string): boolean => elsewhere.some((name) => key === name || key.startsWith(`${name}.`))
  const all = new Set([...table.locales.values()].flatMap((node) => [...entries(node).keys()]))
  return [...table.locales].flatMap(([locale, node]) => {
    const own = entries(node)
    return [...all]
      .filter((key) => !own.has(key) && !(shared(key) && (locale === 'en-US' || elsewhere.includes(key))))
      .map((key) => `${at(table)} ${locale} ${key}`)
  })
}

function englishLeft(table: Table): Array<{ entry: string; where: string }> {
  const en = entries(table.locales.get('en-US')!)
  return [...table.locales].filter(([locale]) => locale !== 'en-US').flatMap(([locale, node]) =>
    [...entries(node)]
      .filter(([key, entry]) => {
        const english = en.has(key) ? textsOf(en.get(key)!) : []
        return textsOf(entry).some((text) => english.some((enText) => isEnglishPhrase(text, enText)))
      })
      .map(([key]) => ({ entry: `${table.file}: ${key}`, where: `${at(table)} ${locale} ${key}` })))
}

function sourceFiles(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((item) => {
    const path = join(dir, item.name)
    if (item.isDirectory()) return sourceFiles(path)
    return /\.ts$/.test(item.name) && !/\.(test|d)\.ts$/.test(item.name) ? [path] : []
  })
}

const tables = sourceFiles(ROOT)
  .map((path) => ({ file: relative(ROOT, path).split('\\').join('/'), code: readFileSync(path, 'utf8') }))
  .filter(({ code }) => code.includes("'en-US':"))
  .flatMap(({ file, code }) => tablesIn(file, code))

describe('texts the main process shows', () => {
  it('finds the tables', () => {
    const files = new Set(tables.map((table) => table.file))
    for (const file of [
      'menuStrings.ts', 'dialogStrings.ts', 'context-menu.ts', 'pluginReviewPrompts.ts', 'browserAgentStrings.ts', 'builtinPluginStrings.ts',
      'plugins/pluginDigestBlock.ts', 'plugins/pluginUserConsent.ts', 'plugins/aiCliDispatch.ts',
      'plugins/developerPublishConfirm.ts', 'plugins/pluginLocalInstall.ts', 'plugins/pluginThirdPartyBackends.ts',
      'webCredentials/credentialPromptStrings.ts'
    ]) expect(files, file).toContain(file)
  })

  it('exist in every language', () => {
    expect(tables.flatMap(missingLanguages)).toEqual([])
  })

  it('have the same entries in every language', () => {
    expect(tables.flatMap(differingEntries)).toEqual([])
  })

  it('leave no English sentence in another language', () => {
    expect(tables.flatMap(englishLeft).filter(({ entry }) => !(entry in KEPT_ENGLISH)).map(({ where }) => where)).toEqual([])
  })

  it('keeps only exceptions that are still needed', () => {
    const needed = new Set(tables.flatMap(englishLeft).map(({ entry }) => entry))
    expect(Object.keys(KEPT_ENGLISH).filter((entry) => !needed.has(entry))).toEqual([])
  })
})

describe('the checks themselves', () => {
  const table = (code: string): Table => {
    const [found] = tablesIn('sample.ts', code)
    expect(found).toBeDefined()
    return found!
  }

  it('name each missing language', () => {
    const missing = missingLanguages(table(`const T = { 'en-US': 'Close', 'zh-TW': '關閉' }`))
    expect(missing).toHaveLength(SUPPORTED_LOCALES.length - 2)
    expect(missing).toContain('sample.ts:1 de-DE')
  })

  it('see a missing entry, also inside a list', () => {
    expect(differingEntries(table(`const T = {
      'en-US': { a: 'One', b: ['Yes', 'No'] }, 'zh-TW': { a: '一', b: ['是'] }, 'ja-JP': { b: ['はい', 'いいえ'] }
    }`))).toEqual(['sample.ts:1 zh-TW b.1', 'sample.ts:1 ja-JP a'])
  })

  it('take an English entry kept in a shared table, but not a language that lacks one of its keys', () => {
    expect(differingEntries(table(`const T = {
      'en-US': { legal: LABELS }, 'zh-TW': { legal: { a: '一', b: '二' } }, 'ja-JP': { legal: { a: '一' } }
    }`))).toEqual(['sample.ts:1 ja-JP legal.b'])
  })

  it('see an English sentence in a plain text, a template and one arm of a choice', () => {
    const left = englishLeft(table(`const T = {
      'en-US': { a: 'Close the window now', b: (n) => \`Move \${n} open panes here\`, c: (n) => n === 1 ? 'One agent is running' : 'Some are running here', d: 'Git Remote' },
      'fr-FR': { a: 'Close the window now', b: (n) => \`Move \${n} open panes here\`, c: (n) => n === 1 ? 'Un agent' : 'Some are running here', d: 'Git Remote' }
    }`))
    expect(left.map(({ entry }) => entry)).toEqual(['sample.ts: a', 'sample.ts: b', 'sample.ts: c'])
  })
})
