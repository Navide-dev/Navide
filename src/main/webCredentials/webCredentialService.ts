import type { CredentialPromptSubmission } from '../../shared/credentialPrompt'
import type { HostConsentAnswer, HostConsentRequest } from '../plugins/hostConsentCard'
import type { WebFillOutcome } from '../plugins/pluginWebViews'
import type { WebAgentCaller } from '../plugins/webCapability'
import {
  isHandle,
  WebCredentialStoreUnavailableError,
  type WebCredentialRecord,
  type WebCredentialRisk,
  type WebCredentialSecret,
  type WebCredentialStore,
} from './webCredentialStore'

/** The credential vault, as agents reach it through Navide Browser.
 *
 * An agent gets handles, never a user name or password. A sign-in reaches a
 * page only through the Host: typed by the user into the vault's dialog on
 * this computer, or filled from the system store after the user approves the
 * use (on the desktop card or in a chat: a button, never a password) and,
 * when the unlock window has run out or the site or sign-in is a high-risk one, proves
 * they are present with Touch ID, Windows Hello or a desktop confirmation.
 * The page must be on exactly the origin the sign-in was saved for, over
 * https; the fill itself is the view registry's (fillSecret). */

/** How long one tool call waits before answering `waiting`: under the
 *  plugin agent tool limit (120 s), so the agent calls again to keep waiting. */
export const CALL_WAIT_MS = 100_000
/** After the user proves they are present, fills need no new proof for this long. */
export const UNLOCK_WINDOW_MS = 10 * 60_000

/** Sites where every fill asks for proof of presence: payments, banks and
 *  cloud consoles, where a sign-in reaches money or infrastructure. */
const HIGH_RISK_HOSTS = [
  'paypal.com', 'stripe.com', 'wise.com', 'revolut.com',
  'console.aws.amazon.com', 'signin.aws.amazon.com', 'portal.azure.com', 'login.microsoftonline.com',
  'console.cloud.google.com', 'accounts.google.com', 'appleid.apple.com', 'dash.cloudflare.com',
]

export function isHighRiskOrigin(origin: string): boolean {
  let host: string
  try {
    host = new URL(origin).hostname.toLowerCase()
  } catch {
    return true
  }
  return /(^|[.-])bank([.-]|$)/.test(host) || HIGH_RISK_HOSTS.some(item => host === item || host.endsWith(`.${item}`))
}

export type RequestStatus = 'filled' | 'cancelled' | 'declined' | 'unavailable' | 'not-https' | 'no-field' | 'waiting' | 'origin-mismatch'
export type FillStatus = 'filled' | 'declined' | 'not-found' | 'origin-mismatch' | 'not-https' | 'no-field' | 'unverified' | 'unavailable' | 'waiting'

export interface CredentialCallContext {
  plugin: { id: string; name: string }
  viewId: string
  caller: WebAgentCaller | undefined
}

export interface WebCredentialServiceDeps {
  store: WebCredentialStore
  /** The view registry's side (see PluginWebViewRegistry). */
  views: {
    credentialOrigin(pluginId: string, viewId: string, caller: WebAgentCaller | undefined): string | null
    fillSecret(pluginId: string, viewId: string, caller: WebAgentCaller | undefined, origin: string, secret: WebCredentialSecret, onTyping?: () => void): Promise<WebFillOutcome>
  }
  /** Show the sign-in dialog over the caller's window. */
  prompt(context: CredentialCallContext, origin: string, canSave: boolean): { done: Promise<CredentialPromptSubmission | null>; close(): void }
  /** The change gate card (desktop and chat). */
  ask(request: HostConsentRequest, signal?: AbortSignal): Promise<HostConsentAnswer>
  /** Touch ID, Windows Hello, or a desktop confirmation where neither exists. */
  provePresence(origin: string): Promise<boolean>
  now?(): number
  log?(line: string): void
}

type Pending<T> = { promise: Promise<T> }

export class WebCredentialService {
  private unlockedUntil = 0
  private readonly requests = new Map<string, Pending<RequestResult>>()
  private readonly fills = new Map<string, Pending<FillResult>>()

  constructor(private readonly deps: WebCredentialServiceDeps) {}

  private now(): number {
    return this.deps.now ? this.deps.now() : Date.now()
  }

  /** Saved sign-ins for the view's site: handles and masked user names. */
  list(context: CredentialCallContext): { origin: string; items: Array<Pick<WebCredentialRecord, 'handle' | 'username' | 'savedAt'>> } {
    const origin = this.deps.views.credentialOrigin(context.plugin.id, context.viewId, context.caller)
    if (origin === null) return { origin: '', items: [] }
    return {
      origin,
      items: this.deps.store.list(origin).map(({ handle, username, savedAt }) => ({ handle, username, savedAt })),
    }
  }

  /** The user types a sign-in into the dialog on this computer; it goes into
   *  the page, and into the system store when they keep "save" checked. */
  async request(context: CredentialCallContext): Promise<RequestResult> {
    const origin = this.deps.views.credentialOrigin(context.plugin.id, context.viewId, context.caller)
    if (origin === null) return { status: 'not-https' }
    const key = `${context.plugin.id}\n${context.viewId}`
    let pending = this.requests.get(key)
    if (!pending) {
      const promise = this.runRequest(context, origin).finally(() => this.requests.delete(key))
      // A call that stopped waiting leaves nobody to hear a failure.
      promise.catch(() => undefined)
      pending = { promise }
      this.requests.set(key, pending)
    }
    return this.waitFor(pending.promise)
  }

  /** Fill a saved sign-in, once the user approves this use. */
  async fill(context: CredentialCallContext, handle: string): Promise<FillResult> {
    const record = isHandle(handle) ? this.deps.store.record(handle) : null
    if (record === null) return { status: 'not-found' }
    const origin = this.deps.views.credentialOrigin(context.plugin.id, context.viewId, context.caller)
    if (origin === null) return { status: 'not-https' }
    if (origin !== record.origin) return { status: 'origin-mismatch' }
    const key = `${context.plugin.id}\n${context.viewId}\n${handle}`
    let pending = this.fills.get(key)
    if (!pending) {
      const promise = this.runFill(context, record).finally(() => this.fills.delete(key))
      // A call that stopped waiting leaves nobody to hear a failure.
      promise.catch(() => undefined)
      pending = { promise }
      this.fills.set(key, pending)
    }
    return this.waitFor(pending.promise)
  }

  private async waitFor<T extends { status: string }>(promise: Promise<T>): Promise<T | { status: 'waiting' }> {
    let timer: ReturnType<typeof setTimeout> | undefined
    const waiting = new Promise<{ status: 'waiting' }>(resolve => {
      timer = setTimeout(() => resolve({ status: 'waiting' }), CALL_WAIT_MS)
    })
    try {
      return await Promise.race([promise, waiting])
    } finally {
      clearTimeout(timer)
    }
  }

  private async runRequest(context: CredentialCallContext, origin: string): Promise<RequestResult> {
    const canSave = this.deps.store.available()
    const dialog = this.deps.prompt(context, origin, canSave)
    // The chat only says to go to the computer; "no" there closes the dialog.
    const withdraw = new AbortController()
    void this.deps.ask({
      kind: 'plugin.web_credential_enter',
      plugin: context.plugin,
      ...(context.caller?.workspace ? { workspace: context.caller.workspace } : {}),
      ...(context.caller?.paneId ? { paneId: context.caller.paneId } : {}),
      items: [{ id: origin, label: origin }],
    }, withdraw.signal).then(answer => { if (answer === false) dialog.close() }, () => undefined)
    let entered: CredentialPromptSubmission | null
    try {
      entered = await dialog.done
    } finally {
      withdraw.abort()
    }
    if (entered === null) return { status: 'cancelled' }
    const secret = { username: entered.username, password: entered.password }
    let record: WebCredentialRecord | null = null
    if (entered.save) {
      try {
        record = await this.deps.store.save(origin, secret, entered.risk)
      } catch (error) {
        // Entered anyway: the user asked for the sign-in, saving is extra.
        this.deps.log?.(`[web-credentials] not saved for ${origin}: ${error instanceof WebCredentialStoreUnavailableError ? 'store unavailable' : 'invalid'}`)
      }
    }
    const outcome = await this.deps.views.fillSecret(context.plugin.id, context.viewId, context.caller, origin, secret)
    this.deps.log?.(`[web-credentials] entered for ${origin}: ${outcome}${record ? ` (saved ${record.handle})` : ''}`)
    if (record !== null && outcome === 'filled') this.deps.store.markUsed(record.handle)
    return {
      status: outcome,
      saved: record !== null,
      ...(record === null ? {} : { handle: record.handle, username: record.username }),
    }
  }

  private async runFill(context: CredentialCallContext, record: WebCredentialRecord): Promise<FillResult> {
    // A sign-in the user marked high risk: chats only get a notice, and
    // every fill needs proof of presence on this computer.
    const highRiskRecord = record.risk === 'high'
    let filled = (_whole: boolean): void => undefined
    let typing = false
    const answer = await this.deps.ask({
      kind: highRiskRecord ? 'plugin.web_credential_use_high' : 'plugin.web_credential_use',
      plugin: context.plugin,
      ...(context.caller?.workspace ? { workspace: context.caller.workspace } : {}),
      ...(context.caller?.paneId ? { paneId: context.caller.paneId } : {}),
      items: [{ id: record.handle, label: record.origin, lines: [record.username] }],
      done: new Promise<boolean>(resolve => { filled = resolve }),
    })
    if (answer !== true) return { status: 'declined', username: record.username }
    // Raised to high risk while the question was open: that answer may have
    // come from a chat, so it no longer counts.
    const current = this.deps.store.record(record.handle)
    if (current === null) return { status: 'not-found', username: record.username }
    if (current.risk === 'high' && !highRiskRecord) return { status: 'declined', username: record.username }
    const highRisk = highRiskRecord || isHighRiskOrigin(record.origin)
    if (highRisk || this.now() >= this.unlockedUntil) {
      if (!(await this.deps.provePresence(record.origin))) return { status: 'unverified', username: record.username }
      // A high-risk site's or sign-in's proof covers that fill alone.
      if (!highRisk) this.unlockedUntil = this.now() + UNLOCK_WINDOW_MS
    }
    let secret: (WebCredentialSecret & { risk: WebCredentialRisk }) | null
    try {
      secret = await this.deps.store.secret(record.handle)
    } catch {
      return { status: 'unavailable', username: record.username }
    }
    if (secret === null) return { status: 'not-found', username: record.username }
    // The protected item says high risk although the index did not.
    if (secret.risk === 'high' && !highRiskRecord) return { status: 'declined', username: record.username }
    const outcome = await this.deps.views.fillSecret(context.plugin.id, context.viewId, context.caller, record.origin, {
      username: secret.username,
      password: secret.password,
    }, () => { typing = true }).catch((error: unknown) => { if (typing) filled(false); throw error })
    this.deps.log?.(`[web-credentials] filled ${record.handle} for ${record.origin}: ${outcome}`)
    if (outcome === 'filled') {
      filled(true)
      try {
        this.deps.store.markUsed(record.handle)
      } catch (error) {
        // It is in the page: an agent told of a failure would type it again.
        this.deps.log?.(`[web-credentials] use of ${record.handle} not noted: ${(error as NodeJS.ErrnoException).code ?? 'failed'}`)
      }
    }
    return { status: outcome, username: record.username }
  }
}

export interface RequestResult {
  status: RequestStatus
  handle?: string
  username?: string
  saved?: boolean
}

export interface FillResult {
  status: FillStatus
  username?: string
}
