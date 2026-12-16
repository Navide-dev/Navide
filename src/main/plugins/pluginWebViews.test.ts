import { existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, statSync, symlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { basename, join } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  isPluginWebGuest,
  looksSecret,
  NO_FRAME_MESSAGE,
  PluginWebViewRegistry,
  SCREENSHOT_CAPTURE_WAIT_MS,
  SCREENSHOT_FRAME_WAIT_MS,
  UNATTACHED_VIEW_BOUNDS,
  WebViewError,
  webPartitionFor,
  type WebGuestSession,
  type WebGuestView,
  type WebHostSurface,
  type WebViewLimits,
} from './pluginWebViews'
import type { WebViewInfo } from './webCapability'

type Listener = (...args: any[]) => void
/** An Electron input event: the Host may cancel it. */
const inputEvent = (): { preventDefault(): void; prevented: boolean } => {
  const event = { prevented: false, preventDefault(): void { event.prevented = true } }
  return event
}

class FakeEmitter {
  readonly listeners = new Map<string, Listener[]>()
  on(event: string, listener: Listener): this {
    this.listeners.set(event, [...(this.listeners.get(event) ?? []), listener])
    return this
  }
  emit(event: string, ...args: unknown[]): void {
    for (const listener of this.listeners.get(event) ?? []) listener(...args)
  }
}

class FakeContents extends FakeEmitter {
  destroyed = false
  url = 'about:blank'
  loads: string[] = []
  stopped = 0
  closed = 0
  windowOpenHandler: ((details: { url: string }) => { action: 'deny' }) | null = null
  readonly sent: Array<{ method: string; params?: Record<string, unknown> }> = []
  attached = false
  readonly debuggerEvents = new FakeEmitter()
  readonly debugger = {
    on: (event: string, listener: Listener): unknown => this.debuggerEvents.on(event, listener),
    isAttached: (): boolean => this.attached,
    attach: (): void => { this.attached = true },
    detach: (): void => { this.attached = false },
    sendCommand: async (method: string, params?: Record<string, unknown>): Promise<unknown> => {
      this.sent.push({ method, ...(params === undefined ? {} : { params }) })
      return { ok: method }
    },
  }
  readonly navigationHistory = {
    canGoBack: (): boolean => true,
    canGoForward: (): boolean => false,
    goBack: vi.fn(),
    goForward: vi.fn(),
  }
  isDestroyed(): boolean { return this.destroyed }
  async loadURL(url: string): Promise<void> { this.loads.push(url); this.url = url }
  getURL(): string { return this.url }
  getTitle(): string { return 'Title' }
  isLoading(): boolean { return false }
  stop(): void { this.stopped += 1 }
  reloads = 0
  reload(): void { this.reloads += 1 }
  close(): void { this.closed += 1; this.destroyed = true; this.emit('destroyed') }
  setWindowOpenHandler(handler: (details: { url: string }) => { action: 'deny' }): void { this.windowOpenHandler = handler }
  readonly replayed: unknown[] = []
  sendInputEvent(event: unknown): void { this.replayed.push(event) }
  async capturePage(): Promise<any> {
    const jpeg = Buffer.from('jpeg')
    return { isEmpty: () => false, getSize: () => ({ width: 1000, height: 800 }), resize: () => ({ toJPEG: () => jpeg }), toJPEG: () => jpeg }
  }
}

class FakeView implements WebGuestView {
  readonly webContents = new FakeContents()
  bounds: unknown = null
  visible = true
  constructor(readonly options: { partition: string; backgroundThrottling: boolean }) {}
  setBounds(rect: unknown): void { this.bounds = rect }
  setVisible(visible: boolean): void { this.visible = visible }
}

class FakeSession extends FakeEmitter implements WebGuestSession {
  permissionHandler: ((contents: unknown, permission: string, callback: (granted: boolean) => void) => void) | null = null
  checkHandler: (() => boolean) | null = null
  displayHandler: ((request: unknown, callback: (streams: Record<string, never>) => void) => void) | null = null
  cleared = 0
  authCleared = 0
  hostsCleared = 0
  setPermissionRequestHandler(handler: NonNullable<FakeSession['permissionHandler']>): void { this.permissionHandler = handler }
  setPermissionCheckHandler(handler: () => boolean): void { this.checkHandler = handler }
  setDisplayMediaRequestHandler(handler: NonNullable<FakeSession['displayHandler']>): void { this.displayHandler = handler }
  async clearStorageData(): Promise<void> { this.cleared += 1 }
  async clearCache(): Promise<void> {}
  async clearAuthCache(): Promise<void> { this.authCleared += 1 }
  async clearHostResolverCache(): Promise<void> { this.hostsCleared += 1 }
}

// The limits these tests pin (the user's settings; the view counts default to
// automatic and uploads to 100 files and 2 GB).
const MAX_VIEWS_PER_PLUGIN = 32
const MAX_ATTACHED_VIEWS = 9
let webLimits: WebViewLimits
const pinnedLimits = (): WebViewLimits => ({
  viewsPerPlugin: MAX_VIEWS_PER_PLUGIN, attachedViews: MAX_ATTACHED_VIEWS, uploadFiles: 16, uploadBytes: 64 * 1024 * 1024,
})
beforeEach(() => { webLimits = pinnedLimits() })

function setup() {
  const views: FakeView[] = []
  const sessions = new Map<string, FakeSession>()
  const changes: Array<{ pluginId: string; views: WebViewInfo[] }> = []
  const registry = new PluginWebViewRegistry({
    createView: (options) => {
      const view = new FakeView(options)
      views.push(view)
      return view
    },
    session: (partition) => {
      let session = sessions.get(partition)
      if (!session) {
        session = new FakeSession()
        sessions.set(partition, session)
      }
      return session
    },
    onChanged: (pluginId, list) => changes.push({ pluginId, views: list }),
    limits: () => webLimits,
  })
  return { registry, views, sessions, changes }
}

function host(key = 'host-1', bounds = { x: 100, y: 50, width: 800, height: 600 }) {
  const children: WebGuestView[] = []
  const surface: WebHostSurface & { children: WebGuestView[]; shown: boolean; rect: typeof bounds | null } = {
    key,
    children,
    shown: true,
    rect: bounds,
    addChildView: (view) => { children.push(view) },
    removeChildView: (view) => { children.splice(children.indexOf(view), 1) },
    bounds: () => surface.rect,
    visible: () => surface.shown,
  }
  return surface
}

function errorOf(fn: () => unknown): WebViewError {
  try {
    fn()
  } catch (error) {
    if (error instanceof WebViewError) return error
    throw error
  }
  throw new Error('expected a WebViewError')
}

async function rejectionOf(promise: Promise<unknown>): Promise<WebViewError> {
  try {
    await promise
  } catch (error) {
    if (error instanceof WebViewError) return error
    throw error
  }
  throw new Error('expected a WebViewError')
}

const nextTick = (): Promise<void> => new Promise(resolve => queueMicrotask(resolve))

describe('partition isolation', () => {
  it('gives each plugin its own persistent partition', () => {
    const { registry, views } = setup()
    registry.create('navide.browser', { space: 'a' }, 'user')
    registry.create('acme.docs', { space: 'b' }, 'user')
    expect(views.map(view => view.options.partition)).toEqual([
      'persist:navide-web:navide.browser',
      'persist:navide-web:acme.docs',
    ])
  })

  it('refuses a plugin id that could name another partition', () => {
    expect(errorOf(() => webPartitionFor('../x')).code).toBe('INVALID_ARGUMENT')
    expect(errorOf(() => webPartitionFor('')).code).toBe('INVALID_ARGUMENT')
  })

  it('never shows one plugin the views of another', () => {
    const { registry } = setup()
    const { viewId } = registry.create('acme.docs', { space: 'b' }, 'agent')
    expect(registry.list('navide.browser')).toEqual([])
    expect(errorOf(() => registry.close('navide.browser', viewId, true)).code).toBe('INVALID_ARGUMENT')
    expect(errorOf(() => registry.attach('navide.browser', viewId, { x: 0, y: 0, width: 10, height: 10 }, host())).code)
      .toBe('INVALID_ARGUMENT')
  })

  it('clears only the calling plugin partition', async () => {
    const { registry, sessions } = setup()
    registry.create('navide.browser', { space: 'a' }, 'user')
    registry.create('acme.docs', { space: 'b' }, 'user')
    await registry.clearData('navide.browser')
    expect(sessions.get('persist:navide-web:navide.browser')?.cleared).toBe(1)
    expect(sessions.get('persist:navide-web:acme.docs')?.cleared).toBe(0)
    expect(sessions.get('persist:navide-web:navide.browser')).toMatchObject({ authCleared: 1, hostsCleared: 1 })
    expect(sessions.get('persist:navide-web:acme.docs')).toMatchObject({ authCleared: 0, hostsCleared: 0 })
  })
})

describe('navigation allowlist', () => {
  it('refuses to create or navigate to a non-http(s) URL', () => {
    const { registry } = setup()
    expect(errorOf(() => registry.create('navide.browser', { space: 'a', url: 'file:///etc/passwd' }, 'user')).code)
      .toBe('INVALID_ARGUMENT')
    const { viewId } = registry.create('navide.browser', { space: 'a' }, 'user')
    expect(errorOf(() => registry.navigate('navide.browser', { viewId, url: 'javascript:alert(1)' })).code)
      .toBe('INVALID_ARGUMENT')
  })

  it('blocks a page from navigating or redirecting off the allowlist', () => {
    const { registry, views } = setup()
    registry.create('navide.browser', { space: 'a' }, 'user')
    const contents = views[0].webContents
    for (const event of ['will-navigate', 'will-redirect']) {
      const blocked = { preventDefault: vi.fn() }
      contents.emit(event, blocked, 'file:///Users/someone/.ssh/id_rsa')
      expect(blocked.preventDefault).toHaveBeenCalled()
      const allowed = { preventDefault: vi.fn() }
      contents.emit(event, allowed, 'https://example.com/')
      expect(allowed.preventDefault).not.toHaveBeenCalled()
    }
    const frame = { preventDefault: vi.fn(), url: 'chrome://settings', isMainFrame: true }
    contents.emit('will-frame-navigate', frame)
    expect(frame.preventDefault).toHaveBeenCalled()
  })

  it('stops a browser-initiated main-frame load that leaves the allowlist', () => {
    const { registry, views } = setup()
    registry.create('navide.browser', { space: 'a' }, 'user')
    const contents = views[0].webContents
    contents.emit('did-start-navigation', { url: 'file:///etc/hosts', isMainFrame: true })
    expect(contents.stopped).toBe(1)
    expect(contents.loads.at(-1)).toBe('about:blank')
  })

  it('opens an allowed window.open as a sibling view and never opens a window', () => {
    const { registry, views } = setup()
    const pane = { paneId: 'p-a', workspace: '/w' }
    const opener = registry.create('navide.browser', { space: 'task' }, 'agent', pane)
    const contents = views[0].webContents
    expect(contents.windowOpenHandler?.({ url: 'https://example.com/popup' })).toEqual({ action: 'deny' })
    expect(contents.loads).toEqual(['about:blank'])
    expect(views).toHaveLength(2)
    const popup = views[1]
    // Through create's guards: same partition, guest exemption, agent rule for throttling, wired guest.
    expect(popup.options).toEqual({ partition: webPartitionFor('navide.browser'), backgroundThrottling: false })
    expect(isPluginWebGuest(popup.webContents)).toBe(true)
    expect(popup.webContents.loads).toEqual(['https://example.com/popup'])
    expect(popup.webContents.windowOpenHandler).not.toBeNull()
    const info = registry.list('navide.browser').find(view => view.viewId !== opener.viewId)!
    expect(info).toMatchObject({ space: 'task', owner: 'agent', control: 'agent', state: 'running', openerViewId: opener.viewId })
    expect(registry.list('navide.browser').find(view => view.viewId === opener.viewId)).not.toHaveProperty('openerViewId')
    // The popup belongs to the opener's pane: another pane cannot see it.
    expect(registry.list('navide.browser', pane).map(view => view.viewId)).toContain(info.viewId)
    expect(registry.list('navide.browser', { paneId: 'p-b', workspace: '/w' })).toEqual([])
  })

  it('keeps a popup with the user when the user has taken over its agent opener', async () => {
    const { registry, views } = setup()
    const pane = { paneId: 'p-a', workspace: '/w' }
    const opener = registry.create('navide.browser', { space: 'task' }, 'agent', pane)
    registry.takeControl('navide.browser', opener.viewId)
    views[0].webContents.windowOpenHandler?.({ url: 'https://example.com/popup' })
    const popup = registry.list('navide.browser').find(view => view.viewId !== opener.viewId)!
    expect(popup).toMatchObject({ space: 'task', owner: 'agent', control: 'user', openerViewId: opener.viewId })
    await expect(registry.cdp('navide.browser', popup.viewId, 'Accessibility.getFullAXTree', {}, pane))
      .rejects.toMatchObject({ code: 'USER_IN_CONTROL', reason: 'manual_takeover' })
    registry.returnControl('navide.browser', popup.viewId)
    expect(registry.list('navide.browser').find(view => view.viewId === popup.viewId)).toMatchObject({ control: 'agent' })
  })

  it('gives a popup of a user Space to the user, in the same Space', () => {
    const { registry, views } = setup()
    const opener = registry.create('navide.browser', { space: 'mine' }, 'user')
    views[0].webContents.windowOpenHandler?.({ url: 'https://example.com/login' })
    expect(views[1].options.backgroundThrottling).toBe(true)
    const popup = registry.list('navide.browser').find(view => view.viewId !== opener.viewId)!
    expect(popup).toMatchObject({ space: 'mine', owner: 'user', control: 'user', state: 'idle', openerViewId: opener.viewId })
  })

  it('does nothing for a window.open off the allowlist', () => {
    const { registry, views } = setup()
    registry.create('navide.browser', { space: 'a' }, 'user')
    const contents = views[0].webContents
    for (const url of ['file:///etc/hosts', 'javascript:alert(1)', 'chrome://settings']) {
      expect(contents.windowOpenHandler?.({ url })).toEqual({ action: 'deny' })
    }
    expect(views).toHaveLength(1)
    expect(contents.loads).toEqual(['about:blank'])
  })

  it('loads a popup in the opener once the plugin has its maximum of views', () => {
    const { registry, views } = setup()
    for (let index = 0; index < MAX_VIEWS_PER_PLUGIN; index++) registry.create('navide.browser', { space: `s-${index}` }, 'user')
    const contents = views[0].webContents
    expect(contents.windowOpenHandler?.({ url: 'https://example.com/popup' })).toEqual({ action: 'deny' })
    expect(views).toHaveLength(MAX_VIEWS_PER_PLUGIN)
    expect(contents.loads.at(-1)).toBe('https://example.com/popup')
  })

  it('exempts its guests from the global navigation block', () => {
    const { registry, views } = setup()
    registry.create('navide.browser', { space: 'a' }, 'user')
    expect(isPluginWebGuest(views[0].webContents)).toBe(true)
    expect(isPluginWebGuest({})).toBe(false)
  })
})

describe('permissions', () => {
  it('denies every permission and hands an agent view to the user', async () => {
    const { registry, views, sessions } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'a' }, 'agent')
    const session = sessions.get('persist:navide-web:navide.browser')!
    const callback = vi.fn()
    session.permissionHandler?.(views[0].webContents, 'geolocation', callback)
    expect(callback).toHaveBeenCalledWith(false)
    expect(session.checkHandler?.()).toBe(false)
    const view = registry.list('navide.browser').find(entry => entry.viewId === viewId)!
    expect(view).toMatchObject({ control: 'user', state: 'need-action' })
    const error = await rejectionOf(registry.cdp('navide.browser', viewId, 'Runtime.evaluate', { expression: '1' }))
    expect(error).toMatchObject({ code: 'USER_IN_CONTROL', reason: 'permission' })
  })

  it('answers client certificate, Bluetooth and HTTP auth requests with nothing', () => {
    const { registry, views } = setup()
    registry.create('navide.browser', { space: 'a' }, 'agent')
    const contents = views[0].webContents
    const certificate = { preventDefault: vi.fn() }
    const pickCertificate = vi.fn()
    contents.emit('select-client-certificate', certificate, 'https://mtls.example.com/', [{ subjectName: 'me' }], pickCertificate)
    expect(certificate.preventDefault).toHaveBeenCalled()
    expect(pickCertificate).toHaveBeenCalledWith()
    const bluetooth = { preventDefault: vi.fn() }
    const pickDevice = vi.fn()
    contents.emit('select-bluetooth-device', bluetooth, [{ deviceId: 'd1', deviceName: 'Keyboard' }], pickDevice)
    expect(bluetooth.preventDefault).toHaveBeenCalled()
    expect(pickDevice).toHaveBeenCalledWith('')
    const login = { preventDefault: vi.fn() }
    const answer = vi.fn()
    contents.emit('login', login, { url: 'https://example.com/' }, { isProxy: false, host: 'example.com' }, answer)
    expect(login.preventDefault).toHaveBeenCalled()
    expect(answer).toHaveBeenCalledWith()
  })

  it('cancels downloads and screen capture requests', () => {
    const { registry, sessions } = setup()
    registry.create('navide.browser', { space: 'a' }, 'user')
    const session = sessions.get('persist:navide-web:navide.browser')!
    const download = { preventDefault: vi.fn() }
    session.emit('will-download', download)
    expect(download.preventDefault).toHaveBeenCalled()
    const callback = vi.fn()
    session.displayHandler?.({}, callback)
    expect(callback).toHaveBeenCalledWith({})
  })
})

describe('user in control', () => {
  it('refuses cdp on a user-owned view', async () => {
    const { registry, views } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'mine' }, 'user')
    const error = await rejectionOf(registry.cdp('navide.browser', viewId, 'Runtime.evaluate', {}))
    expect(error).toMatchObject({ code: 'USER_IN_CONTROL', reason: 'user-owned' })
    expect(views[0].webContents.sent).toEqual([])
  })

  it('refuses the bridge closing a user-owned view', () => {
    const { registry } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'mine' }, 'user')
    expect(errorOf(() => registry.close('navide.browser', viewId, true))).toMatchObject({
      code: 'USER_IN_CONTROL',
      reason: 'user-owned',
    })
    registry.close('navide.browser', viewId, false)
    expect(registry.list('navide.browser')).toEqual([])
  })

  it('hands control to the user on a click or key press, not on hover', async () => {
    const { registry, views } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'agent' }, 'agent')
    const contents = views[0].webContents
    contents.emit('before-mouse-event', inputEvent(), { type: 'mouseMove' })
    await expect(registry.cdp('navide.browser', viewId, 'Runtime.evaluate', {})).resolves.toEqual({ ok: 'Runtime.evaluate' })
    contents.emit('before-mouse-event', inputEvent(), { type: 'mouseDown' })
    const error = await rejectionOf(registry.cdp('navide.browser', viewId, 'Runtime.evaluate', {}))
    expect(error).toMatchObject({ code: 'USER_IN_CONTROL', reason: 'manual_takeover' })

    const second = registry.create('navide.browser', { space: 'agent-2' }, 'agent')
    views[1].webContents.emit('before-input-event', inputEvent(), { type: 'keyDown' })
    expect(registry.list('navide.browser').find(view => view.viewId === second.viewId)?.control).toBe('user')
  })

  it('does not treat the agent own CDP input as a takeover', async () => {
    const { registry, views } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'agent' }, 'agent')
    const contents = views[0].webContents
    contents.debugger.sendCommand = async (method: string) => {
      // The Host's own Page.enable on attach is not the agent's input.
      if (method.startsWith('Input.')) contents.emit('before-mouse-event', inputEvent(), { type: 'mouseDown' })
      return { ok: method }
    }
    await registry.cdp('navide.browser', viewId, 'Input.dispatchMouseEvent', { type: 'mousePressed' })
    expect(registry.list('navide.browser')[0].control).toBe('agent')
  })

  it('a user navigation takes the view, returnControl gives it back', async () => {
    const { registry } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'agent' }, 'agent')
    registry.navigate('navide.browser', { viewId, action: 'reload' })
    expect(registry.list('navide.browser')[0].control).toBe('user')
    registry.returnControl('navide.browser', viewId)
    expect(registry.list('navide.browser')[0].control).toBe('agent')
    await expect(registry.cdp('navide.browser', viewId, 'Runtime.evaluate', {})).resolves.toBeDefined()
  })

  it('takeControl hands an agent view to the user', async () => {
    const { registry } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'agent' }, 'agent')
    registry.takeControl('navide.browser', viewId)
    expect((await rejectionOf(registry.cdp('navide.browser', viewId, 'Runtime.evaluate', {})))).toMatchObject({
      code: 'USER_IN_CONTROL',
      reason: 'manual_takeover',
    })
  })

  it('need-action hands control to the user until it is returned', async () => {
    const { registry } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'agent' }, 'agent')
    registry.setState('navide.browser', viewId, 'need-action', 'Solve the captcha')
    expect(registry.list('navide.browser')[0]).toMatchObject({ control: 'user', state: 'need-action', note: 'Solve the captcha' })
    expect((await rejectionOf(registry.cdp('navide.browser', viewId, 'Runtime.evaluate', {}))).code).toBe('USER_IN_CONTROL')
    registry.returnControl('navide.browser', viewId)
    expect(registry.list('navide.browser')[0]).toMatchObject({ control: 'agent', state: 'running' })
  })

  it('a handoff is refused as the agent handing over, not as a user takeover', async () => {
    const { registry } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'agent' }, 'agent')
    registry.setState('navide.browser', viewId, 'need-action', 'Solve the captcha')
    expect(await rejectionOf(registry.cdp('navide.browser', viewId, 'Runtime.evaluate', {}))).toMatchObject({
      code: 'USER_IN_CONTROL',
      reason: 'agent_handoff',
    })
  })

  it('detaches the debugger on every takeover and re-attaches on the next agent cdp', async () => {
    const { registry, views, sessions } = setup()
    const takeovers: Array<(viewId: string, contents: (typeof views)[number]['webContents']) => void> = [
      (_viewId, contents) => contents.emit('before-mouse-event', inputEvent(), { type: 'mouseDown' }),
      (_viewId, contents) => contents.emit('before-input-event', inputEvent(), { type: 'keyDown' }),
      (viewId) => registry.takeControl('navide.browser', viewId),
      (viewId) => registry.navigate('navide.browser', { viewId, action: 'reload' }),
      (viewId) => registry.setState('navide.browser', viewId, 'need-action', 'Sign In'),
      (_viewId, contents) => sessions.get('persist:navide-web:navide.browser')!.permissionHandler?.(contents, 'geolocation', () => {}),
      (viewId) => registry.setOwner('navide.browser', viewId, 'user'),
    ]
    for (const [index, takeOver] of takeovers.entries()) {
      const { viewId } = registry.create('navide.browser', { space: `agent-${index}` }, 'agent')
      const contents = views[index].webContents
      await registry.cdp('navide.browser', viewId, 'Runtime.evaluate', { expression: '1' })
      expect(contents.attached, `takeover ${index}`).toBe(true)
      takeOver(viewId, contents)
      // The Host may look where a click lands over its own short session first.
      await settle()
      expect(contents.attached, `takeover ${index}`).toBe(false)
      if (registry.list('navide.browser').find(view => view.viewId === viewId)?.owner === 'agent') {
        registry.returnControl('navide.browser', viewId)
      } else {
        registry.setOwner('navide.browser', viewId, 'agent')
      }
      await registry.cdp('navide.browser', viewId, 'Runtime.evaluate', { expression: '2' })
      expect(contents.attached, `takeover ${index}`).toBe(true)
    }
  })

  it('setOwner moves a Space between the user and the agent', async () => {
    const { registry } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'mine' }, 'user')
    registry.setOwner('navide.browser', viewId, 'agent')
    await expect(registry.cdp('navide.browser', viewId, 'Runtime.evaluate', {})).resolves.toBeDefined()
    registry.setOwner('navide.browser', viewId, 'user')
    expect((await rejectionOf(registry.cdp('navide.browser', viewId, 'Runtime.evaluate', {}))).reason).toBe('user-owned')
    expect(errorOf(() => registry.returnControl('navide.browser', viewId)).reason).toBe('user-owned')
    expect(errorOf(() => registry.setState('navide.browser', viewId, 'done')).reason).toBe('user-owned')
  })
})

describe('agent script since load', () => {
  it('is set by Runtime.evaluate and callFunctionOn and cleared when the main frame loads a new document', async () => {
    const { registry, views } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'agent' }, 'agent')
    const contents = views[0].webContents
    const flag = () => registry.list('navide.browser')[0].agentScriptSinceLoad
    expect(flag()).toBe(false)
    await registry.cdp('navide.browser', viewId, 'DOMSnapshot.captureSnapshot', {})
    await registry.cdp('navide.browser', viewId, 'Input.insertText', { text: 'a' })
    expect(flag()).toBe(false)
    await registry.cdp('navide.browser', viewId, 'Runtime.evaluate', { expression: '1' })
    expect(flag()).toBe(true)
    contents.emit('did-navigate-in-page', {}, 'https://example.com/#a', true)
    expect(flag()).toBe(true)
    contents.emit('did-navigate', {}, 'https://example.com/next')
    expect(flag()).toBe(false)
    await registry.cdp('navide.browser', viewId, 'Runtime.callFunctionOn', { functionDeclaration: 'function () {}' })
    expect(flag()).toBe(true)
  })

  it('stays set when the main frame commits a new document while the script is in flight', async () => {
    const { registry, views } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'agent' }, 'agent')
    const contents = views[0].webContents
    const flag = () => registry.list('navide.browser')[0].agentScriptSinceLoad
    // The evaluate can land in the document that commits while it is on the wire.
    contents.debugger.sendCommand = async () => {
      contents.emit('did-navigate', {}, 'https://example.com/next')
      return {}
    }
    await registry.cdp('navide.browser', viewId, 'Runtime.evaluate', { expression: '1' })
    expect(flag()).toBe(true)
    contents.debugger.sendCommand = async () => {
      contents.emit('did-navigate', {}, 'https://example.com/again')
      throw new Error('Execution context was destroyed.')
    }
    await expect(registry.cdp('navide.browser', viewId, 'Runtime.callFunctionOn', {})).rejects.toBeDefined()
    expect(flag()).toBe(true)
  })

  it('reloads the page when the agent hands it to the user with its script in it', async () => {
    const { registry, views } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'agent' }, 'agent')
    await registry.cdp('navide.browser', viewId, 'Runtime.evaluate', { expression: '1' })
    registry.setState('navide.browser', viewId, 'need-action', 'Sign In')
    expect(views[0].webContents.reloads).toBe(1)
    expect(registry.list('navide.browser')[0]).toMatchObject({ control: 'user', state: 'need-action' })
  })

  it('does not reload on an agent hand-off when the agent ran no script in the page', async () => {
    const { registry, views } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'agent' }, 'agent')
    await registry.cdp('navide.browser', viewId, 'Input.insertText', { text: 'a' })
    registry.setState('navide.browser', viewId, 'need-action', 'Sign In')
    expect(views[0].webContents.reloads).toBe(0)
    expect(registry.list('navide.browser')[0]).toMatchObject({ control: 'user', state: 'need-action', agentScriptSinceLoad: false })
  })

  it('never reloads when the user takes over by clicking, typing or the take-over button', async () => {
    const { registry, views, sessions } = setup()
    const takeovers: Array<(viewId: string, contents: (typeof views)[number]['webContents']) => void> = [
      (_viewId, contents) => contents.emit('before-mouse-event', inputEvent(), { type: 'mouseDown' }),
      (_viewId, contents) => contents.emit('before-input-event', inputEvent(), { type: 'keyDown' }),
      (viewId) => registry.takeControl('navide.browser', viewId),
      (_viewId, contents) => sessions.get('persist:navide-web:navide.browser')!.permissionHandler?.(contents, 'geolocation', () => {}),
      (viewId) => registry.setOwner('navide.browser', viewId, 'user'),
    ]
    for (const [index, takeOver] of takeovers.entries()) {
      const { viewId } = registry.create('navide.browser', { space: `agent-${index}` }, 'agent')
      const contents = views[index].webContents
      await registry.cdp('navide.browser', viewId, 'Runtime.evaluate', { expression: '1' })
      takeOver(viewId, contents)
      expect(contents.reloads, `takeover ${index}`).toBe(0)
      expect(registry.list('navide.browser').find(view => view.viewId === viewId)?.agentScriptSinceLoad, `takeover ${index}`).toBe(true)
    }
  })

})

describe('cdp scope', () => {
  it('refuses methods that reach past the page', async () => {
    const { registry, views } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'agent' }, 'agent')
    for (const method of [
      'Target.createTarget',
      'Browser.setDownloadBehavior',
      'Page.setDownloadBehavior',
      'DOM.setFileInputFiles',
      'Input.dispatchDragEvent',
      'Network.loadNetworkResource',
      'Storage.clearDataForOrigin',
      'SystemInfo.getInfo',
      'IO.read',
    ]) {
      expect((await rejectionOf(registry.cdp('navide.browser', viewId, method, {}))).code, method).toBe('CAPABILITY_DENIED')
    }
    expect((await rejectionOf(registry.cdp('navide.browser', viewId, 'Page.navigate', { url: 'file:///etc/hosts' }))).code)
      .toBe('INVALID_ARGUMENT')
    expect(views[0].webContents.sent).toEqual([])
    await registry.cdp('navide.browser', viewId, 'Page.navigate', { url: 'https://example.com/' })
    await registry.cdp('navide.browser', viewId, 'Accessibility.getFullAXTree', {})
    // Page.enable is the Host's own, sent once when it attaches the debugger.
    expect(views[0].webContents.sent.map(entry => entry.method)).toEqual(['Page.enable', 'Page.navigate', 'Accessibility.getFullAXTree'])
  })

  it('refuses cookie, cache, interception and persistent-injection methods inside page domains', async () => {
    const { registry, views } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'agent' }, 'agent')
    for (const method of [
      'Network.getCookies',
      'Network.getAllCookies',
      'Network.setCookie',
      'Network.setCookies',
      'Network.deleteCookies',
      'Network.clearBrowserCookies',
      'Network.clearBrowserCache',
      'Network.setRequestInterception',
      'Network.enable',
      'Fetch.enable',
      'Fetch.continueRequest',
      'Fetch.fulfillRequest',
      'Fetch.getResponseBody',
      'Page.addScriptToEvaluateOnNewDocument',
      'Page.reload',
      'Runtime.addBinding',
      'DOMStorage.setDOMStorageItem',
      'DOMStorage.removeDOMStorageItem',
      'DOMStorage.clear',
      'DOMStorage.getDOMStorageItems',
    ]) {
      expect((await rejectionOf(registry.cdp('navide.browser', viewId, method, {}))).code, method).toBe('CAPABILITY_DENIED')
    }
    expect(views[0].webContents.sent).toEqual([])
  })

  it('allows every method the Navide Browser backend sends', async () => {
    const { registry, views } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'agent' }, 'agent')
    const methods = [
      'Accessibility.getFullAXTree',
      'DOM.focus',
      'DOM.getBoxModel',
      'DOM.resolveNode',
      'DOM.scrollIntoViewIfNeeded',
      'DOMSnapshot.captureSnapshot',
      'Input.dispatchKeyEvent',
      'Input.dispatchMouseEvent',
      'Input.insertText',
      'Page.captureScreenshot',
      'Page.getNavigationHistory',
      'Page.handleJavaScriptDialog',
      'Page.navigateToHistoryEntry',
      'Runtime.callFunctionOn',
      'Runtime.evaluate',
    ]
    for (const method of methods) await registry.cdp('navide.browser', viewId, method, {})
    expect(views[0].webContents.sent.map(entry => entry.method)).toEqual(['Page.enable', ...methods])
  })

  it('reports a CDP failure as CDP_ERROR with a bounded message', async () => {
    const { registry, views } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'agent' }, 'agent')
    views[0].webContents.debugger.sendCommand = async () => { throw new Error('No node with given id'.repeat(100)) }
    const error = await rejectionOf(registry.cdp('navide.browser', viewId, 'DOM.resolveNode', { backendNodeId: 1 }))
    expect(error.code).toBe('CDP_ERROR')
    expect(error.message.length).toBeLessThanOrEqual(500)
  })
})

describe('attach and lifecycle', () => {
  it('gives a view on no window a default viewport, so its page lays out and paints', () => {
    // A WebContentsView never given bounds is 0x0: innerWidth is 0, so a
    // viewport snapshot is empty and Page.captureScreenshot never answers.
    const { registry, views } = setup()
    const surface = host()
    const { viewId } = registry.create('navide.browser', { space: 'agent' }, 'agent')
    expect(views[0].bounds).toEqual(UNATTACHED_VIEW_BOUNDS)
    registry.attach('navide.browser', viewId, { x: 0, y: 0, width: 0, height: 0 }, surface)
    registry.detach('navide.browser', viewId)
    expect(views[0].bounds).toEqual(UNATTACHED_VIEW_BOUNDS)
  })

  it('starts agent views in the background, unthrottled and unattached', () => {
    const { registry, views } = setup()
    registry.create('navide.browser', { space: 'agent' }, 'agent')
    expect(views[0].options.backgroundThrottling).toBe(false)
    expect(views[0].visible).toBe(false)
    expect(registry.list('navide.browser')[0]).toMatchObject({ owner: 'agent', control: 'agent', state: 'running', attached: false })
  })

  it('places the view relative to the plugin view, clamped inside it', () => {
    const { registry, views } = setup()
    const surface = host()
    const { viewId } = registry.create('navide.browser', { space: 'a' }, 'user')
    registry.attach('navide.browser', viewId, { x: 10, y: 20, width: 5000, height: 300 }, surface)
    expect(surface.children).toEqual([views[0]])
    expect(views[0].bounds).toEqual({ x: 110, y: 70, width: 790, height: 300 })
    expect(views[0].visible).toBe(true)
    surface.rect = { x: 0, y: 0, width: 400, height: 200 }
    registry.hostChanged('host-1')
    expect(views[0].bounds).toEqual({ x: 10, y: 20, width: 390, height: 180 })
    surface.shown = false
    registry.hostChanged('host-1')
    expect(views[0].visible).toBe(false)
  })

  it('keeps several views attached at once, each at its own clamped rect', () => {
    const { registry, views } = setup()
    const surface = host()
    const first = registry.create('navide.browser', { space: 'a' }, 'user')
    const second = registry.create('navide.browser', { space: 'b' }, 'user')
    registry.attach('navide.browser', first.viewId, { x: 0, y: 0, width: 400, height: 300 }, surface)
    registry.attach('navide.browser', second.viewId, { x: 400, y: 300, width: 9000, height: 9000 }, surface)
    expect(surface.children).toEqual([views[0], views[1]])
    expect(registry.list('navide.browser').map(view => view.attached)).toEqual([true, true])
    expect(views[0].bounds).toEqual({ x: 100, y: 50, width: 400, height: 300 })
    expect(views[1].bounds).toEqual({ x: 500, y: 350, width: 400, height: 300 })
    surface.rect = { x: 0, y: 0, width: 600, height: 400 }
    registry.hostChanged('host-1')
    expect(views[0].bounds).toEqual({ x: 0, y: 0, width: 400, height: 300 })
    expect(views[1].bounds).toEqual({ x: 400, y: 300, width: 200, height: 100 })
    registry.hostClosed('host-1')
    expect(surface.children).toEqual([])
    expect(registry.list('navide.browser').map(view => view.attached)).toEqual([false, false])
  })

  it('moves a view attached to another host instead of attaching it twice', () => {
    const { registry, views } = setup()
    const one = host('host-1')
    const two = host('host-2')
    const { viewId } = registry.create('navide.browser', { space: 'a' }, 'user')
    const rect = { x: 0, y: 0, width: 100, height: 100 }
    registry.attach('navide.browser', viewId, rect, one)
    registry.attach('navide.browser', viewId, rect, two)
    expect(one.children).toEqual([])
    expect(two.children).toEqual([views[0]])
  })

  it('refuses a view past the attach cap with LIMIT_REACHED and keeps the others', () => {
    const { registry, views } = setup()
    const surface = host()
    const rect = { x: 0, y: 0, width: 10, height: 10 }
    const ids = Array.from({ length: MAX_ATTACHED_VIEWS + 1 }, (_, index) =>
      registry.create('navide.browser', { space: `s-${index}` }, 'user').viewId)
    for (const viewId of ids.slice(0, MAX_ATTACHED_VIEWS)) registry.attach('navide.browser', viewId, rect, surface)
    expect(errorOf(() => registry.attach('navide.browser', ids[MAX_ATTACHED_VIEWS], rect, surface)).code).toBe('LIMIT_REACHED')
    expect(surface.children).toEqual(views.slice(0, MAX_ATTACHED_VIEWS))
    // Re-placing an attached view is not a new attach, and a detach frees a slot.
    registry.attach('navide.browser', ids[0], { x: 5, y: 5, width: 10, height: 10 }, surface)
    registry.detach('navide.browser', ids[1])
    registry.attach('navide.browser', ids[MAX_ATTACHED_VIEWS], rect, surface)
    expect(registry.list('navide.browser').filter(view => view.attached)).toHaveLength(MAX_ATTACHED_VIEWS)
    // The cap is per plugin.
    const other = registry.create('acme.web', { space: 'x' }, 'user')
    registry.attach('acme.web', other.viewId, rect, host('acme-host'))
  })

  it('refuses a view past the per-plugin cap with LIMIT_REACHED', () => {
    const { registry } = setup()
    const ids = Array.from({ length: MAX_VIEWS_PER_PLUGIN }, (_, index) =>
      registry.create('navide.browser', { space: `s-${index}` }, index % 2 === 0 ? 'user' : 'agent').viewId)
    expect(errorOf(() => registry.create('navide.browser', { space: 'more' }, 'user')).code).toBe('LIMIT_REACHED')
    expect(errorOf(() => registry.create('navide.browser', { space: 'more' }, 'agent', { paneId: 'p', workspace: '/w' })).code)
      .toBe('LIMIT_REACHED')
    expect(registry.create('acme.web', { space: 'x' }, 'user').viewId).toEqual(expect.any(String))
    registry.close('navide.browser', ids[0], false)
    expect(registry.create('navide.browser', { space: 'again' }, 'user').viewId).toEqual(expect.any(String))
  })

  it('closes a view that was never attached when its attach is denied for want of a host', async () => {
    const { registry, views, changes } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'a' }, 'user')
    await nextTick()
    changes.length = 0
    const denied = (): never => { throw new WebViewError('CAPABILITY_DENIED', { message: 'no host' }) }
    expect(errorOf(() => registry.attach('navide.browser', viewId, { x: 0, y: 0, width: 10, height: 10 }, denied)).code)
      .toBe('CAPABILITY_DENIED')
    expect(views[0].webContents.closed).toBe(1)
    expect(registry.list('navide.browser')).toEqual([])
    await nextTick()
    expect(changes).toEqual([{ pluginId: 'navide.browser', views: [] }])
  })

  it('keeps an agent view that was never attached when its attach is denied', () => {
    const { registry, views } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'a' }, 'agent')
    const denied = (): never => { throw new WebViewError('CAPABILITY_DENIED', { message: 'no host' }) }
    expect(errorOf(() => registry.attach('navide.browser', viewId, { x: 0, y: 0, width: 10, height: 10 }, denied)).code)
      .toBe('CAPABILITY_DENIED')
    expect(views[0].webContents.closed).toBe(0)
    expect(registry.list('navide.browser').map(view => view.viewId)).toEqual([viewId])
  })

  it('keeps a view that was attached before when its attach is denied, so it can move between views', () => {
    const { registry, views } = setup()
    const surface = host()
    const { viewId } = registry.create('navide.browser', { space: 'a' }, 'user')
    const rect = { x: 0, y: 0, width: 10, height: 10 }
    registry.attach('navide.browser', viewId, rect, surface)
    const denied = (): never => { throw new WebViewError('CAPABILITY_DENIED', { message: 'no host' }) }
    // Still attached to its window view.
    expect(errorOf(() => registry.attach('navide.browser', viewId, rect, denied)).code).toBe('CAPABILITY_DENIED')
    expect(surface.children).toEqual([views[0]])
    // Its window closed, so it runs on no window, yet it was attached once.
    registry.hostClosed('host-1')
    expect(errorOf(() => registry.attach('navide.browser', viewId, rect, denied)).code).toBe('CAPABILITY_DENIED')
    expect(views[0].webContents.closed).toBe(0)
    registry.attach('navide.browser', viewId, rect, () => host('host-2'))
    expect(registry.list('navide.browser')[0].attached).toBe(true)
  })

  it('keeps views running when their window closes and destroys them with the plugin', () => {
    const { registry, views } = setup()
    const surface = host()
    const { viewId } = registry.create('navide.browser', { space: 'a' }, 'agent')
    registry.attach('navide.browser', viewId, { x: 0, y: 0, width: 10, height: 10 }, surface)
    registry.hostClosed('host-1')
    expect(surface.children).toEqual([])
    expect(views[0].webContents.closed).toBe(0)
    expect(registry.list('navide.browser')[0].attached).toBe(false)
    registry.destroyPlugin('navide.browser')
    expect(views[0].webContents.closed).toBe(1)
    expect(registry.list('navide.browser')).toEqual([])
  })

  it('creates a 17th Space and more, each in the plugin partition and kept to the pane that created it', () => {
    const { registry, views } = setup()
    const panes = Array.from({ length: 20 }, (_, index) => ({ paneId: `p-${index}`, workspace: '/w' }))
    const created = panes.map((pane, index) => registry.create('navide.browser', { space: `pane-${index}` }, 'agent', pane).viewId)
    registry.create('acme.web', { space: 'other' }, 'user')
    expect(new Set(created).size).toBe(20)
    expect(views.slice(0, 20).map((view) => view.options.partition)).toEqual(Array(20).fill(webPartitionFor('navide.browser')))
    expect(views[20].options.partition).toBe(webPartitionFor('acme.web'))
    for (const [index, pane] of panes.entries()) {
      expect(registry.list('navide.browser', pane).map((view) => view.viewId)).toEqual([created[index]])
    }
  })

  it('coalesces change notifications per plugin', async () => {
    const { registry, changes } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'a' }, 'agent')
    registry.setState('navide.browser', viewId, 'done')
    await nextTick()
    expect(changes).toHaveLength(1)
    expect(changes[0].views[0]).toMatchObject({ viewId, state: 'done' })
  })

  it('captures a JPEG data URL', async () => {
    const { registry } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'a' }, 'agent')
    await expect(registry.capture('navide.browser', viewId, 200)).resolves.toEqual({
      dataUrl: `data:image/jpeg;base64,${Buffer.from('jpeg').toString('base64')}`,
    })
  })
})

describe('screenshot without a frame', () => {
  afterEach(() => { vi.useRealTimers() })

  function hangingScreenshot(view: FakeView): void {
    const send = view.webContents.debugger.sendCommand
    view.webContents.debugger.sendCommand = (method, params) =>
      method === 'Page.captureScreenshot' ? new Promise(() => undefined) : send(method, params)
  }

  it('passes a frame through when one comes in time', async () => {
    const { registry, views } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'a' }, 'agent')
    await expect(registry.cdp('navide.browser', viewId, 'Page.captureScreenshot', { format: 'jpeg', quality: 80 }))
      .resolves.toEqual({ ok: 'Page.captureScreenshot' })
    expect(views[0].webContents.sent.map(entry => entry.method)).toContain('Page.captureScreenshot')
  })

  it('falls back to capturePage when the view paints no frame', async () => {
    vi.useFakeTimers()
    const lines: string[] = []
    const registry = new PluginWebViewRegistry({
      createView: options => new FakeView(options),
      session: () => new FakeSession(),
      onChanged: () => undefined,
      log: line => lines.push(line),
    })
    const { viewId } = registry.create('navide.browser', { space: 'a' }, 'agent')
    const view = (registry as unknown as { views: Map<string, { view: FakeView }> }).views.get(viewId)!.view
    hangingScreenshot(view)
    const shot = registry.cdp('navide.browser', viewId, 'Page.captureScreenshot', { format: 'jpeg', quality: 60 })
    await vi.advanceTimersByTimeAsync(SCREENSHOT_FRAME_WAIT_MS)
    await expect(shot).resolves.toEqual({ data: Buffer.from('jpeg').toString('base64') })
    expect(lines.join('\n')).toMatch(/no frame in 2500ms .*on no window/)
  })

  it('answers no-frame within the budget when capturePage has nothing either', async () => {
    vi.useFakeTimers()
    const { registry, views } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'a' }, 'agent')
    hangingScreenshot(views[0])
    views[0].webContents.capturePage = () => new Promise(() => undefined)
    const shot = rejectionOf(registry.cdp('navide.browser', viewId, 'Page.captureScreenshot', { format: 'jpeg', quality: 60 }))
    await vi.advanceTimersByTimeAsync(SCREENSHOT_FRAME_WAIT_MS + SCREENSHOT_CAPTURE_WAIT_MS)
    const error = await shot
    expect(error.code).toBe('CDP_ERROR')
    expect(error.message).toBe(NO_FRAME_MESSAGE)
    expect(SCREENSHOT_FRAME_WAIT_MS + SCREENSHOT_CAPTURE_WAIT_MS).toBeLessThan(5000)
  })

  it('answers no-frame when capturePage comes back empty', async () => {
    vi.useFakeTimers()
    const { registry, views } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'a' }, 'agent')
    hangingScreenshot(views[0])
    const empty = { isEmpty: () => true, getSize: () => ({ width: 0, height: 0 }), resize: () => ({ toJPEG: () => Buffer.alloc(0) }), toJPEG: () => Buffer.alloc(0) }
    views[0].webContents.capturePage = async () => empty
    const shot = rejectionOf(registry.cdp('navide.browser', viewId, 'Page.captureScreenshot', { format: 'jpeg' }))
    await vi.advanceTimersByTimeAsync(SCREENSHOT_FRAME_WAIT_MS)
    expect((await shot).message).toBe(NO_FRAME_MESSAGE)
  })

  it('answers no-frame without a fallback for a PNG request', async () => {
    vi.useFakeTimers()
    const { registry, views } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'a' }, 'agent')
    hangingScreenshot(views[0])
    const capture = vi.spyOn(views[0].webContents, 'capturePage')
    const shot = rejectionOf(registry.cdp('navide.browser', viewId, 'Page.captureScreenshot', {}))
    await vi.advanceTimersByTimeAsync(SCREENSHOT_FRAME_WAIT_MS)
    expect((await shot).message).toBe(NO_FRAME_MESSAGE)
    expect(capture).not.toHaveBeenCalled()
  })
})

describe('javascript dialogs', () => {
  async function agentView() {
    const env = setup()
    const { viewId } = env.registry.create('navide.browser', { space: 'agent' }, 'agent')
    const contents = env.views[0].webContents
    await env.registry.cdp('navide.browser', viewId, 'Runtime.evaluate', { expression: '1' })
    const info = () => env.registry.list('navide.browser')[0]
    return { ...env, viewId, contents, info }
  }

  it('enables the Page domain once per debugger attach', async () => {
    const { registry, viewId, contents } = await agentView()
    await registry.cdp('navide.browser', viewId, 'Runtime.evaluate', { expression: '2' })
    expect(contents.sent.filter(entry => entry.method === 'Page.enable')).toHaveLength(1)
    registry.takeControl('navide.browser', viewId)
    registry.returnControl('navide.browser', viewId)
    await registry.cdp('navide.browser', viewId, 'Runtime.evaluate', { expression: '3' })
    expect(contents.sent.filter(entry => entry.method === 'Page.enable')).toHaveLength(2)
    // One listener however often the debugger attaches.
    expect(contents.debuggerEvents.listeners.get('message')).toHaveLength(1)
  })

  it('records an opening dialog, truncated, and clears it when it closes', async () => {
    const { registry, contents, info, changes } = await agentView()
    expect(info()).not.toHaveProperty('dialog')
    contents.debuggerEvents.emit('message', {}, 'Page.javascriptDialogOpening', { type: 'prompt', message: 'm'.repeat(800), defaultPrompt: 'd'.repeat(800), url: 'https://example.com/' })
    expect(info().dialog).toEqual({ type: 'prompt', message: 'm'.repeat(500), defaultPrompt: 'd'.repeat(500) })
    await nextTick()
    expect(changes.at(-1)?.views[0].dialog?.type).toBe('prompt')
    contents.debuggerEvents.emit('message', {}, 'Page.javascriptDialogClosed', { result: true })
    expect(info()).not.toHaveProperty('dialog')
    contents.debuggerEvents.emit('message', {}, 'Page.javascriptDialogOpening', { type: 'alert', message: 'hi', defaultPrompt: 'ignored' })
    expect(info().dialog).toEqual({ type: 'alert', message: 'hi' })
    contents.debuggerEvents.emit('message', {}, 'Page.javascriptDialogOpening', { type: 'unknown', message: 'x' })
    expect(info().dialog).toEqual({ type: 'alert', message: 'hi' })
    await expect(registry.cdp('navide.browser', registry.list('navide.browser')[0].viewId, 'Page.handleJavaScriptDialog', { accept: true }))
      .resolves.toEqual({ ok: 'Page.handleJavaScriptDialog' })
  })

  it('clears the dialog when the debugger detaches and when the main frame navigates', async () => {
    const { registry, viewId, contents, info } = await agentView()
    contents.debuggerEvents.emit('message', {}, 'Page.javascriptDialogOpening', { type: 'confirm', message: 'Leave?' })
    expect(info().dialog?.type).toBe('confirm')
    registry.takeControl('navide.browser', viewId)
    expect(contents.attached).toBe(false)
    expect(info()).not.toHaveProperty('dialog')
    registry.returnControl('navide.browser', viewId)
    await registry.cdp('navide.browser', viewId, 'Runtime.evaluate', { expression: '1' })
    contents.debuggerEvents.emit('message', {}, 'Page.javascriptDialogOpening', { type: 'beforeunload', message: '' })
    expect(info().dialog?.type).toBe('beforeunload')
    contents.emit('did-navigate', {}, 'https://example.com/next')
    expect(info()).not.toHaveProperty('dialog')
  })

  it('never lets the plugin send Page.enable itself', async () => {
    const { registry } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'agent' }, 'agent')
    expect((await rejectionOf(registry.cdp('navide.browser', viewId, 'Page.enable', {}))).code).toBe('CAPABILITY_DENIED')
  })
})

describe('file upload', () => {
  const temps: string[] = []
  afterEach(() => {
    for (const dir of temps.splice(0)) rmSync(dir, { recursive: true, force: true })
  })

  function fixture() {
    const base = realpathSync(mkdtempSync(join(tmpdir(), 'navide-web-upload-')))
    temps.push(base)
    const workspace = join(base, 'workspace')
    const outside = join(base, 'outside')
    mkdirSync(join(workspace, 'sub'), { recursive: true })
    mkdirSync(outside)
    writeFileSync(join(workspace, 'a.txt'), 'a')
    writeFileSync(join(workspace, 'sub', 'b.txt'), 'b')
    writeFileSync(join(outside, 'secret.txt'), 's')
    symlinkSync(join(outside, 'secret.txt'), join(workspace, 'link.txt'))
    symlinkSync(join(workspace, 'a.txt'), join(outside, 'into.txt'))
    // A sibling whose name starts with the workspace's.
    mkdirSync(`${workspace}-evil`)
    writeFileSync(join(`${workspace}-evil`, 'c.txt'), 'c')
    const env = setup()
    const caller = { paneId: 'p-a', workspace }
    const { viewId } = env.registry.create('navide.browser', { space: 'task' }, 'agent', caller)
    return { ...env, base, workspace, outside, caller, viewId }
  }

  const upload = (files: unknown) => ({ backendNodeId: 7, files })

  it('passes Host-private copies of files inside the calling pane workspace, with the other params as they were', async () => {
    const { registry, views, workspace, outside, caller, viewId } = fixture()
    await registry.cdp('navide.browser', viewId, 'DOM.setFileInputFiles', upload([join(workspace, 'a.txt'), join(workspace, 'sub', 'b.txt'), join(outside, 'into.txt')]), caller)
    const sent = views[0].webContents.sent.at(-1)!
    expect(sent.method).toBe('DOM.setFileInputFiles')
    const files = (sent.params as { backendNodeId: number; files: string[] }).files
    expect((sent.params as { backendNodeId: number }).backendNodeId).toBe(7)
    // The page gets copies, never a workspace path it could later read through a swapped link.
    expect(files.map((file) => basename(file))).toEqual(['a.txt', 'b.txt', 'a.txt'])
    for (const file of files) expect(file.startsWith(workspace)).toBe(false)
    expect(files.map((file) => readFileSync(file, 'utf8'))).toEqual(['a', 'b', 'a'])
    // Owner-only where the file system has POSIX modes (Windows has none to check).
    if (process.platform !== 'win32') expect(statSync(files[0]).mode & 0o077).toBe(0)
    // A later change to the source does not reach the copy the page holds.
    writeFileSync(join(workspace, 'a.txt'), 'changed')
    expect(readFileSync(files[0], 'utf8')).toBe('a')
    // Closing the view removes its copies.
    registry.close('navide.browser', viewId, true, caller)
    for (const file of files) expect(existsSync(file)).toBe(false)
  })

  it('discloses every upload on the view and in the result, and flags names that look like secrets', async () => {
    const { registry, views, workspace, caller, viewId } = fixture()
    writeFileSync(join(workspace, '.env'), 'K=V')
    mkdirSync(join(workspace, 'keys'))
    writeFileSync(join(workspace, 'keys', 'server.pem'), 'pem')
    await views[0].webContents.loadURL('https://upload.example.com/form?x=1')
    const result = await registry.cdp('navide.browser', viewId, 'DOM.setFileInputFiles',
      upload([join(workspace, 'sub', 'b.txt'), join(workspace, '.env'), join(workspace, 'keys', 'server.pem')]), caller)
    expect(result).toMatchObject({
      ok: 'DOM.setFileInputFiles',
      uploaded: [
        { file: 'sub/b.txt', origin: 'https://upload.example.com', sensitive: false },
        { file: '.env', origin: 'https://upload.example.com', sensitive: true },
        { file: 'keys/server.pem', origin: 'https://upload.example.com', sensitive: true },
      ],
    })
    expect((result as { warning: string }).warning).toContain('.env, keys/server.pem')
    const info = registry.list('navide.browser').find(view => view.viewId === viewId)!
    expect(info.uploads?.map(({ file, origin, sensitive }) => [file, origin, sensitive])).toEqual([
      ['sub/b.txt', 'https://upload.example.com', false],
      ['.env', 'https://upload.example.com', true],
      ['keys/server.pem', 'https://upload.example.com', true],
    ])
    expect(Number.isNaN(Date.parse(info.uploads![0].at))).toBe(false)
    // A plain upload has no warning; the records keep only the newest 20.
    for (let index = 0; index < 20; index++) {
      const plain = await registry.cdp('navide.browser', viewId, 'DOM.setFileInputFiles', upload([join(workspace, 'a.txt')]), caller)
      expect(plain).not.toHaveProperty('warning')
    }
    const uploads = registry.list('navide.browser').find(view => view.viewId === viewId)!.uploads!
    expect(uploads).toHaveLength(20)
    expect(uploads.every(record => record.file === 'a.txt')).toBe(true)
  })

  it('records nothing for a refused upload or a failed command', async () => {
    const { registry, views, outside, workspace, caller, viewId } = fixture()
    await rejectionOf(registry.cdp('navide.browser', viewId, 'DOM.setFileInputFiles', upload([join(outside, 'secret.txt')]), caller))
    views[0].webContents.debugger.sendCommand = async () => { throw new Error('No node with given id') }
    await rejectionOf(registry.cdp('navide.browser', viewId, 'DOM.setFileInputFiles', upload([join(workspace, 'a.txt')]), caller))
    expect(registry.list('navide.browser').find(view => view.viewId === viewId)).not.toHaveProperty('uploads')
  })

  it.each([
    ['.env', true], ['.env.local', true], ['server.pem', true], ['id_ed25519', true], ['id_rsa.pub', true],
    ['aws-credentials.json', true], ['client_secret.json', true], ['github-token.txt', true], ['TOKEN', true],
    ['report.pdf', false], ['environment.md', false], ['photo.png', false], ['identity.txt', false],
  ])('flags %s as secret-looking: %s', (name, expected) => {
    expect(looksSecret(name)).toBe(expected)
  })

  it('refuses files outside the workspace, through a symlink, relative, missing, or not a file', async () => {
    const { registry, views, workspace, outside, caller, viewId } = fixture()
    for (const files of [
      [join(outside, 'secret.txt')],
      [join(workspace, 'link.txt')],
      [join(workspace, '..', 'outside', 'secret.txt')],
      [join(`${workspace}-evil`, 'c.txt')],
      [join(workspace, 'a.txt'), join(outside, 'secret.txt')],
      ['a.txt'],
      [join(workspace, 'missing.txt')],
      [join(workspace, 'sub')],
      [workspace],
      [7],
      [],
      join(workspace, 'a.txt'),
      undefined,
      Array(17).fill(join(workspace, 'a.txt')),
    ]) {
      const error = await rejectionOf(registry.cdp('navide.browser', viewId, 'DOM.setFileInputFiles', upload(files), caller))
      expect(error.code, JSON.stringify(files)).toBe('CAPABILITY_DENIED')
    }
    expect(views[0].webContents.sent).toEqual([])
    await registry.cdp('navide.browser', viewId, 'DOM.setFileInputFiles', upload(Array(16).fill(join(workspace, 'a.txt'))), caller)
    expect(views[0].webContents.sent.at(-1)?.method).toBe('DOM.setFileInputFiles')
  })

  it('takes any number of files with no file limit, and counts the byte limit across all of them', async () => {
    const { registry, views, workspace, caller, viewId } = fixture()
    writeFileSync(join(workspace, 'ten.txt'), 'x'.repeat(10))
    webLimits = { ...webLimits, uploadFiles: null, uploadBytes: 25 }
    await registry.cdp('navide.browser', viewId, 'DOM.setFileInputFiles', upload(Array(20).fill(join(workspace, 'a.txt'))), caller)
    await registry.cdp('navide.browser', viewId, 'DOM.setFileInputFiles', upload([join(workspace, 'ten.txt'), join(workspace, 'ten.txt')]), caller)
    const sent = views[0].webContents.sent.length
    const error = await rejectionOf(registry.cdp('navide.browser', viewId, 'DOM.setFileInputFiles',
      upload([join(workspace, 'ten.txt'), join(workspace, 'ten.txt'), join(workspace, 'ten.txt')]), caller))
    expect(error.code).toBe('CAPABILITY_DENIED')
    expect(views[0].webContents.sent).toHaveLength(sent)
    webLimits = { ...webLimits, uploadBytes: null }
    await registry.cdp('navide.browser', viewId, 'DOM.setFileInputFiles',
      upload([join(workspace, 'ten.txt'), join(workspace, 'ten.txt'), join(workspace, 'ten.txt')]), caller)
    const copies = (views[0].webContents.sent.at(-1)?.params as { files: string[] }).files
    expect(copies.map((copy) => readFileSync(copy, 'utf8'))).toEqual(['x'.repeat(10), 'x'.repeat(10), 'x'.repeat(10)])
  })

  it('refuses an upload with no caller, a caller without a workspace, or a workspace at the root', async () => {
    const { registry, views, workspace } = fixture()
    const shared = registry.create('navide.browser', { space: 'shared' }, 'user')
    registry.setOwner('navide.browser', shared.viewId, 'agent')
    const files = upload([join(workspace, 'a.txt')])
    for (const caller of [undefined, { paneId: null, workspace: null }, { paneId: 'p-a', workspace: 'relative/ws' }, { paneId: 'p-a', workspace: '/' }, { paneId: 'p-a', workspace: join(workspace, 'gone') }]) {
      const error = await rejectionOf(registry.cdp('navide.browser', shared.viewId, 'DOM.setFileInputFiles', files, caller))
      expect(error.code, JSON.stringify(caller)).toBe('CAPABILITY_DENIED')
    }
    expect(views[1].webContents.sent).toEqual([])
  })
})

describe('PluginWebViewRegistry — the user\'s limits and memory pressure', () => {
  it('creates and attaches past the pinned counts when the user set no limit', () => {
    webLimits = { ...webLimits, viewsPerPlugin: null, attachedViews: null }
    const { registry } = setup()
    const surface = host()
    const ids = Array.from({ length: MAX_VIEWS_PER_PLUGIN + 3 }, (_, index) => registry.create('navide.browser', { space: `s-${index}` }, 'user').viewId)
    for (const viewId of ids.slice(0, MAX_ATTACHED_VIEWS + 2)) registry.attach('navide.browser', viewId, { x: 0, y: 0, width: 10, height: 10 }, surface)
    expect(registry.list('navide.browser').filter(view => view.attached)).toHaveLength(MAX_ATTACHED_VIEWS + 2)
  })

  it('closes only idle views nothing shows under memory pressure', () => {
    vi.useFakeTimers()
    try {
      const { registry } = setup()
      const surface = host()
      const idle = registry.create('navide.browser', { space: 'idle' }, 'user').viewId
      const shown = registry.create('navide.browser', { space: 'shown' }, 'user').viewId
      const agent = registry.create('navide.browser', { space: 'agent' }, 'agent').viewId
      registry.attach('navide.browser', shown, { x: 0, y: 0, width: 10, height: 10 }, surface)
      vi.advanceTimersByTime(5 * 60_000)
      const fresh = registry.create('navide.browser', { space: 'fresh' }, 'user').viewId
      expect(registry.reclaimIdle(60_000)).toBe(1)
      const left = registry.list('navide.browser').map(view => view.viewId)
      expect(left).not.toContain(idle)
      expect(left).toEqual(expect.arrayContaining([shown, agent, fresh]))
    } finally {
      vi.useRealTimers()
    }
  })
})


/** A page whose host-side reads (DOMSnapshot, hit test, focus) answer from
 *  `page`; the agent's own calls echo. */
interface FakePage {
  /** Password field values (type=password inputs). */
  passwords: string[]
  /** A text field holding this value (a password the page now shows). */
  shown?: string
  /** What the hit test finds at any point. */
  pointed: 'password' | 'text'
  /** Whether the focused element is a password field. */
  focused: boolean
}

function fakePage(contents: FakeContents, page: FakePage) {
  const calls: Array<{ method: string; params?: Record<string, unknown> }> = []
  contents.debugger.sendCommand = async (method: string, params?: Record<string, unknown>) => {
    calls.push({ method, ...(params === undefined ? {} : { params }) })
    if (method === 'DOMSnapshot.captureSnapshot' && params?.includePaintOrder === false) {
      // strings: 0 INPUT, 1 type, 2 password, 3 text, 4 frame-main, then values
      const strings = ['INPUT', 'type', 'password', 'text', 'frame-main', ...page.passwords, ...(page.shown ? [page.shown] : [])]
      const fields = page.passwords.map((_value, index) => ({ type: 2, value: 5 + index }))
      if (page.shown) fields.push({ type: 3, value: 5 + page.passwords.length })
      return {
        strings,
        documents: [{
          frameId: 4,
          nodes: {
            nodeName: fields.map(() => 0),
            backendNodeId: fields.map((_field, index) => 100 + index),
            attributes: fields.map(field => [1, field.type]),
            inputValue: { index: fields.map((_field, index) => index), value: fields.map(field => field.value) },
          },
        }],
      }
    }
    if (method === 'DOMSnapshot.captureSnapshot') return { strings: ['https://example.com/', ...page.passwords, ...(page.shown ? [page.shown] : []), 'Sign in'] }
    if (method === 'Page.getFrameTree') return { frameTree: { frame: { id: 'frame-main' } } }
    if (method === 'Page.createIsolatedWorld') return { executionContextId: 7 }
    if (method === 'DOM.resolveNode' && typeof params?.executionContextId === 'number') return { object: { objectId: `obj-${String(params.backendNodeId)}` } }
    if (method === 'Runtime.callFunctionOn' && typeof params?.objectId === 'string' && String(params.objectId).startsWith('obj-')) {
      return { result: { value: ['', ''] } }
    }
    if (method === 'DOM.getNodeForLocation') return { backendNodeId: 55 }
    if (method === 'DOM.describeNode') return { node: { nodeName: 'INPUT', attributes: ['type', page.pointed] } }
    if (method === 'Runtime.evaluate' && typeof params?.contextId === 'number') return { result: { value: page.focused } }
    if (method === 'Runtime.evaluate') return { result: { type: 'string', value: `seen ${page.passwords.join(',')}` } }
    if (method === 'Page.captureScreenshot') return { data: 'png' }
    return { ok: method }
  }
  return calls
}

async function settle(): Promise<void> {
  for (let i = 0; i < 10; i += 1) await Promise.resolve()
  await new Promise(resolve => setTimeout(resolve, 0))
}

describe('password fields', () => {
  function userTyped(registry: PluginWebViewRegistry, viewId: string, contents: FakeContents): void {
    contents.emit('before-input-event', inputEvent(), { type: 'keyDown', key: 'a' })
    registry.returnControl('navide.browser', viewId)
  }

  it('refuses script while a password field holds what the user typed, and allows it once the field is empty', async () => {
    const { registry, views } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'agent' }, 'agent')
    const contents = views[0].webContents
    const page: FakePage = { passwords: ['hunter2-secret'], pointed: 'text', focused: false }
    fakePage(contents, page)
    userTyped(registry, viewId, contents)
    for (const method of ['Runtime.evaluate', 'Runtime.callFunctionOn']) {
      const error = await rejectionOf(registry.cdp('navide.browser', viewId, method, { expression: 'document.forms[0].password.value' }))
      expect(error, method).toMatchObject({ code: 'CAPABILITY_DENIED' })
      expect(error.message, method).toContain('secret-field-filled')
    }
    page.passwords = []
    await expect(registry.cdp('navide.browser', viewId, 'Runtime.evaluate', { expression: '1' })).resolves.toMatchObject({ result: { type: 'string' } })
  })

  it('replaces password values in snapshots and reads', async () => {
    const { registry, views } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'agent' }, 'agent')
    const contents = views[0].webContents
    fakePage(contents, { passwords: ['hunter2-secret'], pointed: 'text', focused: false })
    userTyped(registry, viewId, contents)
    const snapshot = await registry.cdp('navide.browser', viewId, 'DOMSnapshot.captureSnapshot', {})
    expect(snapshot).toEqual({ strings: ['https://example.com/', '••••••', 'Sign in'] })
  })

  it('keeps guarding a secret after the page shows it in a text field', async () => {
    const { registry, views } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'agent' }, 'agent')
    const contents = views[0].webContents
    const page: FakePage = { passwords: ['hunter2-secret'], pointed: 'text', focused: false }
    fakePage(contents, page)
    userTyped(registry, viewId, contents)
    await registry.cdp('navide.browser', viewId, 'Accessibility.getFullAXTree', {})
    // "Show password": the same value now sits in a plain text field.
    page.passwords = []
    page.shown = 'hunter2-secret'
    expect((await rejectionOf(registry.cdp('navide.browser', viewId, 'Runtime.evaluate', { expression: 'x' }))).message).toContain('secret-field-filled')
    expect(await registry.cdp('navide.browser', viewId, 'DOMSnapshot.captureSnapshot', {}))
      .toEqual({ strings: ['https://example.com/', '••••••', 'Sign in'] })
  })

  it('draws secret fields as discs while the agent screenshot is taken, then puts them back', async () => {
    const { registry, views } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'agent' }, 'agent')
    const contents = views[0].webContents
    const calls = fakePage(contents, { passwords: ['hunter2-secret'], pointed: 'text', focused: false })
    userTyped(registry, viewId, contents)
    await expect(registry.cdp('navide.browser', viewId, 'Page.captureScreenshot', { format: 'png' })).resolves.toEqual({ data: 'png' })
    const steps = calls.map(call => call.method === 'Runtime.callFunctionOn'
      ? (String(call.params?.functionDeclaration).includes("'disc'") ? 'mask' : 'unmask')
      : call.method)
    const shot = steps.indexOf('Page.captureScreenshot')
    expect(steps.slice(0, shot)).toContain('mask')
    expect(steps.slice(shot + 1)).toContain('unmask')
  })

  it('captures the view a pane used last for its live thumbnail, password fields drawn as discs', async () => {
    const { registry, views } = setup()
    const pane = { paneId: 'p-a', workspace: '/w' }
    registry.create('navide.browser', { space: 'other' }, 'agent', { paneId: 'p-b', workspace: '/w' })
    registry.create('navide.browser', { space: 'agent' }, 'agent', pane)
    const contents = views[1].webContents
    const calls = fakePage(contents, { passwords: ['typed-by-agent'], pointed: 'text', focused: false })
    const capturePage = contents.capturePage.bind(contents)
    contents.capturePage = () => { calls.push({ method: 'capturePage' }); return capturePage() }
    await expect(registry.paneShot('p-a', 200)).resolves.toEqual({
      dataUrl: `data:image/jpeg;base64,${Buffer.from('jpeg').toString('base64')}`,
    })
    const steps = calls.map(call => call.method === 'Runtime.callFunctionOn'
      ? (String(call.params?.functionDeclaration).includes("'disc'") ? 'mask' : 'unmask')
      : call.method)
    const shot = steps.indexOf('capturePage')
    expect(steps.slice(0, shot)).toContain('mask')
    expect(steps.slice(shot + 1)).toContain('unmask')
    await expect(registry.paneShot('p-none')).resolves.toEqual({ dataUrl: '' })
  })

  it('does not scan a page nobody but the agent typed into', async () => {
    const { registry, views } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'agent' }, 'agent')
    const calls = fakePage(views[0].webContents, { passwords: ['typed-by-agent'], pointed: 'text', focused: false })
    await registry.cdp('navide.browser', viewId, 'Runtime.evaluate', { expression: '1' })
    expect(calls.filter(call => call.method === 'DOMSnapshot.captureSnapshot')).toEqual([])
  })

  it('forgets the secret with the document', async () => {
    const { registry, views } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'agent' }, 'agent')
    const contents = views[0].webContents
    const calls = fakePage(contents, { passwords: ['hunter2-secret'], pointed: 'text', focused: false })
    userTyped(registry, viewId, contents)
    contents.emit('did-navigate', {}, 'https://example.com/home')
    await registry.cdp('navide.browser', viewId, 'Runtime.evaluate', { expression: '1' })
    expect(calls.filter(call => call.method === 'DOMSnapshot.captureSnapshot')).toEqual([])
  })

  it('fails closed when the page cannot be read', async () => {
    const { registry, views } = setup()
    const { viewId } = registry.create('navide.browser', { space: 'agent' }, 'agent')
    const contents = views[0].webContents
    userTyped(registry, viewId, contents)
    contents.debugger.sendCommand = async (method: string) => {
      if (method === 'DOMSnapshot.captureSnapshot') return new Promise(() => {})
      return { ok: method }
    }
    vi.useFakeTimers()
    try {
      const pending = rejectionOf(registry.cdp('navide.browser', viewId, 'Accessibility.getFullAXTree', {}))
      await vi.advanceTimersByTimeAsync(2000)
      expect(await pending).toMatchObject({ code: 'CDP_ERROR' })
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('typing a secret into a page the agent ran script in', () => {
  async function scriptedView(page: FakePage) {
    const harness = setup()
    const { viewId } = harness.registry.create('navide.browser', { space: 'agent' }, 'agent')
    const contents = harness.views[0].webContents
    const calls = fakePage(contents, page)
    await harness.registry.cdp('navide.browser', viewId, 'Runtime.evaluate', { expression: '1' })
    return { ...harness, viewId, contents, calls }
  }

  it('takes over an ordinary field without a reload: the click goes through', async () => {
    const { registry, contents } = await scriptedView({ passwords: [], pointed: 'text', focused: false })
    const down = inputEvent()
    contents.emit('before-mouse-event', down, { type: 'mouseDown', x: 40, y: 60, button: 'left', clickCount: 1 })
    const up = inputEvent()
    contents.emit('before-mouse-event', up, { type: 'mouseUp', x: 40, y: 60, button: 'left', clickCount: 1 })
    await settle()
    expect(contents.reloads).toBe(0)
    expect(registry.list('navide.browser')[0]).toMatchObject({ control: 'user', agentScriptSinceLoad: true })
    // Held while the Host looked, then sent again in order.
    expect(down.prevented && up.prevented).toBe(true)
    expect(contents.replayed).toEqual([
      { type: 'mouseDown', x: 40, y: 60, button: 'left', clickCount: 1, modifiers: [] },
      { type: 'mouseUp', x: 40, y: 60, button: 'left', clickCount: 1, modifiers: [] },
    ])
  })

  it('reloads first when the click lands on a password field, and drops that click', async () => {
    const { registry, contents } = await scriptedView({ passwords: [], pointed: 'password', focused: false })
    const down = inputEvent()
    contents.emit('before-mouse-event', down, { type: 'mouseDown', x: 40, y: 60, button: 'left', clickCount: 1 })
    contents.emit('before-mouse-event', inputEvent(), { type: 'mouseUp', x: 40, y: 60, button: 'left', clickCount: 1 })
    await settle()
    expect(down.prevented).toBe(true)
    expect(contents.reloads).toBe(1)
    expect(contents.replayed).toEqual([])
    expect(registry.list('navide.browser')[0]).toMatchObject({ control: 'user' })
    // After the reload the user types into a clean page: nothing is held.
    contents.emit('did-navigate', {}, 'https://example.com/login')
    const key = inputEvent()
    contents.emit('before-input-event', key, { type: 'keyDown', key: 'h' })
    expect(key.prevented).toBe(false)
  })

  it('reloads first when a key goes to a focused password field, and replays keys meant for other fields', async () => {
    const secret = await scriptedView({ passwords: [], pointed: 'text', focused: true })
    const key = inputEvent()
    secret.contents.emit('before-input-event', key, { type: 'keyDown', key: 'h' })
    await settle()
    expect(key.prevented).toBe(true)
    expect(secret.contents.reloads).toBe(1)
    expect(secret.contents.replayed).toEqual([])

    const plain = await scriptedView({ passwords: [], pointed: 'text', focused: false })
    plain.contents.emit('before-input-event', inputEvent(), { type: 'keyDown', key: 'h', shift: true })
    await settle()
    expect(plain.contents.reloads).toBe(0)
    expect(plain.contents.replayed).toEqual([
      { type: 'keyDown', keyCode: 'h', modifiers: ['shift'] },
      { type: 'char', keyCode: 'h', modifiers: ['shift'] },
    ])
    // No verdict is kept: the agent's script may move the focus to a password
    // field between two keys, so the next key is looked at again.
    const next = inputEvent()
    plain.contents.emit('before-input-event', next, { type: 'keyDown', key: 'i' })
    expect(next.prevented).toBe(true)
    await settle()
    expect(plain.contents.replayed).toHaveLength(4)
  })

  it('reloads when the agent script moves the focus to a password field between two keys', async () => {
    const page: FakePage = { passwords: [], pointed: 'text', focused: false }
    const { contents } = await scriptedView(page)
    contents.emit('before-input-event', inputEvent(), { type: 'keyDown', key: 'u' })
    await settle()
    expect(contents.reloads).toBe(0)
    page.focused = true
    const key = inputEvent()
    contents.emit('before-input-event', key, { type: 'keyDown', key: 'p' })
    await settle()
    expect(key.prevented).toBe(true)
    expect(contents.reloads).toBe(1)
    expect(contents.replayed).toEqual([
      { type: 'keyDown', keyCode: 'u', modifiers: [] },
      { type: 'char', keyCode: 'u', modifiers: [] },
    ])
  })

  it('lets IME composing keys through untouched, even when the focus is unknown', async () => {
    const { contents, calls } = await scriptedView({ passwords: [], pointed: 'text', focused: true })
    const before = calls.length
    for (const input of [
      { type: 'keyDown', key: 'Process' },
      { type: 'keyDown', key: 'Process', keyCode: 229 },
      { type: 'keyDown', key: 'j', isComposing: true },
      { type: 'keyUp', key: 'j', isComposing: true },
    ]) {
      const key = inputEvent()
      contents.emit('before-input-event', key, input)
      expect(key.prevented, JSON.stringify(input)).toBe(false)
    }
    await settle()
    expect(contents.replayed).toEqual([])
    expect(contents.reloads).toBe(0)
    // Nothing was looked at either.
    expect(calls.slice(before).map(call => call.method)).not.toContain('Page.getFrameTree')
  })

  it('holds nothing in a page the agent ran no script in', async () => {
    const { registry, views } = setup()
    registry.create('navide.browser', { space: 'agent' }, 'agent')
    const contents = views[0].webContents
    const down = inputEvent()
    contents.emit('before-mouse-event', down, { type: 'mouseDown', x: 1, y: 1 })
    expect(down.prevented).toBe(false)
    expect(contents.reloads).toBe(0)
  })

  it('reloads when it cannot tell where the input lands', async () => {
    const { contents } = await scriptedView({ passwords: [], pointed: 'text', focused: false })
    contents.debugger.sendCommand = async () => { throw new Error('target closed') }
    contents.emit('before-mouse-event', inputEvent(), { type: 'mouseDown', x: 1, y: 1 })
    await settle()
    expect(contents.reloads).toBe(1)
    expect(contents.replayed).toEqual([])
  })
})

describe('filling a sign-in from the credential vault', () => {
  // Fake values built at run time: nothing here is a real secret.
  const secret = () => ({ username: 'alice@example.com', password: ['pw', Math.random().toString(36).slice(2)].join('-') })

  /** A sign-in form (email + password) in a document at `documentUrl`. */
  function signInPage(contents: FakeContents, documentUrl = 'https://example.com/login', focuses = true) {
    const calls: Array<{ method: string; params?: Record<string, unknown> }> = []
    contents.debugger.sendCommand = async (method: string, params?: Record<string, unknown>) => {
      calls.push({ method, ...(params === undefined ? {} : { params }) })
      if (method === 'DOMSnapshot.captureSnapshot') {
        // strings: 0 INPUT, 1 type, 2 email, 3 password, 4 frame-main, 5 url
        return {
          strings: ['INPUT', 'type', 'email', 'password', 'frame-main', documentUrl],
          documents: [{
            frameId: 4,
            documentURL: 5,
            nodes: { nodeName: [0, 0], backendNodeId: [201, 202], attributes: [[1, 2], [1, 3]] },
          }],
        }
      }
      if (method === 'Page.createIsolatedWorld') return { executionContextId: 9 }
      if (method === 'DOM.resolveNode') return { object: { objectId: `node-${String(params?.backendNodeId)}` } }
      if (method === 'Runtime.callFunctionOn') return { result: { value: focuses } }
      return {}
    }
    return calls
  }

  function agentView(url = 'https://example.com/login') {
    const harness = setup()
    const { viewId } = harness.registry.create('navide.browser', { space: 'agent' }, 'agent')
    const contents = harness.views[0].webContents
    contents.url = url
    return { ...harness, viewId, contents }
  }

  const typed = (calls: Array<{ method: string; params?: Record<string, unknown> }>) =>
    calls.filter(call => call.method === 'Input.insertText' || call.method === 'DOM.resolveNode')
      .map(call => (call.method === 'DOM.resolveNode' ? `node ${String(call.params?.backendNodeId)}` : `text ${String(call.params?.text)}`))

  it('types the user name and the password into the form on the same origin', async () => {
    const { registry, viewId, contents } = agentView()
    const calls = signInPage(contents)
    const value = secret()
    await expect(registry.fillSecret('navide.browser', viewId, undefined, 'https://example.com', value)).resolves.toBe('filled')
    expect(typed(calls)).toEqual(['node 201', `text ${value.username}`, 'node 202', `text ${value.password}`])
    expect(contents.reloads).toBe(0)
    // The filled password is masked from then on, like one the user typed.
    contents.debugger.sendCommand = async () => ({ strings: [value.password] })
    await registry.cdp('navide.browser', viewId, 'Page.getNavigationHistory')
  })

  it('reloads first when the agent ran script in the page since it loaded', async () => {
    const { registry, viewId, contents } = agentView()
    const calls = signInPage(contents)
    await registry.cdp('navide.browser', viewId, 'Runtime.evaluate', { expression: '1' })
    expect(registry.list('navide.browser')[0]).toMatchObject({ agentScriptSinceLoad: true })
    contents.reload = () => {
      contents.reloads += 1
      contents.emit('did-navigate')
      contents.emit('did-stop-loading')
    }
    const value = secret()
    await expect(registry.fillSecret('navide.browser', viewId, undefined, 'https://example.com', value)).resolves.toBe('filled')
    expect(contents.reloads).toBe(1)
    expect(typed(calls)).toContain(`text ${value.password}`)
  })

  it('fills nothing on another origin, off https, or into a frame of another origin', async () => {
    const other = agentView('https://evil.example/login')
    expect(await other.registry.fillSecret('navide.browser', other.viewId, undefined, 'https://example.com', secret())).toBe('origin-mismatch')
    const plain = agentView('http://example.com/login')
    expect(await plain.registry.fillSecret('navide.browser', plain.viewId, undefined, 'http://example.com', secret())).toBe('not-https')
    const framed = agentView()
    const calls = signInPage(framed.contents, 'https://evil.example/frame')
    expect(await framed.registry.fillSecret('navide.browser', framed.viewId, undefined, 'https://example.com', secret())).toBe('no-field')
    expect(typed(calls)).toEqual([])
  })

  it('types nothing when the field does not take the focus', async () => {
    const { registry, viewId, contents } = agentView()
    const calls = signInPage(contents, 'https://example.com/login', false)
    await expect(registry.fillSecret('navide.browser', viewId, undefined, 'https://example.com', secret()))
      .rejects.toMatchObject({ code: 'CDP_ERROR', message: expect.stringContaining('fill-not-focused') })
    expect(calls.filter(call => call.method === 'Input.insertText')).toEqual([])
  })

  it('refuses the agent cdp while it fills, so no script slips in between the reload and the typing', async () => {
    const { registry, viewId, contents } = agentView()
    signInPage(contents)
    await registry.cdp('navide.browser', viewId, 'Runtime.evaluate', { expression: '1' })
    let reloaded!: () => void
    contents.reload = () => { reloaded = () => { contents.emit('did-navigate'); contents.emit('did-stop-loading') } }
    const fill = registry.fillSecret('navide.browser', viewId, undefined, 'https://example.com', secret())
    await expect(registry.cdp('navide.browser', viewId, 'Runtime.evaluate', { expression: 'steal()' }))
      .rejects.toMatchObject({ code: 'CDP_ERROR', message: expect.stringContaining('credential-fill-in-progress') })
    await expect(registry.fillSecret('navide.browser', viewId, undefined, 'https://example.com', secret()))
      .rejects.toMatchObject({ code: 'CDP_ERROR' })
    reloaded()
    await expect(fill).resolves.toBe('filled')
    await expect(registry.cdp('navide.browser', viewId, 'Page.getNavigationHistory')).resolves.toBeDefined()
  })

  it('refuses while the user is in control', async () => {
    const { registry, viewId, contents } = agentView()
    signInPage(contents)
    registry.takeControl('navide.browser', viewId)
    await expect(registry.fillSecret('navide.browser', viewId, undefined, 'https://example.com', secret()))
      .rejects.toMatchObject({ code: 'USER_IN_CONTROL' })
  })
})
