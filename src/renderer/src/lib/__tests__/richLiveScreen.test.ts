// The live screen strip's presentation hook: raw text by default, a
// registered presenter for a screen it recognizes, never a hidden screen.
import { afterEach, describe, expect, it } from 'vitest'
import { presentLiveScreen, progressLines, registerLiveScreenPresenter, trimScreen, unframeScreen } from '../richLiveScreen'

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

describe('unframeScreen', () => {
  it('strips a boxed prompt\'s edges and blanks frame-only rows, keeping row places', () => {
    const boxed = ['╭──────╮', '│ Run it? │', '│ ❯ 1. Yes │', '│   2. No  │', '╰──────╯'].join('\n')
    expect(unframeScreen(boxed)).toBe(['', 'Run it?', '❯ 1. Yes', '  2. No', ''].join('\n'))
  })
})

describe('progressLines', () => {
  it('keeps the latest lines, without frame-only or blank rows and a row\'s frame edges', () => {
    const screen = ['one', '', '╭────╮', '│ two │', '╰────╯', 'three', '────', 'four'].join('\n')
    expect(progressLines(screen, 3)).toEqual(['two', 'three', 'four'])
    expect(progressLines('', 3)).toEqual([])
    expect(progressLines('Ran tests            3 passed', 1)).toEqual(['Ran tests  3 passed'])
  })

  it('leaves out the CLI\'s own input area, key hints, tips and spinner: the view has one input box', () => {
    const claude = ['● Read app.ts', '✻ Thinking… (3s · esc to interrupt)', '╭────────╮', '│ > fix it │', '╰────────╯', '  ? for shortcuts'].join('\n')
    expect(progressLines(claude, 6)).toEqual(['● Read app.ts'])
    const agy = ['> ', '>', '● Ran ls', '  └ Tip: Use /skills to list skills', 'esc to cancel                 auto · Gemini · high', '⠋ Working… (3s)'].join('\n')
    expect(progressLines(agy, 6)).toEqual(['● Ran ls'])
    // A prompt echoed above the turn's output is not the input area.
    expect(progressLines(['> fix it', '● Ran ls', 'Done reading'].join('\n'), 6)).toEqual(['> fix it', '● Ran ls', 'Done reading'])
  })
})
