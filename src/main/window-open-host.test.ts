import { describe, expect, it, vi } from 'vitest'
import { WINDOW_OPEN_REQUEST, handleWindowOpenRequest } from './window-open-host'

describe('handleWindowOpenRequest', () => {
  it('is the event the backend sends', () => {
    expect(WINDOW_OPEN_REQUEST).toBe('app.window_open.request')
  })

  it('opens a window on the workspace the chat asked to wake', () => {
    const openWorkspace = vi.fn(() => ({ ok: true }))
    handleWindowOpenRequest({ workspace_path: '/Users/me/project' }, openWorkspace)
    expect(openWorkspace).toHaveBeenCalledWith('/Users/me/project')
  })

  it('opens nothing for a missing or relative path', () => {
    const openWorkspace = vi.fn(() => ({ ok: true }))
    for (const payload of [null, 'x', [], {}, { workspace_path: '' }, { workspace_path: 'project' }, { workspace_path: 7 }]) {
      handleWindowOpenRequest(payload, openWorkspace)
    }
    expect(openWorkspace).not.toHaveBeenCalled()
  })
})
