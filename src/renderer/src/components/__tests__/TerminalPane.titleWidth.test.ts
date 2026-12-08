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

describe('TerminalPane – CLI header never overlaps or clips a word', () => {
  const block = (q: string): string => {
    const at = style.lastIndexOf(`@container cli-pane-header (max-width: ${q})`)
    expect(at, `container query ${q} not found`).toBeGreaterThan(-1)
    return style.slice(at, style.indexOf('\n}\n', at))
  }

  it('keeps every element in its own order: no width reorders the row', () => {
    expect(style).not.toMatch(/\.pane:not\(\.pane-agent\) \.header-main > [^{]*\{[^}]*\border:/)
  })

  it('turns the status into a dot and the queue into its count when words do not fit', () => {
    const narrow = block('300px')
    expect(narrow).toMatch(/> \.status \{[^}]*border-radius: 50%;[^}]*background: currentColor;/)
    expect(narrow).toMatch(/> \.queued-inline::before \{ content: attr\(data-n\);/)
  })

  it('wraps in the same order when the name and the controls cannot share one line', () => {
    const tiny = block('140px')
    expect(tiny).toMatch(/\.header-main \{[^}]*flex-wrap: wrap;[^}]*height: auto; \}/)
    for (const control of ['.role-chip', '.ps-anchor', '.multi-answer-btn', '.rich-toggle', '.readback-toggle', '.muted-inline']) {
      expect(tiny, `${control} must stay in the row`).toMatch(new RegExp(`:not\\([^)]*\\${control}[,)]`))
    }
  })
})
