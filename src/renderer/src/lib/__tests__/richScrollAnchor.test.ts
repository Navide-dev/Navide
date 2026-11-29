import { describe, expect, it } from 'vitest'
import { locateTurnRows, rowForTurnIndex, turnIndexAtRow } from '../richScrollAnchor'

const lines = (...texts: string[]) => texts.map((text, row) => ({ row: row * 2, text }))

describe('richScrollAnchor', () => {
  it('finds each turn where the CLI echoed its prompt, in order', () => {
    const buf = lines('> fix the bug', 'done', '❯ fix the bug', 'again', '› add a   test\nplease')
    expect(locateTurnRows(buf, ['fix the bug', 'fix the bug', 'add a test'])).toEqual([0, 4, 8])
  })

  it('ignores a prompt quoted inside a reply, and turns it cannot find', () => {
    const buf = lines('The user said fix the bug', '> other')
    expect(locateTurnRows(buf, ['fix the bug', '', 'other'])).toEqual([null, null, 2])
  })

  it('matches a long prompt by its start, which fits on one row', () => {
    const long = 'please refactor the whole module so that every function is pure'
    expect(locateTurnRows(lines(`> ${long.slice(0, 30)}`), [long])).toEqual([0])
  })

  it('maps a row to the turn showing there and a turn back to a row', () => {
    const rows = [null, 10, 40, null]
    expect(turnIndexAtRow(rows, 5)).toBe(-1)
    expect(turnIndexAtRow(rows, 10)).toBe(1)
    expect(turnIndexAtRow(rows, 99)).toBe(2)
    expect(rowForTurnIndex(rows, 3)).toBe(40)
    expect(rowForTurnIndex(rows, 1)).toBe(10)
    expect(rowForTurnIndex(rows, 0)).toBeNull()
  })
})
