import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

// Three panes in an 860px window are 218px wide each; two are 428px. At those
// widths the CLI header once pushed the account quota out of the row and
// squeezed the pane name to zero width. happy-dom does no layout, so this
// applies the header's container queries for each width by hand and checks
// what they leave: the quota shown and ranked right after the name, the name
// with a floor above zero, and the row clipped inside the header so nothing
// runs under the corner buttons, with "…" and the chat button kept on the line.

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

describe.each([218, 428])('TerminalPane – CLI header in a %ipx pane', (paneWidth) => {
  const width = containerWidth(paneWidth)
  const rules = rulesAt(styleOf(pane), width)
  const badgeRules = rulesAt(styleOf(badge), width)

  it('keeps the account quota in the row, ranked right after the name', () => {
    const hides = rules.filter((r) => /usage-badge/.test(r.selector) && /display:\s*none/.test(r.body))
    expect(hides).toEqual([])
    expect(decl(badgeRules, '.usage-badge', 'display')).not.toBe('none')
    expect(decl(badgeRules, '.usage-badge-num', 'display')).not.toBe('none')
    expect(decl(rules, `${ROW} > :deep(.usage-badge)`, 'order')).toBe('1')
    expect(decl(rules, `${ROW} > *`, 'order')).toBe('4')
    // The quota never shrinks away: it keeps its own width.
    expect(decl(badgeRules, '.usage-badge', 'flex-shrink')).toBe('0')
  })

  it('gives the pane name a floor above zero, cut with …', () => {
    const floor = decl(rules, `${ROW} > .title`, 'min-width')
    expect(floor).toBeDefined()
    expect(floor).not.toMatch(/^0/)
    expect(floor).toMatch(/\d+em/)
    expect(decl(rules, '.title', 'text-overflow')).toBe('ellipsis')
    expect(decl(rules, `${ROW} > .title`, 'order')).toBe('0')
  })

  it('clips the row inside the header and keeps "…" and the chat button on the line', () => {
    expect(decl(rules, ROW, 'overflow')).toBe('hidden')
    expect(decl(rules, ROW, 'min-width')).toBe('0')
    expect(decl(rules, `.pane:not(.pane-agent) .header-more`, 'display')).toBe('inline-flex')
    expect(decl(rules, `${ROW} > .header-more`, 'order')).toBe('1')
    expect(decl(rules, `${ROW} > :deep(.pane-channel)`, 'order')).toBe('2')
    // The view toggle and the other controls fold behind "…" instead of being cut.
    expect(decl(rules, `${ROW} > .rich-toggle`, 'display')).toBe('none')
    // In the 218px pane the quota drops its trailing note so the chat button
    // still fits on the line (measured in dev web: it wrapped out otherwise).
    if (paneWidth === 218) expect(decl(badgeRules, '.usage-badge small', 'display')).toBe('none')
  })
})

describe('TerminalPane – CLI header in a wide pane', () => {
  it.each([1200, 601])('keeps every control in place in a %ipx header', (width) => {
    const rules = rulesAt(styleOf(pane), width)
    expect(decl(rules, `${ROW} > .rich-toggle`, 'display')).toBeUndefined()
    expect(decl(rules, '.header-more', 'display')).toBe('none')
  })

  it('folds the controls behind "…" from a 600px header down', () => {
    const rules = rulesAt(styleOf(pane), 600)
    expect(decl(rules, `${ROW} > .rich-toggle`, 'display')).toBe('none')
    expect(decl(rules, `.pane:not(.pane-agent) .header-more`, 'display')).toBe('inline-flex')
  })
})

describe('TerminalPane – quota when only the name and "…" fit', () => {
  it('keeps the quota next to "…"', () => {
    const rules = rulesAt(styleOf(pane), 120)
    const hide = rules.find((r) => r.selector.includes(':not(.pipe-tag') && /display:\s*none/.test(r.body))
    expect(hide?.selector).toContain('.usage-badge')
  })
})
