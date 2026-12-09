import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

// A short pane name must sit right next to the first badge after it. happy-dom
// does no layout, so this pins the CSS that decides it: the name's floor
// (min-width) outranks its max-content cap, and a fixed floor such as
// min(7em, 40%) held a four-character name at 7em, leaving a gap before the
// warning badge. The floor has to be capped by the name's own width.

const source = readFileSync(join(__dirname, '../TerminalPane.vue'), 'utf8')
const style = source.slice(source.indexOf('<style'))

function ruleBody(selector: string): string {
  const at = style.indexOf(`${selector} {`)
  expect(at, `rule ${selector} not found`).toBeGreaterThan(-1)
  return style.slice(at, style.indexOf('}', at))
}

function lastDecl(body: string, prop: string): string {
  const values = [...body.matchAll(new RegExp(`(?:^|[;{\\s])${prop}:\\s*([^;]+);`, 'g'))].map((m) => m[1].trim())
  expect(values.length, `${prop} missing`).toBeGreaterThan(0)
  return values[values.length - 1]
}

describe('TerminalPane – CLI header name width', () => {
  const body = ruleBody('.pane:not(.pane-agent) .header-main > .title')

  it('keeps a short name no wider than its text, so the next badge sits beside it', () => {
    const floor = lastDecl(body, 'min-width')
    expect(floor).toMatch(/^calc-size\(\s*max-content\s*,/)
    expect(floor).toMatch(/min\(\s*size\s*,/)
    expect(lastDecl(body, 'max-width')).toBe('max-content')
  })

  it('still keeps a readable floor for a long name, which ellipsizes', () => {
    expect(lastDecl(body, 'min-width')).toContain('7em')
    // The engine that cannot parse calc-size keeps the plain floor.
    expect(body).toMatch(/min-width:\s*min\(7em, 40%\);/)
  })
})

describe('TerminalPane – CLI header "…" in a narrow pane', () => {
  it('ranks the name and "…" ahead of every badge, so the row clips badges first', () => {
    expect(style).toMatch(/\.pane:not\(\.pane-agent\) \.header-main > \* \{ order: 4; \}/)
    expect(style).toMatch(/\.pane:not\(\.pane-agent\) \.header-main > \.header-more \{ order: 1; \}/)
    expect(style).toMatch(/\.pane:not\(\.pane-agent\) \.header-main > \.auto-name-mark \{ order: 0; \}/)
  })

  it('keeps only the name and "…" when they cannot share one line', () => {
    expect(style).toMatch(/\.header-main > :not\(\.pipe-tag, \.title, \.title-edit, \.header-more, \.usage-badge\) \{ display: none; \}/)
  })
})

describe('TerminalPane – CLI header never overlaps or clips a word', () => {
  const block = (q: string): string => {
    const at = style.lastIndexOf(`@container cli-pane-header (max-width: ${q})`)
    expect(at, `container query ${q} not found`).toBeGreaterThan(-1)
    return style.slice(at, style.indexOf('\n}\n', at))
  }

  it('wraps a badge that does not fit onto a hidden second line instead of cutting it', () => {
    expect(block('520px')).toMatch(/\.header-main \{ flex-wrap: wrap; align-content: flex-start; height: max\(calc\(var\(--font-3xs\) \+ 6px\), 1lh\); \}/)
    expect(block('520px')).toMatch(/\.header-main > \.queued-inline \{ order: 3; \}/)
  })

  it('turns the status into a dot and the queue into its count when words do not fit', () => {
    const narrow = block('300px')
    expect(narrow).toMatch(/> \.status \{[^}]*border-radius: 50%;[^}]*background: currentColor;/)
    expect(narrow).toMatch(/> \.queued-inline::before \{ content: attr\(data-n\);/)
  })

  it('keeps the waiting count on "…" when only the name and "…" remain', () => {
    const tiny = block('140px')
    expect(tiny).toMatch(/\.header-main \{[^}]*height: auto; \}/)
    expect(tiny).toMatch(/\.header-more\[data-queued\]::after \{[^}]*content: attr\(data-queued\);/)
    expect(tiny).toMatch(/:not\(:has\(> \.header-more\)\) > \.queued-inline \{ display: inline-block; \}/)
  })

  it('names what the row could not show in the "…" tip', () => {
    expect(source).toContain(':data-queued="queuedMessages || undefined"')
    expect(source).toContain(':data-n="queuedMessages"')
    expect(source).toMatch(/desc: hiddenBadgeText \|\| undefined/)
    expect(source).toContain('@mouseenter="collectHiddenBadges"')
  })
})
