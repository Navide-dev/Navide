import { describe, it, expect } from 'vitest'
import { paletteColor, readStyledScreen, styledRow, trimScreenRows, type CellLike, type LineLike, type ScreenSource } from '../liveScreenRows'

interface FakeCell {
  ch: string
  width?: number
  fg?: number | 'rgb'
  rgb?: number
  bg?: number
  bold?: boolean
  inverse?: boolean
  dim?: boolean
}

function cell(c: FakeCell): CellLike {
  return {
    getChars: () => c.ch,
    getWidth: () => c.width ?? 1,
    isFgDefault: () => c.fg === undefined,
    isFgPalette: () => typeof c.fg === 'number',
    isFgRGB: () => c.fg === 'rgb',
    getFgColor: () => (c.fg === 'rgb' ? c.rgb ?? 0 : c.fg ?? 0),
    isBgDefault: () => c.bg === undefined,
    isBgPalette: () => c.bg !== undefined,
    isBgRGB: () => false,
    getBgColor: () => c.bg ?? 0,
    isBold: () => (c.bold ? 1 : 0),
    isItalic: () => 0,
    isDim: () => (c.dim ? 1 : 0),
    isUnderline: () => 0,
    isInverse: () => (c.inverse ? 1 : 0),
    isInvisible: () => 0,
    isStrikethrough: () => 0,
  }
}

function line(cells: FakeCell[]): LineLike {
  return { getCell: (x) => (x < cells.length ? cell(cells[x]) : undefined) }
}

const plain = (s: string): FakeCell[] => [...s].map((ch) => ({ ch }))
const theme = { foreground: '#fff', background: '#000', red: '#f00', brightRed: '#f88' }

describe('styledRow', () => {
  it('groups cells that share a style into one run', () => {
    const row = styledRow(line([...plain('ab'), { ch: 'c', fg: 1 }, { ch: 'd', fg: 1 }]), 4, theme)
    expect(row.runs).toEqual([{ text: 'ab', style: '' }, { text: 'cd', style: 'color:#f00' }])
  })

  it('draws bold base colours bright, as xterm does', () => {
    expect(styledRow(line([{ ch: 'x', fg: 1, bold: true }]), 1, theme).runs[0].style).toBe('color:#f88;font-weight:bold')
  })

  it('swaps colours for inverse cells — a TUI menu highlight', () => {
    expect(styledRow(line([{ ch: '❯', inverse: true }]), 1, theme).runs[0].style).toBe('color:#000;background:#fff')
  })

  it('reads RGB colours', () => {
    expect(styledRow(line([{ ch: 'x', fg: 'rgb', rgb: 0x12ab34 }]), 1, theme).runs[0].style).toBe('color:#12ab34')
  })

  it('skips the trailing half of a wide character', () => {
    expect(styledRow(line([{ ch: '中', width: 2 }, { ch: '', width: 0 }, { ch: 'a' }]), 3, theme).runs[0].text).toBe('中a')
  })

  it('drops trailing default blanks but keeps a styled bar', () => {
    expect(styledRow(line(plain('ab   ')), 5, theme).runs).toEqual([{ text: 'ab', style: '' }])
    const bar = styledRow(line([...plain('a'), { ch: ' ', bg: 1 }, { ch: ' ' }]), 3, theme)
    expect(bar.runs).toEqual([{ text: 'a', style: '' }, { text: ' ', style: 'background:#f00' }])
  })

  it('gives equal rows equal signatures and a restyled row a new one', () => {
    const a = styledRow(line(plain('model')), 5, theme)
    expect(styledRow(line(plain('model')), 5, theme).sig).toBe(a.sig)
    expect(styledRow(line([...plain('mode'), { ch: 'l', inverse: true }]), 5, theme).sig).not.toBe(a.sig)
  })
})

describe('readStyledScreen', () => {
  it('reads the viewport rows from baseY, not the scrollback', () => {
    const lines = [line(plain('old')), line(plain('top')), line(plain('bottom'))]
    const term: ScreenSource = { rows: 2, cols: 6, options: { theme }, buffer: { active: { baseY: 1, getLine: (y) => lines[y] } } }
    expect(readStyledScreen(term).map((r) => r.runs.map((x) => x.text).join(''))).toEqual(['top', 'bottom'])
  })
})

describe('trimScreenRows', () => {
  it('drops blank rows at both ends only', () => {
    const rows = [line([]), line(plain('a')), line([]), line(plain('b')), line([])].map((l) => styledRow(l, 2, theme))
    expect(trimScreenRows(rows).map((r) => r.runs.length)).toEqual([1, 0, 1])
  })
})

describe('paletteColor', () => {
  it('maps the 256-colour cube and greys', () => {
    expect(paletteColor(16, theme)).toBe('#000000')
    expect(paletteColor(196, theme)).toBe('#ff0000')
    expect(paletteColor(232, theme)).toBe('#080808')
    expect(paletteColor(4, {})).toBe('#3465a4')
  })
})
