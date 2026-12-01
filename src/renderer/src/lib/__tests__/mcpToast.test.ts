import { afterEach, describe, expect, it, vi } from 'vitest'
import { useNotify } from '@navide/plugin-ui/foundation'
import { dismissMcpToast, MCP_TOAST_MS, mcpToastKey, showMcpToast } from '../mcpToast'

const notify = useNotify()
const reconnect = { label: 'Reconnect', run: () => {} }

function mcpToasts(paneId: string) {
  return notify.toasts.value.filter((t) => t.key === mcpToastKey(paneId))
}

describe('mcpToast', () => {
  afterEach(() => {
    for (const t of [...notify.toasts.value]) notify.dismissToast(t.id)
    vi.useRealTimers()
  })

  it('keeps one toast per pane when the event repeats', () => {
    showMcpToast(notify, 'p1', 'Not connected', 'first', reconnect)
    showMcpToast(notify, 'p1', 'Disconnected', 'second', reconnect)
    showMcpToast(notify, 'p2', 'Not connected', 'other pane', reconnect)
    expect(mcpToasts('p1').map((t) => t.message)).toEqual(['second'])
    expect(mcpToasts('p2')).toHaveLength(1)
  })

  it('goes at once when the pane connects, leaving other panes alone', () => {
    showMcpToast(notify, 'p1', 'Not connected', 'body', reconnect)
    showMcpToast(notify, 'p2', 'Not connected', 'body', reconnect)
    dismissMcpToast(notify, 'p1')
    expect(mcpToasts('p1')).toHaveLength(0)
    expect(mcpToasts('p2')).toHaveLength(1)
    dismissMcpToast(notify, 'p1') // nothing left to dismiss: a no-op
  })

  it('always times out on its own', () => {
    vi.useFakeTimers()
    expect(MCP_TOAST_MS).toBeGreaterThan(0)
    showMcpToast(notify, 'p1', 'Not connected', 'body', reconnect)
    vi.advanceTimersByTime(MCP_TOAST_MS)
    expect(mcpToasts('p1')).toHaveLength(0)
  })
})
