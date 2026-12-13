import { describe, expect, it, vi } from 'vitest'
import {
  answerPluginAdminAction,
  isPluginAdminAction,
  parsePluginAdminActionRequest,
  type PluginAdminActionDeps,
} from './pluginAgentAdminAction'

const requester = { paneId: 'p-41', paneName: 'dev', workspace: '/Users/me/project', callerKind: 'pane' as const }
const ID = 'nerdtechnic.devmap'
const DIGEST = 'd'.repeat(64)
// Built at runtime: never a real Testplace code in the source.
const FAKE_CODE = ['tpc', 'fake' + String(Date.now())].join('_')

function req(action: string, pluginId: string, args: Record<string, unknown>) {
  return { request_id: 'pa:1', action, plugin_id: pluginId, requester, args }
}

function makeDeps(overrides: Partial<PluginAdminActionDeps> = {}): PluginAdminActionDeps {
  return {
    resumeAll: vi.fn(async () => ({ resumed: ['a.one'], failed: [{ id: 'b.two', error: 'boom' }, { id: '', error: 'switches' }] })),
    globalStopState: vi.fn(async () => [{ id: 'a.one', byUser: false }, { id: 'b.two', byUser: true }]),
    setNetworkStrict: vi.fn(async () => ({ before: false, networkStrict: true })),
    setPrerelease: vi.fn(async () => ({ before: false, enabled: true })),
    setNotifyAgents: vi.fn(async () => ({ before: false, notifyAgents: true })),
    restart: vi.fn(async () => ({ packageVersion: '1.2.0' })),
    listPacks: vi.fn(async () => [{ id: 'acme.pack', version: '1.0.0', members: [ID], installedByPack: [ID] }]),
    removePack: vi.fn(async () => ({ removed: true })),
    previewDeveloperReload: vi.fn(async () => ({ changed: true, permissionsDigest: DIGEST, folder: '/dev/x', trusted: true, capabilities: [{ key: 'nativeBackend' as const, params: {} }], risk: 'high' as const })),
    reloadDeveloperPlugin: vi.fn(async () => ({ reloaded: true as const })),
    removeDeveloperFolder: vi.fn(async () => ({ enabled: true, folders: [] })),
    testplaceJoin: vi.fn(async () => ({ id: ID })),
    testplaceLeave: vi.fn(async () => ({ ok: true })),
    testplaceManage: vi.fn(async () => ({ ok: true as const, status: 200, body: { versions: [{ version: '0.1.0' }] } })),
    ...overrides,
  }
}

interface Case {
  action: string
  pluginId: string
  args: Record<string, unknown>
  dep: keyof PluginAdminActionDeps
  calledWith: unknown[]
  result: unknown
  bad: Record<string, unknown>
}

const cases: Case[] = [
  { action: 'resumeAll', pluginId: '', args: { includeUserStopped: false }, dep: 'resumeAll', calledWith: [false], result: { resumed: ['a.one'], failed: ['b.two'] }, bad: {} },
  { action: 'resumeAll', pluginId: '', args: { includeUserStopped: true }, dep: 'resumeAll', calledWith: [true], result: { resumed: ['a.one'], failed: ['b.two'] }, bad: { includeUserStopped: 'yes' } },
  {
    action: 'globalStopState', pluginId: '', args: {}, dep: 'globalStopState', calledWith: [],
    result: { stopped: [{ id: 'a.one', byUser: false }, { id: 'b.two', byUser: true }] }, bad: { includeUserStopped: true },
  },
  { action: 'networkStrict', pluginId: ID, args: { strict: true }, dep: 'setNetworkStrict', calledWith: [ID, true], result: { before: false, networkStrict: true }, bad: { strict: 'yes' } },
  { action: 'prerelease', pluginId: ID, args: { enabled: true }, dep: 'setPrerelease', calledWith: [ID, true], result: { before: false, enabled: true }, bad: { enabled: 1 } },
  { action: 'notifyAgents', pluginId: ID, args: { allowed: true }, dep: 'setNotifyAgents', calledWith: [ID, true], result: { before: false, notifyAgents: true }, bad: { allowed: true, strict: true } },
  { action: 'restart', pluginId: ID, args: {}, dep: 'restart', calledWith: [ID], result: { packageVersion: '1.2.0' }, bad: { force: true } },
  { action: 'packList', pluginId: '', args: {}, dep: 'listPacks', calledWith: [], result: { packs: [{ id: 'acme.pack', version: '1.0.0', members: [ID], installedByPack: [ID] }] }, bad: { all: true } },
  { action: 'packRemove', pluginId: 'acme.pack', args: { members: [ID] }, dep: 'removePack', calledWith: ['acme.pack', [ID]], result: { removed: true }, bad: { members: ['../x'] } },
  {
    action: 'devReloadPreview', pluginId: ID, args: {}, dep: 'previewDeveloperReload', calledWith: [ID],
    result: { changed: true, permissionsDigest: DIGEST, folder: '/dev/x', trusted: true, capabilities: [{ key: 'nativeBackend', params: {} }], risk: 'high' },
    bad: { path: '/x' },
  },
  {
    action: 'devReload', pluginId: ID, args: { expectedDigest: DIGEST, expectedFolder: '/dev/x' }, dep: 'reloadDeveloperPlugin',
    calledWith: [ID, DIGEST, '/dev/x', requester], result: { reloaded: true }, bad: { expectedDigest: 'not-a-digest', expectedFolder: '/dev/x' },
  },
  { action: 'devRemove', pluginId: ID, args: {}, dep: 'removeDeveloperFolder', calledWith: [ID], result: {}, bad: { path: '/tmp' } },
  { action: 'testplaceJoin', pluginId: '', args: { code: FAKE_CODE }, dep: 'testplaceJoin', calledWith: [FAKE_CODE], result: { id: ID }, bad: { code: '' } },
  { action: 'testplaceLeave', pluginId: ID, args: {}, dep: 'testplaceLeave', calledWith: [ID], result: {}, bad: { id: ID } },
  {
    action: 'testplaceManage', pluginId: ID, args: { op: 'versions' }, dep: 'testplaceManage',
    calledWith: [{ id: ID, action: 'versions' }], result: { versions: [{ version: '0.1.0' }] }, bad: { op: 'codes', codeId: 3 },
  },
]

describe('plugins admin actions', () => {
  it('recognises only the admin kinds', () => {
    expect(isPluginAdminAction(req('resumeAll', '', { includeUserStopped: false }))).toBe(true)
    expect(isPluginAdminAction({ request_id: 'pa:1', action: 'disable', plugin_id: ID, requester })).toBe(false)
    expect(isPluginAdminAction(null)).toBe(false)
  })

  for (const c of cases) {
    describe(`${c.action} ${JSON.stringify(c.args)}`, () => {
      it('calls the window handler and answers its result', async () => {
        const deps = makeDeps()
        const answer = await answerPluginAdminAction(req(c.action, c.pluginId, c.args), deps)
        expect(answer).toEqual({ ok: true, admin: true, action: c.action, pluginId: c.pluginId, result: c.result })
        expect(deps[c.dep]).toHaveBeenCalledWith(...c.calledWith)
      })

      it('refuses malformed args without calling anything', async () => {
        const deps = makeDeps()
        const answer = await answerPluginAdminAction(req(c.action, c.pluginId, c.bad), deps)
        expect(answer).toMatchObject({ ok: false, error_code: 'BAD_REQUEST' })
        expect(deps[c.dep]).not.toHaveBeenCalled()
      })

      it('answers ACTION_FAILED with the error the handler threw', async () => {
        const deps = makeDeps({ [c.dep]: vi.fn(async () => { throw new Error('handler refused') }) })
        await expect(answerPluginAdminAction(req(c.action, c.pluginId, c.args), deps))
          .resolves.toEqual({ ok: false, error: 'handler refused', error_code: 'ACTION_FAILED' })
      })
    })
  }

  it('checks plugin_id: "" for the global actions, a plugin id for the others', () => {
    expect(parsePluginAdminActionRequest(req('resumeAll', ID, { includeUserStopped: true }))).toBeNull()
    expect(parsePluginAdminActionRequest(req('globalStopState', ID, {}))).toBeNull()
    expect(parsePluginAdminActionRequest(req('restart', '', {}))).toBeNull()
    expect(parsePluginAdminActionRequest(req('restart', '../evil', {}))).toBeNull()
    expect(parsePluginAdminActionRequest(req('restart', ID, {}))).toEqual({ action: 'restart', pluginId: ID, requester, args: {} })
  })

  it('needs exactly the five request keys and a valid requester', () => {
    const { args: _args, ...noArgs } = req('restart', ID, {})
    expect(parsePluginAdminActionRequest(noArgs)).toBeNull()
    expect(parsePluginAdminActionRequest({ ...req('restart', ID, {}), version: '1.0.0' })).toBeNull()
    expect(parsePluginAdminActionRequest({ ...req('restart', ID, {}), requester: { ...requester, callerKind: 'root' } })).toBeNull()
    expect(parsePluginAdminActionRequest({ ...req('restart', ID, {}), args: [] })).toBeNull()
  })

  it('answers ACTION_FAILED when Navide has no admin deps', async () => {
    await expect(answerPluginAdminAction(req('restart', ID, {}), undefined))
      .resolves.toEqual({ ok: false, error: 'Navide cannot do this now', error_code: 'ACTION_FAILED' })
  })

  it('answers packageVersion null when restart names none', async () => {
    const deps = makeDeps({ restart: vi.fn(async () => ({})) })
    await expect(answerPluginAdminAction(req('restart', ID, {}), deps)).resolves.toMatchObject({ result: { packageVersion: null } })
  })

  it('reloads a developer folder only with the folder and digest the card showed, and passes only `reloaded` on', async () => {
    expect(parsePluginAdminActionRequest(req('devReload', ID, {}))).toBeNull()
    expect(parsePluginAdminActionRequest(req('devReload', ID, { expectedDigest: DIGEST }))).toBeNull()
    const deps = makeDeps({ reloadDeveloperPlugin: vi.fn(async () => ({ reloaded: true, prepared: { id: ID } }) as never) })
    const answer = await answerPluginAdminAction(req('devReload', ID, { expectedDigest: DIGEST, expectedFolder: '/dev/x' }), deps)
    expect(answer).toMatchObject({ ok: true, result: { reloaded: true } })
    expect(JSON.stringify(answer)).not.toContain('prepared')
  })

  describe('testplaceManage', () => {
    it('lists codes with only id, state, max_testers, testers and created_at', async () => {
      const deps = makeDeps({
        testplaceManage: vi.fn(async () => ({
          ok: true as const, status: 200,
          body: { codes: [{ id: 3, state: 'open', max_testers: 50, testers: 4, created_at: '2026-12-01', code: FAKE_CODE, review_reason: null }] },
        })),
      })
      const answer = await answerPluginAdminAction(req('testplaceManage', ID, { op: 'codes' }), deps)
      expect(answer).toEqual({
        ok: true, admin: true, action: 'testplaceManage', pluginId: ID,
        result: { codes: [{ id: 3, state: 'open', max_testers: 50, testers: 4, created_at: '2026-12-01' }] },
      })
      expect(JSON.stringify(answer)).not.toContain(FAKE_CODE)
      expect(deps.testplaceManage).toHaveBeenCalledWith({ id: ID, action: 'codes' })
    })

    it('revokes a code and answers only its id and state', async () => {
      const deps = makeDeps({
        testplaceManage: vi.fn(async () => ({ ok: true as const, status: 200, body: { id: 3, state: 'revoked', code: FAKE_CODE } })),
      })
      const answer = await answerPluginAdminAction(req('testplaceManage', ID, { op: 'code-revoke', codeId: 3 }), deps)
      expect(answer).toMatchObject({ ok: true, result: { id: 3, state: 'revoked' } })
      expect(JSON.stringify(answer)).not.toContain(FAKE_CODE)
      expect(deps.testplaceManage).toHaveBeenCalledWith({ id: ID, action: 'code-revoke', codeId: 3 })
    })

    it('never creates a code: it is shown once, to the user, on the Marketplace page', async () => {
      const deps = makeDeps()
      await expect(answerPluginAdminAction(req('testplaceManage', ID, { op: 'code-create', maxTesters: 10 }), deps)).resolves.toEqual({
        ok: false, error: 'a test code is created on the Marketplace page, where it is shown to you once', error_code: 'BAD_REQUEST',
      })
      expect(deps.testplaceManage).not.toHaveBeenCalled()
    })

    it('sends the approved version to review and passes only its version and status on', async () => {
      const deps = makeDeps({
        testplaceManage: vi.fn(async () => ({ ok: true as const, status: 200, body: { version: '0.1.0', targets: ['x'], promotion_status: 'requested' } })),
      })
      await expect(answerPluginAdminAction(req('testplaceManage', ID, { op: 'promote', version: '0.1.0' }), deps)).resolves.toMatchObject({
        ok: true, result: { version: '0.1.0', promotion_status: 'requested' },
      })
      expect(deps.testplaceManage).toHaveBeenCalledWith({ id: ID, action: 'promote', version: '0.1.0' })
      for (const args of [{ op: 'promote' }, { op: 'promote', version: ' ' }, { op: 'promote', version: '0.1.0', extra: 1 }, { op: 'anything' }]) {
        expect(parsePluginAdminActionRequest(req('testplaceManage', ID, args))).toBeNull()
      }
    })

    it('takes only a version the backend accepts', () => {
      for (const version of ['..', '../x', '-1', 'a/b', '1.0 beta', 'x'.repeat(129)]) {
        expect(parsePluginAdminActionRequest(req('testplaceManage', ID, { op: 'promote', version }))).toBeNull()
      }
      for (const version of ['1.0.0-beta.1+build', 'x'.repeat(128)]) {
        expect(parsePluginAdminActionRequest(req('testplaceManage', ID, { op: 'promote', version }))).not.toBeNull()
      }
    })

    it('answers ACTION_FAILED with the Registry refusal', async () => {
      const deps = makeDeps({
        testplaceManage: vi.fn(async () => ({ ok: false as const, status: 403, code: 'NOT_OWNER', message: 'not yours' })),
      })
      await expect(answerPluginAdminAction(req('testplaceManage', ID, { op: 'versions' }), deps))
        .resolves.toEqual({ ok: false, error: 'NOT_OWNER: not yours', error_code: 'ACTION_FAILED' })
    })
  })
})
