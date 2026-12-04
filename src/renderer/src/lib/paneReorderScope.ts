// Guards around drag-reorder of panes. A reorder splices the window-wide pane
// array, but each workspace stores its own order and the sidebar draws one
// section per run group, so a reorder only means something between panes of
// the same workspace and run group. And the order a workspace stores is keyed
// by pane id, so an order written while a resume swaps a pane's id can name an
// id the backend record does not hold at that moment.

/** Same trailing-slash trim as workspaceGroups.ts: a workspace can be listed
 *  as `/x/` while its panes record `/x`, and the two must compare equal. */
const norm = (p: string): string => p.replace(/\/+$/, '')

/** The only fields of a pane this file reads. */
export interface ReorderScopePane {
  id: string
  workspacePath: string
  runGroupId?: string
}

const scopeOf = (p: ReorderScopePane): string => `${norm(p.workspacePath ?? '')}\n${p.runGroupId ?? ''}`

/**
 * Whether the dragged batch may be reordered onto `toId`: every pane of the
 * batch this window holds must share the target's workspace and run group.
 * Ids this window does not hold are ignored (a drag from another window);
 * a batch with none it holds, or an unknown target, is refused.
 */
export function reorderScopeAllows(
  batchIds: readonly string[],
  toId: string,
  panes: readonly ReorderScopePane[],
): boolean {
  const byId = new Map(panes.map((p) => [p.id, p]))
  const target = byId.get(toId)
  if (!target) return false
  const known = batchIds.map((id) => byId.get(id)).filter((p): p is ReorderScopePane => !!p)
  if (!known.length) return false
  const scope = scopeOf(target)
  return known.every((p) => scopeOf(p) === scope)
}

export interface OrderSwapTracker {
  /** A pane of `workspacePath` is about to take a new id (`oldId` retires). */
  begin(oldId: string, workspacePath: string): void
  /** An order for `workspacePath` was just written. */
  noteOrderWrite(workspacePath: string): void
  /** The swap finished and the record holds the new id. Returns the workspace
   *  whose order must be written again, or null when nothing was written
   *  during the swap. */
  end(oldId: string): string | null
  /** The swap did not happen; forget it. */
  cancel(oldId: string): void
}

/** Tracks pane-id swaps in flight so an order written during one is written
 *  again once the record holds the new id. */
export function createOrderSwapTracker(): OrderSwapTracker {
  const swaps = new Map<string, { workspacePath: string; dirty: boolean }>()
  return {
    begin(oldId, workspacePath) {
      swaps.set(oldId, { workspacePath, dirty: false })
    },
    noteOrderWrite(workspacePath) {
      const ws = norm(workspacePath)
      for (const swap of swaps.values()) if (norm(swap.workspacePath) === ws) swap.dirty = true
    },
    end(oldId) {
      const swap = swaps.get(oldId)
      swaps.delete(oldId)
      return swap?.dirty ? swap.workspacePath : null
    },
    cancel(oldId) {
      swaps.delete(oldId)
    },
  }
}
