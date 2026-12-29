import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { CredentialPromptSubmission } from '../../shared/credentialPrompt'
import type { HostConsentRequest } from '../plugins/hostConsentCard'
import type { WebFillOutcome } from '../plugins/pluginWebViews'
import { CALL_WAIT_MS, isHighRiskOrigin, UNLOCK_WINDOW_MS, WebCredentialService } from './webCredentialService'
import { WebCredentialStore, type SecretItemStore } from './webCredentialStore'

const fakePassword = (): string => ['pw', Math.random().toString(36).slice(2), 'Q7'].join('-')

function memorySecrets(): SecretItemStore {
  const items = new Map<string, string>()
  return {
    set: async (s, a, v) => { items.set(`${s}/${a}`, v) },
    get: async (s, a) => items.get(`${s}/${a}`) ?? null,
    delete: async (s, a) => items.delete(`${s}/${a}`),
  }
}

let dir: string
beforeEach(() => { dir = mkdtempSync(join(tmpdir(), 'web-cred-svc-')) })
afterEach(() => { rmSync(dir, { recursive: true, force: true }); vi.useRealTimers() })

function harness(options: { origin?: string | null; available?: boolean } = {}) {
  let clock = 1_000_000
  const store = new WebCredentialStore({ filePath: join(dir, 'w.json'), secrets: memorySecrets(), available: () => options.available ?? true })
  const fills: Array<{ origin: string; secret: { username: string; password: string } }> = []
  const asks: HostConsentRequest[] = []
  const signals: AbortSignal[] = []
  let answer: (request: HostConsentRequest) => Promise<boolean | null> = async () => true
  let entered: { resolve: (value: CredentialPromptSubmission | null) => void } | null = null
  let fillOutcome: WebFillOutcome = 'filled'
  let breaks: 'no' | 'before' | 'typing' = 'no'
  const presence = vi.fn(async () => true)
  const closed = vi.fn()
  const service = new WebCredentialService({
    store,
    views: {
      credentialOrigin: () => (options.origin === undefined ? 'https://example.com' : options.origin),
      fillSecret: async (_p, _v, _c, origin, secret, onTyping) => {
        if (breaks === 'before') throw new Error('broke')
        onTyping?.()
        if (breaks === 'typing') throw new Error('broke')
        fills.push({ origin, secret })
        return fillOutcome
      },
    },
    prompt: () => {
      const done = new Promise<CredentialPromptSubmission | null>(resolve => { entered = { resolve } })
      return { done, close: () => { closed(); entered?.resolve(null) } }
    },
    ask: (request, signal) => {
      asks.push(request)
      if (signal) signals.push(signal)
      return answer(request)
    },
    provePresence: presence,
    now: () => clock,
  })
  const context = { plugin: { id: 'navide.browser', name: 'Navide Browser' }, viewId: 'v1', caller: { paneId: 'p1', workspace: '/ws' } }
  return {
    store, service, context, fills, asks, signals, presence, closed,
    enter: (value: CredentialPromptSubmission | null) => entered!.resolve(value),
    setAnswer: (fn: typeof answer) => { answer = fn },
    setFillOutcome: (value: WebFillOutcome) => { fillOutcome = value },
    setBreaks: (value: typeof breaks) => { breaks = value },
    tick: (ms: number) => { clock += ms },
  }
}

const settle = async (): Promise<void> => { for (let i = 0; i < 10; i += 1) await Promise.resolve() }

describe('request: the user types the sign-in on this computer', () => {
  it('fills what the user entered, saves it, and hands the agent a handle only', async () => {
    const h = harness()
    h.setAnswer(() => new Promise(() => {}))
    const password = fakePassword()
    const pending = h.service.request(h.context)
    await settle()
    expect(h.asks[0]).toMatchObject({ kind: 'plugin.web_credential_enter', items: [{ label: 'https://example.com' }], paneId: 'p1', workspace: '/ws' })
    h.enter({ username: 'alice@example.com', password, save: true, risk: 'normal' })
    const result = await pending
    expect(result).toMatchObject({ status: 'filled', saved: true, username: 'a•••@example.com' })
    expect(h.fills).toEqual([{ origin: 'https://example.com', secret: { username: 'alice@example.com', password } }])
    expect(JSON.stringify(result)).not.toContain(password)
    expect(JSON.stringify(result)).not.toContain('alice@')
    expect(h.store.list('https://example.com').map(item => item.handle)).toEqual([(result as { handle: string }).handle])
    // The chat card goes once the dialog is answered.
    expect(h.signals[0].aborted).toBe(true)
  })

  it('saves the sign-in with the risk level chosen in the dialog', async () => {
    const h = harness()
    const pending = h.service.request(h.context)
    await settle()
    h.enter({ username: 'u', password: fakePassword(), save: true, risk: 'high' })
    const result = await pending as { handle: string }
    expect(h.store.record(result.handle)?.risk).toBe('high')
  })

  it('fills without saving when the box is cleared or no safe store exists', async () => {
    const h = harness({ available: false })
    const pending = h.service.request(h.context)
    await settle()
    h.enter({ username: 'u', password: fakePassword(), save: true, risk: 'normal' })
    expect(await pending).toEqual({ status: 'filled', saved: false })
    expect(h.store.list()).toEqual([])
  })

  it('closes the dialog when the user says no in the chat', async () => {
    const h = harness()
    h.setAnswer(async () => false)
    expect(await h.service.request(h.context)).toEqual({ status: 'cancelled' })
    expect(h.closed).toHaveBeenCalled()
    expect(h.fills).toEqual([])
  })

  it('refuses a page that is not on https', async () => {
    expect(await harness({ origin: null }).service.request(harness().context)).toEqual({ status: 'not-https' })
  })

  it('answers waiting before the tool limit, and the next call picks the same dialog up', async () => {
    vi.useFakeTimers()
    const h = harness()
    h.setAnswer(() => new Promise(() => {}))
    const first = h.service.request(h.context)
    await vi.advanceTimersByTimeAsync(CALL_WAIT_MS)
    expect(await first).toEqual({ status: 'waiting' })
    const second = h.service.request(h.context)
    h.enter({ username: 'u', password: fakePassword(), save: false, risk: 'normal' })
    expect(await second).toEqual({ status: 'filled', saved: false })
    expect(h.asks).toHaveLength(1)
  })
})

describe('fill: a saved sign-in, once the user approves', () => {
  async function saved(h: ReturnType<typeof harness>, origin = 'https://example.com') {
    return h.store.save(origin, { username: 'alice@example.com', password: fakePassword() })
  }

  it('asks on the card, proves presence once per unlock window, then fills', async () => {
    const h = harness()
    const record = await saved(h)
    expect(await h.service.fill(h.context, record.handle)).toEqual({ status: 'filled', username: 'a•••@example.com' })
    expect(h.asks[0]).toMatchObject({ kind: 'plugin.web_credential_use', items: [{ id: record.handle, label: 'https://example.com', lines: ['a•••@example.com'] }] })
    expect(JSON.stringify(h.asks)).not.toContain(h.fills[0].secret.password)
    expect(h.presence).toHaveBeenCalledTimes(1)
    await h.service.fill(h.context, record.handle)
    expect(h.presence).toHaveBeenCalledTimes(1)
    h.tick(UNLOCK_WINDOW_MS)
    await h.service.fill(h.context, record.handle)
    expect(h.presence).toHaveBeenCalledTimes(2)
    expect(h.store.record(record.handle)?.usedAt).toBeDefined()
  })

  it('proves presence on every fill for a high-risk site', async () => {
    const h = harness({ origin: 'https://www.paypal.com' })
    const record = await saved(h, 'https://www.paypal.com')
    await h.service.fill(h.context, record.handle)
    await h.service.fill(h.context, record.handle)
    expect(h.presence).toHaveBeenCalledTimes(2)
  })

  it('asks with the high-risk kind and proves presence on every fill of a high-risk sign-in', async () => {
    const h = harness()
    const record = await h.store.save('https://example.com', { username: 'alice@example.com', password: fakePassword() }, 'high')
    expect(await h.service.fill(h.context, record.handle)).toEqual({ status: 'filled', username: 'a•••@example.com' })
    expect(h.asks[0]).toMatchObject({ kind: 'plugin.web_credential_use_high', items: [{ id: record.handle, label: 'https://example.com', lines: ['a•••@example.com'] }] })
    await h.service.fill(h.context, record.handle)
    expect(h.presence).toHaveBeenCalledTimes(2)
    expect(h.asks.map(ask => ask.kind)).toEqual(['plugin.web_credential_use_high', 'plugin.web_credential_use_high'])
  })

  it('neither opens nor uses the unlock window for a high-risk sign-in', async () => {
    const h = harness()
    const normal = await saved(h)
    const high = await h.store.save('https://example.com', { username: 'bob', password: fakePassword() }, 'high')
    await h.service.fill(h.context, high.handle)
    expect(h.presence).toHaveBeenCalledTimes(1)
    // The high-risk proof opened no window: the normal sign-in still asks.
    await h.service.fill(h.context, normal.handle)
    expect(h.presence).toHaveBeenCalledTimes(2)
    expect(h.asks[1].kind).toBe('plugin.web_credential_use')
    // The window the normal fill opened does not cover the high-risk sign-in.
    await h.service.fill(h.context, high.handle)
    expect(h.presence).toHaveBeenCalledTimes(3)
    await h.service.fill(h.context, normal.handle)
    expect(h.presence).toHaveBeenCalledTimes(3)
  })

  it('drops an answer given while the sign-in was raised to high risk', async () => {
    const h = harness()
    const record = await saved(h)
    h.setAnswer(async () => {
      await h.store.setRisk(record.handle, 'high')
      return true
    })
    expect((await h.service.fill(h.context, record.handle)).status).toBe('declined')
    expect(h.asks[0].kind).toBe('plugin.web_credential_use')
    expect(h.presence).not.toHaveBeenCalled()
    expect(h.fills).toEqual([])
  })

  it('treats a sign-in as high risk when only its index was lowered', async () => {
    const h = harness()
    const record = await h.store.save('https://example.com', { username: 'a', password: fakePassword() }, 'high')
    const file = join(dir, 'w.json')
    writeFileSync(file, readFileSync(file, 'utf-8').replace('"risk":"high"', '"risk":"normal"').replace('"risk": "high"', '"risk": "normal"'))
    expect(h.store.record(record.handle)?.risk).toBe('normal')
    expect((await h.service.fill(h.context, record.handle)).status).toBe('declined')
    expect(h.fills).toEqual([])
    // The index is put right, so the next fill asks as high risk.
    expect(h.store.record(record.handle)?.risk).toBe('high')
    expect((await h.service.fill(h.context, record.handle)).status).toBe('filled')
    expect(h.asks.map(ask => ask.kind)).toEqual(['plugin.web_credential_use', 'plugin.web_credential_use_high'])
  })

  it('stops a high-risk fill when presence is not proved', async () => {
    const h = harness()
    const record = await h.store.save('https://example.com', { username: 'a', password: fakePassword() }, 'high')
    h.presence.mockResolvedValueOnce(false)
    expect((await h.service.fill(h.context, record.handle)).status).toBe('unverified')
    expect(h.fills).toEqual([])
  })

  it.each(['normal', 'high'] as const)('says a %s sign-in is in only once it is', async (risk) => {
    const h = harness()
    const record = await h.store.save('https://example.com', { username: 'a', password: fakePassword() }, risk)
    const told = vi.fn()
    const fill = async (): Promise<string> => {
      const { status } = await h.service.fill(h.context, record.handle)
      void h.asks.at(-1)!.done?.then(told)
      await settle()
      return status
    }
    h.presence.mockResolvedValueOnce(false)
    expect(await fill()).toBe('unverified')
    h.setFillOutcome('no-field')
    expect(await fill()).toBe('no-field')
    expect(told).not.toHaveBeenCalled()
    h.setFillOutcome('filled')
    expect(await fill()).toBe('filled')
    expect(told.mock.calls).toEqual([[true]])
  })

  it('says a sign-in is in although noting its use failed', async () => {
    const h = harness()
    const record = await saved(h)
    vi.spyOn(h.store, 'markUsed').mockImplementation(() => { throw new Error('disk full') })
    const told = vi.fn()
    expect((await h.service.fill(h.context, record.handle)).status).toBe('filled')
    void h.asks.at(-1)!.done?.then(told)
    await settle()
    expect(h.fills).toHaveLength(1)
    expect(told.mock.calls).toEqual([[true]])
  })

  it('says a sign-in broke off only when typing had begun', async () => {
    const h = harness()
    const record = await saved(h)
    const told = vi.fn()
    const fill = async (): Promise<void> => {
      await expect(h.service.fill(h.context, record.handle)).rejects.toThrow('broke')
      void h.asks.at(-1)!.done?.then(told)
      await settle()
    }
    h.setBreaks('before')
    await fill()
    expect(told).not.toHaveBeenCalled()
    h.setBreaks('typing')
    await fill()
    expect(told.mock.calls).toEqual([[false]])
  })

  it('fills nothing when the user declines, does not answer, or cannot prove presence', async () => {
    const h = harness()
    const record = await saved(h)
    h.setAnswer(async () => false)
    expect((await h.service.fill(h.context, record.handle)).status).toBe('declined')
    h.setAnswer(async () => null)
    expect((await h.service.fill(h.context, record.handle)).status).toBe('declined')
    h.setAnswer(async () => true)
    h.presence.mockResolvedValueOnce(false)
    expect((await h.service.fill(h.context, record.handle)).status).toBe('unverified')
    expect(h.fills).toEqual([])
  })

  it('never fills another site, an unknown handle or a page off https', async () => {
    const h = harness({ origin: 'https://evil.example' })
    const record = await saved(h)
    expect(await h.service.fill(h.context, record.handle)).toEqual({ status: 'origin-mismatch' })
    expect(await h.service.fill(h.context, '00000000-0000-4000-8000-000000000000')).toEqual({ status: 'not-found' })
    expect(h.asks).toEqual([])
    const plain = harness({ origin: null })
    const kept = await saved(plain)
    expect(await plain.service.fill(plain.context, kept.handle)).toEqual({ status: 'not-https' })
    expect(plain.asks).toEqual([])
  })
})

describe('list', () => {
  it('lists the handles and masked names saved for the page site only', async () => {
    const h = harness()
    const record = await h.store.save('https://example.com', { username: 'bob', password: fakePassword() })
    await h.store.save('https://other.example', { username: 'eve', password: fakePassword() })
    expect(h.service.list(h.context)).toEqual({ origin: 'https://example.com', items: [{ handle: record.handle, username: 'b•••b', savedAt: record.savedAt }] })
  })
})

describe('isHighRiskOrigin', () => {
  it('flags payment, bank and cloud console sites', () => {
    expect(isHighRiskOrigin('https://www.paypal.com')).toBe(true)
    expect(isHighRiskOrigin('https://console.aws.amazon.com')).toBe(true)
    expect(isHighRiskOrigin('https://online.bank-example.com')).toBe(true)
    expect(isHighRiskOrigin('https://example.com')).toBe(false)
    expect(isHighRiskOrigin('https://notpaypal.com')).toBe(false)
  })
})
