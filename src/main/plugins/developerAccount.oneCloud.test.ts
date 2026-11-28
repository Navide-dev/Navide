// 0.2.51: one Navide Cloud account. The Marketplace developer account follows
// it in the background: exchanged and renewed through Cloud, revoked and
// forgotten on a Cloud sign-out, marked as needing sign-in on a Registry 401.
import { mkdtempSync, rmSync } from 'fs'
import { tmpdir } from 'os'
import { join } from 'path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DEVELOPER_RENEW_BEFORE_MS, DeveloperAccount, type DeveloperCloudBridge, type PublishConfirmRequest } from './developerAccount'
import { createDeveloperQueryHandler } from './developerIpc'
import { DeveloperVault, type DeveloperVaultCrypto } from './developerVault'

// Built at run time so no scanner mistakes a fixture for a credential.
const ACCOUNT_TOKEN = ['nva', 'one' + 'A'.repeat(24)].join('_')
const PUBLISHER_TOKEN = ['nvp', 'one' + 'B'.repeat(24)].join('_')
const ASSERTION = ['nvsa1', 'k1', 'p'.repeat(20), 's'.repeat(20)].join('.')
const REGISTRY = 'https://registry.example.test/registry'
const NOW = Date.parse('2026-11-29T00:00:00Z')
const FAR = '2099-01-01T00:00:00Z'
const SOON = new Date(NOW + DEVELOPER_RENEW_BEFORE_MS / 2).toISOString()

const fakeCrypto: DeveloperVaultCrypto = {
  available: async () => true,
  encrypt: async (plain) => Buffer.from(Buffer.from(plain).map((b) => b ^ 0x5a)).toString('base64'),
  decrypt: async (enc) => Buffer.from(Buffer.from(enc, 'base64').map((b) => b ^ 0x5a)).toString(),
}

interface Call { url: string; method: string; body: unknown; auth: string | undefined }

let dir: string
let vault: DeveloperVault

beforeEach(() => {
  dir = mkdtempSync(join(tmpdir(), 'navide-dev-one-cloud-'))
  vault = new DeveloperVault(join(dir, 'marketplace-developer.json'), fakeCrypto, () => NOW)
})

afterEach(() => {
  vi.restoreAllMocks()
  rmSync(dir, { recursive: true, force: true })
})

interface Setup {
  identity?: { memberId: string; name: string } | null
  signedOut?: boolean
  registry?: (call: Call) => { status: number; body: unknown } | null
  confirm?: (request: PublishConfirmRequest) => Promise<string | null>
}

function setup(options: Setup = {}) {
  const calls: Call[] = []
  const assertions: Array<{ scope: string; namespace: string | null }> = []
  const fetchImpl = vi.fn(async (input: string | URL | Request, init?: RequestInit) => {
    const headers = (init?.headers ?? {}) as Record<string, string>
    const call: Call = {
      url: String(input),
      method: init?.method ?? 'GET',
      body: typeof init?.body === 'string' ? JSON.parse(init.body) : init?.body,
      auth: headers.Authorization,
    }
    calls.push(call)
    const answer = options.registry?.(call) ?? defaultRegistry(call)
    return new Response(JSON.stringify(answer.body), { status: answer.status })
  }) as unknown as typeof fetch
  const cloud: DeveloperCloudBridge = {
    identity: async () => (options.identity === undefined ? { memberId: 'm_1', name: 'Neo' } : options.identity),
    signedOut: async () => options.signedOut === true,
    assertion: async (request) => {
      assertions.push({ scope: request.scope, namespace: request.namespace })
      return { ok: true, assertion: ASSERTION, memberId: 'm_1' }
    },
  }
  const confirmPublish = vi.fn(options.confirm ?? (async (request: PublishConfirmRequest) => request.namespaces[0]))
  const account = new DeveloperAccount({
    vault, registryUrl: () => REGISTRY, openExternal: vi.fn(), fetch: fetchImpl, cloud, confirmPublish, loginTimeoutMs: 50, now: () => NOW,
  })
  return { account, calls, assertions, confirmPublish }
}

function defaultRegistry(call: Call): { status: number; body: unknown } {
  if (call.url.endsWith('/api/cli/cloud-exchange')) {
    const body = call.body as { scope: string; namespace: string | null }
    return body.scope === 'publish'
      ? { status: 200, body: { token: PUBLISHER_TOKEN, scope: 'publisher', namespace: body.namespace, expires_at: FAR } }
      : { status: 200, body: { token: ACCOUNT_TOKEN, scope: 'account', namespace: null, expires_at: FAR } }
  }
  if (call.url.endsWith('/api/developer/me/namespaces')) return { status: 200, body: { namespaces: ['acme', 'other'] } }
  if (call.url.endsWith('/api/publisher/me/key')) return { status: 200, body: {} }
  if (call.url.endsWith('/api/developer/me/application')) return { status: 200, body: { status: 'approved', fields: {} } }
  if (call.url.endsWith('/api/publisher/me/members')) return { status: 200, body: { your_role: 'owner', members: [] } }
  if (call.url.endsWith('/api/cli/token/revoke')) return { status: 200, body: { revoked: true } }
  return { status: 404, body: { detail: 'Not Found' } }
}

const exchanges = (calls: Call[]) => calls.filter((call) => call.url.endsWith('/api/cli/cloud-exchange'))

describe('the status tool without opening the Developer page', () => {
  it('reports the account signed in through Navide Cloud, with no token in the answer', async () => {
    const { account } = setup()
    const answer = await createDeveloperQueryHandler(account)({ kind: 'developer-status' })
    expect(answer.ok).toBe(true)
    const result = (answer as { result: Record<string, unknown> }).result
    expect(result.signed_in).toEqual({ account: true, publisher: false })
    expect(result.via_navide_cloud).toBe(true)
    // S4: nothing of a token or an assertion crosses.
    const text = JSON.stringify(answer)
    for (const secret of [ACCOUNT_TOKEN, PUBLISHER_TOKEN, ASSERTION]) {
      expect(text).not.toContain(secret.slice(4, 20))
    }
  })

  it('says to sign in to Navide Cloud when it is not signed in', async () => {
    const { account } = setup({ identity: null })
    const answer = await createDeveloperQueryHandler(account)({ kind: 'developer-status' })
    expect(answer).toMatchObject({ ok: false, error_code: 'NOT_SIGNED_IN' })
    expect((answer as { error: string }).error).toMatch(/Navide Cloud/)
  })
})

describe('Navide Cloud sign-out', () => {
  it('revokes each kept token at the Registry, then forgets them; the signing key stays', async () => {
    const first = setup()
    await first.account.syncCloudAccount()
    await first.account.signIn('publish')
    const { publicKeyPem } = await vault.signingKey(REGISTRY)
    const { account, calls } = setup({ identity: null, signedOut: true })
    const state = await account.syncCloudAccount()
    expect(state.signedIn).toEqual({ account: false, publisher: false })
    expect(state.publishAutoRenew).toBe(false)
    const revokes = calls.filter((call) => call.url === `${REGISTRY}/api/cli/token/revoke`)
    expect(revokes.map((call) => call.auth).sort()).toEqual([`Bearer ${ACCOUNT_TOKEN}`, `Bearer ${PUBLISHER_TOKEN}`])
    expect((await vault.signingKey(REGISTRY)).publicKeyPem).toBe(publicKeyPem)
  })

  it('S2: a browser sign-in\'s tokens go too', async () => {
    await vault.saveToken(REGISTRY, 'publisher', PUBLISHER_TOKEN, FAR, 'acme')
    const { account, calls } = setup({ identity: null, signedOut: true })
    expect((await account.syncCloudAccount()).signedIn.publisher).toBe(false)
    expect(vault.hasToken(REGISTRY, 'publisher')).toBe(false)
    expect(calls.map((call) => call.auth)).toEqual([`Bearer ${PUBLISHER_TOKEN}`])
  })

  it('S2: after switching Cloud accounts, the previous account\'s token is no longer used', async () => {
    const OTHER = ['nva', 'prev' + 'C'.repeat(24)].join('_')
    await vault.saveToken(REGISTRY, 'account', OTHER, FAR, null)
    vault.setCloudMember(REGISTRY, 'm_prev')
    const { account, calls } = setup()
    await account.syncCloudAccount()
    await account.application()
    expect(calls.find((call) => call.url.endsWith('/api/cli/token/revoke'))?.auth).toBe(`Bearer ${OTHER}`)
    expect(calls.find((call) => call.url.endsWith('/api/developer/me/application'))?.auth).toBe(`Bearer ${ACCOUNT_TOKEN}`)
    expect(account.state().cloudMemberId).toBe('m_1')
  })

  it('a Registry without the revoke endpoint still signs out here', async () => {
    await setup().account.syncCloudAccount()
    const { account } = setup({
      identity: null, signedOut: true,
      registry: (call) => (call.url.endsWith('/api/cli/token/revoke') ? { status: 404, body: {} } : null),
    })
    expect((await account.syncCloudAccount()).signedIn.account).toBe(false)
  })

  it('offline is not signed out: the tokens stay', async () => {
    await setup().account.syncCloudAccount()
    const { account, calls } = setup({ identity: null, signedOut: false })
    expect((await account.syncCloudAccount()).signedIn.account).toBe(true)
    expect(calls).toHaveLength(0)
  })
})

describe('renewal near expiry', () => {
  it('re-exchanges an account token close to expiry, and leaves a fresh one alone', async () => {
    await vault.saveToken(REGISTRY, 'account', ACCOUNT_TOKEN, SOON, null)
    vault.setCloudMember(REGISTRY, 'm_1')
    const { account, calls } = setup()
    expect((await account.syncCloudAccount()).tokenExpiresAt.account).toBe(FAR)
    expect(exchanges(calls)).toHaveLength(1)
    await account.syncCloudAccount()
    expect(exchanges(calls)).toHaveLength(1)
  })

  it('decision 2: after one native confirm, the publisher token for that namespace renews without asking', async () => {
    const { account, confirmPublish } = setup()
    await account.signIn('publish')
    expect(account.state().publishAutoRenew).toBe(true)
    await vault.saveToken(REGISTRY, 'publisher', PUBLISHER_TOKEN, SOON, 'acme')
    const later = setup()
    await later.account.syncCloudAccount()
    const renewals = exchanges(later.calls).filter((call) => (call.body as { scope: string }).scope === 'publish')
    expect(renewals.map((call) => (call.body as { namespace: string }).namespace)).toEqual(['acme'])
    expect(later.confirmPublish).not.toHaveBeenCalled()
    expect(confirmPublish).toHaveBeenCalledTimes(1)
    expect(later.account.state().tokenExpiresAt.publisher).toBe(FAR)
  })

  it('S5: no publish exchange without a grant the user confirmed', async () => {
    const { account, assertions } = setup()
    await account.syncCloudAccount()
    expect(assertions.map((item) => item.scope)).toEqual(['account'])
  })

  it('S6: a grant with no publisher token kept here makes no new publishing rights', async () => {
    await setup().account.syncCloudAccount()
    vault.setPublishGrant(REGISTRY, { namespace: 'acme', memberId: 'm_1' })
    const { account, assertions } = setup()
    const state = await account.syncCloudAccount()
    expect(assertions).toHaveLength(0)
    expect(state).toMatchObject({ signedIn: { publisher: false }, publishAutoRenew: false })
  })

  it('S6: a publisher token whose 401 dropped it is not renewed without asking', async () => {
    await setup().account.signIn('publish')
    const refused = setup({ registry: (call) => (call.url.endsWith('/api/publisher/me') ? { status: 401, body: {} } : null) })
    await refused.account.me()
    const { account, assertions } = setup()
    await account.syncCloudAccount()
    expect(assertions.some((item) => item.scope === 'publish')).toBe(false)
    expect(account.state().publishAutoRenew).toBe(false)
  })

  it('a grant from another Cloud member is not renewed', async () => {
    vault.setPublishGrant(REGISTRY, { namespace: 'acme', memberId: 'm_other' })
    const { account, assertions } = setup()
    const state = await account.syncCloudAccount()
    expect(assertions.every((item) => item.scope === 'account')).toBe(true)
    expect(state.publishAutoRenew).toBe(false)
  })

  it('a renewal the Registry refuses for this account drops the grant, so the next publish asks again', async () => {
    await setup().account.signIn('publish')
    await vault.saveToken(REGISTRY, 'publisher', PUBLISHER_TOKEN, SOON, 'acme')
    const { account } = setup({
      registry: (call) => (call.url.endsWith('/api/cli/cloud-exchange') && (call.body as { scope: string }).scope === 'publish'
        ? { status: 403, body: { detail: { code: 'NOT_A_MEMBER', message: 'no' } } }
        : null),
    })
    await expect(account.syncCloudAccount()).rejects.toThrow(/403/)
    expect(account.state().publishAutoRenew).toBe(false)
  })
})

describe('S3: a Registry 401', () => {
  it('drops that token and marks the state as needing sign-in; the next sync renews it', async () => {
    await vault.saveToken(REGISTRY, 'account', ACCOUNT_TOKEN, FAR, null)
    const offline = setup({
      identity: null,
      registry: (call) => (call.url.endsWith('/api/developer/me/application') ? { status: 401, body: { detail: 'revoked' } } : null),
    })
    expect((await offline.account.application()).status).toBe(401)
    expect(offline.account.state()).toMatchObject({ signedIn: { account: false, publisher: false }, reauthRequired: true })
    const { account } = setup()
    expect(await account.syncCloudAccount()).toMatchObject({ signedIn: { account: true }, reauthRequired: false })
  })
})
