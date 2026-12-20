import { ipcMain, WebContentsView, type BrowserWindow, type IpcMainEvent } from 'electron'
import { randomUUID } from 'node:crypto'
import {
  credentialOrigin,
  type CredentialPromptInit,
  type CredentialPromptMode,
  type CredentialPromptRisk,
  type CredentialPromptStrings,
  type CredentialPromptSubmission,
} from '../../shared/credentialPrompt'

/** The credential vault's sign-in dialog: a Host-only view laid over a
 *  window, with its own sandboxed preload and nothing else (no backend, no
 *  plugin, no app state). What the user types reaches main through its IPC
 *  alone; main never forwards it anywhere but the system store and the page. */

export interface CredentialPromptRequest {
  window: BrowserWindow
  origin: string
  canSave: boolean
  dark: boolean
  strings: CredentialPromptStrings
  /** Absent means fill. Add: `origin` is empty and typed in the dialog. */
  mode?: CredentialPromptMode
  /** Edit: the masked user name and the current risk level. */
  username?: string
  risk?: CredentialPromptRisk
}

interface Prompt {
  id: string
  view: WebContentsView
  request: CredentialPromptRequest
  attached: boolean
  finish(result: CredentialPromptSubmission | null): void
}

const MAX_FIELD = 1024

export class CredentialPromptOverlay {
  private readonly prompts = new Map<string, Prompt>()

  constructor(private readonly options: {
    preloadPath: string
    entry: { filePath: string } | { url: string }
  }) {
    ipcMain.on('credential-prompt:ready', this.onReady)
    ipcMain.on('credential-prompt:submit', this.onSubmit)
    ipcMain.on('credential-prompt:cancel', this.onCancel)
  }

  private fromEvent(event: IpcMainEvent, id?: unknown): Prompt | undefined {
    if (event.senderFrame !== event.sender.mainFrame) return undefined
    const prompt = [...this.prompts.values()].find(item => item.view.webContents.id === event.sender.id)
    if (!prompt || (id !== undefined && prompt.id !== id)) return undefined
    if (prompt.request.window.isDestroyed()) {
      prompt.finish(null)
      return undefined
    }
    return prompt
  }

  private readonly onReady = (event: IpcMainEvent): void => {
    const prompt = this.fromEvent(event)
    if (!prompt) return
    if (!prompt.attached) {
      prompt.request.window.contentView.addChildView(prompt.view)
      prompt.attached = true
    }
    const init: CredentialPromptInit = {
      promptId: prompt.id,
      origin: prompt.request.origin,
      dark: prompt.request.dark,
      canSave: prompt.request.canSave,
      strings: prompt.request.strings,
      ...(prompt.request.mode ? { mode: prompt.request.mode } : {}),
      ...(prompt.request.username !== undefined ? { username: prompt.request.username } : {}),
      ...(prompt.request.risk ? { risk: prompt.request.risk } : {}),
    }
    prompt.view.webContents.send('credential-prompt:init', init)
    if (prompt.request.window.isMinimized()) prompt.request.window.restore()
    prompt.request.window.show()
    prompt.request.window.focus()
    prompt.view.webContents.focus()
  }

  private readonly onSubmit = (event: IpcMainEvent, id: unknown, submission: unknown): void => {
    if (typeof id !== 'string') return
    const prompt = this.fromEvent(event, id)
    if (!prompt) return
    const mode = prompt.request.mode ?? 'fill'
    const value = parseSubmission(submission, prompt.request.canSave, mode)
    // The Settings dialogs check before sending; anything else ends them.
    if (value) prompt.finish(value)
    else if (mode !== 'fill') prompt.finish(null)
  }

  private readonly onCancel = (event: IpcMainEvent, id: unknown): void => {
    if (typeof id === 'string') this.fromEvent(event, id)?.finish(null)
  }

  /** Show the dialog; resolves with what the user entered, or null. */
  open(request: CredentialPromptRequest): { done: Promise<CredentialPromptSubmission | null>; close(): void } {
    if (request.window.isDestroyed()) return { done: Promise.resolve(null), close: () => undefined }
    const view = new WebContentsView({ webPreferences: {
      preload: this.options.preloadPath, contextIsolation: true, nodeIntegration: false, sandbox: true, spellcheck: false,
    } })
    view.setBackgroundColor('#00000000')
    view.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
    let prompt!: Prompt
    const done = new Promise<CredentialPromptSubmission | null>(resolve => {
      const close = (): void => prompt.finish(null)
      const resize = (): void => {
        if (request.window.isDestroyed()) { close(); return }
        const [width, height] = request.window.getContentSize()
        view.setBounds({ x: 0, y: 0, width, height })
      }
      prompt = {
        id: randomUUID(), view, request, attached: false,
        finish: result => {
          if (!this.prompts.delete(prompt.id)) return
          request.window.off('closed', close)
          request.window.off('resize', resize)
          if (prompt.attached && !request.window.isDestroyed()) request.window.contentView.removeChildView(view)
          if (!view.webContents.isDestroyed()) view.webContents.close()
          resolve(result)
        },
      }
      this.prompts.set(prompt.id, prompt)
      request.window.once('closed', close)
      request.window.on('resize', resize)
      view.webContents.on('will-navigate', event => { event.preventDefault(); close() })
      view.webContents.once('destroyed', close)
      view.webContents.once('render-process-gone', close)
      resize()
      const entry = this.options.entry
      const url = 'url' in entry ? new URL(entry.url) : null
      url?.searchParams.set('credential_prompt', '1')
      void (url ? view.webContents.loadURL(url.href) : view.webContents.loadFile((entry as { filePath: string }).filePath, { query: { credential_prompt: '1' } }))
        .catch(close)
    })
    return { done, close: () => prompt.finish(null) }
  }

  dispose(): void {
    for (const prompt of this.prompts.values()) prompt.finish(null)
    ipcMain.off('credential-prompt:ready', this.onReady)
    ipcMain.off('credential-prompt:submit', this.onSubmit)
    ipcMain.off('credential-prompt:cancel', this.onCancel)
  }
}

export function parseSubmission(value: unknown, canSave: boolean, mode: CredentialPromptMode = 'fill'): CredentialPromptSubmission | null {
  if (typeof value !== 'object' || value === null) return null
  const { origin, username, password, save, risk = 'normal' } = value as Record<string, unknown>
  if (typeof username !== 'string' || typeof password !== 'string' || typeof save !== 'boolean') return null
  // Edit: an empty password keeps the saved one.
  if ((password === '' && mode !== 'edit') || password.length > MAX_FIELD || username.length > MAX_FIELD) return null
  if (risk !== 'normal' && risk !== 'high') return null
  // Edit changes only the password and the risk level: no user name, no site.
  if (mode === 'edit') return { username: '', password, save: true, risk }
  if (mode === 'add') {
    const site = typeof origin === 'string' && origin.length <= MAX_FIELD ? credentialOrigin(origin) : null
    return site ? { origin: site, username, password, save: true, risk } : null
  }
  return { username, password, save: save && canSave, risk }
}
