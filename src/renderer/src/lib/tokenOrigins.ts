// What the workspace's tokens were spent answering: the ledger rows of
// `tokens.origin_report`, shaped for the Token panel's card.

/** One origin × pane × CLI of `tokens.origin_report`. */
export interface OriginRow {
  /** A turn_origin category; '' when the call could not be told apart. */
  origin: string
  pane: string
  vendor: string
  calls: number
  tokens: number
}

export interface OriginReport {
  ok: boolean
  error?: string
  rows: OriginRow[]
  pane_names: Record<string, string>
}

/** The categories the card names, with their colour; anything else is unclassified. */
export const ORIGIN_COLORS: Record<string, string> = {
  background: 'var(--accent-fg)',
  subagent: 'var(--done-fg)',
  typed: 'var(--success-fg)',
  pane: 'var(--attention-emphasis)',
  chat: 'var(--ansi-cyan)',
  schedule: 'var(--danger-fg)',
  group: 'var(--accent-muted)',
  other: 'var(--text-secondary)',
  unclassified: 'var(--text-disabled)',
}

export interface OriginPane {
  /** '' for panes with no known name. */
  name: string
  vendor: string
  tokens: number
  /** Share of the category's tokens, 0–100. */
  pct: number
}

export interface OriginPurpose {
  id: string
  color: string
  tokens: number
  calls: number
  /** Share of all tokens in the range, 0–100. */
  pct: number
  panes: OriginPane[]
}

/** The categories in use, largest first, "other" and then unclassified last. */
export function originPurposes(rows: readonly OriginRow[], names: Record<string, string>): OriginPurpose[] {
  const total = rows.reduce((sum, r) => sum + r.tokens, 0)
  const byId = new Map<string, OriginPurpose>()
  for (const r of rows) {
    const id = r.origin !== '' && Object.hasOwn(ORIGIN_COLORS, r.origin) ? r.origin : 'unclassified'
    const purpose = byId.get(id) ?? { id, color: ORIGIN_COLORS[id], tokens: 0, calls: 0, pct: 0, panes: [] }
    purpose.tokens += r.tokens
    purpose.calls += r.calls
    // A pane reopened under the same name is the same pane to the reader.
    const name = names[r.pane] ?? ''
    const pane = purpose.panes.find((p) => p.name === name && p.vendor === r.vendor)
    if (pane) pane.tokens += r.tokens
    else purpose.panes.push({ name, vendor: r.vendor, tokens: r.tokens, pct: 0 })
    byId.set(id, purpose)
  }
  for (const purpose of byId.values()) {
    purpose.pct = (purpose.tokens / total) * 100
    for (const pane of purpose.panes) pane.pct = (pane.tokens / purpose.tokens) * 100
    purpose.panes.sort((a, b) => b.tokens - a.tokens)
  }
  const last = (id: string): number => (id === 'unclassified' ? 2 : id === 'other' ? 1 : 0)
  return [...byId.values()].sort((a, b) => last(a.id) - last(b.id) || b.tokens - a.tokens)
}

export function fmtShare(pct: number): string {
  return pct > 0 && pct < 0.1 ? '<0.1%' : `${pct.toFixed(1)}%`
}
