import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import type { IpcMain, IpcMainInvokeEvent } from 'electron'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { CREDENTIAL_REMOVE_PRESENCE_STRINGS, credentialRemovePresenceStrings } from './credentialPromptStrings'
import { registerWebCredentialSettingsIpc } from './webCredentialSettingsIpc'
import { WEB_CREDENTIAL_SERVICE, WebCredentialStore, type SecretItemStore } from './webCredentialStore'

// Fake values built at run time: nothing here is a real secret, and no test
// touches the operating system's keychain.
const fakePassword = (): string => ['pw', Math.random().toString(36).slice(2), 'Q7'].join('-')

class FakeSecrets implements SecretItemStore {
  readonly items = new Map<string, string>()
  failDelete = false
  async set(service: string, account: string, secret: string): Promise<void> {
    this.items.set(`${service}/${account}`, secret)
  }
  async get(service: string, account: string): Promise<string | null> {
    return this.items.get(`${service}/${account}`) ?? null
  }
  async delete(service: string, account: string): Promise<boolean> {
    if (this.failDelete) throw new Error('locked')
    return this.items.delete(`${service}/${account}`)
  }
}

let dir: string
beforeEach(() => { dir = mkdtempSync(join(tmpdir(), 'web-cred-settings-')) })
afterEach(() => { rmSync(dir, { recursive: true, force: true }) })

function setup(opts: { app?: boolean; present?: boolean | (() => Promise<boolean>); available?: boolean } = {}) {
  const secrets = new FakeSecrets()
  let available = opts.available ?? true
  const store = new WebCredentialStore({
    filePath: join(dir, 'web-credentials.json'),
    secrets,
    available: () => available,
    now: () => new Date('2026-12-15T12:00:00Z'),
  })
  const present = opts.present ?? true
  const provePresence = vi.fn(typeof present === 'function' ? present : async () => present)
  const handlers = new Map<string, (event: IpcMainInvokeEvent, ...args: unknown[]) => Promise<unknown>>()
  registerWebCredentialSettingsIpc(
    { handle: (channel: string, fn: (event: IpcMainInvokeEvent, ...args: unknown[]) => Promise<unknown>) => void handlers.set(channel, fn) } as unknown as Pick<IpcMain, 'handle'>,
    { store, isAppWindow: () => opts.app ?? true, provePresence },
  )
  const invoke = (channel: string, ...args: unknown[]) => Promise.resolve(handlers.get(channel)!({} as IpcMainInvokeEvent, ...args))
  return { store, secrets, provePresence, invoke, setAvailable: (value: boolean) => { available = value } }
}

describe('Settings › Saved sign-ins IPC', () => {
  it('refuses any caller but an app window top frame', async () => {
    const { store, invoke, provePresence } = setup({ app: false })
    const saved = await store.save('https://example.com', { username: 'alice@example.com', password: fakePassword() })
    expect(await invoke('web-credentials:list')).toEqual({ ok: false, error: 'unauthorized sender' })
    expect(await invoke('web-credentials:remove', saved.handle)).toEqual({ ok: false, error: 'unauthorized sender' })
    expect(provePresence).not.toHaveBeenCalled()
    expect(store.list()).toHaveLength(1)
  })

  it('lists sites, masked user names and dates, never a password', async () => {
    const { store, invoke } = setup()
    const password = fakePassword()
    await store.save('https://example.com', { username: 'alice@example.com', password })
    const resp = await invoke('web-credentials:list') as { ok: true; available: boolean; items: Record<string, unknown>[] }
    expect(resp.ok).toBe(true)
    expect(resp.available).toBe(true)
    expect(resp.items).toEqual([{ handle: expect.any(String), origin: 'https://example.com', username: 'a•••@example.com', savedAt: '2026-12-15T12:00:00.000Z' }])
    expect(JSON.stringify(resp)).not.toContain(password)
    expect(JSON.stringify(resp)).not.toContain('alice')
  })

  it('deletes from the keychain only after the person at this computer confirms', async () => {
    const { store, secrets, invoke, provePresence } = setup()
    const saved = await store.save('https://example.com', { username: 'alice', password: fakePassword() })
    expect(await invoke('web-credentials:remove', saved.handle)).toEqual({ ok: true })
    expect(provePresence).toHaveBeenCalledWith('https://example.com')
    expect(secrets.items.has(`${WEB_CREDENTIAL_SERVICE}/${saved.handle}`)).toBe(false)
    expect(store.list()).toEqual([])
  })

  it('keeps the sign-in when the confirmation is declined', async () => {
    const { store, secrets, invoke } = setup({ present: false })
    const saved = await store.save('https://example.com', { username: 'alice', password: fakePassword() })
    expect(await invoke('web-credentials:remove', saved.handle)).toEqual({ ok: false, error: 'not-verified' })
    expect(secrets.items.has(`${WEB_CREDENTIAL_SERVICE}/${saved.handle}`)).toBe(true)
    expect(store.list()).toHaveLength(1)
  })

  it('asks for a confirmation on every removal', async () => {
    const { store, invoke, provePresence } = setup()
    const a = await store.save('https://a.example', { username: 'a', password: fakePassword() })
    const b = await store.save('https://b.example', { username: 'b', password: fakePassword() })
    await invoke('web-credentials:remove', a.handle)
    await invoke('web-credentials:remove', b.handle)
    expect(provePresence).toHaveBeenCalledTimes(2)
  })

  it('rejects a malformed or unknown handle without asking', async () => {
    const { invoke, provePresence } = setup()
    expect(await invoke('web-credentials:remove', '../x')).toEqual({ ok: false, error: 'invalid' })
    expect(await invoke('web-credentials:remove', '00000000-0000-4000-8000-000000000000')).toEqual({ ok: false, error: 'not-found' })
    expect(provePresence).not.toHaveBeenCalled()
  })

  it('does not ask when the keychain is unavailable', async () => {
    const { store, invoke, provePresence, setAvailable } = setup()
    const saved = await store.save('https://example.com', { username: 'alice', password: fakePassword() })
    setAvailable(false)
    expect(await invoke('web-credentials:remove', saved.handle)).toEqual({ ok: false, error: 'unavailable' })
    expect(provePresence).not.toHaveBeenCalled()
  })

  it('runs one confirmation at a time', async () => {
    let release: (value: boolean) => void = () => undefined
    const { store, invoke, provePresence } = setup({ present: () => new Promise<boolean>((resolve) => { release = resolve }) })
    const saved = await store.save('https://example.com', { username: 'alice', password: fakePassword() })
    const first = invoke('web-credentials:remove', saved.handle)
    await vi.waitFor(() => expect(provePresence).toHaveBeenCalledTimes(1))
    expect(await invoke('web-credentials:remove', saved.handle)).toEqual({ ok: false, error: 'busy' })
    release(true)
    expect(await first).toEqual({ ok: true })
  })

  it('reports a keychain failure without throwing', async () => {
    const { store, secrets, invoke } = setup()
    const saved = await store.save('https://example.com', { username: 'alice', password: fakePassword() })
    secrets.failDelete = true
    expect(await invoke('web-credentials:remove', saved.handle)).toEqual({ ok: false, error: 'remove-failed' })
    expect(store.list()).toHaveLength(1)
  })
})

describe('removal confirmation strings', () => {
  it('names the site in every language', () => {
    expect(Object.keys(CREDENTIAL_REMOVE_PRESENCE_STRINGS)).toHaveLength(11)
    for (const locale of Object.keys(CREDENTIAL_REMOVE_PRESENCE_STRINGS)) {
      const s = credentialRemovePresenceStrings(locale, 'https://example.com')
      expect(s.reason).toContain('https://example.com')
      expect(s.confirmMessage).toContain('https://example.com')
    }
    expect(credentialRemovePresenceStrings('zh-TW', 'https://example.com').allow).toBe('刪除')
  })
})
