// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// happy-dom lays nothing out: these are narrow source-text checks on the styles.
const read = (file: string): string => readFileSync(resolve(process.cwd(), 'src/renderer/src/components', file), 'utf8')
const block = (source: string, selector: string): string => {
  const at = source.indexOf(`\n${selector} {`)
  return at < 0 ? '' : source.slice(at, source.indexOf('}', at) + 1)
}

describe('a change card on its pane, taller than the room it has there', () => {
  it('keeps its buttons at the bottom of what shows, the rest scrolling above them', () => {
    const actions = block(read('ChangeRequestCard.vue'), '.cr-pane .cr-actions')
    expect(actions).toContain('position: sticky;')
    expect(actions).toContain('bottom: 0;')
    expect(actions).toContain('background:')
  })

  it('gives the cards the room they had, or 160px in a short pane, and leaves the bell\'s cards as they are', () => {
    const list = block(read('TerminalPane.vue'), '.pane-change-list')
    expect(list).toContain('max-height: max(60%, 160px);')
    expect(list).toContain('overflow-y: auto;')
    expect(block(read('ChangeRequestCard.vue'), '.cr-bell .cr-actions')).toBe('')
  })

  // The buttons are at the bottom of the cards: past the bottom of the pane they are cut off.
  it('ends inside the pane however short it is: first the header gives way, down to the name, then the cards', () => {
    const pane = read('TerminalPane.vue')
    // Both ends are tied to the pane, over the grid's layout bar.
    expect(block(pane, '.pane-change-requests')).toContain('inset: 0 8px;')
    expect(block(pane, '.pane-change-requests')).toContain('flex-direction: column;')
    const header = block(pane, '.pane-change-requests::before')
    expect(header).toContain('flex: 0 100000 var(--change-top);')
    expect(header).toContain('min-height: var(--change-name-bottom);')
    expect(block(pane, '.pane-change-list')).toContain('min-height: 0;')
    expect(block(pane, '.pane-change-list')).toContain('margin-bottom: 44px;')
    // What the header still shows can be pressed.
    expect(block(pane, '.pane-change-requests')).toContain('pointer-events: none;')
    expect(block(pane, '.pane-change-list')).toContain('pointer-events: auto;')
  })
})
