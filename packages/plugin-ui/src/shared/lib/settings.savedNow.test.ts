// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'

// settingsSaved: something that must not run before a setting reaches the
// backend (an ACP pane, right after ACP was turned on) waits for it, not for
// the debounce.

async function harness() {
  vi.resetModules()
  const settings = await import('./settings')
  const status = ref<'connected' | 'disconnected'>('connected')
  let release: () => void = () => {}
  const setMany = vi.fn(() => new Promise<void>((resolve) => { release = resolve }))
  settings.initSettingsBackend({
    status,
    getAll: vi.fn(async () => ({})),
    setMany,
    onChanged: () => () => undefined,
  })
  await settings.settingsReady()
  // The module queues its own legacy-migration flag at import time: drain it.
  settings.flushSettingsOnExit()
  release()
  await vi.advanceTimersByTimeAsync(0)
  setMany.mockClear()
  return { settings, setMany, release: () => release() }
}

beforeEach(() => { vi.useFakeTimers() })
afterEach(() => {
  vi.useRealTimers()
  vi.resetModules()
})

describe('settingsSaved', () => {
  it('sends a held write at once and answers once the backend has it', async () => {
    const h = await harness()
    h.settings.settingsSet('acpExperimental', true)
    let saved: boolean | undefined
    void h.settings.settingsSaved('acpExperimental').then((v) => { saved = v })
    await vi.advanceTimersByTimeAsync(0)
    expect(h.setMany).toHaveBeenCalledWith({ acpExperimental: true })
    expect(saved).toBeUndefined()
    h.release()
    await vi.advanceTimersByTimeAsync(0)
    expect(saved).toBe(true)
  })

  it('waits for a batch already on its way, without sending it again', async () => {
    const h = await harness()
    h.settings.settingsSet('acpExperimental', true)
    await vi.advanceTimersByTimeAsync(h.settings.SETTINGS_FLUSH_DEBOUNCE_MS)
    expect(h.setMany).toHaveBeenCalledTimes(1)
    let saved: boolean | undefined
    void h.settings.settingsSaved('acpExperimental').then((v) => { saved = v })
    await vi.advanceTimersByTimeAsync(0)
    expect(saved).toBeUndefined()
    h.release()
    await vi.advanceTimersByTimeAsync(0)
    expect(saved).toBe(true)
    expect(h.setMany).toHaveBeenCalledTimes(1)
  })

  it('answers at once when nothing is held for the key', async () => {
    const h = await harness()
    await expect(h.settings.settingsSaved('acpExperimental')).resolves.toBe(true)
    expect(h.setMany).not.toHaveBeenCalled()
  })
})
