import { describe, expect, it } from 'vitest'
import { createPluginCrashLoopRelay } from './pluginCrashLoopRelay'

function fakeWindow(loading = false) {
  const sent: Array<[string, unknown]> = []
  return {
    sent,
    isDestroyed: () => false,
    webContents: { isLoading: () => loading, send: (channel: string, payload: unknown) => { sent.push([channel, payload]) } },
  }
}

describe('createPluginCrashLoopRelay', () => {
  it('sends to a loaded main window at once', () => {
    const win = fakeWindow()
    createPluginCrashLoopRelay({ window: () => win }).notify({ pluginId: 'acme.x', name: 'Acme' })
    expect(win.sent).toEqual([['plugins:backendCrashLoop', { pluginId: 'acme.x', name: 'Acme' }]])
  })

  it('holds a notice once per plugin until a window has loaded', () => {
    const relay = createPluginCrashLoopRelay({ window: () => null })
    relay.notify({ pluginId: 'acme.x', name: 'Acme' })
    relay.notify({ pluginId: 'acme.x', name: 'Acme' })
    const loading = fakeWindow(true)
    relay.flush(loading)
    expect(loading.sent).toEqual([])
    const win = fakeWindow()
    relay.flush(win)
    expect(win.sent).toHaveLength(1)
    relay.flush(win)
    expect(win.sent).toHaveLength(1)
  })
})
