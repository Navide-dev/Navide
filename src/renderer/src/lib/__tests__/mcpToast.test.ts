import { afterEach, describe, expect, it, vi } from 'vitest'
import { setErrorToastListener, useNotify } from '@navide/plugin-ui/foundation'
import { reportErrorToasts } from '../errorToastLedger'
import { setDiagnosticSink } from '../uiDiagnostics'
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
    showMcpToast(notify, 'p1', 'Not connected', 'first', reconnect, 'pane.terminal.mcp-never-connected-title')
    showMcpToast(notify, 'p1', 'Disconnected', 'second', reconnect, 'pane.terminal.mcp-never-connected-title')
    showMcpToast(notify, 'p2', 'Not connected', 'other pane', reconnect, 'pane.terminal.mcp-never-connected-title')
    expect(mcpToasts('p1').map((t) => t.message)).toEqual(['second'])
    expect(mcpToasts('p2')).toHaveLength(1)
  })

  it('goes at once when the pane connects, leaving other panes alone', () => {
    showMcpToast(notify, 'p1', 'Not connected', 'body', reconnect, 'pane.terminal.mcp-never-connected-title')
    showMcpToast(notify, 'p2', 'Not connected', 'body', reconnect, 'pane.terminal.mcp-never-connected-title')
    dismissMcpToast(notify, 'p1')
    expect(mcpToasts('p1')).toHaveLength(0)
    expect(mcpToasts('p2')).toHaveLength(1)
    dismissMcpToast(notify, 'p1') // nothing left to dismiss: a no-op
  })

  it('names its key to the error ledger, so the chat says what happened', () => {
    const keys: (string | undefined)[] = []
    setErrorToastListener((_message, _title, report) => { keys.push(report?.key) })
    try {
      showMcpToast(notify, 'p1', 'Disconnected', 'body', reconnect, 'pane.terminal.mcp-disconnected-title')
    } finally {
      setErrorToastListener(null)
    }
    expect(keys).toEqual(['pane.terminal.mcp-disconnected-title'])
  })

  it('names its pane to the error ledger, so only chats related to that pane hear of it', () => {
    const sunk: Array<Record<string, unknown>> = []
    setDiagnosticSink((e) => sunk.push({ ...e }))
    reportErrorToasts()
    try {
      showMcpToast(notify, 'p9', 'Disconnected', 'body', reconnect, 'pane.terminal.mcp-disconnected-title')
    } finally {
      setErrorToastListener(null)
      setDiagnosticSink(null)
    }
    expect(sunk.at(-1)).toMatchObject({ paneId: 'p9', reportKey: 'pane.terminal.mcp-disconnected-title' })
  })

  it('always times out on its own', () => {
    vi.useFakeTimers()
    expect(MCP_TOAST_MS).toBeGreaterThan(0)
    showMcpToast(notify, 'p1', 'Not connected', 'body', reconnect, 'pane.terminal.mcp-never-connected-title')
    vi.advanceTimersByTime(MCP_TOAST_MS)
    expect(mcpToasts('p1')).toHaveLength(0)
  })
})
