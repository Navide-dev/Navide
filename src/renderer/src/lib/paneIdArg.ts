// The ui.pane.* actions key on `paneId`. A caller that reads cli_list_targets
// sees the id under `pane_id` and tends to send that key, and telling it it
// sent "a pane name" then points at the wrong mistake. These messages name the
// key the action reads, and the key it got instead when there is one.

const PANE_ID_SOURCE = 'cli_list_targets reports it as pane_id, and ui_snapshot lists panes[].id'

/** A key that is a misspelling of paneId (pane_id, paneid, PaneIds, id, …). */
const MISNAMED_PANE_ID_KEY = /^(pane[_-]?ids?|id)$/i

/** The refusal for an action called without a usable `paneId`. `plural` adds
 *  the array form, for actions that take several ids. */
export function missingPaneIdMessage(action: string, args: unknown, plural = false): string {
  const keys = args && typeof args === 'object' ? Object.keys(args) : []
  const misnamed = keys.find((k) => k !== 'paneId' && MISNAMED_PANE_ID_KEY.test(k))
  const shape = plural ? '{"paneId": "<id>"} or {"paneId": ["<id>", ...]}' : '{"paneId": "<id>"}'
  if (misnamed) {
    return `${action} reads the pane id from "paneId", and got "${misnamed}" instead: pass ${shape} (${PANE_ID_SOURCE})`
  }
  return `${action} requires "paneId", a pane id, not a pane name: pass ${shape} (${PANE_ID_SOURCE})`
}

/** The coded refusal for an id no pane in this window has. */
export function unknownPaneIdError(action: string, paneId: string): Error {
  return Object.assign(
    new Error(`${action}: this window has no pane "${paneId}" — take a current id from cli_list_targets or ui_snapshot`),
    { code: 'unknown-pane-id', params: { paneId } },
  )
}
