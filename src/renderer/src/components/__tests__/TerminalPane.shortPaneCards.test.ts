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

describe('the cards at the bottom of a pane, in a short pane', () => {
  // The first is shared: remote and SSH disconnected, session not resumed, remote sign-in, failed and declined starts.
  it.each(['.remote-disconnected,\n.remote-login', '.withheld-command'])('%s ends over the grid\'s layout bar, stops at the pane\'s name and scrolls', (selector) => {
    const card = block(read('TerminalPane.vue'), selector)
    expect(card).toContain('bottom: 48px;')
    expect(card).toContain('max-height: calc(100% - 48px - 34px);')
    expect(card).toContain('overflow-y: auto;')
    expect(card).toContain('box-sizing: border-box;')
  })

  it('keeps their buttons at the bottom of what shows', () => {
    const actions = block(read('TerminalPane.vue'), '.remote-actions,\n.withheld-command-actions')
    expect(actions).toContain('position: sticky;')
    // At the edge of the card, over its 10px of padding: nothing shows under them.
    expect(actions).toContain('  bottom: -10px;')
    expect(actions).toContain('padding-bottom: 10px;')
    expect(actions).toContain('background: var(--bg-base);')
  })
})

describe('the newer conversation card in a short pane', () => {
  it('stays over the grid\'s layout bar, centred when there is room', () => {
    const source = read('NewerConversationCard.vue')
    expect(block(source, '.newer-layer')).toContain('flex-direction: column;')
    expect(block(source, '.newer-layer::before,\n.newer-layer::after')).toContain('flex: 1 1 0;')
    expect(source).toContain('\n.newer-layer::after { min-height: 36px; }')
    expect(block(source, '.newer-card')).toContain('min-height: 0;')
    expect(block(source, '.newer-card')).toContain('overflow-y: auto;')
  })

  it('keeps its buttons at the bottom of what shows', () => {
    const source = read('NewerConversationCard.vue')
    expect(block(source, '.newer-actions')).toContain('position: sticky;')
    expect(block(source, '.newer-actions')).toContain('background: var(--bg-base);')
    expect(block(source, '.newer-actions:last-child')).toContain('bottom: -14px; margin-bottom: -14px; padding-bottom: 14px;')
  })

  it('takes the room of the prompt over it, in a pane that is not opened again yet', () => {
    const source = read('RestoredPanePlaceholder.vue')
    expect(block(source, '.resume-prompt:has(+ .card-area)')).toContain('flex: 0 100000 auto; min-height: 0;')
    expect(block(source, '.card-area')).toContain('flex: 1 1 124px;')
  })
})
