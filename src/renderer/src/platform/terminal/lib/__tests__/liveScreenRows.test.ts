import { describe, it, expect } from 'vitest'
import { ensureContrast, paletteColor, readStyledScreen, styledRow, trimScreenRows, type CellLike, type LineLike, type ScreenSource } from '../liveScreenRows'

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
    getCode: () => c.ch.codePointAt(0) ?? 0,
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

describe('minimum contrast, as xterm draws it', () => {
  it('leaves a readable pair alone', () => {
    expect(ensureContrast('#0d1117', '#e6edf3', 7)).toBeNull()
  })

  it('lifts a dim grey on a dark background until it reads', () => {
    const out = ensureContrast('#0d1117', '#3a3a3a', 7)
    expect(out).not.toBeNull()
    expect(out).not.toBe('#3a3a3a')
  })

  it('matches xterm for a known pair (10% steps toward white)', () => {
    // xterm: increaseLuminance(#000000, #444444, 7) → steps of ceil((255-v)*0.1)
    let v = 0x44
    const lum = (x: number): number => { const s = x / 255; return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4) }
    while ((lum(v) + 0.05) / 0.05 < 7) v = Math.min(255, v + Math.ceil((255 - v) * 0.1))
    const hex = v.toString(16).padStart(2, '0')
    expect(ensureContrast('#000000', '#444444', 7)).toBe(`#${hex}${hex}${hex}`)
  })

  it('applies to a row read with a minimum ratio, but not to box-drawing glyphs', () => {
    const dark = { foreground: '#e6edf3', background: '#000000', black: '#111111' }
    const row = styledRow(line([{ ch: 'a', fg: 0 }, { ch: '─', fg: 0 }]), 2, dark, 7)
    expect(row.runs[0].style).not.toBe('color:#111111')
    expect(row.runs[1].style).toBe('color:#111111')
  })

  it('halves the ratio for dim cells, as xterm does', () => {
    const t = { foreground: '#777777', background: '#000000' }
    expect(styledRow(line([{ ch: 'a', dim: true }]), 1, t, 7).runs[0].style).toBe('opacity:0.5')
    expect(styledRow(line([{ ch: 'a' }]), 1, t, 7).runs[0].style).not.toBe('')
  })
})
