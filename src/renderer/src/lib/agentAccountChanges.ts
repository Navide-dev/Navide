// Account switching changes an agent made on its own (agent_account_changes.py):
// an API key's switches and budget note, the quota switch policy and the
// account order. The backend records each and tells the main bot's chat too;
// this shows the same sentence as a toast. It only tells: nothing waits on it.

interface Backend {
  on: (type: string, handler: (payload: unknown) => void) => (() => void) | void
}

interface Toasts {
  toast: (message: string, opts: { type?: 'success' | 'error' | 'info' }) => void
}

export interface AgentAccountChange {
  notice: string
  pane?: string
  name?: string
  amount?: string
  cli?: string
  mode?: string
}

const NOTICES = new Set([
  'api_key_auto_switch_on',
  'api_key_auto_switch_off',
  'api_key_allow_agents_on',
  'api_key_allow_agents_off',
  'api_key_reminder_set',
  'api_key_reminder_clear',
  'failover_policy',
  'account_order_set',
  'account_order_clear'
])
const MODES = new Set(['off', 'notify', 'auto'])

/** The toast's sentence, or null for a notice this window has no words for. */
export function agentAccountChangeText(
  ev: AgentAccountChange,
  t: (key: string, params?: Record<string, unknown>) => string
): string | null {
  if (!ev || !NOTICES.has(ev.notice)) return null
  const who = ev.pane ? t('usage.agent-change-by-pane', { pane: ev.pane }) : t('usage.agent-change-by-outside')
  const mode = ev.mode && MODES.has(ev.mode) ? t(`usage.failover-mode-${ev.mode}`) : ''
  return t(`usage.agent-change-${ev.notice.replace(/_/g, '-')}`, {
    who,
    name: ev.name ?? '',
    amount: ev.amount ?? '',
    cli: ev.cli ?? '',
    mode
  })
}

export function installAgentAccountChanges(
  backend: Backend,
  notify: Toasts,
  t: (key: string, params?: Record<string, unknown>) => string
): () => void {
  const off = backend.on('accounts.agent_change', (raw) => {
    const text = agentAccountChangeText(raw as AgentAccountChange, t)
    if (text) notify.toast(text, { type: 'info' })
  })
  return () => {
    if (typeof off === 'function') off()
  }
}
