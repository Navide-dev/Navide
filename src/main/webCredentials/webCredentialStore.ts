import { randomUUID } from 'node:crypto'
import { chmodSync, mkdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'

import { credentialOrigin } from '../../shared/credentialPrompt'

/** Site sign-ins the user saved for agents (the credential vault).
 *
 * The user name and password live only in the operating system's own store,
 * one item per saved sign-in: the macOS Keychain (a generic password, never
 * synchronized to iCloud), the Windows Credential Manager (DPAPI) or the
 * Linux Secret Service. Nothing else holds them: not this file, not the
 * backend, not a log. This file keeps only what may be shown: the handle the
 * agent refers to a sign-in by, the site it belongs to, a masked user name,
 * the risk level the user gave it and when it was saved and last used. */

export const WEB_CREDENTIAL_SERVICE = 'navide.web-cred'
export const WEB_CREDENTIALS_FILE = 'web-credentials.json'

/** One item in the operating system's store: account = handle. */
export interface SecretItemStore {
  set(service: string, account: string, secret: string): Promise<void>
  get(service: string, account: string): Promise<string | null>
  delete(service: string, account: string): Promise<boolean>
}

/** Set by the user per sign-in, never guessed from the site. */
export type WebCredentialRisk = 'normal' | 'high'
export const WEB_CREDENTIAL_RISKS: readonly WebCredentialRisk[] = ['normal', 'high']

export interface WebCredentialRecord {
  handle: string
  /** Exactly the origin it was saved on (https only). */
  origin: string
  /** For display: never the user name itself. */
  username: string
  risk: WebCredentialRisk
  savedAt: string
  usedAt?: string
}

export interface WebCredentialSecret {
  username: string
  password: string
}

export class WebCredentialStoreUnavailableError extends Error {
  constructor(message = 'the system credential store is not available') {
    super(message)
    this.name = 'WebCredentialStoreUnavailableError'
  }
}

interface Doc {
  version: 2
  items: WebCredentialRecord[]
}

const HANDLE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
/** Windows Credential Manager holds at most 2560 bytes per item. */
const MAX_SECRET_BYTES = 2560
const MAX_FIELD = 1024

export function isHandle(value: unknown): value is string {
  return typeof value === 'string' && HANDLE.test(value)
}

export { credentialOrigin }

/** "alice@example.com" -> "a•••@example.com"; "alice" -> "a•••e". */
export function maskUsername(username: string): string {
  const name = username.trim()
  if (name === '') return ''
  const at = name.indexOf('@')
  if (at > 0) return `${[...name.slice(0, at)][0]}•••${name.slice(at)}`
  const chars = [...name]
  return chars.length <= 2 ? `${chars[0]}•••` : `${chars[0]}•••${chars[chars.length - 1]}`
}

export class WebCredentialStore {
  constructor(private readonly options: {
    filePath: string
    secrets: SecretItemStore
    /** False when the only store left would keep secrets as plain text. */
    available(): boolean
    now?(): Date
  }) {}

  available(): boolean {
    return this.options.available()
  }

  /** Saved sign-ins, for one origin when given. */
  list(origin?: string): WebCredentialRecord[] {
    return this.read().items
      .filter(item => origin === undefined || item.origin === origin)
      .map(item => ({ ...item }))
  }

  record(handle: string): WebCredentialRecord | null {
    const item = this.read().items.find(entry => entry.handle === handle)
    return item ? { ...item } : null
  }

  /** Save a sign-in for `origin`; returns its record (with the new handle). */
  async save(origin: string, secret: WebCredentialSecret, risk: WebCredentialRisk = 'normal'): Promise<WebCredentialRecord> {
    if (!this.available()) throw new WebCredentialStoreUnavailableError()
    if (credentialOrigin(origin) !== origin) throw new Error('not an https origin')
    if (!WEB_CREDENTIAL_RISKS.includes(risk)) throw new Error('invalid risk level')
    if (secret.password === '' || secret.password.length > MAX_FIELD || secret.username.length > MAX_FIELD) {
      throw new Error('invalid sign-in')
    }
    // The origin and the risk level go into the protected item too: an
    // edited index can neither send a sign-in to another site nor lower its
    // risk level.
    const payload = JSON.stringify({ o: origin, u: secret.username, p: secret.password, r: risk })
    if (Buffer.byteLength(payload, 'utf8') > MAX_SECRET_BYTES) throw new Error('sign-in too long')
    const handle = randomUUID()
    try {
      await this.options.secrets.set(WEB_CREDENTIAL_SERVICE, handle, payload)
    } catch {
      throw new WebCredentialStoreUnavailableError()
    }
    const record: WebCredentialRecord = {
      handle,
      origin,
      username: maskUsername(secret.username),
      risk,
      savedAt: this.now().toISOString(),
    }
    const doc = this.read()
    doc.items.push(record)
    this.write(doc)
    return { ...record }
  }

  /** The secret behind a handle, for the Host to fill in; never for display.
   *  `risk` is high when either the protected item or the index says so. */
  async secret(handle: string): Promise<(WebCredentialSecret & { risk: WebCredentialRisk }) | null> {
    const record = isHandle(handle) ? this.record(handle) : null
    if (!record) return null
    let raw: string | null
    try {
      raw = await this.options.secrets.get(WEB_CREDENTIAL_SERVICE, handle)
    } catch {
      throw new WebCredentialStoreUnavailableError()
    }
    if (raw === null) return null
    let parsed: { o?: unknown; u?: unknown; p?: unknown; r?: unknown }
    try {
      parsed = JSON.parse(raw) as { o?: unknown; u?: unknown; p?: unknown; r?: unknown }
    } catch {
      return null
    }
    if (parsed.o !== record.origin || typeof parsed.u !== 'string' || typeof parsed.p !== 'string' || parsed.p === '') return null
    const risk: WebCredentialRisk = parsed.r === 'high' || record.risk === 'high' ? 'high' : 'normal'
    // An index lowered behind the user's back is put right for next time.
    if (risk !== record.risk) this.setIndexRisk(handle, risk)
    return { username: parsed.u, password: parsed.p, risk }
  }

  /** Change the risk level of a saved sign-in, in the protected item first. */
  async setRisk(handle: string, risk: WebCredentialRisk): Promise<boolean> {
    if (!WEB_CREDENTIAL_RISKS.includes(risk)) throw new Error('invalid risk level')
    const record = isHandle(handle) ? this.record(handle) : null
    if (!record) return false
    let raw: string | null
    try {
      raw = await this.options.secrets.get(WEB_CREDENTIAL_SERVICE, handle)
    } catch {
      throw new WebCredentialStoreUnavailableError()
    }
    if (raw === null) return false
    let parsed: Record<string, unknown>
    try {
      parsed = JSON.parse(raw) as Record<string, unknown>
    } catch {
      return false
    }
    if (parsed.o !== record.origin) return false
    try {
      await this.options.secrets.set(WEB_CREDENTIAL_SERVICE, handle, JSON.stringify({ ...parsed, r: risk }))
    } catch {
      throw new WebCredentialStoreUnavailableError()
    }
    return this.setIndexRisk(handle, risk)
  }

  /** Replace the password and/or the risk level of a saved sign-in: the
   *  protected item first, then the index. The site and the user name stay.
   *  Null when there is no such sign-in, or its item does not match. */
  async update(handle: string, change: { password?: string; risk?: WebCredentialRisk }): Promise<WebCredentialRecord | null> {
    if (!this.available()) throw new WebCredentialStoreUnavailableError()
    if (change.risk !== undefined && !WEB_CREDENTIAL_RISKS.includes(change.risk)) throw new Error('invalid risk level')
    if (change.password !== undefined && (change.password === '' || change.password.length > MAX_FIELD)) {
      throw new Error('invalid sign-in')
    }
    const record = isHandle(handle) ? this.record(handle) : null
    if (!record) return null
    let raw: string | null
    try {
      raw = await this.options.secrets.get(WEB_CREDENTIAL_SERVICE, handle)
    } catch {
      throw new WebCredentialStoreUnavailableError()
    }
    if (raw === null) return null
    let parsed: { o?: unknown; u?: unknown; p?: unknown; r?: unknown }
    try {
      parsed = JSON.parse(raw) as { o?: unknown; u?: unknown; p?: unknown; r?: unknown }
    } catch {
      return null
    }
    if (parsed.o !== record.origin || typeof parsed.u !== 'string' || typeof parsed.p !== 'string') return null
    const risk: WebCredentialRisk = change.risk ?? (parsed.r === 'high' || record.risk === 'high' ? 'high' : 'normal')
    const payload = JSON.stringify({ o: record.origin, u: parsed.u, p: change.password ?? parsed.p, r: risk })
    if (Buffer.byteLength(payload, 'utf8') > MAX_SECRET_BYTES) throw new Error('sign-in too long')
    try {
      await this.options.secrets.set(WEB_CREDENTIAL_SERVICE, handle, payload)
    } catch {
      throw new WebCredentialStoreUnavailableError()
    }
    this.setIndexRisk(handle, risk)
    return this.record(handle)
  }

  private setIndexRisk(handle: string, risk: WebCredentialRisk): boolean {
    const doc = this.read()
    const item = doc.items.find(entry => entry.handle === handle)
    if (!item) return false
    item.risk = risk
    this.write(doc)
    return true
  }

  markUsed(handle: string): void {
    const doc = this.read()
    const item = doc.items.find(entry => entry.handle === handle)
    if (!item) return
    item.usedAt = this.now().toISOString()
    this.write(doc)
  }

  /** Forget a sign-in here and in the operating system's store. */
  async remove(handle: string): Promise<boolean> {
    const doc = this.read()
    const index = doc.items.findIndex(entry => entry.handle === handle)
    if (index < 0) return false
    await this.options.secrets.delete(WEB_CREDENTIAL_SERVICE, handle)
    doc.items.splice(index, 1)
    this.write(doc)
    return true
  }

  private now(): Date {
    return this.options.now ? this.options.now() : new Date()
  }

  private read(): Doc {
    let text: string
    try {
      text = readFileSync(this.options.filePath, 'utf-8')
    } catch {
      return { version: 2, items: [] }
    }
    let data: { version?: unknown; items?: unknown }
    try {
      data = JSON.parse(text) as { version?: unknown; items?: unknown }
    } catch {
      return { version: 2, items: [] }
    }
    const raw = Array.isArray(data.items) ? data.items : []
    // Sign-ins saved before risk levels existed are "normal": written back
    // once, so the file says what the list shows.
    const migrate = data.version !== 2
    const items = raw
      .map(item => (migrate && isObject(item) && item.risk === undefined ? { ...item, risk: 'normal' } : item))
      .filter(isRecord)
    const doc: Doc = { version: 2, items }
    if (migrate && items.length > 0) this.write(doc)
    return doc
  }

  /** Atomic write: sibling tmp + rename, owner-only. */
  private write(doc: Doc): void {
    mkdirSync(dirname(this.options.filePath), { recursive: true })
    const tmp = join(dirname(this.options.filePath), `.${WEB_CREDENTIALS_FILE}.tmp`)
    writeFileSync(tmp, JSON.stringify(doc, null, 2), { encoding: 'utf-8', mode: 0o600 })
    renameSync(tmp, this.options.filePath)
    chmodSync(this.options.filePath, 0o600)
  }
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function isRecord(value: unknown): value is WebCredentialRecord {
  if (!isObject(value)) return false
  const item = value
  return isHandle(item.handle) && typeof item.origin === 'string' && credentialOrigin(item.origin) === item.origin
    && typeof item.username === 'string' && typeof item.savedAt === 'string'
    && WEB_CREDENTIAL_RISKS.includes(item.risk as WebCredentialRisk)
    && (item.usedAt === undefined || typeof item.usedAt === 'string')
}

/** The operating system's store through @napi-rs/keyring: Keychain generic
 *  passwords on macOS (not synchronizable), Credential Manager on Windows,
 *  the Secret Service on Linux (never the kernel keyring, which does not
 *  survive a reboot). */
export function systemSecretItemStore(linux: boolean): SecretItemStore {
  // Loaded on first use: a missing native binary fails the vault, not the app.
  const entry = (service: string, account: string): import('@napi-rs/keyring').AsyncEntry => {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const { AsyncEntry } = require('@napi-rs/keyring') as typeof import('@napi-rs/keyring')
    return new AsyncEntry(service, account, linux ? { linux: { store: 'secret-service' } } : undefined)
  }
  return {
    set: (service, account, secret) => entry(service, account).setPassword(secret),
    get: (service, account) => entry(service, account).getPassword(),
    delete: (service, account) => entry(service, account).deleteCredential(),
  }
}
