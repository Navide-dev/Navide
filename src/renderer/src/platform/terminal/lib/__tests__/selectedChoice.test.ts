// The highlighted choice of opencode/kilo's permission bar, read from a fake
// terminal buffer the way the pane reads its own (readStyledScreen). Colours
// as kilo 7.4.22 draws them, measured on a real PTY: the choice under the
// cursor #d7af00, the others #1c1c1c.
import { describe, expect, it } from 'vitest'
import { readStyledScreen, type CellLike, type ScreenSource } from '../liveScreenRows'
import { readSelectedChoice } from '../selectedChoice'

const LABELS = ['Allow once', 'Allow always', 'Reject']

/** A fake buffer: each row is [text, background (RGB) | null][] segments. */
function source(rows: [string, number | null][][]): ScreenSource {
  const lines = rows.map((segments) => {
    const cells = segments.flatMap(([text, bg]) => [...text].map((ch) => ({ ch, bg })))
    return {
      getCell(x: number): CellLike | undefined {
        const c = cells[x] ?? { ch: ' ', bg: null }
        return {
          getChars: () => c.ch, getCode: () => c.ch.codePointAt(0) ?? 32, getWidth: () => 1,
          isFgDefault: () => true, isFgPalette: () => false, isFgRGB: () => false, getFgColor: () => 0,
          isBgDefault: () => c.bg === null, isBgPalette: () => false, isBgRGB: () => c.bg !== null, getBgColor: () => c.bg ?? 0,
          isBold: () => 0, isItalic: () => 0, isDim: () => 0, isUnderline: () => 0, isInverse: () => 0,
          isInvisible: () => 0, isStrikethrough: () => 0,
        }
      },
    }
  })
  return { rows: lines.length, cols: 120, buffer: { active: { baseY: 0, getLine: (y) => lines[y] } }, options: {} }
}

function bar(selected: number, on = 0xd7af00, off = 0x1c1c1c): [string, number | null][] {
  return [
    ['  ┃ ', 0x1c1c1c], ['  ', 0x262626],
    ...LABELS.flatMap((label, i): [string, number | null][] => [[` ${label} `, i === selected ? on : off], ['  ', 0x262626]]),
    ['        ctrl+f fullscreen  ⇆ select  enter confirm', 0x262626],
  ]
}

const read = (rows: [string, number | null][][]) => readSelectedChoice(readStyledScreen(source(rows)), LABELS)

describe('readSelectedChoice', () => {
  it('reads each of the three choices as the highlighted one', () => {
    for (const selected of [0, 1, 2]) expect(read([[['  ┃  △ Permission required', null]], bar(selected)])).toBe(selected)
  })

  it('reads another theme the same: no colour is assumed', () => {
    expect(read([bar(2, 0x005f87, 0xeeeeee)])).toBe(2)
  })

  it('reads nothing when every choice has the same background', () => {
    expect(read([bar(-1)])).toBe(null)
  })

  it('reads nothing when more than one choice stands apart', () => {
    const row = bar(0)
    row[4] = [' Allow always ', 0x00ff00]
    expect(read([row])).toBe(null)
  })

  it('reads nothing when the choices are not on one row', () => {
    expect(read([[[' Allow once ', 0xd7af00], [' Allow always ', 0x1c1c1c]], [[' Reject ', 0x1c1c1c]]])).toBe(null)
  })

  it('reads the lowest row that holds the choices', () => {
    expect(read([bar(2), [['  ┃', null]], bar(1)])).toBe(1)
  })
})
