import { describe, expect, it, vi } from 'vitest'
import { restartPaneForAccountSwitch, switchMovesPane } from '../accountSwitchRestart'
import {
  clearSwitchInterrupted,
  markSwitchInterrupted,
  switchInterruptedMark,
} from '../../composables/useSwitchInterrupted'

function deps(opts: { running: boolean; failure?: string; replacement?: string | null }) {
  const interrupted = vi.fn()
  const rebuild = vi.fn(async (_id: string, o: { onReplaced: (id: string) => void }) => {
    if (opts.replacement !== null) o.onReplaced(opts.replacement ?? 'new-pane')
    return opts.failure
  })
  return { interrupted, rebuild, d: { running: () => opts.running, rebuild, interrupted } }
}

describe('restartPaneForAccountSwitch', () => {
  it('rebuilds a claude pane through resume, forced, keeping its scrollback', async () => {
    const { rebuild, interrupted, d } = deps({ running: false })
    expect(await restartPaneForAccountSwitch('old-pane', 'claude', d)).toBeUndefined()
    expect(rebuild).toHaveBeenCalledWith('old-pane', expect.objectContaining({
      suppressBusyToast: true, forceWhenRunning: true, preserveScrollback: true,
    }))
    expect(rebuild.mock.calls[0][1]).not.toHaveProperty('offerContinue')
    expect(interrupted).not.toHaveBeenCalled()
  })

  it('reports a running turn it cut off, with the old and new pane ids, and offers continue', async () => {
    const { rebuild, interrupted, d } = deps({ running: true, replacement: 'new-pane' })
    await restartPaneForAccountSwitch('old-pane', 'claude', d)
    expect(rebuild.mock.calls[0][1]).toMatchObject({ offerContinue: true, preserveScrollback: true })
    expect(interrupted).toHaveBeenCalledExactlyOnceWith('new-pane', 'old-pane')
  })

  it('reports nothing when the rebuild failed or never replaced the pane', async () => {
    for (const o of [{ running: true, failure: 'spawn-failed' }, { running: true, replacement: null }]) {
      const { interrupted, d } = deps(o)
      await restartPaneForAccountSwitch('old-pane', 'claude', d)
      expect(interrupted).not.toHaveBeenCalled()
    }
  })

  it('tells a pane the usage limit had stopped to carry on, once it is back on the new account', async () => {
    // 12-06: a pane on the limit menu was moved by a switch from a chat
    // button and sat at its prompt, never told the account had changed.
    const { d } = deps({ running: false, replacement: 'new-pane' })
    const resumedFromLimit = vi.fn()
    await restartPaneForAccountSwitch('old-pane', 'claude', { ...d, atLimit: () => true, resumedFromLimit })
    expect(resumedFromLimit).toHaveBeenCalledExactlyOnceWith('new-pane', 'old-pane')
  })

  it('hands the old limit to the replacement the moment it exists, so its repaint is not a new hit', async () => {
    const { d } = deps({ running: false, replacement: 'new-pane' })
    const order: string[] = []
    const replacedAtLimit = vi.fn(() => { order.push('replaced') })
    const resumedFromLimit = vi.fn(() => { order.push('resumed') })
    await restartPaneForAccountSwitch('old-pane', 'claude', { ...d, atLimit: () => true, replacedAtLimit, resumedFromLimit })
    expect(replacedAtLimit).toHaveBeenCalledExactlyOnceWith('new-pane', 'old-pane')
    expect(order).toEqual(['replaced', 'resumed'])
    const idle = deps({ running: false, replacement: 'new-pane' })
    const notAtLimit = vi.fn()
    await restartPaneForAccountSwitch('old-pane', 'claude', { ...idle.d, atLimit: () => false, replacedAtLimit: notAtLimit })
    expect(notAtLimit).not.toHaveBeenCalled()
  })

  it('does not tell a pane the limit had not stopped, or one whose rebuild failed', async () => {
    for (const [atLimit, failure] of [[false, undefined], [true, 'spawn-failed']] as const) {
      const { d } = deps({ running: false, failure })
      const resumedFromLimit = vi.fn()
      await restartPaneForAccountSwitch('old-pane', 'claude', { ...d, atLimit: () => atLimit, resumedFromLimit })
      expect(resumedFromLimit).not.toHaveBeenCalled()
    }
  })

  it('leaves other vendors on the rebuild they always had', async () => {
    const { rebuild, interrupted, d } = deps({ running: true })
    await restartPaneForAccountSwitch('old-pane', 'codex', d)
    expect(rebuild.mock.calls[0][1]).not.toHaveProperty('preserveScrollback')
    expect(rebuild.mock.calls[0][1]).not.toHaveProperty('offerContinue')
    expect(interrupted).not.toHaveBeenCalled()
  })
})

describe('switchMovesPane', () => {
  it('moves only the claude panes that follow the active account', () => {
    const follows = (id: string) => id === 'following'
    expect(switchMovesPane('following', 'claude', follows)).toBe(true)
    expect(switchMovesPane('fixed', 'claude', follows)).toBe(false)
    expect(switchMovesPane('fixed', 'codex', follows)).toBe(true)
  })
})

describe('switch-interrupted marks', () => {
  it('marks, reads and clears per pane', () => {
    markSwitchInterrupted('p1', 'Account B', 1000)
    expect(switchInterruptedMark('p1')).toEqual({ account: 'Account B', at: 1000 })
    expect(switchInterruptedMark('p2')).toBeUndefined()
    expect(switchInterruptedMark(undefined)).toBeUndefined()
    clearSwitchInterrupted('p1')
    expect(switchInterruptedMark('p1')).toBeUndefined()
  })
})
