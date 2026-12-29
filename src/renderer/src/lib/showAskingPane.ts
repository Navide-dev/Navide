/** What going to a pane takes of the window (App.vue hands its own). */
export interface ShowAskingPaneDeps {
  hasPane(paneId: string): boolean
  closePopover(): void
  isMinimized(paneId: string): boolean
  restore(paneId: string): void
  revealTab(paneId: string): void
  select(paneId: string): void
  revealGridPage(paneId: string): void
}

/** Goes to the pane that asked for a change, from its card in the bell: closes
 *  the popover, brings a minimized pane back, shows its tab and selects it. A
 *  pane this window does not have is left alone, popover and all. */
export function showAskingPane(paneId: string, deps: ShowAskingPaneDeps): void {
  if (!deps.hasPane(paneId)) return
  deps.closePopover()
  if (deps.isMinimized(paneId)) deps.restore(paneId)
  deps.revealTab(paneId)
  deps.select(paneId)
  deps.revealGridPage(paneId)
}
