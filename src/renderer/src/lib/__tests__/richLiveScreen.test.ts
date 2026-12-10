// The live screen strip's presentation hook: raw text by default, a
// registered presenter for a screen it recognizes, never a hidden screen.
import { afterEach, describe, expect, it } from 'vitest'
import { presentLiveScreen, progressLines, registerLiveScreenPresenter, trimScreen } from '../richLiveScreen'

const cleanups: Array<() => void> = []
afterEach(() => cleanups.splice(0).forEach((off) => off()))

describe('presentLiveScreen', () => {
  it('shows any screen as raw text, trimmed', () => {
    expect(presentLiveScreen('\n\n  ✻ Thinking…   \n> \n\n', 'claude')).toEqual({ kind: 'raw', text: '  ✻ Thinking…\n>' })
  })

  it('uses the latest presenter that claims the screen', () => {
    cleanups.push(registerLiveScreenPresenter((s) => (s.includes('Select model') ? { kind: 'old', text: s } : null)))
    cleanups.push(registerLiveScreenPresenter((s, agent) => (agent === 'claude' && s.includes('Select model') ? { kind: 'model-picker', text: s, data: { rows: 3 } } : null)))
    expect(presentLiveScreen('Select model', 'claude')).toMatchObject({ kind: 'model-picker', data: { rows: 3 } })
    expect(presentLiveScreen('Select model', 'codex').kind).toBe('old')
    expect(presentLiveScreen('anything else', 'claude').kind).toBe('raw')
  })

  it('falls back to raw when a presenter throws, and a removed one is gone', () => {
    const off = registerLiveScreenPresenter(() => { throw new Error('boom') })
    expect(presentLiveScreen('x', 'claude')).toEqual({ kind: 'raw', text: 'x' })
    off()
    cleanups.push(registerLiveScreenPresenter(() => ({ kind: 'k', text: 'x' })))
    expect(presentLiveScreen('x', 'claude').kind).toBe('k')
  })

  it('trimScreen keeps inner blank rows', () => {
    expect(trimScreen('a  \n\n b\t\n')).toBe('a\n\n b')
  })
})

describe('progressLines', () => {
  it('keeps the latest lines, without frame-only or blank rows and a row\'s frame edges', () => {
    const screen = ['one', '', '╭────╮', '│ two │', '╰────╯', 'three', '────', 'four'].join('\n')
    expect(progressLines(screen, 3)).toEqual(['two', 'three', 'four'])
    expect(progressLines('', 3)).toEqual([])
  })
})
