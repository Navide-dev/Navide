import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import type { IpcMain, IpcMainInvokeEvent } from 'electron'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { CredentialPromptSubmission } from '../../shared/credentialPrompt'
import {
  CREDENTIAL_ADD_PRESENCE_STRINGS,
  CREDENTIAL_EDIT_PRESENCE_STRINGS,
  CREDENTIAL_REMOVE_PRESENCE_STRINGS,
  CREDENTIAL_RISK_PRESENCE_STRINGS,
  credentialAddPresenceStrings,
  credentialEditPresenceStrings,
  credentialRemovePresenceStrings,
  credentialRiskPresenceStrings,
} from './credentialPromptStrings'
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
// The Settings window that sent the request; every confirmation opens over it.
const SENDER = { sender: { id: 7 } } as unknown as IpcMainInvokeEvent
beforeEach(() => { dir = mkdtempSync(join(tmpdir(), 'web-cred-settings-')) })
afterEach(() => { rmSync(dir, { recursive: true, force: true }) })

function setup(opts: {
  app?: boolean
  present?: boolean | (() => Promise<boolean>)
  lowering?: boolean | (() => Promise<boolean>)
  available?: boolean
  submit?: CredentialPromptSubmission | null | (() => Promise<CredentialPromptSubmission | null>)
} = {}) {
  const log = vi.fn()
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
  const lowering = opts.lowering ?? true
  const proveRiskLowering = vi.fn(typeof lowering === 'function' ? lowering : async () => lowering)
  const proveAdd = vi.fn(async () => (typeof present === 'function' ? present() : present))
  const proveEdit = vi.fn(async (_event: IpcMainInvokeEvent, _origin: string) => (typeof present === 'function' ? present() : present))
  const submit = opts.submit === undefined ? null : opts.submit
  const prompt = vi.fn((_event: IpcMainInvokeEvent, _request: unknown) => ({
    done: typeof submit === 'function' ? submit() : Promise.resolve(submit),
    close: () => undefined,
  }))
  const handlers = new Map<string, (event: IpcMainInvokeEvent, ...args: unknown[]) => Promise<unknown>>()
  registerWebCredentialSettingsIpc(
    { handle: (channel: string, fn: (event: IpcMainInvokeEvent, ...args: unknown[]) => Promise<unknown>) => void handlers.set(channel, fn) } as unknown as Pick<IpcMain, 'handle'>,
    { store, isAppWindow: () => opts.app ?? true, provePresence, proveRiskLowering, proveAdd, proveEdit, prompt, log },
  )
  const invoke = (channel: string, ...args: unknown[]) => Promise.resolve(handlers.get(channel)!(SENDER, ...args))
  return { store, secrets, provePresence, proveRiskLowering, proveAdd, proveEdit, prompt, log, invoke, setAvailable: (value: boolean) => { available = value } }
}

describe('Settings › Saved sign-ins IPC', () => {
  it('refuses any caller but an app window top frame', async () => {
    const { store, invoke, provePresence } = setup({ app: false })
    const saved = await store.save('https://example.com', { username: 'alice@example.com', password: fakePassword() })
    expect(await invoke('web-credentials:list')).toEqual({ ok: false, error: 'unauthorized sender' })
    expect(await invoke('web-credentials:remove', saved.handle)).toEqual({ ok: false, error: 'unauthorized sender' })
    expect(await invoke('web-credentials:set-risk', saved.handle, 'high')).toEqual({ ok: false, error: 'unauthorized sender' })
    expect(provePresence).not.toHaveBeenCalled()
    expect(store.record(saved.handle)?.risk).toBe('normal')
    expect(store.list()).toHaveLength(1)
  })

  it('lists sites, masked user names, risk levels and dates, never a password', async () => {
    const { store, invoke } = setup()
    const password = fakePassword()
    await store.save('https://example.com', { username: 'alice@example.com', password }, 'high')
    const resp = await invoke('web-credentials:list') as { ok: true; available: boolean; items: Record<string, unknown>[] }
    expect(resp.ok).toBe(true)
    expect(resp.available).toBe(true)
    expect(resp.items).toEqual([{ handle: expect.any(String), origin: 'https://example.com', username: 'a•••@example.com', risk: 'high', savedAt: '2026-12-15T12:00:00.000Z' }])
    expect(JSON.stringify(resp)).not.toContain(password)
    expect(JSON.stringify(resp)).not.toContain('alice')
  })

  it('deletes from the keychain only after the person at this computer confirms', async () => {
    const { store, secrets, invoke, provePresence } = setup()
    const saved = await store.save('https://example.com', { username: 'alice', password: fakePassword() })
    expect(await invoke('web-credentials:remove', saved.handle)).toEqual({ ok: true })
    expect(provePresence).toHaveBeenCalledWith(SENDER, 'https://example.com')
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

describe('Settings › Saved sign-ins risk level IPC', () => {
  it('raises a sign-in to high risk without asking', async () => {
    const { store, invoke, provePresence, proveRiskLowering } = setup()
    const saved = await store.save('https://example.com', { username: 'alice', password: fakePassword() })
    expect(await invoke('web-credentials:set-risk', saved.handle, 'high')).toEqual({ ok: true })
    expect(store.record(saved.handle)?.risk).toBe('high')
    expect(proveRiskLowering).not.toHaveBeenCalled()
    expect(provePresence).not.toHaveBeenCalled()
  })

  it('lowers a high-risk sign-in only after the person at this computer confirms', async () => {
    const { store, invoke, proveRiskLowering } = setup()
    const saved = await store.save('https://example.com', { username: 'alice', password: fakePassword() }, 'high')
    expect(await invoke('web-credentials:set-risk', saved.handle, 'normal')).toEqual({ ok: true })
    expect(proveRiskLowering).toHaveBeenCalledWith(SENDER, 'https://example.com')
    expect(store.record(saved.handle)?.risk).toBe('normal')
  })

  it('keeps it high when the confirmation is declined', async () => {
    const { store, invoke } = setup({ lowering: false })
    const saved = await store.save('https://example.com', { username: 'alice', password: fakePassword() }, 'high')
    expect(await invoke('web-credentials:set-risk', saved.handle, 'normal')).toEqual({ ok: false, error: 'not-verified' })
    expect(store.record(saved.handle)?.risk).toBe('high')
  })

  it('asks nothing when the level does not change', async () => {
    const { store, invoke, proveRiskLowering } = setup()
    const saved = await store.save('https://example.com', { username: 'alice', password: fakePassword() })
    expect(await invoke('web-credentials:set-risk', saved.handle, 'normal')).toEqual({ ok: true })
    expect(proveRiskLowering).not.toHaveBeenCalled()
  })

  it('rejects a malformed handle, an unknown level or an unknown handle without asking', async () => {
    const { store, invoke, proveRiskLowering } = setup()
    const saved = await store.save('https://example.com', { username: 'alice', password: fakePassword() }, 'high')
    expect(await invoke('web-credentials:set-risk', '../x', 'normal')).toEqual({ ok: false, error: 'invalid' })
    expect(await invoke('web-credentials:set-risk', saved.handle, 'low')).toEqual({ ok: false, error: 'invalid' })
    expect(await invoke('web-credentials:set-risk', '00000000-0000-4000-8000-000000000000', 'normal')).toEqual({ ok: false, error: 'not-found' })
    expect(proveRiskLowering).not.toHaveBeenCalled()
    expect(store.record(saved.handle)?.risk).toBe('high')
  })

  it('runs one lowering confirmation at a time', async () => {
    let release: (value: boolean) => void = () => undefined
    const { store, invoke, proveRiskLowering } = setup({ lowering: () => new Promise<boolean>((resolve) => { release = resolve }) })
    const saved = await store.save('https://example.com', { username: 'alice', password: fakePassword() }, 'high')
    const first = invoke('web-credentials:set-risk', saved.handle, 'normal')
    await vi.waitFor(() => expect(proveRiskLowering).toHaveBeenCalledTimes(1))
    expect(await invoke('web-credentials:set-risk', saved.handle, 'normal')).toEqual({ ok: false, error: 'busy' })
    release(true)
    expect(await first).toEqual({ ok: true })
  })
})

describe('Settings › Saved sign-ins add and edit IPC', () => {
  const submission = (over: Partial<CredentialPromptSubmission> = {}): CredentialPromptSubmission => ({
    origin: 'https://example.com', username: 'alice@example.com', password: fakePassword(), save: true, risk: 'normal', ...over,
  })

  it('refuses any caller but an app window top frame, asking nothing', async () => {
    const { store, invoke, proveAdd, proveEdit, prompt } = setup({ app: false, submit: submission() })
    const saved = await store.save('https://example.com', { username: 'alice', password: fakePassword() })
    expect(await invoke('web-credentials:add')).toEqual({ ok: false, error: 'unauthorized sender' })
    expect(await invoke('web-credentials:edit', saved.handle)).toEqual({ ok: false, error: 'unauthorized sender' })
    expect(proveAdd).not.toHaveBeenCalled()
    expect(proveEdit).not.toHaveBeenCalled()
    expect(prompt).not.toHaveBeenCalled()
    expect(store.list()).toHaveLength(1)
  })

  it('adds a sign-in after the confirmation, returning the listed item and no password', async () => {
    const typed = submission({ risk: 'high' })
    const { store, secrets, invoke, proveAdd, prompt } = setup({ submit: typed })
    const resp = await invoke('web-credentials:add') as { ok: true; item: Record<string, unknown> }
    expect(proveAdd).toHaveBeenCalledWith(SENDER)
    expect(prompt).toHaveBeenCalledWith(expect.anything(), { mode: 'add' })
    expect(resp).toEqual({ ok: true, item: { handle: expect.any(String), origin: 'https://example.com', username: 'a•••@example.com', risk: 'high', savedAt: '2026-12-15T12:00:00.000Z' } })
    expect(JSON.stringify(resp)).not.toContain(typed.password)
    expect(JSON.stringify(resp)).not.toContain('alice')
    expect(await store.secret(resp.item.handle as string)).toEqual({ username: 'alice@example.com', password: typed.password, risk: 'high' })
    expect(secrets.items.size).toBe(1)
  })

  it('opens no dialog when the confirmation is declined', async () => {
    const { store, invoke, prompt } = setup({ present: false, submit: submission() })
    const saved = await store.save('https://example.com', { username: 'alice', password: fakePassword() })
    expect(await invoke('web-credentials:add')).toEqual({ ok: false, error: 'not-verified' })
    expect(await invoke('web-credentials:edit', saved.handle)).toEqual({ ok: false, error: 'not-verified' })
    expect(prompt).not.toHaveBeenCalled()
    expect(store.list()).toHaveLength(1)
  })

  it('changes nothing when the dialog is cancelled', async () => {
    const { store, secrets, invoke } = setup({ submit: null })
    const password = fakePassword()
    const saved = await store.save('https://example.com', { username: 'alice', password }, 'high')
    expect(await invoke('web-credentials:add')).toEqual({ ok: false, error: 'cancelled' })
    expect(await invoke('web-credentials:edit', saved.handle)).toEqual({ ok: false, error: 'cancelled' })
    expect(store.list()).toHaveLength(1)
    expect(secrets.items.size).toBe(1)
    expect(await store.secret(saved.handle)).toEqual({ username: 'alice', password, risk: 'high' })
  })

  it('refuses a site that is not https', async () => {
    const { store, invoke } = setup({ submit: submission({ origin: 'http://example.com' }) })
    expect(await invoke('web-credentials:add')).toEqual({ ok: false, error: 'invalid' })
    expect(store.list()).toEqual([])
  })

  it('edits after confirming on the site: a new password replaces the old, an empty one keeps it', async () => {
    const next = fakePassword()
    let typed = submission({ origin: undefined, username: '', password: next, risk: 'high' })
    const { store, invoke, proveEdit, prompt } = setup({ submit: async () => typed })
    const saved = await store.save('https://example.com', { username: 'alice@example.com', password: fakePassword() })
    const resp = await invoke('web-credentials:edit', saved.handle)
    expect(proveEdit).toHaveBeenCalledWith(SENDER, 'https://example.com')
    expect(prompt).toHaveBeenCalledWith(expect.anything(), { mode: 'edit', origin: 'https://example.com', username: 'a•••@example.com', risk: 'normal' })
    expect(resp).toEqual({ ok: true, item: { handle: saved.handle, origin: 'https://example.com', username: 'a•••@example.com', risk: 'high', savedAt: '2026-12-15T12:00:00.000Z' } })
    expect(JSON.stringify(resp)).not.toContain(next)
    expect(await store.secret(saved.handle)).toEqual({ username: 'alice@example.com', password: next, risk: 'high' })
    typed = submission({ origin: undefined, username: '', password: '', risk: 'normal' })
    expect(await invoke('web-credentials:edit', saved.handle)).toMatchObject({ ok: true, item: { risk: 'normal' } })
    expect(await store.secret(saved.handle)).toEqual({ username: 'alice@example.com', password: next, risk: 'normal' })
  })

  it('rejects a malformed or unknown handle without asking', async () => {
    const { invoke, proveEdit, prompt } = setup({ submit: submission() })
    expect(await invoke('web-credentials:edit', '../x')).toEqual({ ok: false, error: 'invalid' })
    expect(await invoke('web-credentials:edit', '00000000-0000-4000-8000-000000000000')).toEqual({ ok: false, error: 'not-found' })
    expect(proveEdit).not.toHaveBeenCalled()
    expect(prompt).not.toHaveBeenCalled()
  })

  it('asks nothing when the keychain is unavailable', async () => {
    const { store, invoke, proveAdd, proveEdit, setAvailable } = setup({ submit: submission() })
    const saved = await store.save('https://example.com', { username: 'alice', password: fakePassword() })
    setAvailable(false)
    expect(await invoke('web-credentials:add')).toEqual({ ok: false, error: 'unavailable' })
    expect(await invoke('web-credentials:edit', saved.handle)).toEqual({ ok: false, error: 'unavailable' })
    expect(proveAdd).not.toHaveBeenCalled()
    expect(proveEdit).not.toHaveBeenCalled()
  })

  it('runs one add or edit at a time', async () => {
    let release: (value: CredentialPromptSubmission | null) => void = () => undefined
    const { store, invoke, prompt } = setup({ submit: () => new Promise((resolve) => { release = resolve }) })
    const saved = await store.save('https://example.com', { username: 'alice', password: fakePassword() })
    const first = invoke('web-credentials:add')
    await vi.waitFor(() => expect(prompt).toHaveBeenCalledTimes(1))
    expect(await invoke('web-credentials:add')).toEqual({ ok: false, error: 'busy' })
    expect(await invoke('web-credentials:edit', saved.handle)).toEqual({ ok: false, error: 'busy' })
    release(null)
    expect(await first).toEqual({ ok: false, error: 'cancelled' })
    expect(prompt).toHaveBeenCalledTimes(1)
  })

  it('reports a keychain failure without throwing or logging what was typed', async () => {
    const typed = submission()
    const { store, secrets, invoke, log } = setup({ submit: typed })
    const saved = await store.save('https://example.com', { username: 'alice', password: fakePassword() })
    secrets.set = async () => { throw new Error(typed.password) }
    expect(await invoke('web-credentials:add')).toEqual({ ok: false, error: 'unavailable' })
    expect(await invoke('web-credentials:edit', saved.handle)).toEqual({ ok: false, error: 'unavailable' })
    for (const [message] of log.mock.calls) expect(String(message)).not.toContain(typed.password)
  })
})

describe('add and edit confirmation strings', () => {
  it('names the site for an edit in every language', () => {
    expect(Object.keys(CREDENTIAL_ADD_PRESENCE_STRINGS)).toHaveLength(11)
    expect(Object.keys(CREDENTIAL_EDIT_PRESENCE_STRINGS)).toHaveLength(11)
    for (const locale of Object.keys(CREDENTIAL_EDIT_PRESENCE_STRINGS)) {
      const s = credentialEditPresenceStrings(locale, 'https://example.com')
      expect(s.reason).toContain('https://example.com')
      expect(s.confirmMessage).toContain('https://example.com')
      const a = credentialAddPresenceStrings(locale)
      expect(a.reason).not.toBe('')
      expect(a.confirmMessage).not.toBe('')
    }
    expect(credentialAddPresenceStrings('zh-TW').allow).toBe('新增')
  })
})

describe('risk lowering confirmation strings', () => {
  it('names the site in every language', () => {
    expect(Object.keys(CREDENTIAL_RISK_PRESENCE_STRINGS)).toHaveLength(11)
    for (const locale of Object.keys(CREDENTIAL_RISK_PRESENCE_STRINGS)) {
      const s = credentialRiskPresenceStrings(locale, 'https://example.com')
      expect(s.reason).toContain('https://example.com')
      expect(s.confirmMessage).toContain('https://example.com')
    }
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
