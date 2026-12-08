/** How cli_open_agent(category=...) picked the CLI a pane runs on. The backend
 *  adds it to agent_spawn.request; the window keeps it on the pane for this
 *  session only (it is not saved with the pane record). */
import { AGENT_SPECS } from '@navide/plugin-shell'

export interface TaskRoutingSkip {
  rank: number
  agent: string
  model: string
  effort: string
  account: string
  /** no-cli, no-quota, unknown-account, account-of-another-cli,
   *  agents-not-allowed, signed-out, login-pending; anything else is shown as
   *  a generic "could not be used". */
  reason: string
}

export interface TaskRouting {
  category: string
  layer: 'global' | 'project' | 'command'
  /** 1-based position of the pick that was used. */
  rank: number
  /** Earlier picks that could not be used, in list order. */
  skipped: TaskRoutingSkip[]
  overridden: string[]
  /** The CLI key the pane runs. */
  agent: string
}

type Translate = (key: string, params?: Record<string, unknown>) => string

const KNOWN_REASONS = new Set([
  'no-cli', 'no-quota', 'unknown-account', 'account-of-another-cli',
  'agents-not-allowed', 'signed-out', 'login-pending',
])

/** A CLI key's display name, the key itself when no CLI has it. */
export function cliDisplayName(agentKey: string): string {
  return AGENT_SPECS.find((s) => s.agentKey === agentKey)?.label ?? agentKey
}

export function routingSkipReason(reason: string, t: Translate): string {
  return t(`pane.routing.reason.${KNOWN_REASONS.has(reason) ? reason : 'other'}`)
}

/** The badge's text: the category and the CLI it opened on. */
export function routingChipText(routing: TaskRouting): string {
  return `${routing.category} → ${cliDisplayName(routing.agent)}`
}

/** The badge's hover lines: where the choice came from, which pick it is, and
 *  why each earlier pick was passed over. */
export function routingTooltipLines(routing: TaskRouting, t: Translate): string[] {
  const lines: string[] = []
  if (routing.layer === 'global' || routing.layer === 'project' || routing.layer === 'command') {
    lines.push(t(`pane.routing.source-${routing.layer}`))
  }
  if (routing.rank > 0) lines.push(t('pane.routing.pick', { rank: routing.rank }))
  for (const skip of routing.skipped ?? []) {
    lines.push(`${cliDisplayName(skip.agent)} — ${routingSkipReason(skip.reason, t)}`)
  }
  return lines
}

/** The window toast for a pane that opened on a backup pick; null when the
 *  first pick was used. */
export function routingBackupToast(
  routing: TaskRouting | undefined,
  paneName: string,
  t: Translate,
  locale?: string,
): string | null {
  if (!routing?.skipped?.length) return null
  const names = [...new Set(routing.skipped.map((s) => cliDisplayName(s.agent)))]
  let skipped: string
  try {
    skipped = new Intl.ListFormat(locale || undefined, { type: 'conjunction' }).format(names)
  } catch {
    skipped = names.join(', ')
  }
  return t('pane.routing.backup-toast', {
    pane: paneName,
    category: routing.category,
    cli: cliDisplayName(routing.agent),
    skipped,
  })
}
