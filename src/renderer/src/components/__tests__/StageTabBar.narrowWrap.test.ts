import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

// With an open side panel and several panes the stage can be ~220px wide. The
// view controls (the actions slot) do not shrink, so on one line they squeezed
// the run-group tabs to nothing. happy-dom does no layout, so this pins the CSS
// that moves the controls to a second line instead.

const source = readFileSync(join(__dirname, '../StageTabBar.vue'), 'utf8')
const style = source.slice(source.indexOf('<style'))

describe('StageTabBar – narrow stage', () => {
  it('is a size container, so it can react to its own width', () => {
    expect(style).toMatch(/\.stage-tab-bar \{[^}]*container: stage-tab-bar \/ inline-size;/)
  })

  it('wraps the actions below the tabs when narrow, keeping the tabs a full line', () => {
    const at = style.indexOf('@container stage-tab-bar (max-width: 420px)')
    expect(at).toBeGreaterThan(-1)
    const block = style.slice(at, style.indexOf('\n}\n', at))
    expect(block).toMatch(/\.stage-tab-row \{ flex-wrap: wrap; height: auto; \}/)
    expect(block).toMatch(/\.stage-tab-scroll \{ flex-basis: 100%; height: 36px; \}/)
  })

  it('keeps the tabs and the actions in one row element', () => {
    expect(source).toMatch(/<div class="stage-tab-row">\s*<div class="stage-tab-scroll"/)
  })
})
