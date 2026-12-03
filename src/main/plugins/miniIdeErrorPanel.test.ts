import { describe, expect, it, vi } from 'vitest'
import { createMiniIdeRetryRequests, deliverMiniIdeErrorPanel, type MiniIdePanelWindow, type MiniIdeUnavailableNotice } from './miniIdeErrorPanel'

const notice: MiniIdeUnavailableNotice = { kind: 'file', reason: 'activation timed out', storage: false, requestId: 'r1' }

function fakeWindow(state: { minimized?: boolean; visible?: boolean; showWorks?: boolean; loading?: boolean; destroyed?: boolean } = {}) {
  const s = { minimized: false, visible: true, showWorks: true, loading: false, destroyed: false, ...state }
  const win = {
    isDestroyed: () => s.destroyed,
    isMinimized: () => s.minimized,
    isVisible: () => s.visible,
    restore: vi.fn(() => { s.minimized = false }),
    show: vi.fn(() => { if (s.showWorks) s.visible = true }),
    focus: vi.fn(),
    webContents: { isLoading: () => s.loading, send: vi.fn() },
  }
  return win satisfies MiniIdePanelWindow
}

describe('deliverMiniIdeErrorPanel', () => {
  it('shows the panel in the main window that asked', () => {
    const main = fakeWindow()
    const other = fakeWindow()
    expect(deliverMiniIdeErrorPanel({ target: main, mainWindow: other, isMainWindow: () => true, notice })).toBe(true)
    expect(main.focus).toHaveBeenCalled()
    expect(main.webContents.send).toHaveBeenCalledWith('miniIde:unavailable', notice)
    expect(other.webContents.send).not.toHaveBeenCalled()
  })

  it('leaves an aux window its own message box', () => {
    const aux = fakeWindow()
    const main = fakeWindow()
    expect(deliverMiniIdeErrorPanel({ target: aux, mainWindow: main, isMainWindow: (w) => w === main, notice })).toBe(false)
    expect(main.webContents.send).not.toHaveBeenCalled()
    expect(aux.webContents.send).not.toHaveBeenCalled()
  })

  it('restores and shows a minimized, hidden main window before the panel', () => {
    const main = fakeWindow({ minimized: true, visible: false })
    expect(deliverMiniIdeErrorPanel({ target: main, mainWindow: main, isMainWindow: () => true, notice })).toBe(true)
    expect(main.restore).toHaveBeenCalled()
    expect(main.show).toHaveBeenCalled()
    expect(main.webContents.send).toHaveBeenCalledOnce()
  })

  it('uses the current main window when no window asked (agent, MCP, plugin)', () => {
    const main = fakeWindow({ visible: false })
    expect(deliverMiniIdeErrorPanel({ target: null, mainWindow: main, isMainWindow: () => true, notice })).toBe(true)
    expect(main.show).toHaveBeenCalled()
    expect(main.webContents.send).toHaveBeenCalledWith('miniIde:unavailable', notice)
  })

  it('falls back to the message box when no main window can be seen', () => {
    const cannotShow = fakeWindow({ visible: false, showWorks: false })
    expect(deliverMiniIdeErrorPanel({ target: null, mainWindow: cannotShow, isMainWindow: () => true, notice })).toBe(false)
    expect(cannotShow.webContents.send).not.toHaveBeenCalled()
    const destroyed = fakeWindow({ destroyed: true })
    expect(deliverMiniIdeErrorPanel({ target: null, mainWindow: destroyed, isMainWindow: () => true, notice })).toBe(false)
    const loading = fakeWindow({ loading: true })
    expect(deliverMiniIdeErrorPanel({ target: null, mainWindow: loading, isMainWindow: () => true, notice })).toBe(false)
    expect(deliverMiniIdeErrorPanel({ target: null, mainWindow: null, isMainWindow: () => true, notice })).toBe(false)
  })
})

describe('createMiniIdeRetryRequests', () => {
  it('hands back the request its id names, once', () => {
    let n = 0
    const requests = createMiniIdeRetryRequests<{ params: Record<string, string> }>({ limit: 8, newId: () => `r${++n}` })
    const first = requests.remember({ params: { workspace_path: '/a', filepath: 'one.ts' } })
    const second = requests.remember({ params: { workspace_path: '/b', filepath: 'two.ts' } })
    expect(requests.take(first)?.params).toEqual({ workspace_path: '/a', filepath: 'one.ts' })
    expect(requests.take(first)).toBeUndefined()
    expect(requests.take(second)?.params.filepath).toBe('two.ts')
    expect(requests.take(42)).toBeUndefined()
  })

  it('keeps only the most recent requests', () => {
    let n = 0
    const requests = createMiniIdeRetryRequests<number>({ limit: 2, newId: () => `r${++n}` })
    const ids = [1, 2, 3].map((value) => requests.remember(value))
    expect(requests.take(ids[0])).toBeUndefined()
    expect(requests.take(ids[1])).toBe(2)
    expect(requests.take(ids[2])).toBe(3)
  })
})
