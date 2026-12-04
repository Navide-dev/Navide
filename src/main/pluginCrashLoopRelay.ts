import type { NoticeWindow } from './plansBackendStoppedRelay'

export interface PluginCrashLoopNotice {
  pluginId: string
  name: string
}

/**
 * Tells the main window that a plugin's native backend keeps crashing
 * (`plugins:backendCrashLoop`); the Host keeps restarting it. With no usable
 * main window the notice is held (once per plugin) until `flush`.
 */
export function createPluginCrashLoopRelay(deps: {
  window: () => NoticeWindow | null
}): { notify(notice: PluginCrashLoopNotice): void; flush(win: NoticeWindow): void } {
  const held: PluginCrashLoopNotice[] = []
  const usable = (win: NoticeWindow | null): win is NoticeWindow =>
    !!win && !win.isDestroyed() && !win.webContents.isLoading()
  const send = (win: NoticeWindow, notice: PluginCrashLoopNotice): void => {
    win.webContents.send('plugins:backendCrashLoop', { pluginId: notice.pluginId, name: notice.name })
  }
  return {
    notify(notice) {
      const target = deps.window()
      if (usable(target)) send(target, notice)
      else if (!held.some((row) => row.pluginId === notice.pluginId)) held.push(notice)
    },
    flush(win) {
      if (!usable(win)) return
      for (const notice of held.splice(0)) send(win, notice)
    },
  }
}
