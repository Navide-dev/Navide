/** The notice the main window turns into the Mini-IDE error panel (G4).
 * `requestId` names the open the panel's Retry repeats; it is absent when the
 * Host has no request to repeat (an activation failure after the window was
 * already open). */
export interface MiniIdeUnavailableNotice {
  kind: 'diff' | 'file' | 'bare'
  reason: string
  storage: boolean
  requestId?: string
}

/** The BrowserWindow surface the panel delivery needs. */
export interface MiniIdePanelWindow {
  isDestroyed(): boolean
  isMinimized(): boolean
  isVisible(): boolean
  restore(): void
  show(): void
  focus(): void
  webContents: {
    isLoading(): boolean
    send(channel: string, payload: unknown): void
  }
}

/**
 * Hand the notice to a main window the user will see, or return false so the
 * caller shows the native message box instead. A target that is not a main
 * window (an aux window such as the legacy Plans window) keeps its message
 * box, parented to it as before. With no target (agent, MCP or plugin
 * open_in_editor) the current main window is used. A minimized or hidden main
 * window is restored and shown first; if it still is not visible, the message
 * box is the fallback.
 */
export function deliverMiniIdeErrorPanel<W extends MiniIdePanelWindow>(options: {
  target: W | null
  mainWindow: W | null
  isMainWindow(win: W): boolean
  notice: MiniIdeUnavailableNotice
}): boolean {
  const { target, mainWindow, isMainWindow, notice } = options
  if (target && !target.isDestroyed() && !isMainWindow(target)) return false
  const win = target && !target.isDestroyed() ? target : mainWindow
  if (!win || win.isDestroyed() || win.webContents.isLoading()) return false
  if (win.isMinimized()) win.restore()
  if (!win.isVisible()) win.show()
  if (win.isDestroyed() || !win.isVisible()) return false
  win.focus()
  win.webContents.send('miniIde:unavailable', notice)
  return true
}

/** The opens the panel can retry, by the requestId its notice carries, so a
 * Retry repeats exactly the open that failed. Only the most recent `limit`
 * are kept; `take` consumes an entry. */
export function createMiniIdeRetryRequests<R>(options: { limit: number; newId(): string }): {
  remember(request: R): string
  take(requestId: unknown): R | undefined
} {
  const requests = new Map<string, R>()
  return {
    remember(request) {
      const requestId = options.newId()
      requests.set(requestId, request)
      for (const key of requests.keys()) {
        if (requests.size <= options.limit) break
        requests.delete(key)
      }
      return requestId
    },
    take(requestId) {
      if (typeof requestId !== 'string') return undefined
      const request = requests.get(requestId)
      requests.delete(requestId)
      return request
    },
  }
}
