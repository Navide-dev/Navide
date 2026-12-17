// What the Formatted view's prompt card picked, per pane, under the turn it was
// picked in (NO_TURN before the first). Kept here, outside the view, so closing
// and reopening the view keeps it.
import { reactive } from 'vue'

export const NO_TURN = -1
const PICKS_MAX = 50
const picksByPane = reactive(new Map<string, Map<number, string[]>>())

export function picksFor(paneId: string, turnId: number): string[] {
  return picksByPane.get(paneId)?.get(turnId) ?? []
}

export function addPick(paneId: string, turnId: number, label: string): void {
  if (!picksByPane.has(paneId)) picksByPane.set(paneId, new Map())
  const picks = picksByPane.get(paneId) as Map<number, string[]>
  picks.set(turnId, [...(picks.get(turnId) ?? []), label])
  while (picks.size > PICKS_MAX) picks.delete(picks.keys().next().value as number)
}
