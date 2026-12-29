import { randomUUID } from 'node:crypto'
import { closeSync, constants, fstatSync, mkdirSync, mkdtempSync, openSync, readSync, realpathSync, rmSync, statSync, writeSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { basename, isAbsolute, join, parse, relative, sep } from 'node:path'
import { MB } from '../../shared/limitSettings'
import { pluginLimits } from './pluginLimitSettings'
import {
  GUARD_SNAPSHOT_PARAMS,
  signInFields,
  snapshotFields,
  typeIntoField,
  SecretScanError,
  clearSecretFields,
  redactSecrets,
  maskAxSecrets,
  maskSnapshotSecrets,
  secretNodeIds,
  type SendCommand,
} from './webSecretGuard'
import {
  AutoReturnWatch,
  fieldsToEmpty,
  readPage,
  TICK_MS,
  type AutoReturnCause,
  type AutoReturnCountdown,
  type PageReading,
} from './webAutoReturn'
import { credentialOrigin } from '../webCredentials/webCredentialStore'
import {
  isAllowedWebUrl,
  type WebViewUpload,
  type WebAgentCaller,
  type WebControlReason,
  type WebViewControl,
  type WebViewDialog,
  type WebViewInfo,
  type WebViewOwner,
  type WebViewRect,
  type WebViewState,
} from './webCapability'

/** Host side of the `web` system namespace: plugin-owned browser views.
 *
 * Every boundary that keeps a plugin (and the agent driving its backend) in
 * its lane lives here, not in the plugin: one persistent partition per
 * plugin, a sandboxed guest with no preload, an http(s)-only navigation
 * allowlist, denied permission requests, the owner/control flags that make
 * `cdp` answer USER_IN_CONTROL, a per-method CDP allowlist that keeps the
 * debugger inside the page (no cookies, no interception, no persistent
 * scripts, no download directory, no other targets; file chooser paths only
 * for regular files inside the calling pane's workspace), and per-plugin caps
 * on live and attached views. The Electron objects are injected so the rules
 * are tested without a browser. */

export type WebViewErrorCode =
  | 'INVALID_ARGUMENT'
  | 'USER_IN_CONTROL'
  | 'CAPABILITY_DENIED'
  | 'CDP_ERROR'
  | 'LIMIT_REACHED'

/** Host key prefix of the main window's browser panel surface. */
export const PANE_PANEL_HOST = 'pane-panel:'
/** Electron's `input-event` types for scrolling and touching a page. */
const SCROLL_OR_TOUCH = new Set(['mouseWheel', 'touchStart', 'touchMove', 'gestureScrollBegin', 'gestureScrollUpdate',
  'gestureTapDown', 'gesturePinchBegin', 'gesturePinchUpdate'])

/** Keys pressed to go to another program (or only held with another key). */
const SWITCH_KEYS = new Set(['Meta', 'Super', 'Alt', 'AltGraph', 'Control', 'Shift', 'Tab'])

export class WebViewError extends Error {
  readonly code: WebViewErrorCode
  readonly reason: WebControlReason | undefined

  constructor(code: WebViewErrorCode, options: { reason?: WebControlReason; message?: string } = {}) {
    super(options.message ?? code)
    this.name = 'WebViewError'
    this.code = code
    this.reason = options.reason
  }
}

type Listener = (...args: any[]) => void

/** What a vault fill did. */
export type WebFillOutcome = 'filled' | 'no-field' | 'origin-mismatch' | 'not-https'

/** How long a fill waits for the page it reloaded. */
export const FILL_RELOAD_WAIT_MS = 15_000
/** How long a fill waits to read the page's fields. */
const FILL_READ_WAIT_MS = 5_000
/** How long returning control waits to empty the page's password fields. */
const CLEAR_WAIT_MS = 5_000
/** How long an automatic return waits to read the page. */
const RETURN_READ_WAIT_MS = 3_000
/** How long after an automatic return the agent may show it noticed. */
export const RETURN_NOTICE_WAIT_MS = 3_000

async function snapshotFieldsOf(send: SendCommand): Promise<ReturnType<typeof snapshotFields>> {
  return snapshotFields(await send('DOMSnapshot.captureSnapshot', { ...GUARD_SNAPSHOT_PARAMS }))
}

/** The subset of Electron's WebContents the registry uses. */
export interface WebGuestContents {
  isDestroyed(): boolean
  loadURL(url: string): Promise<void>
  getURL(): string
  getTitle(): string
  isLoading(): boolean
  /** The page itself, not a frame in it. */
  isLoadingMainFrame(): boolean
  /** The frame with the focus; null when nothing in the page has it. */
  readonly focusedFrame?: { readonly processId: number } | null
  readonly mainFrame?: { readonly processId: number }
  stop(): void
  reload(): void
  close(): void
  on(event: string, listener: Listener): unknown
  setWindowOpenHandler(handler: (details: { url: string }) => { action: 'deny' }): void
  capturePage(): Promise<{ isEmpty(): boolean; getSize(): { width: number; height: number }; resize(options: { width: number }): { toJPEG(quality: number): Buffer } ; toJPEG(quality: number): Buffer }>
  navigationHistory: { canGoBack(): boolean; canGoForward(): boolean; goBack(): void; goForward(): void }
  debugger: {
    isAttached(): boolean
    attach(protocolVersion?: string): void
    detach(): void
    sendCommand(method: string, params?: Record<string, unknown>): Promise<unknown>
    on(event: string, listener: Listener): unknown
  }
}

export interface WebGuestView {
  readonly webContents: WebGuestContents
  setBounds(rect: WebViewRect): void
  setVisible(visible: boolean): void
}

export interface WebGuestSession {
  setPermissionRequestHandler(handler: (contents: unknown, permission: string, callback: (granted: boolean) => void) => void): void
  setPermissionCheckHandler(handler: () => boolean): void
  setDisplayMediaRequestHandler(handler: (request: unknown, callback: (streams: Record<string, never>) => void) => void): void
  on(event: string, listener: Listener): unknown
  clearStorageData(): Promise<void>
  clearCache(): Promise<void>
  clearAuthCache(): Promise<void>
  clearHostResolverCache(): Promise<void>
}

/** The plugin view a web view is stacked on: its window's content view and
 *  the plugin view's own bounds in window coordinates. */
export interface WebHostSurface {
  readonly key: string
  addChildView(view: WebGuestView): void
  removeChildView(view: WebGuestView): void
  /** Plugin view bounds in window coordinates; null when the surface is gone. */
  bounds(): WebViewRect | null
  visible(): boolean
}

export interface PluginWebViewDeps {
  createView(options: { partition: string; backgroundThrottling: boolean }): WebGuestView
  session(partition: string): WebGuestSession
  /** Called (coalesced per microtask) whenever a plugin's view list changes. */
  onChanged(pluginId: string, views: WebViewInfo[]): void
  /** Diagnostic lines for the main log. */
  log?(line: string): void
  /** The user's limits (default: the settings, see webViewLimits). */
  limits?(): WebViewLimits
  /** Whether a page the user took over goes back by itself (default: no). */
  autoReturn?(): boolean
  /** Whether a window of the App has the focus, and where in `view` the mouse
   *  is (null outside it). */
  seat?(view: WebGuestView): { windowFocused: boolean; pointer: string | null }
  /** A page went back by itself and its agent has not touched it since. */
  onAutoReturned?(paneId: string): void
}

/** How many views a plugin may hold and show, and what an upload may carry,
 *  from Settings → General → Resource limits (plan_054cc6 B12); null is no
 *  limit. The view counts default to "auto", sized from physical memory. */
export interface WebViewLimits {
  viewsPerPlugin: number | null
  attachedViews: number | null
  uploadFiles: number | null
  uploadBytes: number | null
}

export function webViewLimits(): WebViewLimits {
  const limits = pluginLimits()
  return {
    viewsPerPlugin: limits.webViewsPerPlugin,
    attachedViews: limits.webViewsAttached,
    uploadFiles: limits.uploadFiles,
    uploadBytes: limits.uploadTotalMb === null ? null : limits.uploadTotalMb * MB,
  }
}

export const DEFAULT_CAPTURE_WIDTH = 480

const THUMBNAIL_MASK_WORLD = 'navide-thumbnail-mask'
/** Draws password fields (shadow roots included) as discs in one frame, or
 *  puts back what it drew; runs in an isolated world of that frame. */
const THUMBNAIL_MASK_SCRIPT = (mask: boolean): string => `(() => {
  const g = globalThis
  if (${mask}) {
    g.__navideMasked = []
    const walk = (root) => {
      for (const el of root.querySelectorAll('input[type=password i], input[autocomplete~="current-password" i], input[autocomplete~="new-password" i]')) {
        g.__navideMasked.push([el, el.style.getPropertyValue('-webkit-text-security'), el.style.getPropertyPriority('-webkit-text-security')])
        el.style.setProperty('-webkit-text-security', 'disc', 'important')
      }
      for (const el of root.querySelectorAll('*')) if (el.shadowRoot) walk(el.shadowRoot)
    }
    walk(document)
  } else {
    for (const [el, value, priority] of g.__navideMasked || []) {
      if (value) el.style.setProperty('-webkit-text-security', value, priority)
      else el.style.removeProperty('-webkit-text-security')
    }
    g.__navideMasked = []
  }
})()`

function frameIds(tree: unknown, into: string[] = []): string[] {
  if (!isRecord(tree)) return into
  const frame = isRecord(tree.frame) ? tree.frame.id : undefined
  if (typeof frame === 'string') into.push(frame)
  if (Array.isArray(tree.childFrames)) for (const child of tree.childFrames) frameIds(child, into)
  return into
}

/** The live thumbnail's own mask, for the picture shown to the person only:
 *  every frame's password fields drawn as discs while `capture` runs. A
 *  frame that cannot be masked means no picture. */
async function withThumbnailFieldsMasked<T>(send: SendCommand, capture: () => Promise<T>): Promise<T | typeof TIMED_OUT> {
  const tree = await send('Page.getFrameTree')
  const contexts: number[] = []
  const run = (contextId: number, mask: boolean) =>
    send('Runtime.evaluate', { expression: THUMBNAIL_MASK_SCRIPT(mask), contextId, silent: true, returnByValue: true })
  try {
    for (const frameId of frameIds(isRecord(tree) ? tree.frameTree : undefined)) {
      const world = await send('Page.createIsolatedWorld', { frameId, worldName: THUMBNAIL_MASK_WORLD, grantUniveralAccess: false })
      const contextId = isRecord(world) ? world.executionContextId : undefined
      if (typeof contextId !== 'number') return TIMED_OUT
      contexts.push(contextId)
      const reply = await run(contextId, true)
      if (isRecord(reply) && reply.exceptionDetails) return TIMED_OUT
    }
    return await capture()
  } finally {
    for (const contextId of contexts) await run(contextId, false).catch(() => undefined)
  }
}
/** Bounds of a view on no window. A WebContentsView never given bounds is
 *  0x0: its page has no viewport (innerWidth 0) and never paints, so a
 *  viewport snapshot comes back empty and Page.captureScreenshot never
 *  answers. Hidden views still lay out and paint at this size. */
export const UNATTACHED_VIEW_BOUNDS: WebViewRect = { x: 0, y: 0, width: 1280, height: 800 }
const CDP_PROTOCOL_VERSION = '1.3'
/** How long Page.captureScreenshot may wait for a frame. A view on no window
 *  may never get one: on Linux and Windows its layer has no compositor, and
 *  under software rendering a hidden view does not paint at all. */
export const SCREENSHOT_FRAME_WAIT_MS = 2500
/** How long the capturePage fallback may take after that. */
export const SCREENSHOT_CAPTURE_WAIT_MS = 1500
/** CDP_ERROR message prefix the browser backend reads as VIEW_NOT_RENDERED. */
export const NO_FRAME_MESSAGE = 'no-frame: the page produced no frame to capture (it is on no window and does not paint here)'
const TIMED_OUT: unique symbol = Symbol('timed-out')

function withTimeout<T>(promise: Promise<T>, ms: number): Promise<T | typeof TIMED_OUT> {
  let timer: ReturnType<typeof setTimeout> | undefined
  return Promise.race([
    promise,
    new Promise<typeof TIMED_OUT>(resolve => { timer = setTimeout(() => resolve(TIMED_OUT), ms) }),
  ]).finally(() => clearTimeout(timer))
}
const MAX_CDP_ERROR_MESSAGE = 500
const PLUGIN_ID_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/
const MAX_DIALOG_TEXT = 500
/** Bytes copied per read while staging an upload. */
const UPLOAD_COPY_CHUNK_BYTES = 1024 * 1024
const DIALOG_TYPES: readonly string[] = ['alert', 'confirm', 'prompt', 'beforeunload']

/** The only CDP methods the plugin may send: exactly what the Navide Browser
 *  backend uses to read and drive a page. Anything else is refused, which
 *  keeps out the cookie jar (shared with the user's own Spaces), the cache,
 *  request interception (`Fetch.*`, `Network.setRequestInterception`),
 *  scripts and bindings that outlive a page (`Page.addScriptToEvaluateOnNewDocument`,
 *  `Runtime.addBinding`), DOM storage, the download directory and every other
 *  target. `DOM.setFileInputFiles` is allowed only with files the Host checked
 *  are regular files inside the calling pane's workspace; `Page.enable` is the
 *  Host's own (for dialog events), never the plugin's. */
const CDP_ALLOWED_METHODS: ReadonlySet<string> = new Set([
  'Accessibility.getFullAXTree',
  'DOM.focus',
  'DOM.getBoxModel',
  'DOM.resolveNode',
  'DOM.scrollIntoViewIfNeeded',
  'DOM.setFileInputFiles',
  'DOMSnapshot.captureSnapshot',
  'Input.dispatchKeyEvent',
  'Input.dispatchMouseEvent',
  'Input.insertText',
  'Page.captureScreenshot',
  'Page.getNavigationHistory',
  'Page.handleJavaScriptDialog',
  'Page.navigate',
  'Page.navigateToHistoryEntry',
  'Runtime.callFunctionOn',
  'Runtime.evaluate',
])

/** What the agent may still send between a vault fill and the next document:
 *  driving the page (input, focus, scrolling, geometry, navigation, dialogs),
 *  and only methods whose answer holds no string the page controls (the
 *  agent could paste a revealed value where the page reflects it, such as a
 *  URL or a title, so the history is not here).
 *  Anything that can carry the page's text back (snapshots, the accessibility
 *  tree, script, screenshots) waits. An allowlist, so a read method added
 *  to CDP_ALLOWED_METHODS later is refused here until it is judged safe. */
const CDP_AFTER_FILL_METHODS: ReadonlySet<string> = new Set([
  'DOM.focus',
  'DOM.getBoxModel',
  'DOM.resolveNode',
  'DOM.scrollIntoViewIfNeeded',
  'DOM.setFileInputFiles',
  'Input.dispatchKeyEvent',
  'Input.dispatchMouseEvent',
  'Input.insertText',
  'Page.handleJavaScriptDialog',
  'Page.navigate',
  'Page.navigateToHistoryEntry',
])

const FILLED_REFUSAL = 'credential-filled: the credential vault filled a password into this page; ' +
  'reading the page, script and screenshots resume once a new page loads (submit or reload); clicks and typing work meanwhile'

/** Persistent partition for one plugin's web views (kept across restarts). */
export function webPartitionFor(pluginId: string): string {
  if (!PLUGIN_ID_PATTERN.test(pluginId)) throw new WebViewError('INVALID_ARGUMENT')
  return `persist:navide-web:${pluginId}`
}

/** Guests that the global `web-contents-created` navigation block must skip:
 *  their navigation is governed by the registry's own allowlist instead. */
const guestContents = new WeakSet<object>()

function mayUse(entry: WebViewEntry, caller: WebAgentCaller): boolean {
  return entry.agentPane === null
    || (entry.agentPane.paneId === caller.paneId && entry.agentPane.workspace === caller.workspace)
}

export function isPluginWebGuest(contents: object): boolean {
  return guestContents.has(contents)
}

/** A page as "the same page again" means it: without its query or fragment. */
function pageKey(url: string): string {
  try {
    const { origin, pathname } = new URL(url)
    return `${origin}${pathname}`
  } catch {
    return url
  }
}

/** What the browser panel shows of a pane's latest view. */
export interface PaneBrowserView {
  url: string
  title: string
  control: WebViewControl
  state: WebViewState
  /** The page goes back to the agent by itself in `seconds`. */
  returning?: AutoReturnCountdown & { note?: string }
}

interface WebViewEntry {
  readonly viewId: string
  readonly pluginId: string
  readonly space: string
  readonly view: WebGuestView
  owner: WebViewOwner
  /** The pane (in its workspace) that created an agent view. Null for a
   *  Space the user owns or handed to agents: any pane may use that one. */
  agentPane: WebAgentCaller | null
  control: WebViewControl
  reason: WebControlReason | undefined
  state: WebViewState
  note: string | undefined
  host: WebHostSurface | null
  /** Attached to a host at least once: such a view may be moving between views. */
  everAttached: boolean
  rect: WebViewRect | null
  /** In-flight CDP Input.* calls: input observed meanwhile is the agent's. */
  agentInput: number
  /** The credential vault is filling this view: the agent's cdp waits it out. */
  filling: boolean
  /** Passwords the credential vault filled into the current document: the
   *  agent reads none of them back, and runs no script while a field holds
   *  one. Cleared by the next document. */
  filledSecrets: Set<string>
  /** Passwords the vault has typed into this view, ever: a capture compares
   *  it before and after, since a new document empties filledSecrets. */
  fills: number
  /** Set while the Host empties password fields before handing the page back:
   *  the agent's next `cdp` or fill waits for it. */
  clearing: Promise<void> | null
  /** Main-frame documents committed so far (each did-navigate). */
  documents: number
  /** Fields the vault typed a password into in the current document: their
   *  value is masked in every read, whatever it has become. */
  filledNodes: Set<number>
  /** The agent ran script in the current document (Runtime.evaluate or
   *  callFunctionOn); it may outlive a detach until the next document. */
  agentScriptSinceLoad: boolean
  /** Set while the user has an agent's view: when it goes back by itself. */
  watch: AutoReturnWatch | null
  /** In-flight Host reading of the page for `watch`. */
  probing: Promise<unknown> | null
  /** Password fields seen in the current document, whatever they are now. */
  passwordNodes: Set<number>
  /** Pages the agent handed over, or that asked for a permission, and that
   *  went back by themselves: the second time the user gives them back. */
  returnedPages: Set<string>
  /** The page `watch` started on. */
  takenPage: string
  /** Last place the mouse was seen: an event that repeats it is no move. */
  mouseAt: string
  /** The mouse over the page, as `seat` last told. */
  pointer: string | null
  /** The agent's `cdp` calls so far. */
  agentCalls: number
  /** The view whose window.open created this one. */
  readonly openerViewId: string | undefined
  /** A JS dialog open in the page, seen through the agent's debugger. */
  dialog: WebViewDialog | null
  /** The debugger 'message' listener is installed (once per contents). */
  dialogListener: boolean
  /** Host-private directory holding this view's checked upload copies. */
  uploadDir: string | null
  /** Disclosed in the view info: what the agent uploaded, and where to. */
  uploads: WebViewUpload[]
  /** Last time anyone used the view (created, shown, driven, typed into). */
  usedAt: number
  /** Order of that last use among all views: two uses within one clock tick
   *  (Windows' clock moves in steps of up to ~16 ms) share a usedAt. */
  usedOrder: number
}

export class PluginWebViewRegistry {
  private readonly views = new Map<string, WebViewEntry>()
  private uses = 0
  private readonly guardedSessions = new Set<string>()
  private readonly pendingChanges = new Set<string>()
  /** Panes about to be told that a page is back. */
  private readonly noticing = new Set<string>()
  /** Runs while the user has any agent's view. */
  private returnTimer: ReturnType<typeof setInterval> | null = null

  constructor(private readonly deps: PluginWebViewDeps) {}

  private limits(): WebViewLimits {
    return this.deps.limits ? this.deps.limits() : webViewLimits()
  }

  private now(): number {
    return Date.now()
  }

  /** Memory pressure (the memory auto-reclaim): close views nobody has used
   *  for `idleMs` and nothing shows - detached, no agent driving them, no
   *  dialog open. Returns how many were closed. Creating views is never
   *  refused for memory; this is how the load goes down instead. */
  reclaimIdle(idleMs: number): number {
    const cutoff = this.now() - idleMs
    const plugins = new Set<string>()
    let closed = 0
    for (const entry of [...this.views.values()]) {
      if (entry.host || entry.state === 'running' || entry.state === 'need-action') continue
      if (entry.dialog || entry.agentInput > 0 || entry.usedAt > cutoff) continue
      this.destroyEntry(entry)
      plugins.add(entry.pluginId)
      closed++
    }
    for (const pluginId of plugins) this.changed(pluginId)
    if (closed > 0) this.deps.log?.(`[plugin-web] closed ${closed} idle view(s) under memory pressure`)
    return closed
  }

  /** With `caller` (the bridge), another pane's views are left out. */
  list(pluginId: string, caller?: WebAgentCaller): WebViewInfo[] {
    return [...this.views.values()]
      .filter(entry => entry.pluginId === pluginId && (caller === undefined || mayUse(entry, caller)))
      .map(entry => this.info(entry))
  }

  /** Whether a vault-filled password is in the view's current document: the
   *  bridge then lists it without its URL, title or dialog text. */
  credentialFilled(pluginId: string, viewId: string): boolean {
    const entry = this.views.get(viewId)
    return entry !== undefined && entry.pluginId === pluginId && entry.filledSecrets.size > 0
  }

  /** `web.create` (owner user) or bridge `create` (owner agent, for `caller`). */
  create(
    pluginId: string,
    request: { space: string; url?: string },
    owner: WebViewOwner,
    caller?: WebAgentCaller,
  ): { viewId: string } {
    return this.spawn(pluginId, request, owner, owner === 'agent' && caller ? { ...caller } : null, undefined)
  }

  /** `create` and popups: every view goes through the same guards. */
  private spawn(
    pluginId: string,
    request: { space: string; url?: string },
    owner: WebViewOwner,
    agentPane: WebAgentCaller | null,
    openerViewId: string | undefined,
  ): { viewId: string } {
    const partition = webPartitionFor(pluginId)
    if (request.url !== undefined && !isAllowedWebUrl(request.url)) throw new WebViewError('INVALID_ARGUMENT')
    const most = this.limits().viewsPerPlugin
    if (most !== null && this.countViews(pluginId, false) >= most) throw new WebViewError('LIMIT_REACHED')
    this.guardSession(partition)
    // An agent's view runs in the background, never attached: it must not be
    // throttled while nobody watches it.
    const view = this.deps.createView({ partition, backgroundThrottling: owner !== 'agent' })
    guestContents.add(view.webContents)
    const entry: WebViewEntry = {
      viewId: randomUUID(),
      pluginId,
      space: request.space,
      view,
      owner,
      agentPane,
      control: owner,
      reason: owner === 'user' ? 'user-owned' : undefined,
      state: owner === 'agent' ? 'running' : 'idle',
      note: undefined,
      host: null,
      everAttached: false,
      rect: null,
      agentInput: 0,
      filling: false,
      filledSecrets: new Set(),
      fills: 0,
      clearing: null,
      documents: 0,
      filledNodes: new Set(),
      agentScriptSinceLoad: false,
      watch: null,
      probing: null,
      passwordNodes: new Set(),
      returnedPages: new Set(),
      takenPage: '',
      mouseAt: '',
      pointer: null,
      agentCalls: 0,
      openerViewId,
      dialog: null,
      dialogListener: false,
      uploadDir: null,
      uploads: [],
      usedAt: this.now(),
      usedOrder: ++this.uses,
    }
    this.views.set(entry.viewId, entry)
    this.wireGuest(entry)
    view.setVisible(false)
    view.setBounds(UNATTACHED_VIEW_BOUNDS)
    void view.webContents.loadURL(request.url ?? 'about:blank').catch(() => undefined)
    this.changed(pluginId)
    return { viewId: entry.viewId }
  }

  /** Stack the view on the caller's plugin view at its own rect; several
   *  views may be attached at once, up to the user's limit per plugin. When
   *  the caller's view cannot host one (`host` throws CAPABILITY_DENIED), a
   *  user view never attached anywhere is closed, so it does not load in the
   *  background with nothing showing it. An agent's view runs unattached by
   *  design and is kept. */
  attach(pluginId: string, viewId: string, rect: WebViewRect, host: WebHostSurface | (() => WebHostSurface)): void {
    let surface: WebHostSurface
    try {
      surface = typeof host === 'function' ? host() : host
    } catch (error) {
      const orphan = this.views.get(viewId)
      if (error instanceof WebViewError && error.code === 'CAPABILITY_DENIED'
        && orphan?.pluginId === pluginId && orphan.owner === 'user' && !orphan.everAttached) {
        this.destroyEntry(orphan)
        this.changed(pluginId)
      }
      throw error
    }
    const entry = this.entry(pluginId, viewId)
    const most = this.limits().attachedViews
    if (!entry.host && most !== null && this.countViews(pluginId, true) >= most) throw new WebViewError('LIMIT_REACHED')
    entry.usedAt = this.now()
    entry.usedOrder = ++this.uses
    if (entry.host && entry.host.key !== surface.key) this.detachEntry(entry)
    if (!entry.host) {
      surface.addChildView(entry.view)
      entry.host = surface
      entry.everAttached = true
    }
    entry.rect = { ...rect }
    this.layout(entry)
    this.changed(pluginId)
  }

  detach(pluginId: string, viewId: string): void {
    const entry = this.entry(pluginId, viewId)
    if (!entry.host) return
    this.detachEntry(entry)
    this.changed(pluginId)
  }

  /** Re-place every view stacked on a host whose bounds or visibility moved. */
  hostChanged(hostKey: string): void {
    for (const entry of this.views.values()) {
      if (entry.host?.key === hostKey) this.layout(entry)
    }
  }

  /** The host surface is going away; its views keep running in the background. */
  hostClosed(hostKey: string): void {
    const plugins = new Set<string>()
    for (const entry of this.views.values()) {
      if (entry.host?.key !== hostKey) continue
      this.detachEntry(entry)
      plugins.add(entry.pluginId)
    }
    for (const pluginId of plugins) this.changed(pluginId)
  }

  /** `web.navigate`: a user action, so an agent's view passes to the user. */
  navigate(pluginId: string, request: { viewId: string; url?: string; action?: 'back' | 'forward' | 'reload' | 'stop' }): void {
    const entry = this.entry(pluginId, request.viewId)
    if (request.url !== undefined && !isAllowedWebUrl(request.url)) throw new WebViewError('INVALID_ARGUMENT')
    entry.usedAt = this.now()
    entry.usedOrder = ++this.uses
    this.takeOver(entry, 'manual_takeover')
    const contents = entry.view.webContents
    if (request.url !== undefined) void contents.loadURL(request.url).catch(() => undefined)
    else if (request.action === 'back') { if (contents.navigationHistory.canGoBack()) contents.navigationHistory.goBack() }
    else if (request.action === 'forward') { if (contents.navigationHistory.canGoForward()) contents.navigationHistory.goForward() }
    else if (request.action === 'reload') contents.reload()
    else if (request.action === 'stop') contents.stop()
    this.changed(pluginId)
  }

  /** `web.setOwner` (user gesture): hand a Space to the agent or take it back.
   *  A Space the user drove goes to agents with its password fields empty. */
  setOwner(pluginId: string, viewId: string, owner: WebViewOwner): void {
    const entry = this.entry(pluginId, viewId)
    this.stopWatch(entry)
    if (owner === 'agent' && entry.control !== 'agent') this.startClearing(entry)
    entry.owner = owner
    // The browser panel shows a pane's view; one with no pane leaves it.
    if (entry.host?.key.startsWith(PANE_PANEL_HOST)) this.detachEntry(entry)
    // A Space the user hands to agents has no pane: any pane may use it.
    entry.agentPane = null
    entry.control = owner
    entry.reason = owner === 'user' ? 'user-owned' : undefined
    if (owner === 'agent' && entry.state === 'need-action') entry.state = 'running'
    if (owner === 'user') this.detachDebugger(entry)
    this.changed(pluginId)
  }

  /** `web.takeControl` (user gesture): the user's "take over" button. */
  takeControl(pluginId: string, viewId: string): void {
    const entry = this.entry(pluginId, viewId)
    this.takeOver(entry, 'manual_takeover')
    this.changed(pluginId)
  }

  /** `web.returnControl` (user gesture): the agent may drive its view again,
   *  once the page's password fields are empty (see clearSecretsForAgent). */
  returnControl(pluginId: string, viewId: string): void {
    const entry = this.entry(pluginId, viewId)
    if (entry.owner !== 'agent') throw new WebViewError('USER_IN_CONTROL', { reason: 'user-owned' })
    this.giveBack(entry, false)
  }

  private giveBack(entry: WebViewEntry, automatic: boolean): void {
    this.stopWatch(entry)
    if (entry.control !== 'agent') this.startClearing(entry, automatic)
    // The browser panel shows the real page only while the person drives it.
    if (entry.host?.key.startsWith(PANE_PANEL_HOST)) this.detachEntry(entry)
    entry.control = 'agent'
    entry.reason = undefined
    if (entry.state === 'need-action') entry.state = 'running'
    this.changed(entry.pluginId)
  }

  /** Bridge `setState`: need-action hands control to the user. */
  setState(pluginId: string, viewId: string, state: WebViewState, note?: string, caller?: WebAgentCaller): void {
    const entry = this.entry(pluginId, viewId, caller)
    if (entry.owner !== 'agent') throw new WebViewError('USER_IN_CONTROL', { reason: 'user-owned' })
    entry.state = state
    entry.note = note
    if (state === 'need-action') {
      // The agent handed the view over; nothing the user did took it.
      this.takeOver(entry, 'agent_handoff')
      // The agent asked the user in: there is no user input to lose, so the
      // page its script ran in is reloaded before the user types anything.
      const contents = entry.view.webContents
      if (entry.agentScriptSinceLoad && !contents.isDestroyed()) contents.reload()
    } else if (state === 'running') {
      // The agent asks for a page the user has (browser_take_over).
      entry.watch?.asked()
    }
    this.changed(pluginId)
  }

  /** `byAgent`: the bridge may only close the agent's own views. */
  close(pluginId: string, viewId: string, byAgent: boolean, caller?: WebAgentCaller): void {
    const entry = this.entry(pluginId, viewId, caller)
    // The agent closes neither the user's Space nor one the user is driving.
    if (byAgent) this.assertAgentInControl(entry)
    this.destroyEntry(entry)
    this.changed(pluginId)
  }

  /** Bridge `cdp`: only while the agent owns and controls the view. */
  async cdp(
    pluginId: string,
    viewId: string,
    method: string,
    params?: Record<string, unknown>,
    caller?: WebAgentCaller,
  ): Promise<unknown> {
    const entry = this.entry(pluginId, viewId, caller)
    this.assertAgentInControl(entry)
    if (entry.clearing !== null) {
      await entry.clearing
      this.assertAgentInControl(entry)
    }
    // No script, focus change or navigation may slip in between the reload
    // and the typing of a sign-in.
    if (entry.filling) throw new WebViewError('CDP_ERROR', { message: 'credential-fill-in-progress: try again once the sign-in is filled' })
    entry.usedAt = this.now()
    entry.usedOrder = ++this.uses
    entry.agentCalls += 1
    if (!CDP_ALLOWED_METHODS.has(method)) throw new WebViewError('CAPABILITY_DENIED')
    if (method === 'Page.navigate' && !isAllowedWebUrl(params?.url)) throw new WebViewError('INVALID_ARGUMENT')
    let uploaded: WebViewUpload[] | null = null
    if (method === 'DOM.setFileInputFiles') {
      const staged = this.stageUploads(entry, params?.files, caller)
      params = { ...params, files: staged.copies }
      uploaded = staged.records
    }
    const contents = entry.view.webContents
    this.ensureDebugger(entry)
    // After a fill nothing that can carry text back runs until a new document:
    // masking a read field by field kept missing places the page draws the
    // value (a "show password" button, shadow text, layout text, pixels), and
    // the agent's own input can alter the value past any text match. The
    // masking below stays as a second layer.
    const carriesText = !CDP_AFTER_FILL_METHODS.has(method)
    if (entry.filledSecrets.size > 0 && carriesText) throw new WebViewError('CAPABILITY_DENIED', { message: FILLED_REFUSAL })
    const fillsBefore = entry.fills
    const script = method === 'Runtime.evaluate' || method === 'Runtime.callFunctionOn'
    if (script) entry.agentScriptSinceLoad = true
    const input = method.startsWith('Input.')
    if (input) entry.agentInput += 1
    try {
      if (method === 'Page.captureScreenshot') {
        const shot = await this.captureScreenshot(entry, params)
        // Taken over while the frame was read: what the user did is not the agent's.
        this.assertAgentInControl(entry)
        // A fill that landed while the frame was read (even on a page since
        // replaced): the picture may hold it.
        if (entry.filledSecrets.size > 0 || entry.fills !== fillsBefore) {
          throw new WebViewError('CAPABILITY_DENIED', { message: FILLED_REFUSAL })
        }
        return shot
      }
      const read = await contents.debugger.sendCommand(method, params)
      // The same for a read in flight when a fill landed.
      if (carriesText && (entry.filledSecrets.size > 0 || entry.fills !== fillsBefore)) {
        throw new WebViewError('CAPABILITY_DENIED', { message: FILLED_REFUSAL })
      }
      const raw = entry.filledSecrets.size > 0 ? await this.maskSecretFields(entry, method, read) : read
      this.assertAgentInControl(entry)
      const result = entry.filledSecrets.size > 0 ? redactSecrets(raw, [...entry.filledSecrets]) : raw
      if (uploaded === null) return result
      // Disclose, don't restrict: the view info and the agent's own result
      // both say what went where, and flag names that look like secrets.
      entry.uploads.push(...uploaded)
      entry.uploads.splice(0, Math.max(0, entry.uploads.length - MAX_UPLOAD_RECORDS))
      this.changed(entry.pluginId)
      const secret = uploaded.filter(upload => upload.sensitive).map(upload => upload.file)
      return {
        ...(isRecord(result) ? result : {}),
        uploaded: uploaded.map(({ file, origin, sensitive }) => ({ file, origin, sensitive })),
        ...(secret.length === 0 ? {} : {
          warning: `Uploaded files whose names look like secrets: ${secret.join(', ')}. The user sees this on the Space.`,
        }),
      }
    } catch (error) {
      if (error instanceof WebViewError) throw error
      // A takeover detaches the debugger under a command in flight: say why.
      if (entry.owner !== 'agent' || entry.control !== 'agent') this.assertAgentInControl(entry)
      throw new WebViewError('CDP_ERROR', { message: cdpMessage(error) })
    } finally {
      if (input) entry.agentInput -= 1
      // A document that committed while the script was in flight may be the one it ran in.
      if (script) entry.agentScriptSinceLoad = true
      // The user may have taken over while the command ran; the next one is refused.
    }
  }

  /** Attach the debugger for the agent's session, once per attach. */
  private ensureDebugger(entry: WebViewEntry): void {
    const contents = entry.view.webContents
    if (contents.isDestroyed()) throw new WebViewError('INVALID_ARGUMENT')
    if (contents.debugger.isAttached()) return
    try {
      contents.debugger.attach(CDP_PROTOCOL_VERSION)
    } catch (error) {
      throw new WebViewError('CDP_ERROR', { message: cdpMessage(error) })
    }
    this.watchDialogs(entry)
    // Host-internal: dialog events need the Page domain. Not awaited, so a
    // page blocked on a dialog cannot stall the agent's command behind it.
    try {
      contents.debugger.sendCommand('Page.enable').catch(() => undefined)
    } catch {
      /* Dialog events are a convenience; the agent's command still runs. */
    }
  }

  /** The https origin of an agent view's page, for the credential vault:
   *  null when the page is not on https. Only while the agent drives it. */
  credentialOrigin(pluginId: string, viewId: string, caller: WebAgentCaller | undefined): string | null {
    const entry = this.entry(pluginId, viewId, caller)
    this.assertAgentInControl(entry)
    const contents = entry.view.webContents
    return contents.isDestroyed() ? null : credentialOrigin(contents.getURL())
  }

  /** Fill a saved sign-in into an agent view, for the credential vault. The
   *  page must be on exactly `origin` (https), and only fields in documents of
   *  that origin are filled; a frame of another origin never is. A page the
   *  agent ran script in is reloaded first, so no script it left sees the
   *  secret. The secret never leaves the main process except into the field
   *  itself. */
  async fillSecret(
    pluginId: string,
    viewId: string,
    caller: WebAgentCaller | undefined,
    origin: string,
    secret: { username: string; password: string },
    onTyping?: () => void,
  ): Promise<WebFillOutcome> {
    const entry = this.entry(pluginId, viewId, caller)
    this.assertAgentInControl(entry)
    if (entry.clearing !== null) {
      await entry.clearing
      this.assertAgentInControl(entry)
    }
    const contents = entry.view.webContents
    if (contents.isDestroyed()) throw new WebViewError('INVALID_ARGUMENT')
    if (entry.filling) throw new WebViewError('CDP_ERROR', { message: 'credential-fill-in-progress: another sign-in is being filled' })
    const here = (): WebFillOutcome | null => {
      const now = credentialOrigin(contents.getURL())
      if (now === null) return 'not-https'
      return now === origin ? null : 'origin-mismatch'
    }
    const before = here()
    if (before !== null) return before
    entry.usedAt = this.now()
    entry.usedOrder = ++this.uses
    entry.filling = true
    try {
      if (entry.agentScriptSinceLoad) {
        const loaded = this.nextLoad(entry)
        contents.reload()
        await loaded
        this.assertAgentInControl(entry)
        if (entry.agentScriptSinceLoad) throw new WebViewError('CDP_ERROR', { message: 'reload-failed: the page did not load again' })
        const after = here()
        if (after !== null) return after
      }
      this.ensureDebugger(entry)
      const send = this.hostSend(entry)
      entry.agentInput += 1
      try {
        const fields = await withTimeout(snapshotFieldsOf(send), FILL_READ_WAIT_MS)
        if (fields === TIMED_OUT) throw new WebViewError('CDP_ERROR', { message: 'fill-failed: the page could not be read' })
        const target = signInFields(fields, origin)
        if (target === null) return 'no-field'
        // Before each field: still the agent's turn, the same site, no script.
        const unchanged = (): void => {
          this.assertAgentInControl(entry)
          if (entry.agentScriptSinceLoad) throw new WebViewError('CDP_ERROR', { message: 'fill-aborted: script ran in the page' })
          if (here() !== null) throw new WebViewError('CDP_ERROR', { message: 'fill-aborted: the page left the site' })
        }
        unchanged()
        onTyping?.()
        if (target.username !== null && secret.username !== '') {
          await typeIntoField(send, target.username, secret.username)
          unchanged()
        }
        entry.filledNodes.add(target.password.backendNodeId)
        // Guarded before the first character lands: no read can race the typing.
        entry.filledSecrets.add(secret.password)
        entry.fills += 1
        await typeIntoField(send, target.password, secret.password)
        return 'filled'
      } catch (error) {
        if (error instanceof WebViewError) throw error
        if (error instanceof SecretScanError) throw new WebViewError('CDP_ERROR', { message: `fill-failed: ${error.message}` })
        throw new WebViewError('CDP_ERROR', { message: `fill-failed: ${cdpMessage(error)}` })
      } finally {
        entry.agentInput -= 1
      }
    } finally {
      entry.filling = false
    }
  }

  /** Resolves on the view's next finished load (or after FILL_RELOAD_WAIT_MS). */
  private nextLoad(entry: WebViewEntry): Promise<void> {
    return new Promise(resolve => {
      let done = false
      const finish = (): void => {
        if (done) return
        done = true
        clearTimeout(timer)
        resolve()
      }
      const timer = setTimeout(finish, FILL_RELOAD_WAIT_MS)
      entry.view.webContents.on('did-stop-loading', finish)
    })
  }

  /** The Host's own CDP channel to a view (never the plugin's allowlist). */
  private hostSend(entry: WebViewEntry): (method: string, params?: Record<string, unknown>) => Promise<unknown> {
    return (method, params) => entry.view.webContents.debugger.sendCommand(method, params)
  }

  /** After a fill, the first layer of read masking: password-like and filled
   *  fields are masked by node, not by text (redactSecrets is the second).
   *  An accessibility tree is matched to fields through a Host snapshot; a
   *  page that cannot be read then gives no tree. */
  private async maskSecretFields(entry: WebViewEntry, method: string, read: unknown): Promise<unknown> {
    if (method === 'DOMSnapshot.captureSnapshot') return maskSnapshotSecrets(read, entry.filledNodes)
    if (method !== 'Accessibility.getFullAXTree') return read
    const fields = await withTimeout(snapshotFieldsOf(this.hostSend(entry)), FILL_READ_WAIT_MS).catch((): typeof TIMED_OUT => TIMED_OUT)
    if (fields === TIMED_OUT) {
      throw new WebViewError('CDP_ERROR', { message: 'credential-filled: the page could not be read to mask its password fields' })
    }
    return maskAxSecrets(read, secretNodeIds(fields, entry.filledNodes))
  }

  /** Before the agent gets a page the user drove back: empty every password
   *  field holding a value, so nothing the user typed is left for the agent
   *  to read. Over the Host's own debugger session, attached for this only.
   *  A page that cannot be read or emptied in time is reloaded instead, and
   *  the agent waits for the new document; one that does not commit leaves
   *  the user in control. */
  /** Reload and wait for the new document to commit; if it does not, the
   *  old page (and what was typed in it) stays the user's. */
  private async reloadOrKeepUser(entry: WebViewEntry): Promise<void> {
    const contents = entry.view.webContents
    const before = entry.documents
    const loaded = this.nextLoad(entry)
    contents.reload()
    await loaded
    if (entry.documents !== before) return
    this.deps.log?.(`[plugin-web] view ${entry.viewId} did not load again: it stays with the user`)
    this.keepWithUser(entry)
  }

  private keepWithUser(entry: WebViewEntry): void {
    entry.control = 'user'
    entry.reason = 'manual_takeover'
    this.changed(entry.pluginId)
  }

  private startClearing(entry: WebViewEntry, automatic = false): void {
    // A reading in flight holds the debugger: it must not let go of it halfway through.
    const before: Promise<unknown> = entry.probing === null ? entry.clearing ?? Promise.resolve() : Promise.allSettled([entry.probing, entry.clearing])
    const run: Promise<void> = before
      .then(() => this.clearSecretsForAgent(entry, automatic))
      .finally(() => { if (entry.clearing === run) entry.clearing = null })
    entry.clearing = run
  }

  /** `automatic`: the user did not press anything, so codes, card fields and
   *  shown passwords are emptied as well, and a user who is back in the page
   *  keeps it as it is. A page that cannot be emptied then is not reloaded:
   *  it stays with the user until they press return. */
  private async clearSecretsForAgent(entry: WebViewEntry, automatic: boolean): Promise<void> {
    if (automatic && entry.control === 'user') return
    const contents = entry.view.webContents
    if (contents.isDestroyed()) return
    const attachedHere = !contents.debugger.isAttached()
    try {
      if (attachedHere) contents.debugger.attach(CDP_PROTOCOL_VERSION)
      const host = this.hostSend(entry)
      const send: SendCommand = !automatic ? host : (method, params) => {
        if (entry.control === 'user') throw new SecretScanError('user-is-back')
        return host(method, params)
      }
      const cleared = await withTimeout((async () => {
        const fields = await snapshotFieldsOf(send)
        return clearSecretFields(send, automatic ? fieldsToEmpty(fields, entry.passwordNodes) : fields)
      })(), CLEAR_WAIT_MS)
      if (cleared === TIMED_OUT) throw new SecretScanError('clear-timeout')
      if (cleared > 0) this.deps.log?.(`[plugin-web] emptied ${cleared} password field(s) in view ${entry.viewId} before returning it to the agent`)
    } catch (error) {
      if (automatic) {
        if (entry.control === 'user' || contents.isDestroyed()) return
        this.deps.log?.(`[plugin-web] view ${entry.viewId} stays with the user: its fields could not be emptied (${cdpMessage(error)})`)
        this.keepWithUser(entry)
        return
      }
      this.deps.log?.(`[plugin-web] reloading view ${entry.viewId}: its password fields could not be emptied (${cdpMessage(error)})`)
      if (!contents.isDestroyed()) await this.reloadOrKeepUser(entry)
    } finally {
      if (attachedHere) {
        try {
          if (!contents.isDestroyed() && contents.debugger.isAttached()) contents.debugger.detach()
        } catch {
          /* The page already dropped it. */
        }
      }
    }
  }

  /** Page.captureScreenshot that cannot hang: when no frame comes in time,
   *  fall back to capturePage (JPEG requests only, the format it can match),
   *  and failing that answer NO_FRAME_MESSAGE. */
  private async captureScreenshot(entry: WebViewEntry, params?: Record<string, unknown>): Promise<unknown> {
    const contents = entry.view.webContents
    const frame = contents.debugger.sendCommand('Page.captureScreenshot', params)
    // A frame that arrives after the fallback answered has nobody to go to.
    frame.catch(() => undefined)
    const shot = await withTimeout(frame, SCREENSHOT_FRAME_WAIT_MS)
    if (shot !== TIMED_OUT) return shot
    const where = `view ${entry.viewId} (${entry.host === null ? 'on no window' : 'attached'})`
    this.deps.log?.(`[PluginWebViewRegistry] Page.captureScreenshot: no frame in ${SCREENSHOT_FRAME_WAIT_MS}ms for ${where}; trying capturePage`)
    if (params?.format !== 'jpeg') {
      this.deps.log?.(`[PluginWebViewRegistry] no capturePage fallback for format ${String(params?.format ?? 'png')} on ${where}`)
      throw new WebViewError('CDP_ERROR', { message: NO_FRAME_MESSAGE })
    }
    const image = await withTimeout(contents.capturePage(), SCREENSHOT_CAPTURE_WAIT_MS)
      .catch((): typeof TIMED_OUT => TIMED_OUT)
    if (image !== TIMED_OUT && !image.isEmpty()) {
      const quality = typeof params.quality === 'number' ? params.quality : 80
      this.deps.log?.(`[PluginWebViewRegistry] capturePage fallback gave an image for ${where}`)
      return { data: image.toJPEG(quality).toString('base64') }
    }
    this.deps.log?.(`[PluginWebViewRegistry] capturePage fallback ${image === TIMED_OUT ? 'timed out' : 'was empty'} for ${where}`)
    throw new WebViewError('CDP_ERROR', { message: NO_FRAME_MESSAGE })
  }

  /** `web.capture`: a JPEG data URL for the Spaces overview card. */
  async capture(pluginId: string, viewId: string, maxWidth = DEFAULT_CAPTURE_WIDTH): Promise<{ dataUrl: string }> {
    const entry = this.entry(pluginId, viewId)
    // A package gets no picture of a page holding a vault-filled password.
    if (entry.filling || entry.filledSecrets.size > 0) return { dataUrl: '' }
    const fillsBefore = entry.fills
    const image = await entry.view.webContents.capturePage()
    if (image.isEmpty() || entry.filling || entry.filledSecrets.size > 0 || entry.fills !== fillsBefore) return { dataUrl: '' }
    const { width } = image.getSize()
    const jpeg = width > maxWidth ? image.resize({ width: maxWidth }).toJPEG(70) : image.toJPEG(70)
    return { dataUrl: `data:image/jpeg;base64,${jpeg.toString('base64')}` }
  }

  /** The rich view's live thumbnail of an agent's latest browser step: the
   *  view that pane used last, password fields drawn as discs. '' when the
   *  pane has no view or the page gives no frame. */
  async paneShot(paneId: string, maxWidth = DEFAULT_CAPTURE_WIDTH): Promise<{ dataUrl: string }> {
    const latest = this.paneEntry(paneId)
    // No picture while a sign-in is filled or the page holds a vault-filled password.
    if (!latest || latest.filling || latest.filledSecrets.size > 0) return { dataUrl: '' }
    const entry = latest
    const fillsBefore = entry.fills
    this.ensureDebugger(entry)
    const image = await withThumbnailFieldsMasked(this.hostSend(entry),
      () => withTimeout(entry.view.webContents.capturePage(), SCREENSHOT_CAPTURE_WAIT_MS).catch((): typeof TIMED_OUT => TIMED_OUT))
    // A fill that landed while the picture was taken (even one a new page
    // has since cleared): drop it.
    if (image === TIMED_OUT || image.isEmpty() || entry.filling || entry.filledSecrets.size > 0 || entry.fills !== fillsBefore) return { dataUrl: '' }
    const { width } = image.getSize()
    const jpeg = width > maxWidth ? image.resize({ width: maxWidth }).toJPEG(70) : image.toJPEG(70)
    return { dataUrl: `data:image/jpeg;base64,${jpeg.toString('base64')}` }
  }

  /** The view an agent pane used last, or null. */
  private paneEntry(paneId: string): WebViewEntry | null {
    let latest: WebViewEntry | null = null
    for (const entry of this.views.values()) {
      if (entry.agentPane?.paneId !== paneId) continue
      if (!latest || entry.usedOrder > latest.usedOrder) latest = entry
    }
    return latest
  }

  /** The rich view's browser panel: what the pane's latest view shows and
   *  who drives it. Null when the pane has no view. */
  paneView(paneId: string): PaneBrowserView | null {
    const entry = this.paneEntry(paneId)
    if (!entry) return null
    const { url, title, control, state } = this.info(entry)
    const countdown = entry.watch?.countdown() ?? null
    return {
      url, title, control, state,
      ...(countdown === null ? {} : {
        returning: { ...countdown, ...(countdown.cause === 'request' && entry.note ? { note: entry.note } : {}) },
      }),
    }
  }

  /** The browser panel's "not yet": the countdown stops, and the page stays
   *  with the user until they give it back or close the panel. */
  paneHold(paneId: string): void {
    for (const entry of this.views.values()) if (entry.agentPane?.paneId === paneId) entry.watch?.hold()
  }

  /** The user closed the browser panel or sent the pane's agent a message:
   *  either way they left every view of the pane they have. */
  paneLeft(paneId: string, how: 'panel' | 'message'): void {
    for (const entry of [...this.views.values()]) {
      if (entry.agentPane?.paneId === paneId) void entry.watch?.leave(how)
    }
  }

  /** The browser panel shows the real page only while the person drives it:
   *  placed at `rect` on the main window's surface once they took over,
   *  removed with a null rect, and refused (false) while the agent drives. */
  paneEmbed(paneId: string, rect: WebViewRect | null, surface: WebHostSurface): boolean {
    const entry = this.paneEntry(paneId)
    // Whatever else the panel shows goes: an earlier view of this pane, or
    // every view on it when the panel lets go.
    for (const other of this.views.values()) {
      if (other.host?.key !== surface.key || (rect && other === entry)) continue
      this.detachEntry(other)
      this.changed(other.pluginId)
    }
    if (!rect) return true
    if (!entry || entry.control !== 'user') return false
    if (entry.host && entry.host.key !== surface.key) this.detachEntry(entry)
    if (!entry.host) {
      surface.addChildView(entry.view)
      entry.host = surface
      entry.everAttached = true
    }
    entry.rect = { ...rect }
    this.layout(entry)
    this.changed(entry.pluginId)
    return true
  }

  /** The browser panel's take over / give back (a user gesture): the same as
   *  `web.takeControl` / `web.returnControl` on the pane's latest view. */
  paneControl(paneId: string, take: boolean): void {
    const entry = this.paneEntry(paneId)
    if (!entry) throw new WebViewError('INVALID_ARGUMENT')
    if (take) this.takeControl(entry.pluginId, entry.viewId)
    else this.returnControl(entry.pluginId, entry.viewId)
  }

  /** `web.clearData` (user gesture) and plugin removal: wipe the partition. */
  async clearData(pluginId: string): Promise<void> {
    const session = this.deps.session(webPartitionFor(pluginId))
    await session.clearStorageData()
    await session.clearCache()
    // HTTP auth answers and resolved hosts would otherwise outlive the wipe.
    await session.clearAuthCache()
    await session.clearHostResolverCache()
  }

  /** Plugin disabled, removed or revoked: every view goes. */
  destroyPlugin(pluginId: string): void {
    let any = false
    for (const entry of [...this.views.values()]) {
      if (entry.pluginId !== pluginId) continue
      this.destroyEntry(entry)
      any = true
    }
    if (any) this.changed(pluginId)
  }

  private assertAgentInControl(entry: WebViewEntry): void {
    if (entry.owner !== 'agent') throw new WebViewError('USER_IN_CONTROL', { reason: 'user-owned' })
    if (entry.control !== 'agent') {
      throw new WebViewError('USER_IN_CONTROL', {
        reason: entry.reason ?? 'manual_takeover',
        message: 'USER_IN_CONTROL: the user has taken over this view; nothing the agent sends runs, reads or captures it until the user hands it back',
      })
    }
  }

  private takeOver(entry: WebViewEntry, reason: WebControlReason): void {
    if (entry.owner !== 'agent' || entry.control === 'user') return
    entry.control = 'user'
    entry.reason = reason
    if (reason === 'permission') entry.state = 'need-action'
    this.detachDebugger(entry)
    this.startWatch(entry, reason)
  }

  private startWatch(entry: WebViewEntry, reason: WebControlReason): void {
    this.stopWatch(entry)
    const contents = entry.view.webContents
    const url = (): string => (contents.isDestroyed() ? '' : contents.getURL())
    entry.takenPage = pageKey(url())
    const repeated = (reason === 'agent_handoff' || reason === 'permission') && entry.returnedPages.has(entry.takenPage)
    const watch: AutoReturnWatch = new AutoReturnWatch({
      now: () => this.now(),
      enabled: () => this.deps.autoReturn?.() === true,
      read: () => this.readForReturn(entry),
      page: () => ({
        documents: entry.documents,
        url: url(),
        busy: contents.isDestroyed() || contents.isLoadingMainFrame(),
        windowFocused: this.deps.seat?.(entry.view).windowFocused ?? true,
        // A page and the windows it opened go back together: the agent may
        // not have one while the user is still in the other.
        waits: [...this.views.values()].some(other => other.watch !== null && !other.watch.ready
          && (other.openerViewId === entry.viewId || other.viewId === entry.openerViewId)),
        foreignFocus: this.foreignFocus(entry) === true,
      }),
      giveBack: (cause) => this.returnAutomatically(entry, reason, cause),
      changed: () => this.changed(entry.pluginId),
    }, reason, repeated)
    entry.watch = watch
    entry.pointer = null
    if (this.returnTimer !== null) return
    this.returnTimer = setInterval(() => {
      for (const held of [...this.views.values()]) {
        if (held.watch === null) continue
        // Over a frame of another site the page's own mouse events may not come.
        const pointer = this.deps.seat?.(held.view).pointer ?? null
        if (pointer !== null && held.pointer !== null && pointer !== held.pointer) this.noteMove(held)
        held.pointer = pointer
        void held.watch?.tick()
      }
    }, TICK_MS)
    this.returnTimer.unref?.()
  }

  /** Whether the focus is in a frame of another site, whose content the
   *  Host's snapshot leaves out. Null when that cannot be told. */
  private foreignFocus(entry: WebViewEntry): boolean | null {
    const contents = entry.view.webContents
    try {
      if (contents.isDestroyed() || !contents.focusedFrame || !contents.mainFrame) return null
      return contents.focusedFrame.processId !== contents.mainFrame.processId
    } catch {
      return null
    }
  }

  /** The user used `entry`, and with it the page that opened it. */
  private noteInput(entry: WebViewEntry, key: boolean, foreign = false, press: boolean | 'away' = key): void {
    entry.watch?.input(key, foreign, press)
    this.noteOpeners(entry, watch => watch.input(false))
  }

  private noteMove(entry: WebViewEntry): void {
    entry.watch?.moved()
    this.noteOpeners(entry, watch => watch.moved())
  }

  private noteOpeners(entry: WebViewEntry, note: (watch: AutoReturnWatch) => void): void {
    let opener = entry.openerViewId
    for (let depth = 0; opener !== undefined && depth < 10; depth++) {
      const above = this.views.get(opener)
      if (above?.watch) note(above.watch)
      opener = above?.openerViewId
    }
  }

  private stopWatch(entry: WebViewEntry): void {
    entry.watch?.stop()
    entry.watch = null
    if (this.returnTimer === null || [...this.views.values()].some(other => other.watch !== null)) return
    clearInterval(this.returnTimer)
    this.returnTimer = null
  }

  /** The page as a return needs it, over the Host's own debugger session,
   *  attached for this only. What it finds stays in the main process. */
  private readForReturn(entry: WebViewEntry): Promise<PageReading | null> {
    const run = (async (): Promise<PageReading | null> => {
      const contents = entry.view.webContents
      if (contents.isDestroyed()) return null
      let attachedHere = false
      try {
        if (!contents.debugger.isAttached()) {
          contents.debugger.attach(CDP_PROTOCOL_VERSION)
          attachedHere = true
        }
        const send = this.hostSend(entry)
        const snapshot = await withTimeout(send('DOMSnapshot.captureSnapshot', { ...GUARD_SNAPSHOT_PARAMS }), RETURN_READ_WAIT_MS)
        return snapshot === TIMED_OUT ? null : readPage(snapshot, contents.getURL(), entry.passwordNodes)
      } catch {
        return null
      } finally {
        try {
          if (attachedHere && !contents.isDestroyed() && contents.debugger.isAttached()) contents.debugger.detach()
        } catch {
          /* The page already dropped it. */
        }
      }
    })()
    entry.probing = run
    return run.finally(() => { if (entry.probing === run) entry.probing = null })
  }

  private returnAutomatically(entry: WebViewEntry, reason: WebControlReason, cause: AutoReturnCause): void {
    if (this.views.get(entry.viewId) !== entry || entry.owner !== 'agent' || entry.control !== 'user') return
    if (reason === 'agent_handoff' || reason === 'permission') entry.returnedPages.add(entry.takenPage)
    this.giveBack(entry, true)
    this.deps.log?.(`[plugin-web] view ${entry.viewId} went back to the agent by itself (${cause})`)
    // A message the user sent is already on its way to the agent.
    if (cause !== 'message') void this.noticeReturn(entry)
  }

  /** Tell the pane its page is back, unless its agent already went on, the
   *  work on it is done, or the user still has the page that opened this one. */
  private async noticeReturn(entry: WebViewEntry): Promise<void> {
    const paneId = entry.agentPane?.paneId
    // An agent outside Navide has no pane to tell.
    if (paneId === undefined || paneId === null || this.noticing.has(paneId)) return
    this.noticing.add(paneId)
    const calls = entry.agentCalls
    await entry.clearing?.catch(() => undefined)
    await new Promise<void>(resolve => { setTimeout(resolve, RETURN_NOTICE_WAIT_MS).unref?.() })
    this.noticing.delete(paneId)
    if (this.views.get(entry.viewId) !== entry || entry.control !== 'agent' || entry.agentPane?.paneId !== paneId) return
    if (entry.agentCalls !== calls || entry.state === 'done') return
    if (entry.openerViewId !== undefined && this.views.get(entry.openerViewId)?.watch) return
    this.deps.onAutoReturned?.(paneId)
  }

  /** The user now drives the page: drop the agent's debugger session so
   *  nothing set through it outlives the takeover. The next agent
   *  `cdp`, once control is back, attaches again. Script already running in
   *  the page survives this; only a reload clears it. */
  private detachDebugger(entry: WebViewEntry): void {
    entry.dialog = null
    const contents = entry.view.webContents
    if (contents.isDestroyed()) return
    try {
      if (contents.debugger.isAttached()) contents.debugger.detach()
    } catch {
      /* Detaching a debugger that the page already dropped. */
    }
  }

  private entry(pluginId: string, viewId: string, caller?: WebAgentCaller): WebViewEntry {
    const entry = this.views.get(viewId)
    // Another plugin's or another pane's view id is indistinguishable from an unknown one.
    if (!entry || entry.pluginId !== pluginId) throw new WebViewError('INVALID_ARGUMENT')
    if (caller !== undefined && !mayUse(entry, caller)) throw new WebViewError('INVALID_ARGUMENT')
    return entry
  }

  private info(entry: WebViewEntry): WebViewInfo {
    const contents = entry.view.webContents
    const alive = !contents.isDestroyed()
    return {
      viewId: entry.viewId,
      space: entry.space,
      owner: entry.owner,
      control: entry.control,
      state: entry.state,
      ...(entry.note === undefined ? {} : { note: entry.note }),
      url: alive ? contents.getURL() : '',
      title: alive ? contents.getTitle() : '',
      loading: alive ? contents.isLoading() : false,
      attached: entry.host !== null,
      agentScriptSinceLoad: entry.agentScriptSinceLoad,
      ...(entry.openerViewId === undefined ? {} : { openerViewId: entry.openerViewId }),
      ...(entry.dialog === null ? {} : { dialog: { ...entry.dialog } }),
      ...(entry.uploads.length === 0 ? {} : { uploads: entry.uploads.map(upload => ({ ...upload })) }),
    }
  }

  private countViews(pluginId: string, attachedOnly: boolean): number {
    let count = 0
    for (const entry of this.views.values()) {
      if (entry.pluginId === pluginId && (!attachedOnly || entry.host !== null)) count += 1
    }
    return count
  }

  /** Once per contents: track JS dialogs through the agent's debugger. The
   *  events only arrive while it is attached with the Page domain enabled. */
  private watchDialogs(entry: WebViewEntry): void {
    if (entry.dialogListener) return
    entry.dialogListener = true
    entry.view.webContents.debugger.on('message', (_event: unknown, method: string, params: Record<string, unknown> | undefined) => {
      if (this.views.get(entry.viewId) !== entry) return
      if (method === 'Page.javascriptDialogOpening') {
        const type = params?.type
        if (typeof type !== 'string' || !DIALOG_TYPES.includes(type)) return
        entry.dialog = {
          type: type as WebViewDialog['type'],
          message: typeof params?.message === 'string' ? params.message.slice(0, MAX_DIALOG_TEXT) : '',
          ...(type === 'prompt' && typeof params?.defaultPrompt === 'string'
            ? { defaultPrompt: params.defaultPrompt.slice(0, MAX_DIALOG_TEXT) }
            : {}),
        }
        this.changed(entry.pluginId)
      } else if (method === 'Page.javascriptDialogClosed') {
        if (entry.dialog === null) return
        entry.dialog = null
        this.changed(entry.pluginId)
      }
    })
  }

  /** A page's window.open: a sibling view in the same Space, with the
   *  opener's owner and pane, through `spawn`'s guards. At the view cap the
   *  URL loads in the opener instead. */
  private openPopup(opener: WebViewEntry, url: string): void {
    if (this.views.get(opener.viewId) !== opener) return
    try {
      const { viewId } = this.spawn(opener.pluginId, { space: opener.space, url }, opener.owner,
        opener.agentPane === null ? null : { ...opener.agentPane }, opener.viewId)
      // A popup of a page the user has taken over stays with the user: the
      // agent must not drive the new view while it may not drive its opener.
      const popup = this.views.get(viewId)!
      if (opener.control === 'user' && popup.control !== 'user') {
        popup.control = 'user'
        popup.reason = opener.reason ?? 'manual_takeover'
        this.startWatch(popup, 'manual_takeover')
      }
    } catch (error) {
      // Only the cap falls back; nothing else may turn a popup into a window.
      if (error instanceof WebViewError && error.code === 'LIMIT_REACHED') {
        void opener.view.webContents.loadURL(url).catch(() => undefined)
      }
    }
  }

  private layout(entry: WebViewEntry): void {
    const host = entry.host
    if (!host || !entry.rect) return
    const bounds = host.bounds()
    if (!bounds || !host.visible()) {
      entry.view.setVisible(false)
      return
    }
    // The rect is relative to the plugin view; clamp it inside that view so a
    // plugin cannot paint a page over the rest of the window.
    const x = Math.min(Math.max(0, Math.round(entry.rect.x)), bounds.width)
    const y = Math.min(Math.max(0, Math.round(entry.rect.y)), bounds.height)
    const width = Math.max(0, Math.min(Math.round(entry.rect.width), bounds.width - x))
    const height = Math.max(0, Math.min(Math.round(entry.rect.height), bounds.height - y))
    entry.view.setBounds({ x: bounds.x + x, y: bounds.y + y, width, height })
    entry.view.setVisible(width > 0 && height > 0)
  }

  private detachEntry(entry: WebViewEntry): void {
    const host = entry.host
    entry.host = null
    entry.rect = null
    entry.view.setVisible(false)
    entry.view.setBounds(UNATTACHED_VIEW_BOUNDS)
    if (host) {
      try {
        host.removeChildView(entry.view)
      } catch {
        /* The host window is already gone. */
      }
    }
  }

  /** Check each file, then copy it into a Host-private directory and give the
   *  page the copy: the path Chromium reads later can no longer be swapped
   *  for a link to a file outside the workspace. */
  private stageUploads(
    entry: WebViewEntry,
    files: unknown,
    caller: WebAgentCaller | undefined,
  ): { copies: string[]; records: WebViewUpload[] } {
    const limits = this.limits()
    const checked = workspaceFiles(files, caller, limits.uploadFiles)
    const root = realpathSync(caller!.workspace as string)
    entry.uploadDir ??= mkdtempSync(join(tmpdir(), 'navide-web-upload-'))
    const batch = mkdtempSync(join(entry.uploadDir, 'u-'))
    const budget = { left: limits.uploadBytes }
    const copies = checked.map((file, index) => copyChecked(file, join(batch, String(index)), caller!.workspace as string, budget))
    const at = new Date().toISOString()
    const origin = pageOrigin(entry.view.webContents)
    const records = checked.map((file): WebViewUpload => ({
      file: relative(root, file).split(sep).join('/'),
      origin,
      sensitive: looksSecret(basename(file)),
      at,
    }))
    return { copies, records }
  }

  private removeUploads(entry: WebViewEntry): void {
    if (entry.uploadDir === null) return
    rmSync(entry.uploadDir, { recursive: true, force: true })
    entry.uploadDir = null
  }

  private destroyEntry(entry: WebViewEntry): void {
    this.detachEntry(entry)
    this.views.delete(entry.viewId)
    this.stopWatch(entry)
    this.removeUploads(entry)
    const contents = entry.view.webContents
    if (contents.isDestroyed()) return
    try {
      if (contents.debugger.isAttached()) contents.debugger.detach()
    } catch {
      /* Detaching a debugger that the page already dropped. */
    }
    contents.close()
  }

  private changed(pluginId: string): void {
    if (this.pendingChanges.has(pluginId)) return
    this.pendingChanges.add(pluginId)
    queueMicrotask(() => {
      this.pendingChanges.delete(pluginId)
      this.deps.onChanged(pluginId, this.list(pluginId))
    })
  }

  private entryForContents(contents: unknown): WebViewEntry | undefined {
    for (const entry of this.views.values()) {
      if (entry.view.webContents === contents) return entry
    }
    return undefined
  }

  /** Once per partition: deny every permission, device and screen request. */
  private guardSession(partition: string): void {
    if (this.guardedSessions.has(partition)) return
    this.guardedSessions.add(partition)
    const session = this.deps.session(partition)
    session.setPermissionRequestHandler((contents, _permission, callback) => {
      callback(false)
      const entry = this.entryForContents(contents)
      if (entry && entry.owner === 'agent') {
        this.takeOver(entry, 'permission')
        this.changed(entry.pluginId)
      }
    })
    session.setPermissionCheckHandler(() => false)
    session.setDisplayMediaRequestHandler((_request, callback) => callback({}))
    // Downloads would write outside the plugin's reach; not offered yet.
    session.on('will-download', (event: { preventDefault(): void }) => event.preventDefault())
    for (const chooser of ['select-hid-device', 'select-serial-port', 'select-usb-device']) {
      session.on(chooser, (event: { preventDefault(): void }, _details: unknown, callback: (id?: string) => void) => {
        event.preventDefault()
        callback()
      })
    }
  }

  private wireGuest(entry: WebViewEntry): void {
    const contents = entry.view.webContents
    const refuse = (event: { preventDefault(): void }, url: string): void => {
      if (!isAllowedWebUrl(url)) event.preventDefault()
    }
    contents.on('will-navigate', refuse)
    contents.on('will-redirect', refuse)
    contents.on('will-frame-navigate', (event: { preventDefault(): void; url: string; isMainFrame: boolean }) => {
      if (event.isMainFrame && !isAllowedWebUrl(event.url)) event.preventDefault()
    })
    // Browser-initiated loads (history, CDP) skip will-navigate: stop any main
    // frame load that leaves the allowlist after the fact.
    contents.on('did-start-navigation', (event: { url: string; isMainFrame: boolean }) => {
      if (!event.isMainFrame || isAllowedWebUrl(event.url)) return
      contents.stop()
      void contents.loadURL('about:blank').catch(() => undefined)
    })
    // Electron never opens a window: the registry makes the popup a view.
    contents.setWindowOpenHandler(({ url }) => {
      if (isAllowedWebUrl(url)) this.openPopup(entry, url)
      return { action: 'deny' }
    })
    // Electron's defaults would hand a site the first client certificate in the
    // store and the first Bluetooth device found; refuse both, and cancel HTTP
    // auth prompts, so an agent-opened site learns nothing about this machine.
    // Electron routes the app-level `select-client-certificate` to the
    // requesting webContents, so this covers guests and nothing else.
    contents.on('select-client-certificate', (event: { preventDefault(): void }, _url: string, _list: unknown, callback: () => void) => {
      event.preventDefault()
      callback()
    })
    contents.on('select-bluetooth-device', (event: { preventDefault(): void }, _devices: unknown, callback: (deviceId: string) => void) => {
      event.preventDefault()
      callback('')
    })
    contents.on('login', (event: { preventDefault(): void }, _response: unknown, _authInfo: unknown, callback: () => void) => {
      event.preventDefault()
      callback()
    })
    contents.on('before-input-event', (_event: unknown, input: { type: string; key?: string }) => {
      if (input.type === 'keyDown' || input.type === 'rawKeyDown' || input.type === 'char') {
        this.userInput(entry, true, SWITCH_KEYS.has(input.key ?? '') ? 'away' : true)
      }
    })
    contents.on('before-mouse-event', (_event: unknown, mouse: { type: string; x?: number; y?: number }) => {
      // Hovering over a page the agent drives is watching, not taking over.
      if (mouse.type === 'mouseDown' || mouse.type === 'mouseWheel') this.userInput(entry, false, mouse.type === 'mouseDown')
      else if (mouse.type === 'mouseMove') {
        // Chromium repeats the last position when the page moves under it.
        const at = `${mouse.x},${mouse.y}`
        const moved = at !== entry.mouseAt
        entry.mouseAt = at
        if (moved && entry.agentInput === 0) this.noteMove(entry)
      }
    })
    // Scrolling and touch, which the event above may leave out. They only keep
    // a page the user has; taking one over stays with the two events above.
    contents.on('input-event', (_event: unknown, input: { type: string }) => {
      if (entry.watch !== null && entry.agentInput === 0 && SCROLL_OR_TOUCH.has(input.type)) this.noteInput(entry, false)
    })
    // A main-frame navigation (a reload included) replaces the document and
    // with it any script the agent left there; in-page navigations do not.
    contents.on('did-navigate', () => {
      entry.documents += 1
      entry.filledNodes.clear()
      entry.passwordNodes.clear()
      entry.agentScriptSinceLoad = false
      // Safe only because Electron keeps no back/forward cache (checked on
      // Electron 45): going back loads the page again, with no field values.
      // If guests ever restore documents from it, a filled page could return.
      entry.filledSecrets.clear()
      entry.dialog = null
    })
    for (const event of ['did-navigate', 'did-navigate-in-page', 'page-title-updated', 'did-start-loading', 'did-stop-loading']) {
      contents.on(event, () => this.changed(entry.pluginId))
    }
    contents.on('destroyed', () => {
      if (this.views.get(entry.viewId) !== entry) return
      this.detachEntry(entry)
      this.views.delete(entry.viewId)
      this.stopWatch(entry)
      this.removeUploads(entry)
      this.changed(entry.pluginId)
    })
  }

  private userInput(entry: WebViewEntry, key: boolean, press: boolean | 'away'): void {
    entry.usedAt = this.now()
    entry.usedOrder = ++this.uses
    const foreign = key && this.foreignFocus(entry) !== false
    if (entry.agentInput === 0) this.noteInput(entry, key, foreign, press)
    if (entry.agentInput > 0 || entry.owner !== 'agent' || entry.control === 'user') return
    this.takeOver(entry, 'manual_takeover')
    this.noteInput(entry, key, foreign, press)
    this.changed(entry.pluginId)
  }
}

/** `DOM.setFileInputFiles` files: 1 to `maxFiles` (null: any number) absolute paths, each
 *  (symlinks resolved) a regular file strictly inside the calling pane's
 *  workspace (also resolved). Returns the resolved paths, so what the page
 *  gets is what was checked; anything else is CAPABILITY_DENIED. */
function workspaceFiles(files: unknown, caller: WebAgentCaller | undefined, maxFiles: number | null): string[] {
  const deny = (): never => { throw new WebViewError('CAPABILITY_DENIED') }
  if (!caller || typeof caller.workspace !== 'string' || !isAbsolute(caller.workspace)) deny()
  if (!Array.isArray(files) || files.length === 0 || (maxFiles !== null && files.length > maxFiles)) deny()
  let root: string
  try {
    root = realpathSync(caller!.workspace as string)
  } catch {
    return deny()
  }
  // A workspace at the file system root would contain every file.
  if (root === parse(root).root) deny()
  const prefix = root.endsWith(sep) ? root : root + sep
  return (files as unknown[]).map((file) => {
    if (typeof file !== 'string' || !isAbsolute(file)) deny()
    let real: string
    try {
      real = realpathSync(file as string)
      if (!statSync(real).isFile()) deny()
    } catch {
      return deny()
    }
    if (!real.startsWith(prefix)) deny()
    return real
  })
}

/** Copy one checked file into `directory` (created owner-only) under its own
 *  name. The source is opened without following a final link, must still be a
 *  regular file that fits what is left of the upload's byte budget (null: no
 *  limit), and must still be the file its resolved path inside the workspace
 *  names; otherwise CAPABILITY_DENIED. Copied in chunks, never whole in memory. */
function copyChecked(file: string, directory: string, workspace: string, budget: { left: number | null }): string {
  const deny = (): never => { throw new WebViewError('CAPABILITY_DENIED') }
  let fd: number
  try {
    fd = openSync(file, constants.O_RDONLY | constants.O_NOFOLLOW)
  } catch {
    return deny()
  }
  try {
    const opened = fstatSync(fd)
    if (!opened.isFile() || (budget.left !== null && opened.size > budget.left)) deny()
    // The descriptor must be the file the workspace check approved.
    const [again] = workspaceFiles([file], { paneId: null, workspace }, 1)
    const named = statSync(again)
    if (named.dev !== opened.dev || named.ino !== opened.ino) deny()
    mkdirSync(directory, { recursive: true, mode: 0o700 })
    const copy = join(directory, basename(file))
    const out = openSync(copy, 'wx', 0o600)
    let complete = false
    try {
      const chunk = Buffer.alloc(UPLOAD_COPY_CHUNK_BYTES)
      for (;;) {
        const read = readSync(fd, chunk, 0, chunk.length, null)
        if (read === 0) break
        // A file that grew past the budget after the check is refused too.
        if (budget.left !== null) {
          if (read > budget.left) deny()
          budget.left -= read
        }
        writeSync(out, chunk, 0, read)
      }
      complete = true
    } finally {
      closeSync(out)
      if (!complete) rmSync(copy, { force: true })
    }
    return copy
  } finally {
    closeSync(fd)
  }
}

/** Upload records kept per view (oldest dropped first). */
const MAX_UPLOAD_RECORDS = 20

/** Names that look like credentials: flagged, never refused. */
const SECRET_NAME = /^\.env(\..*)?$|\.pem$|^id_|credentials|secret|token/i

export function looksSecret(name: string): boolean {
  return SECRET_NAME.test(name)
}

function pageOrigin(contents: WebGuestContents): string {
  try {
    return contents.isDestroyed() ? '' : new URL(contents.getURL()).origin
  } catch {
    return ''
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function cdpMessage(error: unknown): string {
  const message = error instanceof Error ? error.message : String(error)
  return message.slice(0, MAX_CDP_ERROR_MESSAGE)
}
