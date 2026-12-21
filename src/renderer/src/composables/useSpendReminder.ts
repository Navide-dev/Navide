import { onScopeDispose } from 'vue'
import type { useBackend } from './useBackend'

/** `cli_profiles.spend_reminder` (backend spend_reminder.py): an API key
 *  account's estimated spend this month passed the amount the user set. Told
 *  once per account per month; nothing is paused or switched. */
export interface SpendReminder {
  profileId: string
  agentKey: string
  name: string
  month: string
  estimatedUsd: number
  reminderUsd: number
}

/** "US$1,234.50": the same shape the chat line uses. */
export function usdText(amount: number): string {
  return `US$${amount.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}

export function useSpendReminder(
  backend: Pick<ReturnType<typeof useBackend>, 'on'>,
  announce: (reminder: SpendReminder) => void,
): void {
  const off = backend.on('cli_profiles.spend_reminder', (raw) => {
    const ev = (raw ?? {}) as Partial<SpendReminder>
    if (!ev.profileId || typeof ev.estimatedUsd !== 'number' || typeof ev.reminderUsd !== 'number') return
    announce({
      profileId: ev.profileId,
      agentKey: ev.agentKey ?? '',
      name: ev.name ?? '',
      month: ev.month ?? '',
      estimatedUsd: ev.estimatedUsd,
      reminderUsd: ev.reminderUsd,
    })
  })
  if (typeof off === 'function') onScopeDispose(off)
}
