import { afterEach, describe, expect, it, vi } from 'vitest'
import type { WsClient } from '../../shared/wsClient'
import { HOST_CONSENT_ASK, HOST_CONSENT_WITHDRAW, HostConsentCards, type HostConsentRequest } from './hostConsentCard'

const REQUEST: HostConsentRequest = {
  kind: 'plugin.workspace_write',
  plugin: { id: 'acme.tool', name: 'Acme Tool' },
  workspace: '/ws',
  items: [{ id: 'w', label: '/ws', lines: ['a', 'b'] }],
}

function clientAnswering(payload: unknown, ok = true): { client: WsClient; send: ReturnType<typeof vi.fn> } {
  const send = vi.fn(async () => ({ ok, payload }))
  return { client: { send } as unknown as WsClient, send }
}

afterEach(() => {
  vi.useRealTimers()
})

describe('HostConsentCards', () => {
  it('asks the backend on the Host session and resolves with the user\'s answer', async () => {
    const { client, send } = clientAnswering({ ok: true, request_id: 'r1' })
    const cards = new HostConsentCards(() => client)
    const answer = cards.ask(REQUEST)
    await vi.waitFor(() => expect(send).toHaveBeenCalled())
    expect(send.mock.calls[0][0]).toBe(HOST_CONSENT_ASK)
    expect(send.mock.calls[0][1]).toEqual({
      kind: 'plugin.workspace_write', plugin: { id: 'acme.tool', name: 'Acme Tool' }, workspace: '/ws',
      pane_id: '', items: [{ id: 'w', label: '/ws', lines: ['a', 'b'] }], client_ref: expect.any(String),
    })
    await Promise.resolve()
    cards.decided({ request_id: 'other', answer: 'allow' })
    cards.decided({ request_id: 'r1', answer: 'allow' })
    await expect(answer).resolves.toBe(true)
  })

  it.each([true, false])('tells the backend once the sign-in it asked about is filled in, or broke off (%s)', async (whole) => {
    const { client, send } = clientAnswering({ ok: true, request_id: 'r1' })
    let filled = (_whole: boolean): void => undefined
    const request = { ...REQUEST, done: new Promise<boolean>((resolve) => { filled = resolve }) }
    const cards = new HostConsentCards(() => client)
    const answer = cards.ask(request)
    await new Promise((r) => setTimeout(r, 0))
    cards.decided({ request_id: 'r1', answer: 'allow' })
    await expect(answer).resolves.toBe(true)
    expect(send).toHaveBeenCalledTimes(1)
    expect(send.mock.calls[0][1]).not.toHaveProperty('filled')
    send.mockResolvedValueOnce({ ok: true, payload: { filled: true } })
    filled(whole)
    await vi.waitFor(() => expect(send).toHaveBeenCalledTimes(2))
    expect(send.mock.calls[1]).toMatchObject([HOST_CONSENT_ASK, { kind: REQUEST.kind, filled: 'r1', broke_off: !whole, items: [{ id: 'w' }] }, 15_000])
  })

  it('passes on the plan document an item is about', async () => {
    const { client, send } = clientAnswering({ ok: false })
    await new HostConsentCards(() => client).ask({
      ...REQUEST, items: [{ id: 'w', label: 'plan', document: { workspacePath: '/ws', relPath: '.agent-team/plans/p.html' } }],
    })
    const sent = send.mock.calls[0][1] as { items: Array<{ document?: unknown }> }
    expect(sent.items[0].document).toEqual({ workspace_path: '/ws', rel_path: '.agent-team/plans/p.html' })
  })

  it('passes on a declared risk and destination, the destination spelled out like a line', async () => {
    const { client, send } = clientAnswering({ ok: false })
    await new HostConsentCards(() => client).ask({
      ...REQUEST, items: [{ id: '1', label: 'Upload', risk: 'high', destination: 'https://a.example\u202e/x' }],
    })
    const sent = send.mock.calls[0][1] as { items: Array<Record<string, unknown>> }
    expect(sent.items[0]).toMatchObject({ risk: 'high', destination: 'https://a.example\\u{202e}/x' })
  })

  it('spells out what package text hides, as the dialogs did', async () => {
    const { client, send } = clientAnswering({ ok: false })
    await new HostConsentCards(() => client).ask({
      ...REQUEST,
      plugin: { id: 'acme.tool', name: 'Acme\u202eTool' },
      items: [{ id: 'w', label: 'a\nb', lines: ['c\u200bd'] }],
    })
    const sent = send.mock.calls[0][1] as { plugin: { name: string }; items: Array<{ label: string; lines: string[] }> }
    expect(sent.plugin.name).toBe('Acme\\u{202e}Tool')
    expect(sent.items[0]).toMatchObject({ label: 'a\\u{a}b', lines: ['c\\u{200b}d'] })
  })

  it('a "no" from the user is false; a lapsed request is no answer (null)', async () => {
    const { client } = clientAnswering({ ok: true, request_id: 'r1' })
    const cards = new HostConsentCards(() => client)
    const denied = cards.ask(REQUEST)
    await new Promise((r) => setTimeout(r, 0))
    cards.decided({ request_id: 'r1', answer: 'deny' })
    await expect(denied).resolves.toBe(false)
    const lapsed = cards.ask(REQUEST)
    await new Promise((r) => setTimeout(r, 0))
    cards.decided({ request_id: 'r1', answer: 'none' })
    await expect(lapsed).resolves.toBe(null)
  })

  it('is no answer with no registered session, a refused request or a failed send', async () => {
    await expect(new HostConsentCards(() => null).ask(REQUEST)).resolves.toBe(null)
    await expect(new HostConsentCards(() => clientAnswering({ ok: false }).client).ask(REQUEST)).resolves.toBe(null)
    await expect(new HostConsentCards(() => clientAnswering(undefined, false).client).ask(REQUEST)).resolves.toBe(null)
    const failing = { send: vi.fn(async () => { throw new Error('closed') }) } as unknown as WsClient
    await expect(new HostConsentCards(() => failing).ask(REQUEST)).resolves.toBe(null)
  })

  it('stops waiting on its own: no answer in time is null', async () => {
    vi.useFakeTimers()
    const { client, send } = clientAnswering({ ok: true, request_id: 'r1' })
    const cards = new HostConsentCards(() => client, 1000)
    const answer = cards.ask(REQUEST)
    await vi.advanceTimersByTimeAsync(1000)
    await expect(answer).resolves.toBe(null)
    // Its card goes too: an Allow pressed later would be recorded as done
    // with nothing here left to do it.
    expect(send.mock.calls.at(-1)?.slice(0, 2)).toEqual([HOST_CONSENT_WITHDRAW, { request_id: 'r1' }])
    cards.decided({ request_id: 'r1', answer: 'allow' })
  })

  it('gives up on an ask with no reply and withdraws it by its own reference', async () => {
    const send = vi.fn(async (type: string, _payload?: unknown) => {
      if (type === HOST_CONSENT_ASK) throw new Error('timed out')
      return { ok: true, payload: { ok: true } }
    })
    const answer = new HostConsentCards(() => ({ send } as unknown as WsClient)).ask(REQUEST)
    await expect(answer).resolves.toBe(null)
    const ref = (send.mock.calls[0][1] as { client_ref?: unknown }).client_ref
    expect(typeof ref).toBe('string')
    expect((ref as string).length).toBeGreaterThanOrEqual(16)
    expect(send.mock.calls[1].slice(0, 2)).toEqual([HOST_CONSENT_WITHDRAW, { client_ref: ref }])
  })

  it('withdrawing is best effort: a closed session does not throw', async () => {
    vi.useFakeTimers()
    let calls = 0
    const client = { send: vi.fn(async () => {
      calls += 1
      if (calls > 1) throw new Error('closed')
      return { ok: true, payload: { ok: true, request_id: 'r1' } }
    }) } as unknown as WsClient
    const answer = new HostConsentCards(() => client, 1000).ask(REQUEST)
    await vi.advanceTimersByTimeAsync(1000)
    await expect(answer).resolves.toBe(null)
  })

  it('a dropped session leaves every waiting request with no answer', async () => {
    const { client } = clientAnswering({ ok: true, request_id: 'r1' })
    const cards = new HostConsentCards(() => client)
    const answer = cards.ask(REQUEST)
    await new Promise((r) => setTimeout(r, 0))
    cards.dropAll()
    await expect(answer).resolves.toBe(null)
  })
})
