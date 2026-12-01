// One "Navide tools not connected" toast per pane (mcp.never_connected,
// mcp.disconnected): a repeat replaces it in place, and the pane reaching the
// tool server again takes it down at once instead of leaving it to time out.
import type { useNotify } from '@navide/plugin-ui/foundation'

type Notify = Pick<ReturnType<typeof useNotify>, 'toast' | 'toasts' | 'dismissToast'>

/** Always timed: the toast never stays until the user closes it. */
export const MCP_TOAST_MS = 15000

export function mcpToastKey(paneId: string): string {
  return `mcp:${paneId}`
}

export function showMcpToast(
  notify: Notify, paneId: string, title: string, body: string, reconnect: { label: string; run: () => void },
): void {
  notify.toast(body, { type: 'error', title, duration: MCP_TOAST_MS, action: reconnect, key: mcpToastKey(paneId) })
}

export function dismissMcpToast(notify: Notify, paneId: string): void {
  const key = mcpToastKey(paneId)
  const shown = notify.toasts.value.find((t) => t.key === key)
  if (shown) notify.dismissToast(shown.id)
}
