import { afterEach, describe, expect, it, vi } from 'vitest'
import type { DeveloperPublicState } from '../../../../shared/marketplaceDeveloper'
import {
  cliNoticeAccount,
  expiringLogins,
  expiryNoticeAccount,
  installIdentityNotices,
  loginDaysLeft,
  marketplaceStatus,
  watchMarketplaceExpiry,
} from '../identityNotices'

const NOW = Date.parse('2026-11-29T00:00:00Z')
const DAY = 86_400_000

function state(over: Partial<DeveloperPublicState> & { reauthRequired?: boolean } = {}): DeveloperPublicState {
  return {
    registry: 'https://marketplace.example',
    signedIn: { account: true, publisher: false },
    namespace: null,
    tokenExpiresAt: { account: null, publisher: null },
    keyFingerprint: null,
    keyRegistered: false,
    keyConflictFingerprint: null,
    cloudMemberId: null,
    ...over,
  } as DeveloperPublicState
}

function fakeBackend() {
  const handlers = new Map<string, (p: unknown) => void>()
  const sent: { type: string; payload: Record<string, unknown> }[] = []
  return {
    handlers,
    sent,
    on: (type: string, cb: (p: unknown) => void) => {
      handlers.set(type, cb)
      return () => handlers.delete(type)
    },
    send: async (type: string, payload: Record<string, unknown>) => {
      sent.push({ type, payload })
      return { ok: true }
    },
  }
}

function fakeNotify() {
  const list: { id: number; message: string; action?: { label: string; run: () => void }; onClose?: () => void }[] = []
  let seq = 0
  return {
    list,
    toasts: { get value() { return list } },
    toast: vi.fn((message: string, opts: { action?: { label: string; run: () => void }; onClose?: () => void }) => {
      list.push({ id: ++seq, message, action: opts.action, onClose: opts.onClose })
    }),
    dismissToast: vi.fn((id: number) => {
      const i = list.findIndex((t) => t.id === id)
      if (i >= 0) list.splice(i, 1)
    }),
  }
}

afterEach(() => {
  vi.useRealTimers()
  expiringLogins.clear()
})

describe('marketplaceStatus', () => {
  it('is ok with no token or a far expiry', () => {
    expect(marketplaceStatus(state(), NOW)).toEqual({ status: 'ok' })
    const far = new Date(NOW + 20 * DAY).toISOString()
    expect(marketplaceStatus(state({ tokenExpiresAt: { account: far, publisher: null } }), NOW)).toEqual({ status: 'ok' })
  })

  it('warns within three days and says how many', () => {
    const soon = new Date(NOW + 2.5 * DAY).toISOString()
    expect(marketplaceStatus(state({ tokenExpiresAt: { account: soon, publisher: null } }), NOW)).toEqual({
      status: 'expiring',
      days: 3,
    })
  })

  it('is expired once the time has passed', () => {
    const past = new Date(NOW - DAY).toISOString()
    expect(marketplaceStatus(state({ tokenExpiresAt: { account: null, publisher: past } }), NOW)).toEqual({
      status: 'expired',
    })
  })

  it('needs sign-in again when the Registry refused the kept token (401)', () => {
    const far = new Date(NOW + 20 * DAY).toISOString()
    expect(
      marketplaceStatus(state({ reauthRequired: true, tokenExpiresAt: { account: far, publisher: null } }), NOW)
    ).toEqual({ status: 'needs-login' })
  })
})

describe('watchMarketplaceExpiry', () => {
  it('reports the status only, never anything token-like', async () => {
    const backend = fakeBackend()
    const soon = new Date(Date.now() + DAY).toISOString()
    const stop = watchMarketplaceExpiry(backend, async () => state({ tokenExpiresAt: { account: soon, publisher: null } }), 60_000, 0)
    await vi.waitFor(() => expect(backend.sent.length).toBe(1))
    stop()
    expect(backend.sent[0]).toEqual({
      type: 'identity.report',
      payload: { kind: 'marketplace', subject: 'https://marketplace.example', status: 'expiring', days: 1 },
    })
  })

  it('says nothing when the main process cannot answer', async () => {
    const backend = fakeBackend()
    const stop = watchMarketplaceExpiry(backend, async () => { throw new Error('gone') }, 60_000, 0)
    await new Promise((r) => setTimeout(r, 5))
    await Promise.resolve()
    await Promise.resolve()
    stop()
    expect(backend.sent).toEqual([])
  })
})

describe('installIdentityNotices', () => {
  const t = (key: string, params?: Record<string, unknown>) => `${key}${params?.name ? `:${params.name}` : ''}`

  it('shows a sticky toast with sign-in-again, and dismisses it when cleared', () => {
    const backend = fakeBackend()
    const notify = fakeNotify()
    const open = vi.fn()
    installIdentityNotices(backend, notify, t, open)

    backend.handlers.get('identity.notice')!({ key: 'bot:telegram:default', kind: 'bot', status: 'needs-login', label: 'Main' })
    expect(notify.toast).toHaveBeenCalledWith('identity.notice.bot-needs-login:Main', expect.objectContaining({ duration: 0, type: 'error' }))
    notify.list[0].action!.run()
    expect(open).toHaveBeenCalledWith('bot', expect.objectContaining({ key: 'bot:telegram:default' }))

    backend.handlers.get('identity.notice_cleared')!({ key: 'bot:telegram:default' })
    expect(notify.list).toEqual([])
  })

  it('shows a CLI login nearing its end as info, naming the days left', () => {
    const backend = fakeBackend()
    const notify = fakeNotify()
    const open = vi.fn()
    installIdentityNotices(backend, notify, t, open)
    backend.handlers.get('identity.notice')!({ key: 'cli:claude:p-1:expiry', kind: 'cli', status: 'expiring', label: 'Work', days: 7 })
    expect(notify.toast).toHaveBeenCalledWith('identity.notice.cli-expiring:Work', expect.objectContaining({ duration: 0, type: 'info' }))
    notify.list[0].action!.run()
    expect(open).toHaveBeenCalledWith('cli', expect.objectContaining({ key: 'cli:claude:p-1:expiry' }))
  })

  it('replaces the toast when the same thing lapses differently', () => {
    const backend = fakeBackend()
    const notify = fakeNotify()
    installIdentityNotices(backend, notify, t, vi.fn())
    backend.handlers.get('identity.notice')!({ key: 'marketplace:r', kind: 'marketplace', status: 'expiring', days: 2 })
    backend.handlers.get('identity.notice')!({ key: 'marketplace:r', kind: 'marketplace', status: 'expired' })
    expect(notify.list.map((x) => x.message)).toEqual(['identity.notice.marketplace-expired'])
  })

  const EXPIRING = { key: 'cli:claude:p-1:expiry', kind: 'cli', status: 'expiring', label: 'Work', days: 7, stage: '7' }

  it('tells the backend when the user closes a CLI login end, and only that kind', () => {
    const backend = fakeBackend()
    const notify = fakeNotify()
    installIdentityNotices(backend, notify, t, vi.fn())
    const notice = backend.handlers.get('identity.notice')!
    notice(EXPIRING)
    notice({ key: 'cli:claude:p-2', kind: 'cli', status: 'needs-login', label: 'Home' })
    notice({ key: 'marketplace:r', kind: 'marketplace', status: 'expiring', days: 2 })
    expect(notify.list.map((x) => !!x.onClose)).toEqual([true, false, false])
    notify.list[0].onClose!()
    expect(backend.sent).toEqual([{ type: 'identity.dismiss', payload: { key: EXPIRING.key, stage: '7' } }])
  })

  it('closes the card in both windows and keeps the days-left mark', () => {
    const windows = [0, 1].map(() => {
      const backend = fakeBackend()
      const notify = fakeNotify()
      installIdentityNotices(backend, notify, t, vi.fn())
      backend.handlers.get('identity.notice')!(EXPIRING)
      return { backend, notify }
    })
    expect(windows.map((w) => w.notify.list.length)).toEqual([1, 1])
    for (const w of windows) w.backend.handlers.get('identity.notice_dismissed')!({ key: EXPIRING.key })
    expect(windows.map((w) => w.notify.list.length)).toEqual([0, 0])
    expect(loginDaysLeft('claude', 'p-1')).toBe(7)
  })

  it('shows no card for one already closed, but marks the account; the next stage shows', () => {
    const backend = fakeBackend()
    const notify = fakeNotify()
    installIdentityNotices(backend, notify, t, vi.fn())
    backend.handlers.get('identity.notice')!({ ...EXPIRING, dismissed: true })
    expect(notify.list).toEqual([])
    expect(loginDaysLeft('claude', 'p-1')).toBe(7)
    backend.handlers.get('identity.notice')!({ ...EXPIRING, days: 2, stage: '2' })
    expect(notify.list).toHaveLength(1)
  })

  it('stops listening when stopped', () => {
    const backend = fakeBackend()
    const stop = installIdentityNotices(backend, fakeNotify(), t, vi.fn())
    stop()
    expect(backend.handlers.size).toBe(0)
  })
})

describe('cliNoticeAccount', () => {
  it('names the managed CLI account a notice is about', () => {
    expect(cliNoticeAccount('cli:claude:p-1:expiry')).toEqual({ agentKey: 'claude', profileId: 'p-1' })
    expect(cliNoticeAccount('cli:claude:p-1')).toEqual({ agentKey: 'claude', profileId: 'p-1' })
  })

  it('names nothing for the Default account or another kind', () => {
    expect(cliNoticeAccount('cli:claude:__default__:expiry')).toBeNull()
    expect(cliNoticeAccount('bot:telegram:default')).toBeNull()
    expect(cliNoticeAccount('cli:claude')).toBeNull()
  })
})

describe('sign-ins nearing their end', () => {
  const t = (key: string) => key

  it('keeps each open login-end notice by account until it clears', () => {
    const backend = fakeBackend()
    installIdentityNotices(backend, fakeNotify(), t, vi.fn())
    const notice = backend.handlers.get('identity.notice')!
    notice({ key: 'cli:claude:p-1:expiry', kind: 'cli', status: 'expiring', label: 'Work', days: 7, endsAt: NOW + 4.2 * DAY })
    notice({ key: 'cli:claude:__default__:expiry', kind: 'cli', status: 'expiring', label: 'Default', days: 2 })
    notice({ key: 'cli:claude:p-2', kind: 'cli', status: 'needs-login', label: 'Home' })

    expect(loginDaysLeft('claude', 'p-1', NOW)).toBe(5)
    expect(loginDaysLeft('claude', '__default__', NOW)).toBe(2)
    expect(loginDaysLeft('claude', 'p-2', NOW)).toBeNull()

    backend.handlers.get('identity.notice_cleared')!({ key: 'cli:claude:p-1:expiry' })
    expect(loginDaysLeft('claude', 'p-1', NOW)).toBeNull()
    expect(loginDaysLeft('claude', '__default__', NOW)).toBe(2)
  })

  it('counts at least one day left until the notice clears', () => {
    expiringLogins.set('claude:p-1', { days: 2, endsAt: NOW - DAY })
    expect(loginDaysLeft('claude', 'p-1', NOW)).toBe(1)
  })

  it('names the account of a login-end notice only', () => {
    expect(expiryNoticeAccount('cli:claude:p-1:expiry')).toBe('claude:p-1')
    expect(expiryNoticeAccount('cli:claude:__default__:expiry')).toBe('claude:__default__')
    expect(expiryNoticeAccount('cli:claude:p-1')).toBeNull()
    expect(expiryNoticeAccount('marketplace:registry')).toBeNull()
  })
})
