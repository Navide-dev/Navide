/** Panes that move this soon after the first one are told about with it. */
const TOGETHER_MS = 10_000

/** Tells which panes, by id, Navide moved to the conversation an account switch copied
 *  theirs to: one notice for those that move together. Each moves once its copy is
 *  known, which can be hours later; that one gets a notice of its own. */
export function createSwitchMovedNotice(show: (paneIds: string[]) => void) {
  const moved = new Set<string>()
  return {
    /** The same move is heard of more than once, and a pane may move twice. */
    moved(paneId: string): void {
      if (!moved.size) {
        setTimeout(() => {
          show([...moved])
          moved.clear()
        }, TOGETHER_MS)
      }
      moved.add(paneId)
    },
    /** A pane reopened under a new id. */
    rekey(oldId: string, newId: string): void {
      if (moved.delete(oldId)) moved.add(newId)
    },
  }
}
