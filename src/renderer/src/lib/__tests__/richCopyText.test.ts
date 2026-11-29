// @vitest-environment happy-dom
import { afterEach, describe, expect, it } from 'vitest'
import { markdownToHtml } from '../richTurns'
import { richCopyText } from '../richCopyText'

const MD = [
  'Intro line.',
  '',
  '- alpha',
  '- beta',
  '  - nested one',
  '  - nested two',
  '- gamma',
  '',
  '1. first',
  '2. second',
  '3. third',
  '',
  '> quoted',
  '',
  '```python',
  'def f():',
  '    return 1',
  '```',
  '',
  '| A | B |',
  '|---|---|',
  '| 1 | 2 |',
].join('\n')

function render(md: string): HTMLElement {
  const root = document.createElement('div')
  root.className = 'rich-reply'
  root.innerHTML = markdownToHtml(md, { copy: 'Copy' }).html
  document.body.appendChild(root)
  return root
}

function rangeOver(root: HTMLElement, from: string, to: string): Range {
  const texts: Text[] = []
  const tw = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
  for (let n = tw.nextNode(); n; n = tw.nextNode()) texts.push(n as Text)
  const a = texts.find((t) => t.data.includes(from))!
  const b = texts.find((t) => t.data.includes(to))!
  const r = document.createRange()
  r.setStart(a, a.data.indexOf(from))
  r.setEnd(b, b.data.indexOf(to) + to.length)
  return r
}

afterEach(() => { document.body.innerHTML = '' })

describe('richCopyText', () => {
  it('keeps bullets, nesting indent and numbers as the source has them', () => {
    const root = render(MD)
    expect(richCopyText(rangeOver(root, 'alpha', 'third'), root)).toBe(
      ['- alpha', '- beta', '  - nested one', '  - nested two', '- gamma', '', '1. first', '2. second', '3. third'].join('\n')
    )
  })

  it('numbers a part of an ordered list by its place in the list', () => {
    const root = render(MD)
    expect(richCopyText(rangeOver(root, 'second', 'third'), root)).toBe('2. second\n3. third')
  })

  it('copies code as written, without the code bar', () => {
    const root = render(MD)
    const r = document.createRange()
    r.selectNodeContents(root.querySelector('.rich-code')!)
    expect(richCopyText(r, root)).toBe('def f():\n    return 1')
  })

  it('keeps quote markers and table pipes', () => {
    const root = render(MD)
    expect(richCopyText(rangeOver(root, 'quoted', '2'), root)).toContain('> quoted')
    expect(richCopyText(rangeOver(root, 'A', '2'), root)).toBe('| A | B |\n| 1 | 2 |')
  })

  it('copies a reply selected whole as its original Markdown', () => {
    const root = render(MD)
    const r = document.createRange()
    r.selectNodeContents(root)
    expect(richCopyText(r, document.body, (el) => (el === root ? MD : null))).toBe(MD)
  })

  it('copies nothing for an empty selection', () => {
    const root = render(MD)
    const r = document.createRange()
    r.setStart(root, 0)
    expect(richCopyText(r, root)).toBe('')
  })
})
