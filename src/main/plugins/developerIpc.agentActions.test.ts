// The change-gated developer actions an agent reaches through the developer
// query (marketplace_developer_sign_in, _key_register, _member_add/_remove).
import { describe, expect, it, vi } from 'vitest'
import type { DeveloperAccount } from './developerAccount'
import { createDeveloperQueryHandler } from './developerIpc'

// Built at run time, so no scanner mistakes it for a real fingerprint.
const FINGERPRINT = 'SHA256:' + 'k3y'.repeat(12)

function fakeAccount(over: Record<string, unknown> = {}) {
  const account = {
    cloudAccount: vi.fn(async () => ({ memberId: 'm-1', name: 'Ann' })),
    signIn: vi.fn(() => new Promise(() => undefined)), // never settles: the handler must not wait
    registerKey: vi.fn(async () => ({ keyRegistered: true, keyFingerprint: FINGERPRINT, keyConflictFingerprint: null })),
    addMember: vi.fn(async () => ({ status: 201, body: { your_role: 'owner', members: [{ member_id: 'cloud-ann', role: 'publisher' }] } })),
    removeMember: vi.fn(async () => ({ status: 200, body: { your_role: 'owner', members: [] } })),
    yank: vi.fn(async () => ({ status: 200, body: {} })),
    submitApplication: vi.fn(async () => ({ status: 201, body: { status: 'pending' } })),
    state: vi.fn(() => ({ signedIn: { account: true, publisher: true } })),
    ...over,
  }
  return { account, handle: createDeveloperQueryHandler(account as unknown as DeveloperAccount) }
}

describe('developer actions through the developer query', () => {
  it('starts a sign-in without waiting for it, and never through a browser', async () => {
    const { account, handle } = fakeAccount()
    const answer = await handle({ kind: 'developer-sign-in', scope: 'publish', namespace: 'acme' })
    expect(answer).toEqual({ ok: true, result: { kind: 'developer-sign-in', started: true } })
    expect(account.signIn).toHaveBeenCalledWith('publish', { namespace: 'acme' })
  })

  it('asks for Navide Cloud on this computer first, and names a namespace to publish under', async () => {
    const { account, handle } = fakeAccount({ cloudAccount: vi.fn(async () => null) })
    const answer = await handle({ kind: 'developer-sign-in', scope: 'account' })
    expect(answer).toMatchObject({ ok: false, error_code: 'NOT_SIGNED_IN' })
    expect(account.signIn).not.toHaveBeenCalled()
    expect(await handle({ kind: 'developer-sign-in', scope: 'publish' })).toMatchObject({ error_code: 'BAD_REQUEST' })
  })

  it('answers a registered key without its fingerprint', async () => {
    const { handle } = fakeAccount()
    const answer = await handle({ kind: 'developer-key-register', replace: false })
    expect(answer).toEqual({ ok: true, result: { kind: 'developer-key-register', registered: true, key_exists: false } })
    expect(JSON.stringify(answer)).not.toContain('k3y')
    const conflict = fakeAccount({
      registerKey: vi.fn(async () => ({ keyRegistered: false, keyFingerprint: null, keyConflictFingerprint: FINGERPRINT })),
    })
    const kept = await conflict.handle({ kind: 'developer-key-register', replace: false })
    expect(kept).toEqual({ ok: true, result: { kind: 'developer-key-register', registered: false, key_exists: true } })
  })

  it('adds and removes a member, and says in words why the Registry refused', async () => {
    const { account, handle } = fakeAccount()
    expect(await handle({ kind: 'developer-member-add', member_id: 'cloud-ann' })).toMatchObject({
      ok: true, result: { kind: 'developer-member-add', members: { your_role: 'owner' } },
    })
    expect(account.addMember).toHaveBeenCalledWith('cloud-ann')
    expect(await handle({ kind: 'developer-member-remove', member_id: 'a/b' })).toMatchObject({ error_code: 'BAD_REQUEST' })
    const refused = fakeAccount({
      removeMember: vi.fn(async () => ({ status: 403, body: { error: { code: 'OWNER_ONLY', message: 'only the namespace owner can change its members' } } })),
    })
    const answer = await refused.handle({ kind: 'developer-member-remove', member_id: 'cloud-ann' })
    expect(answer).toEqual({
      ok: false, error: 'the Navide Marketplace did not let this account remove members', error_code: 'REGISTRY_UNAVAILABLE',
    })
    expect(JSON.stringify(answer)).not.toContain('OWNER_ONLY')
  })

  it('reports a conflicting key without its fingerprint', async () => {
    const { handle } = fakeAccount({
      syncCloudAccount: vi.fn(async () => undefined),
      state: vi.fn(() => ({
        signedIn: { account: true, publisher: true }, cloudMemberId: 'm-1', publishAutoRenew: false, namespace: 'acme',
        keyRegistered: false, keyFingerprint: FINGERPRINT, keyConflictFingerprint: FINGERPRINT,
      })),
      application: vi.fn(async () => ({ status: 200, body: { status: 'approved' } })),
      members: vi.fn(async () => ({ status: 200, body: { your_role: 'owner', members: [] } })),
    })
    const answer = await handle({ kind: 'developer-status' })
    expect(answer).toMatchObject({ ok: true, result: { key_registered: false, key_conflict: true } })
    expect(JSON.stringify(answer)).not.toContain('k3y')
  })

  it('says too many tries, or the Registry\'s own reason, instead of "could not be reached"', async () => {
    const busy = fakeAccount({ addMember: vi.fn(async () => ({ status: 429, body: {} })) })
    expect(await busy.handle({ kind: 'developer-member-add', member_id: 'cloud-ann' }))
      .toMatchObject({ ok: false, error: 'Too many tries. Try again in a bit.' })
    const bad = fakeAccount({
      removeMember: vi.fn(async () => ({ status: 400, body: { detail: { code: 'MEMBER_ID_INVALID', message: 'member id is too long' } } })),
    })
    expect(await bad.handle({ kind: 'developer-member-remove', member_id: 'cloud-ann' }))
      .toMatchObject({ ok: false, error: 'the Navide Marketplace refused this request: member id is too long' })
    const key = fakeAccount({ registerKey: vi.fn(async () => { throw new Error('the signing key was not registered (429): slow down') }) })
    expect(await key.handle({ kind: 'developer-key-register', replace: false }))
      .toMatchObject({ ok: false, error: 'Too many tries. Try again in a bit.' })
  })

  it('never repeats the Registry\'s words when it refuses a key: they can carry its fingerprint', async () => {
    const leaked = 'SHA256:' + 'r3j'.repeat(12)
    const { handle } = fakeAccount({
      registerKey: vi.fn(async () => { throw new Error(`the signing key was not registered (400): key ${leaked} is malformed`) }),
    })
    const answer = await handle({ kind: 'developer-key-register', replace: false })
    expect(answer).toMatchObject({ ok: false, error: 'The Navide Marketplace did not accept this key.' })
    expect(JSON.stringify(answer)).not.toContain('r3j')
  })

  it('submits an application the user confirmed on its card, with who wrote each field', async () => {
    const { account, handle } = fakeAccount()
    const fields = { legal_name: 'Ada', country: 'TW', agreed_terms: true }
    const sources = { legal_name: 'agent-draft', country: 'user', agreed_terms: 'user' }
    expect(await handle({ kind: 'developer-application-submit', fields, field_sources: sources })).toEqual({
      ok: true, result: { kind: 'developer-application-submit', submitted: true },
    })
    expect(account.submitApplication).toHaveBeenCalledWith(fields, sources)
    // A source for a field not sent, or a value that is not text or a switch, goes nowhere.
    await handle({ kind: 'developer-application-submit', fields: { legal_name: 'Ada', x: 3 },
      field_sources: { legal_name: 'robot', country: 'agent-draft' } })
    expect(account.submitApplication).toHaveBeenLastCalledWith({ legal_name: 'Ada' }, { legal_name: 'user' })
    const refused = fakeAccount({
      submitApplication: vi.fn(async () => ({ status: 400, body: { detail: { code: 'APPLICATION_INVALID', message: 'contact_email is not an email address' } } })),
    })
    expect(await refused.handle({ kind: 'developer-application-submit', fields: { contact_email: 'nope' }, field_sources: {} }))
      .toMatchObject({ ok: false, error: 'the Navide Marketplace refused this request: contact_email is not an email address' })
  })

  it('yanks a version, and says in words why the Registry refused', async () => {
    const { account, handle } = fakeAccount()
    expect(await handle({ kind: 'publish-yank', namespace: 'acme', name: 'tool', version: '1.2.0' })).toEqual({
      ok: true, result: { kind: 'publish-yank', yanked: true },
    })
    expect(account.yank).toHaveBeenCalledWith('acme', 'tool', '1.2.0')
    expect(await handle({ kind: 'publish-yank', namespace: 'acme', name: 'tool', version: 'latest' }))
      .toMatchObject({ error_code: 'BAD_REQUEST' })
    const refused = fakeAccount({ yank: vi.fn(async () => ({ status: 404, body: { error: { code: 'NOT_FOUND', message: 'x' } } })) })
    expect(await refused.handle({ kind: 'publish-yank', namespace: 'acme', name: 'tool', version: '9.9.9' })).toEqual({
      ok: false, error: 'the Navide Marketplace does not list that plugin version', error_code: 'NOT_FOUND',
    })
  })

  it('reads a package for the card, and publishes it only through the digest check', async () => {
    const staged = {
      stageId: '', path: '/tmp/x.vsix', fileName: 'x.vsix', id: 'ns.x', version: '1.0.0', publisher: 'ns',
      digest: 'd1', size: 1, defaultTarget: 'universal', hasBackend: false, disclosure: null,
    }
    const publishForAgent = {
      inspect: vi.fn(() => staged),
      publishChecked: vi.fn(async () => ({ staged, result: { ok: false as const, status: 409, code: 'X', message: 'x' } })),
    }
    const { account } = fakeAccount()
    const handle = createDeveloperQueryHandler(account as unknown as DeveloperAccount, undefined, undefined, publishForAgent)
    expect(await handle({ kind: 'publish-inspect', path: '/tmp/x.vsix', target: '' })).toEqual({
      ok: true,
      result: { kind: 'publish-inspect', id: 'ns.x', version: '1.0.0', digest: 'd1', target: 'universal', disclosure: null },
    })
    expect(await handle({ kind: 'publish-checked', path: '/tmp/x.vsix', target: 'universal', digest: 'd1' })).toEqual({
      ok: false, error: 'that version is already published; raise the version and package it again', error_code: 'REGISTRY_UNAVAILABLE',
    })
    expect(publishForAgent.publishChecked).toHaveBeenCalledWith('/tmp/x.vsix', 'universal', 'd1')
    publishForAgent.publishChecked.mockResolvedValueOnce(null as never)
    expect(await handle({ kind: 'publish-checked', path: '/tmp/x.vsix', target: 'universal', digest: 'd1' })).toEqual({
      ok: true, result: { kind: 'publish-checked', published: false, changed: true },
    })
    expect(await handle({ kind: 'publish-inspect', path: '/tmp/x.vsix', target: 'Bad Target' }))
      .toMatchObject({ error_code: 'BAD_REQUEST' })
  })
})

