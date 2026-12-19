import { ref } from 'vue'

// Panes the user hearted. The favorites tab shows the hearted panes of the
// workspace on screen; a pane stays in its run group, so this is only another
// way of looking at it. Persisted per pane by App.vue (PaneRecord.is_favorite,
// which lives in the workspace's own project store); this set is the runtime
// mirror every heart — pane header, sidebar row, pane card — reads, so the
// three always agree.
const favoritePanes = ref(new Set<string>())

/** The synthetic stage tab that shows the favorites, like 'manual' for the
 *  panes in no run group. */
export const FAVORITES_TAB = 'favorites'

export function isPaneFavorite(paneId: string): boolean {
  return favoritePanes.value.has(paneId)
}

export function setPaneFavorite(paneId: string, favorite: boolean): void {
  if (favoritePanes.value.has(paneId) === favorite) return
  const next = new Set(favoritePanes.value)
  if (favorite) next.add(paneId)
  else next.delete(paneId)
  favoritePanes.value = next
}
