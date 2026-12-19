import { describe, expect, it, vi } from 'vitest'
import { showSignInTrashNotice } from '../signInTrashNotice'

type Backend = Parameters<typeof showSignInTrashNotice>[0]

function backend(reply: { ok: boolean; payload?: { show?: boolean } | null } | Error) {
  const send = vi.fn(async () => {
    if (reply instanceof Error) throw reply
    return reply
  })
  return { send, backend: { send } as unknown as Backend }
}

const t = (key: string) => `t:${key}`

describe('showSignInTrashNotice', () => {
  it('shows a sticky info toast when old copies went to the Trash', async () => {
    const b = backend({ ok: true, payload: { show: true } })
    const toast = vi.fn()
    expect(await showSignInTrashNotice(b.backend, toast, t)).toBe(true)
    expect(b.send).toHaveBeenCalledWith('cli_profiles.sign_in_trash_notice', {})
    expect(toast).toHaveBeenCalledWith('t:settings.accounts.cli.sign-ins-trashed', { type: 'info', duration: 0 })
  })

  it.each([
    ['nothing trashed', { ok: true, payload: { show: false } }],
    ['an error reply', { ok: false, payload: null }],
    ['a failed request', new Error('closed')],
  ] as const)('shows nothing on %s', async (_label, reply) => {
    const toast = vi.fn()
    expect(await showSignInTrashNotice(backend(reply).backend, toast, t)).toBe(false)
    expect(toast).not.toHaveBeenCalled()
  })
})
