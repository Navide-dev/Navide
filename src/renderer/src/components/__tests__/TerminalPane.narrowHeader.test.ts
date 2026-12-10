import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

// The CLI header has one layout at every width: every badge and control keeps
// its place and what does not fit wraps onto the next line, so nothing is
// folded behind a menu or cut off. happy-dom does no layout, so this applies
// the header's container queries for each width by hand and checks that they
// change nothing about the CLI row, and that the account badge folds by its
// own steps only.

const pane = readFileSync(join(__dirname, '../TerminalPane.vue'), 'utf8')
const badge = readFileSync(join(__dirname, '../UsageBadge.vue'), 'utf8')
const styleOf = (src: string): string => src.slice(src.indexOf('<style'))

// The header's container is the pane minus its 1px borders and the header's
// 12px + 52px side padding.
const containerWidth = (paneWidth: number): number => paneWidth - 2 - 12 - 52

interface Rule { selector: string; body: string }

/** Top-level rules plus the rules of every `cli-pane-header` query that
 *  matches a header `width` wide, in source order. */
function rulesAt(style: string, width: number): Rule[] {
  const rules: Rule[] = []
  let i = style.indexOf('>') + 1
  const end = style.lastIndexOf('</style>')
  const take = (from: number, to: number): void => {
    const re = /([^{}]+)\{([^{}]*)\}/g
    const chunk = style.slice(from, to)
    for (const m of chunk.matchAll(re)) {
      const selector = m[1].replace(/\/\*[\s\S]*?\*\//g, '').trim()
      if (selector) rules.push({ selector, body: m[2] })
    }
  }
  while (i < end) {
    const at = style.indexOf('@container', i)
    if (at < 0 || at > end) { take(i, end); break }
    take(i, at)
    const open = style.indexOf('{', at)
    let depth = 1
    let j = open + 1
    while (depth > 0) {
      if (style[j] === '{') depth++
      else if (style[j] === '}') depth--
      j++
    }
    const head = style.slice(at, open)
    const max = /cli-pane-header \(max-width: (\d+)px\)/.exec(head)
    if (max && width <= Number(max[1])) take(open + 1, j - 1)
    i = j
  }
  return rules
}

function decl(rules: Rule[], selector: string, prop: string): string | undefined {
  let value: string | undefined
  for (const r of rules) {
    if (!r.selector.split(',').map((s) => s.trim()).includes(selector)) continue
    for (const m of r.body.matchAll(new RegExp(`(?:^|[;\\s])${prop}:\\s*([^;]+);`, 'g'))) value = m[1].trim()
  }
  return value
}

const ROW = '.pane:not(.pane-agent) .header-main'
const CONTROLS = ['.role-chip', ':deep(.ps-anchor)', '.multi-answer-btn', '.rich-toggle', '.readback-toggle', '.muted-inline']

describe.each([218, 428, 860, 1280])('TerminalPane – CLI header in a %ipx pane', (paneWidth) => {
  const width = containerWidth(paneWidth)
  const rules = rulesAt(styleOf(pane), width)
  const badgeRules = rulesAt(styleOf(badge), width)

  it('wraps the row instead of clipping it', () => {
    expect(decl(rules, ROW, 'flex-wrap')).toBe('wrap')
    expect(decl(rules, ROW, 'overflow')).toBeUndefined()
    expect(decl(rules, ROW, 'height')).toBeUndefined()
  })

  it('keeps every control in place', () => {
    for (const c of CONTROLS) expect(decl(rules, `${ROW} > ${c}`, 'display')).toBeUndefined()
    expect(pane).not.toContain('header-more')
  })

  // The account badge keeps its own width steps: the name shrinks to its
  // first character, then the trailing note goes, then the name; the figure
  // always shows.
  it('keeps the account figure, folding the badge by its own width steps', () => {
    const hides = rules.filter((r) => /usage-badge/.test(r.selector) && /display:\s*none/.test(r.body))
    expect(hides).toEqual([])
    expect(decl(badgeRules, '.usage-badge-num', 'display')).not.toBe('none')
    expect(decl(badgeRules, '.usage-badge-name-text', 'display')).toBe(width <= 360 ? 'none' : undefined)
    expect(decl(badgeRules, '.usage-badge small', 'display')).toBe(width <= 300 ? 'none' : undefined)
    expect(decl(badgeRules, '.usage-badge-name', 'display') === 'none').toBe(width <= 200)
  })
})

describe('TerminalPane – CLI header layout', () => {
  it('has no width-dependent rule for the CLI row', () => {
    const queries = [...styleOf(pane).matchAll(/@container cli-pane-header[^{]*\{/g)].map((m) => m.index ?? 0)
    for (const at of queries) {
      const body = styleOf(pane).slice(at, styleOf(pane).indexOf('\n}', at))
      expect(body).not.toContain('.pane:not(.pane-agent) .header-main')
    }
  })

  it('ends a line-long notice in an ellipsis rather than overflowing', () => {
    const rules = rulesAt(styleOf(pane), containerWidth(218))
    expect(decl(rules, `${ROW} > *`, 'max-width')).toBe('100%')
    expect(decl(rules, `${ROW} > .stuck-inline`, 'text-overflow')).toBe('ellipsis')
  })
})
