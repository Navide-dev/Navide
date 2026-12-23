import type { StageSlot } from '../data/stages'

/** What a pipeline step's pane opens on. */
export interface SlotSpawnPick {
  agentKey: string
  model?: string
  effort?: string
  /** An account pin; absent = the CLI's live account. */
  profileId?: string
}

export type SlotPickResult =
  | { ok: true; pick: SlotSpawnPick; note: string }
  | { ok: false; reason: string }

interface RoutingAnswer {
  ok: boolean
  matched?: boolean
  layer?: string | null
  rank?: number | null
  pick?: { agent: string; model: string; effort: string; account: string }
  skipped?: { rank: number; agent: string; reason: string }[]
  error?: string
}

type Send = (type: string, payload: Record<string, unknown>) => Promise<unknown>

const LIVE_ACCOUNT = new Set(['', 'active', 'inherit'])

function own(slot: StageSlot): SlotSpawnPick {
  return {
    agentKey: slot.agentKey,
    ...(slot.model ? { model: slot.model } : {}),
    ...(slot.effort ? { effort: slot.effort } : {}),
  }
}

/** The CLI, model and account a step's pane opens on. A step with a
 *  category asks the task routing table (the step's own model and effort
 *  override the table's); one without, or whose category is in no table,
 *  opens on its own CLI as before. When every pick in the category's row is
 *  unusable the answer is a refusal: nothing outside the table is used. */
export async function resolveSlotPick(slot: StageSlot, workspacePath: string, send: Send): Promise<SlotPickResult> {
  if (!slot.category) return { ok: true, pick: own(slot), note: '' }
  const answer = (await send('task_routing.resolve', {
    workspace_path: workspacePath,
    category: slot.category,
    model: slot.model ?? '',
    effort: slot.effort ?? '',
  })) as RoutingAnswer | null
  if (!answer) return { ok: true, pick: own(slot), note: `category ${slot.category}: lookup failed, using the step's own CLI` }
  if (!answer.ok) return { ok: false, reason: answer.error || `no usable pick for ${slot.category}` }
  if (!answer.matched || !answer.pick?.agent) {
    return { ok: true, pick: own(slot), note: `category ${slot.category}: not in the table` }
  }
  const p = answer.pick
  const skipped = (answer.skipped ?? []).map((s) => `${s.agent} (${s.reason})`).join(', ')
  return {
    ok: true,
    pick: {
      agentKey: p.agent,
      ...(p.model ? { model: p.model } : {}),
      ...(p.effort ? { effort: p.effort } : {}),
      ...(LIVE_ACCOUNT.has(p.account) ? {} : { profileId: p.account }),
    },
    note: `category ${slot.category} → ${p.agent}${p.model ? ` ${p.model}` : ''} (${answer.layer}, #${answer.rank})`
      + (skipped ? `; skipped ${skipped}` : ''),
  }
}
