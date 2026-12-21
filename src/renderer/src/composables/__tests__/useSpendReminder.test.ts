import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import { effectScope } from 'vue'
import { usdText, useSpendReminder } from '../useSpendReminder'

function harness() {
  let listener: ((raw: unknown) => void) | undefined
  const unsubscribe = vi.fn()
  const backend = {
    on: (type: string, cb: (raw: unknown) => void) => {
      expect(type).toBe('cli_profiles.spend_reminder')
      listener = cb
      return unsubscribe
    },
  }
  const announce = vi.fn()
  const scope = effectScope()
  scope.run(() => useSpendReminder(backend as never, announce))
  return { fire: (raw: unknown) => listener!(raw), announce, scope, unsubscribe }
}

describe('useSpendReminder', () => {
  it('announces a reminder with its amounts', () => {
    const { fire, announce } = harness()
    fire({ profileId: 'k1', agentKey: 'claude', name: 'Work', month: '2026-12', estimatedUsd: 52.4, reminderUsd: 50 })
    expect(announce).toHaveBeenCalledWith({
      profileId: 'k1', agentKey: 'claude', name: 'Work', month: '2026-12', estimatedUsd: 52.4, reminderUsd: 50,
    })
  })

  it('ignores an event without an account or amounts', () => {
    const { fire, announce } = harness()
    fire({ estimatedUsd: 1, reminderUsd: 1 })
    fire({ profileId: 'k1', estimatedUsd: '1', reminderUsd: 1 })
    fire(null)
    expect(announce).not.toHaveBeenCalled()
  })

  it('stops listening with its scope', () => {
    const { scope, unsubscribe } = harness()
    scope.stop()
    expect(unsubscribe).toHaveBeenCalledTimes(1)
  })

  it('writes amounts the way the chat line does', () => {
    expect(usdText(52.4)).toBe('US$52.40')
    expect(usdText(1234.5)).toBe('US$1,234.50')
  })

  it('is wired in the main window as a toast that stays until closed', () => {
    const app = readFileSync(resolve(__dirname, '../../App.vue'), 'utf8')
    const start = app.indexOf('useSpendReminder(backend,')
    expect(start).toBeGreaterThan(0)
    const block = app.slice(start, start + 500)
    expect(block).toContain("'cli-account.spend-reminder'")
    expect(block).toContain('duration: 0')
  })
})
