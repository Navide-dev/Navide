import { mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import {
  credentialOrigin,
  maskUsername,
  WEB_CREDENTIAL_SERVICE,
  WebCredentialStore,
  WebCredentialStoreUnavailableError,
  type SecretItemStore,
} from './webCredentialStore'

// Fake values built at run time: nothing here is a real secret.
const fakePassword = (): string => ['pw', Math.random().toString(36).slice(2), 'X9'].join('-')

class FakeSecrets implements SecretItemStore {
  readonly items = new Map<string, string>()
  failing = false
  async set(service: string, account: string, secret: string): Promise<void> {
    if (this.failing) throw new Error('locked')
    this.items.set(`${service}/${account}`, secret)
  }
  async get(service: string, account: string): Promise<string | null> {
    if (this.failing) throw new Error('locked')
    return this.items.get(`${service}/${account}`) ?? null
  }
  async delete(service: string, account: string): Promise<boolean> {
    return this.items.delete(`${service}/${account}`)
  }
}

let dir: string
beforeEach(() => { dir = mkdtempSync(join(tmpdir(), 'web-cred-')) })
afterEach(() => { rmSync(dir, { recursive: true, force: true }) })

function store(available = true) {
  const secrets = new FakeSecrets()
  const filePath = join(dir, 'web-credentials.json')
  return { secrets, filePath, store: new WebCredentialStore({ filePath, secrets, available: () => available, now: () => new Date('2026-12-15T12:00:00Z') }) }
}

describe('WebCredentialStore', () => {
  it('keeps the secret in the system store only, and a masked user name in its file', async () => {
    const { store: vault, secrets, filePath } = store()
    const password = fakePassword()
    const record = await vault.save('https://example.com', { username: 'alice@example.com', password })
    expect(record).toMatchObject({ origin: 'https://example.com', username: 'a•••@example.com', savedAt: '2026-12-15T12:00:00.000Z' })
    expect([...secrets.items.keys()]).toEqual([`${WEB_CREDENTIAL_SERVICE}/${record.handle}`])
    const file = readFileSync(filePath, 'utf-8')
    expect(file).not.toContain(password)
    expect(file).not.toContain('alice@')
    if (process.platform !== 'win32') expect(statSync(filePath).mode & 0o777).toBe(0o600)
    expect(await vault.secret(record.handle)).toEqual({ username: 'alice@example.com', password, risk: 'normal' })
    expect(vault.list('https://example.com').map(item => item.handle)).toEqual([record.handle])
    expect(vault.list('https://other.example')).toEqual([])
  })

  it('gives no secret for a handle whose index entry was moved to another site', async () => {
    const { store: vault, filePath, secrets } = store()
    const record = await vault.save('https://example.com', { username: 'a', password: fakePassword() })
    const { writeFileSync } = await import('node:fs')
    writeFileSync(filePath, readFileSync(filePath, 'utf-8').replace('https://example.com', 'https://evil.example'))
    const moved = new WebCredentialStore({ filePath, secrets, available: () => true })
    expect(moved.record(record.handle)?.origin).toBe('https://evil.example')
    expect(await moved.secret(record.handle)).toBeNull()
  })

  it('refuses to save without a safe store, or when the system store fails', async () => {
    await expect(store(false).store.save('https://example.com', { username: 'a', password: fakePassword() }))
      .rejects.toBeInstanceOf(WebCredentialStoreUnavailableError)
    const { store: vault, secrets } = store()
    secrets.failing = true
    await expect(vault.save('https://example.com', { username: 'a', password: fakePassword() }))
      .rejects.toBeInstanceOf(WebCredentialStoreUnavailableError)
    expect(vault.list()).toEqual([])
  })

  it('saves only for an https origin and a password that is there', async () => {
    const { store: vault } = store()
    await expect(vault.save('http://example.com', { username: 'a', password: fakePassword() })).rejects.toThrow()
    await expect(vault.save('https://example.com/login', { username: 'a', password: fakePassword() })).rejects.toThrow()
    await expect(vault.save('https://example.com', { username: 'a', password: '' })).rejects.toThrow()
  })

  it('forgets a sign-in in both places, and knows no handle it never issued', async () => {
    const { store: vault, secrets } = store()
    const record = await vault.save('https://example.com', { username: 'a', password: fakePassword() })
    expect(await vault.remove(record.handle)).toBe(true)
    expect(secrets.items.size).toBe(0)
    expect(vault.list()).toEqual([])
    expect(await vault.secret(record.handle)).toBeNull()
    expect(await vault.secret('not-a-handle')).toBeNull()
  })
})

describe('WebCredentialStore risk levels', () => {
  const handle = (n: number): string => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`

  it('reads a version 1 file as version 2: every sign-in kept, each one normal, the file rewritten', async () => {
    const { store: vault, filePath } = store()
    const { writeFileSync } = await import('node:fs')
    const items = [1, 2, 3].map(n => ({
      handle: handle(n),
      origin: `https://site${n}.example`,
      username: `u•••${n}`,
      savedAt: '2026-12-01T00:00:00.000Z',
      ...(n === 2 ? { usedAt: '2026-12-02T00:00:00.000Z' } : {}),
    }))
    writeFileSync(filePath, JSON.stringify({ version: 1, items }))
    const listed = vault.list()
    expect(listed).toEqual(items.map(item => ({ ...item, risk: 'normal' })))
    const written = JSON.parse(readFileSync(filePath, 'utf-8')) as { version: number; items: unknown[] }
    expect(written.version).toBe(2)
    expect(written.items).toEqual(items.map(item => ({ ...item, risk: 'normal' })))
  })

  it('saves a sign-in as high risk, and defaults to normal', async () => {
    const { store: vault } = store()
    const high = await vault.save('https://bank.example', { username: 'a', password: fakePassword() }, 'high')
    const plain = await vault.save('https://example.com', { username: 'b', password: fakePassword() })
    expect(high.risk).toBe('high')
    expect(plain.risk).toBe('normal')
    expect(vault.record(high.handle)?.risk).toBe('high')
  })

  it('changes the risk level of a saved sign-in, and of no other', async () => {
    const { store: vault } = store()
    const one = await vault.save('https://example.com', { username: 'a', password: fakePassword() })
    const two = await vault.save('https://example.com', { username: 'b', password: fakePassword() })
    expect(await vault.setRisk(one.handle, 'high')).toBe(true)
    expect(vault.record(one.handle)?.risk).toBe('high')
    expect((await vault.secret(one.handle))?.risk).toBe('high')
    expect(vault.record(two.handle)?.risk).toBe('normal')
    expect(await vault.setRisk(one.handle, 'normal')).toBe(true)
    expect(vault.record(one.handle)?.risk).toBe('normal')
    expect((await vault.secret(one.handle))?.risk).toBe('normal')
    expect(await vault.setRisk(handle(9), 'high')).toBe(false)
  })

  it('keeps the risk level in the protected item, so a lowered index does not lower it', async () => {
    const { store: vault, filePath } = store()
    const record = await vault.save('https://example.com', { username: 'a', password: fakePassword() }, 'high')
    writeFileSync(filePath, readFileSync(filePath, 'utf-8').replace('"risk":"high"', '"risk":"normal"').replace('"risk": "high"', '"risk": "normal"'))
    expect(vault.record(record.handle)?.risk).toBe('normal')
    expect((await vault.secret(record.handle))?.risk).toBe('high')
    expect(vault.record(record.handle)?.risk).toBe('high')
  })

  it('rejects a risk level it does not know', async () => {
    const { store: vault } = store()
    const record = await vault.save('https://example.com', { username: 'a', password: fakePassword() })
    await expect(vault.save('https://example.com', { username: 'a', password: fakePassword() }, 'extreme' as never)).rejects.toThrow()
    await expect(vault.setRisk(record.handle, 'extreme' as never)).rejects.toThrow()
    expect(vault.record(record.handle)?.risk).toBe('normal')
  })
})

describe('WebCredentialStore update', () => {
  const payload = (secrets: FakeSecrets, handle: string) =>
    JSON.parse(secrets.items.get(`${WEB_CREDENTIAL_SERVICE}/${handle}`)!) as Record<string, unknown>

  it('replaces the password in the protected item, keeping the site and the user name', async () => {
    const { store: vault, secrets, filePath } = store()
    const record = await vault.save('https://example.com', { username: 'alice', password: fakePassword() })
    const next = fakePassword()
    const updated = await vault.update(record.handle, { password: next })
    expect(updated).toMatchObject({ handle: record.handle, origin: 'https://example.com', username: 'a•••e', risk: 'normal' })
    expect(await vault.secret(record.handle)).toEqual({ username: 'alice', password: next, risk: 'normal' })
    expect(readFileSync(filePath, 'utf-8')).not.toContain(next)
  })

  it('keeps the password when none is given, and writes the risk level to the protected item and the index', async () => {
    const { store: vault, secrets } = store()
    const password = fakePassword()
    const record = await vault.save('https://example.com', { username: 'alice', password })
    const updated = await vault.update(record.handle, { risk: 'high' })
    expect(updated?.risk).toBe('high')
    expect(payload(secrets, record.handle)).toEqual({ o: 'https://example.com', u: 'alice', p: password, r: 'high' })
    expect(vault.record(record.handle)?.risk).toBe('high')
    await vault.update(record.handle, { risk: 'normal' })
    expect(payload(secrets, record.handle).r).toBe('normal')
    expect(vault.record(record.handle)?.risk).toBe('normal')
  })

  it('rejects an empty or oversized password and an unknown risk level, changing nothing', async () => {
    const { store: vault, secrets } = store()
    const password = fakePassword()
    const record = await vault.save('https://example.com', { username: 'alice', password })
    await expect(vault.update(record.handle, { password: '' })).rejects.toThrow()
    await expect(vault.update(record.handle, { password: 'x'.repeat(1025) })).rejects.toThrow()
    await expect(vault.update(record.handle, { risk: 'extreme' as never })).rejects.toThrow()
    expect(payload(secrets, record.handle)).toEqual({ o: 'https://example.com', u: 'alice', p: password, r: 'normal' })
  })

  it('knows no handle it never issued, and needs a safe store', async () => {
    const { store: vault } = store()
    expect(await vault.update('00000000-0000-4000-8000-000000000009', { risk: 'high' })).toBeNull()
    expect(await vault.update('not-a-handle', { risk: 'high' })).toBeNull()
    await expect(store(false).store.update('00000000-0000-4000-8000-000000000009', { risk: 'high' }))
      .rejects.toBeInstanceOf(WebCredentialStoreUnavailableError)
  })

  it('touches no item whose index entry was moved to another site', async () => {
    const { store: vault, filePath, secrets } = store()
    const password = fakePassword()
    const record = await vault.save('https://example.com', { username: 'a', password })
    writeFileSync(filePath, readFileSync(filePath, 'utf-8').replace('https://example.com', 'https://evil.example'))
    expect(await vault.update(record.handle, { password: fakePassword() })).toBeNull()
    expect(payload(secrets, record.handle).p).toBe(password)
  })
})

describe('credentialOrigin', () => {
  it('takes https origins only, without user info', () => {
    expect(credentialOrigin('https://example.com/login?next=1')).toBe('https://example.com')
    expect(credentialOrigin('https://example.com:443/')).toBe('https://example.com')
    expect(credentialOrigin('https://example.com:8443/')).toBe('https://example.com:8443')
    expect(credentialOrigin('http://example.com/')).toBeNull()
    expect(credentialOrigin('https://user:pw@example.com/')).toBeNull()
    expect(credentialOrigin('about:blank')).toBeNull()
  })
})

describe('maskUsername', () => {
  it('shows the first character, and an email domain', () => {
    expect(maskUsername('alice@example.com')).toBe('a•••@example.com')
    expect(maskUsername('alice')).toBe('a•••e')
    expect(maskUsername('al')).toBe('a•••')
    expect(maskUsername('')).toBe('')
  })
})
