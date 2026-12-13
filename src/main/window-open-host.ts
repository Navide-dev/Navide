/**
 * A wake from the owner's chat with no Navide window open
 * (backend/agent_team_backend/channels/__init__.py open_window): the backend asks main, on
 * the Host socket, to open a window onto the pane's workspace, then waits for it to connect.
 * Fire and forget: the backend sees the window arrive, or tells the chat it did not.
 */
import { isAbsolute } from 'node:path'

export const WINDOW_OPEN_REQUEST = 'app.window_open.request'

export function handleWindowOpenRequest(payload: unknown, openWorkspace: (workspacePath: string) => { ok: boolean }): void {
  const record = typeof payload === 'object' && payload !== null && !Array.isArray(payload)
    ? payload as Record<string, unknown>
    : {}
  const workspacePath = record.workspace_path
  if (typeof workspacePath !== 'string' || !workspacePath || !isAbsolute(workspacePath)) return
  openWorkspace(workspacePath)
}
