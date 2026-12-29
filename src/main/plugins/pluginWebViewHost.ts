import { BrowserWindow, screen, session, WebContentsView, type View } from 'electron'
import { infoMain } from '../main-log'
import {
  PluginWebViewRegistry,
  type WebGuestSession,
  type WebGuestView,
} from './pluginWebViews'
import type { WebViewInfo } from './webCapability'
import { AUTO_RETURN_SETTING_KEY } from '../../shared/browserReturn'

/** The production plugin web view registry: real Electron views and sessions
 *  behind the boundaries {@link PluginWebViewRegistry} enforces. */

type WebViewsChangedHook = (pluginId: string, views: WebViewInfo[]) => void

let registry: PluginWebViewRegistry | null = null
let changedHook: WebViewsChangedHook | null = null
let returnedHook: ((paneId: string) => void) | null = null
let settings: () => Record<string, unknown> = () => ({})
let autoReturn: { at: number; on: boolean } | null = null
const SETTING_REREAD_MS = 1_000

/** Whether a page the user took over goes back by itself (on unless turned
 *  off). Off until {@link setAutoReturnSettingsReader} is called. */
function autoReturnOn(): boolean {
  const now = Date.now()
  if (autoReturn === null || now - autoReturn.at >= SETTING_REREAD_MS || now < autoReturn.at) {
    let on = false
    try {
      const raw = settings()[AUTO_RETURN_SETTING_KEY]
      // Values may be JSON-encoded: main reads ui_settings.json raw.
      on = raw !== false && raw !== 'false'
    } catch {
      /* Unreadable: the page stays with the user. */
    }
    autoReturn = { at: now, on }
  }
  return autoReturn.on
}

/** Where the user is, for a page they took over (PluginWebViewDeps.seat). */
function seatOf(guest: WebGuestView): { windowFocused: boolean; pointer: string | null } {
  const win = BrowserWindow.getFocusedWindow()
  if (!win) return { windowFocused: false, pointer: null }
  const view = guest as unknown as WebContentsView
  const holds = (parent: View): boolean => parent.children.some(child => child === view || holds(child))
  if (!holds(win.contentView)) return { windowFocused: true, pointer: null }
  const at = screen.getCursorScreenPoint()
  const area = win.getContentBounds()
  const { x, y, width, height } = view.getBounds()
  const [left, top] = [at.x - area.x - x, at.y - area.y - y]
  const over = left >= 0 && top >= 0 && left < width && top < height
  return { windowFocused: true, pointer: over ? `${left},${top}` : null }
}

export function setAutoReturnSettingsReader(reader: () => Record<string, unknown>): void {
  settings = reader
  autoReturn = null
}

/** The plugin manager tells the backend, which tells the pane. */
export function setPluginWebViewReturnedHook(hook: ((paneId: string) => void) | null): void {
  returnedHook = hook
}

/** The plugin manager routes `web.changed` through this hook. */
export function setPluginWebViewChangedHook(hook: WebViewsChangedHook | null): void {
  changedHook = hook
}

export function pluginWebViewRegistry(): PluginWebViewRegistry {
  registry ??= new PluginWebViewRegistry({
    createView: ({ partition, backgroundThrottling }) => new WebContentsView({
      webPreferences: {
        partition,
        sandbox: true,
        contextIsolation: true,
        nodeIntegration: false,
        nodeIntegrationInSubFrames: false,
        webSecurity: true,
        webviewTag: false,
        safeDialogs: true,
        spellcheck: false,
        backgroundThrottling,
      },
    }) as unknown as WebGuestView,
    session: (partition) => session.fromPartition(partition) as unknown as WebGuestSession,
    onChanged: (pluginId, views) => changedHook?.(pluginId, views),
    log: infoMain,
    autoReturn: autoReturnOn,
    seat: seatOf,
    onAutoReturned: (paneId) => returnedHook?.(paneId),
  })
  return registry
}
