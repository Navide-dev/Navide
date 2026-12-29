// Sign-in lapse notices in the window (plan 0-2-51_e543ff, D). The backend
// (identity_notice.py) decides when a lapse is new — once per lapse, cleared on
// recovery — and also tells the main bot's direct chat; this shows its
// `identity.notice` as a toast that stays until the lapse clears, with a way
// to sign in again. The window also reports the two lapses only it can see:
// the Marketplace developer token's expiry (read from the main process, never
// the token) and a pane's "Login expired".

import { reactive } from 'vue'
import type { DeveloperPublicState } from '../../../shared/marketplaceDeveloper'

export type IdentityKind = 'cloud' | 'marketplace' | 'cli' | 'bot'
export type IdentityStatus = 'ok' | 'needs-login' | 'expired' | 'expiring'

export interface IdentityNotice {
  key: string
  kind: IdentityKind
  status: Exclude<IdentityStatus, 'ok'>
  label?: string
  days?: number
  /** When a sign-in nearing its end stops working (ms): days left are counted from it. */
  endsAt?: number
  /** Which reminder of a login's end this is; sent back when its card is closed. */
  stage?: string
  /** The user already closed this one's card: keep the marks, show no card. */
  dismissed?: boolean
}

interface Backend {
  on: (type: string, handler: (payload: unknown) => void) => (() => void) | void
  send: (type: string, payload: Record<string, unknown>) => Promise<unknown>
}

interface Toasts {
  toasts: { readonly value: readonly { id: number }[] }
  toast: (
    message: string,
    opts: { type?: 'success' | 'error' | 'info'; duration?: number; action?: { label: string; run: () => void }; onClose?: () => void }
  ) => void
  dismissToast: (id: number) => void
}

/** Days before the Marketplace developer token runs out that the user is told. */
export const MARKETPLACE_WARN_DAYS = 3
export const MARKETPLACE_CHECK_MS = 10 * 60_000
const DAY_MS = 86_400_000

/** The Marketplace developer token as a notice status (and days left when expiring). */
export function marketplaceStatus(
  state: DeveloperPublicState,
  now: number = Date.now()
): { status: IdentityStatus; days?: number } {
  // reauthRequired (0.2.51, branch A): the Registry refused a kept token (401).
  if ((state as { reauthRequired?: boolean }).reauthRequired) return { status: 'needs-login' }
  const raw = state.tokenExpiresAt.account ?? state.tokenExpiresAt.publisher
  const at = raw ? Date.parse(raw) : NaN
  // Never signed in (or no expiry): nothing lapsed.
  if (!Number.isFinite(at)) return { status: 'ok' }
  if (at <= now) return { status: 'expired' }
  const days = Math.ceil((at - now) / DAY_MS)
  return days <= MARKETPLACE_WARN_DAYS ? { status: 'expiring', days } : { status: 'ok' }
}

export function reportIdentity(
  backend: Backend,
  kind: 'marketplace' | 'cli',
  subject: string,
  status: IdentityStatus,
  extra: { label?: string; days?: number } = {}
): void {
  void backend.send('identity.report', { kind, subject, status, ...extra }).catch(() => undefined)
}

/** Read the developer state now and every MARKETPLACE_CHECK_MS; returns a stop. */
export function watchMarketplaceExpiry(
  backend: Backend,
  readState: () => Promise<DeveloperPublicState>,
  intervalMs: number = MARKETPLACE_CHECK_MS,
  // The backend takes reports once this window is a ready main window.
  firstDelayMs: number = 30_000
): () => void {
  const check = async (): Promise<void> => {
    try {
      const state = await readState()
      const { status, days } = marketplaceStatus(state)
      reportIdentity(backend, 'marketplace', state.registry || 'registry', status, days != null ? { days } : {})
    } catch {
      // The main process could not answer: say nothing, look again next time.
    }
  }
  const first = setTimeout(() => void check(), firstDelayMs)
  const timer = setInterval(() => void check(), intervalMs)
  return () => {
    clearTimeout(first)
    clearInterval(timer)
  }
}

/** The CLI account a `cli` notice names (`cli:<agent>:<profile id>[:<part>]`),
 *  or null for anything else and for the built-in Default account. */
export function cliNoticeAccount(key: string): { agentKey: string; profileId: string } | null {
  const [kind, agentKey, profileId] = key.split(':')
  if (kind !== 'cli' || !agentKey || !profileId || profileId === '__default__') return null
  return { agentKey, profileId }
}

/** Sign-ins nearing their end, by `<agent>:<profile id>` (the built-in
 *  Default is `__default__`): what Settings → Accounts and the usage badge
 *  show until the notice clears, its card closed or not. */
export const expiringLogins = reactive(new Map<string, { days?: number; endsAt?: number }>())

/** The account a login-end notice names (`cli:<agent>:<profile id>:expiry`). */
export function expiryNoticeAccount(key: string): string | null {
  const [kind, agentKey, profileId, part] = key.split(':')
  if (kind !== 'cli' || !agentKey || !profileId || part !== 'expiry') return null
  return `${agentKey}:${profileId}`
}

/** Whole days left before an account's sign-in ends, or null when it is not ending soon. */
export function loginDaysLeft(agentKey: string, profileId: string, now: number = Date.now()): number | null {
  const entry = expiringLogins.get(`${agentKey}:${profileId}`)
  if (!entry) return null
  if (typeof entry.endsAt === 'number' && Number.isFinite(entry.endsAt)) {
    return Math.max(1, Math.ceil((entry.endsAt - now) / DAY_MS))
  }
  return typeof entry.days === 'number' ? Math.max(1, entry.days) : null
}

/** Show each `identity.notice` until its `identity.notice_cleared`; returns a stop. */
export function installIdentityNotices(
  backend: Backend,
  notify: Toasts,
  t: (key: string, params?: Record<string, unknown>) => string,
  open: (kind: IdentityKind, notice: IdentityNotice) => void
): () => void {
  const shown = new Map<string, number>()
  const dismiss = (key: string): void => {
    const id = shown.get(key)
    if (id != null) notify.dismissToast(id)
    shown.delete(key)
  }
  const offNotice = backend.on('identity.notice', (raw) => {
    const ev = raw as Partial<IdentityNotice>
    if (!ev?.key || !ev.kind || !ev.status) return
    const account = expiryNoticeAccount(ev.key)
    if (account && ev.status === 'expiring') expiringLogins.set(account, { days: ev.days, endsAt: ev.endsAt })
    dismiss(ev.key)
    if (ev.dismissed) return
    notify.toast(
      t(`identity.notice.${ev.kind}-${ev.status}`, { name: ev.label ?? '', days: ev.days ?? '' }),
      {
        type: ev.status === 'expiring' ? 'info' : 'error',
        duration: 0,
        action: { label: t('identity.notice.sign-in-again'), run: () => open(ev.kind as IdentityKind, ev as IdentityNotice) },
        // Closing a CLI login's reminder closes it in every window, until its next stage.
        ...(ev.kind === 'cli' && ev.status === 'expiring'
          ? { onClose: () => void backend.send('identity.dismiss', { key: ev.key, stage: ev.stage }).catch(() => undefined) }
          : {}),
      }
    )
    const last = notify.toasts.value[notify.toasts.value.length - 1]
    if (last) shown.set(ev.key, last.id)
  })
  const offCleared = backend.on('identity.notice_cleared', (raw) => {
    const key = (raw as { key?: string })?.key
    if (!key) return
    const account = expiryNoticeAccount(key)
    if (account) expiringLogins.delete(account)
    dismiss(key)
  })
  const offDismissed = backend.on('identity.notice_dismissed', (raw) => {
    const key = (raw as { key?: string })?.key
    if (key) dismiss(key)
  })
  return () => {
    offNotice?.()
    offCleared?.()
    offDismissed?.()
  }
}
