import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  AGENT_CONFIRM_KEEP_MS,
  AGENT_CONFIRM_KIND,
  AGENT_CONFIRM_TTL_MS,
  AgentConfirmError,
  AgentConfirmations,
  validateAgentConfirmOperation,
  type AgentConfirmCaller,
} from './agentConfirm'
import type { HostConsentAnswer, HostConsentRequest } from './hostConsentCard'

const CALLER: AgentConfirmCaller = { pluginId: 'acme.tool', name: 'Acme Tool', paneId: 'p-1', workspace: '/ws' }

/** An ask whose answers the test gives, one per request, in order. */
function card() {
  const asked: { request: HostConsentRequest; signal: AbortSignal; answer: (a: HostConsentAnswer) => void }[] = []
  const ask = vi.fn((request: HostConsentRequest, signal: AbortSignal) =>
    new Promise<HostConsentAnswer>((resolve) => { asked.push({ request, signal, answer: resolve }) }))
  return { ask, asked }
}

async function settle(): Promise<void> {
  for (let i = 0; i < 5; i += 1) await Promise.resolve()
}

afterEach(() => { vi.useRealTimers() })

describe('validateAgentConfirmOperation', () => {
  it('takes a one-line summary and optional one-line details for request, nothing else', () => {
    expect(validateAgentConfirmOperation('request', { summary: 'Click Save' })).toBe(true)
    expect(validateAgentConfirmOperation('request', { summary: 'Click Save', lines: ['In: Editor'] })).toBe(true)
    expect(validateAgentConfirmOperation('request', { summary: '  ' })).toBe(false)
    expect(validateAgentConfirmOperation('request', { summary: 'a\nb' })).toBe(false)
    expect(validateAgentConfirmOperation('request', { summary: 'x'.repeat(301) })).toBe(false)
    expect(validateAgentConfirmOperation('request', { summary: 'x', lines: ['ok', 'two\nlines'] })).toBe(false)
    expect(validateAgentConfirmOperation('request', { summary: 'x', lines: Array.from({ length: 21 }, () => 'l') })).toBe(false)
    expect(validateAgentConfirmOperation('request', { summary: 'x', kind: 'plugin.install' })).toBe(false)
    expect(validateAgentConfirmOperation('request', ['x'])).toBe(false)
  })

  it('takes an optional declared risk and a one-line destination', () => {
    for (const risk of ['low', 'medium', 'high']) {
      expect(validateAgentConfirmOperation('request', { summary: 'x', risk })).toBe(true)
    }
    expect(validateAgentConfirmOperation('request', { summary: 'x', risk: 'high', destination: 'https://example.com/upload' })).toBe(true)
    expect(validateAgentConfirmOperation('request', { summary: 'x', destination: 'x'.repeat(300) })).toBe(true)
    expect(validateAgentConfirmOperation('request', { summary: 'x', risk: 'critical' })).toBe(false)
    expect(validateAgentConfirmOperation('request', { summary: 'x', risk: 'HIGH' })).toBe(false)
    expect(validateAgentConfirmOperation('request', { summary: 'x', risk: 2 })).toBe(false)
    expect(validateAgentConfirmOperation('request', { summary: 'x', risk: null })).toBe(false)
    expect(validateAgentConfirmOperation('request', { summary: 'x', destination: 'x'.repeat(301) })).toBe(false)
    expect(validateAgentConfirmOperation('request', { summary: 'x', destination: '  ' })).toBe(false)
    expect(validateAgentConfirmOperation('request', { summary: 'x', destination: 'a\nb' })).toBe(false)
    expect(validateAgentConfirmOperation('request', { summary: 'x', destination: 7 })).toBe(false)
  })

  it('takes only a confirmation id for status', () => {
    expect(validateAgentConfirmOperation('status', { confirmation_id: 'abc' })).toBe(true)
    expect(validateAgentConfirmOperation('status', { confirmation_id: '' })).toBe(false)
    expect(validateAgentConfirmOperation('status', { confirmation_id: 'x'.repeat(65) })).toBe(false)
    expect(validateAgentConfirmOperation('status', { confirmation_id: 'abc', extra: 1 })).toBe(false)
    expect(validateAgentConfirmOperation('decide', { confirmation_id: 'abc' })).toBe(false)
  })
})

describe('AgentConfirmations', () => {
  it('answers at once with an id and the expiry, and puts the card up for the plugin and pane', () => {
    const now = 1_000_000
    const { ask, asked } = card()
    const confirmations = new AgentConfirmations(ask, () => now)
    const out = confirmations.request(CALLER, { summary: 'Click Save', lines: ['In: Editor'] })
    expect(out.confirmation_id).toMatch(/\S/)
    expect(out.expires_at).toBe(now + AGENT_CONFIRM_TTL_MS)
    expect(ask).toHaveBeenCalledTimes(1)
    expect(asked[0].request).toEqual({
      kind: AGENT_CONFIRM_KIND,
      plugin: { id: 'acme.tool', name: 'Acme Tool' },
      workspace: '/ws',
      paneId: 'p-1',
      items: [{ id: '1', label: 'Click Save', lines: ['In: Editor'] }],
    })
    expect(AGENT_CONFIRM_KIND).toBe('plugin.action_confirm')
    expect(confirmations.status('acme.tool', out.confirmation_id)).toEqual({
      state: 'pending', expires_at: now + AGENT_CONFIRM_TTL_MS, decided_at: null,
    })
  })

  it('puts a declared risk and the trimmed destination on the card item, and neither when absent', () => {
    const { ask, asked } = card()
    const confirmations = new AgentConfirmations(ask, () => 1_000_000)
    confirmations.request(CALLER, { summary: 'Upload 3 files', risk: 'high', destination: '  https://example.com/upload ' })
    expect(asked[0].request.items).toEqual([{ id: '1', label: 'Upload 3 files', risk: 'high', destination: 'https://example.com/upload' }])
    confirmations.request(CALLER, { summary: 'Click Save' })
    expect(asked[1].request.items).toEqual([{ id: '1', label: 'Click Save' }])
  })

  it.each([
    [true, 'approved'],
    [false, 'rejected'],
    [null, 'expired'],
  ] as const)('reads the answer %s as %s', async (answer, state) => {
    let now = 1_000_000
    const { ask, asked } = card()
    const confirmations = new AgentConfirmations(ask, () => now)
    const { confirmation_id } = confirmations.request(CALLER, { summary: 'Click Save' })
    now += 5_000
    asked[0].answer(answer)
    await settle()
    expect(confirmations.status('acme.tool', confirmation_id)).toEqual({
      state, expires_at: 1_000_000 + AGENT_CONFIRM_TTL_MS, decided_at: now,
    })
  })

  it('reads an approval that comes after the time is up as expired', async () => {
    let now = 1_000_000
    const { ask, asked } = card()
    const confirmations = new AgentConfirmations(ask, () => now)
    const { confirmation_id } = confirmations.request(CALLER, { summary: 'Click Save' })
    now += AGENT_CONFIRM_TTL_MS + 1
    expect(confirmations.status('acme.tool', confirmation_id).state).toBe('expired')
    asked[0].answer(true)
    await settle()
    expect(confirmations.status('acme.tool', confirmation_id).state).toBe('expired')
  })

  it('withdraws the card when the time is up', () => {
    vi.useFakeTimers()
    const { ask, asked } = card()
    const confirmations = new AgentConfirmations(ask)
    confirmations.request(CALLER, { summary: 'Click Save' })
    vi.advanceTimersByTime(AGENT_CONFIRM_TTL_MS - 1)
    expect(asked[0].signal.aborted).toBe(false)
    vi.advanceTimersByTime(1)
    expect(asked[0].signal.aborted).toBe(true)
  })

  it("reads another plugin's confirmation, or an unknown one, as expired", () => {
    const { ask } = card()
    const confirmations = new AgentConfirmations(ask, () => 1_000_000)
    const { confirmation_id } = confirmations.request(CALLER, { summary: 'Click Save' })
    expect(confirmations.status('other.plugin', confirmation_id)).toEqual({ state: 'expired', expires_at: null, decided_at: null })
    expect(confirmations.status('acme.tool', 'no-such-id')).toEqual({ state: 'expired', expires_at: null, decided_at: null })
  })

  it('lets one plugin have 3 waiting at once, apart from other plugins', async () => {
    let now = 1_000_000
    const { ask, asked } = card()
    const confirmations = new AgentConfirmations(ask, () => now)
    for (let i = 0; i < 3; i += 1) confirmations.request(CALLER, { summary: `Batch ${i}` })
    let thrown: unknown
    try { confirmations.request(CALLER, { summary: 'Batch 4' }) } catch (error) { thrown = error }
    expect(thrown).toBeInstanceOf(AgentConfirmError)
    expect((thrown as AgentConfirmError).code).toBe('RESOURCE_LIMIT')
    expect(ask).toHaveBeenCalledTimes(3)
    expect(() => confirmations.request({ ...CALLER, pluginId: 'other.plugin' }, { summary: 'x' })).not.toThrow()
    // An answered one no longer counts.
    asked[0].answer(false)
    await settle()
    expect(() => confirmations.request(CALLER, { summary: 'Batch 4' })).not.toThrow()
    // Nor does one whose time is up.
    now += AGENT_CONFIRM_TTL_MS + 1
    expect(() => confirmations.request(CALLER, { summary: 'Batch 5' })).not.toThrow()
  })

  it('forgets a confirmation after the keep window', async () => {
    let now = 1_000_000
    const { ask, asked } = card()
    const confirmations = new AgentConfirmations(ask, () => now)
    const { confirmation_id } = confirmations.request(CALLER, { summary: 'Click Save' })
    asked[0].answer(true)
    await settle()
    now += AGENT_CONFIRM_KEEP_MS
    expect(confirmations.status('acme.tool', confirmation_id).state).toBe('approved')
    now += 1
    expect(confirmations.status('acme.tool', confirmation_id)).toEqual({ state: 'expired', expires_at: null, decided_at: null })
  })
})
