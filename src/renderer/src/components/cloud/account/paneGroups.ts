// How the account window files a device's CLI panes, and how it names a
// device. Pure functions over the network snapshot: the computers page draws
// the sections from them and the overview counts what is running with them,
// so the two can never disagree about which pane is in which state.
import type { NetworkDevice, NetworkPane } from './types'

/** The four the server defines; anything else is shown as the server spelled it. */
// 'not-opened' is not one of the server's four: the backend substitutes it
// into this device's own rows for a pane that was restored but never opened,
// because only this machine can know that. Anything else unknown still falls
// through to the raw value below.
/** The wire vocabulary is the sidebar's badge vocabulary, with two words that
 *  do not line up — so they are translated here rather than left to look right
 *  by accident:
 *
 *  - `not-opened` is this device's word for a cold-restore placeholder. The
 *    sidebar has always filed that under `waiting`, whose label already reads
 *    "not opened"; the wire needed a distinct token because `waiting` was taken.
 *  - `waiting` on the wire means the reporting machine only knows the delivery
 *    flag — a build too old to send a badge word, or a window that has not
 *    finished its first tick. `idle` is the nearest word that is actually true.
 *
 *  Everything else is passed through unchanged, which is the point: one pane
 *  must not be called two different things in two places. */
const WIRE_TO_BADGE: Record<string, string> = { 'not-opened': 'waiting', waiting: 'idle' }

/** The badge word for a wire state. The one place the mapping is applied, so a
 *  pane's label, its pill colour and the section it is filed under can never
 *  disagree — they used to: the pill keyed off the raw wire word while the text
 *  keyed off the mapped one, so a pane reading "idle" wore the loud
 *  attention-coloured pill meant for one that is holding a prompt open. */
export function badgeOf(value: string): string {
  return WIRE_TO_BADGE[value] ?? value
}

/** How a person would name the machine; the id is always there, the name is not. */
export function deviceLabel(device: NetworkDevice): string {
  if (device.deviceName) return device.deviceName
  return device.deviceId.length > 12 ? `${device.deviceId.slice(0, 12)}…` : device.deviceId
}

/**
 * The three sections a pane can be filed under, in the order they are drawn.
 *
 * The list used to be flat: seventy-four rows in which the two that were
 * running sat between sixty-three that had never been opened, and the only
 * thing separating them was a pill the eye had to read one row at a time. The
 * sections answer "is anything running" before the first row is read.
 */
export const GROUP_ORDER = ['running', 'idle', 'not-opened'] as const
export type PaneGroupKey = (typeof GROUP_ORDER)[number]

/** Which section a pane belongs to. `not-opened` is decided on the wire
 *  word, not the badge word: the badge word for it is `waiting`, which is also
 *  what an old machine sends for a perfectly live idle pane.
 *
 *  A pane nobody can reach is neither running nor idle: `disconnected` is how
 *  another machine reports its own restore placeholders (only this machine can
 *  say `not-opened`), and a machine that is gone keeps its last rows on the
 *  server. Filed under Idle they outnumbered the panes that were.
 *
 *  Reachability is the device's: `hostOnline` is a directory snapshot that
 *  presence changes do not refresh, while `online` follows them. A row that
 *  does not carry `online` falls back to the snapshot. */
export function paneGroupOf(pane: NetworkPane, device: NetworkDevice): PaneGroupKey {
  const reachable = device.isLocal || (device.online ?? pane.hostOnline)
  if (pane.status === 'not-opened' || pane.status === 'disconnected' || !reachable) {
    return 'not-opened'
  }
  return badgeOf(pane.status) === 'running' ? 'running' : 'idle'
}

/** One line in a section: either a pane, or the workspace rule above the first
 *  pane of a run. The rule is not a third level of folding — it is a caption on
 *  the boundary, so a pane is always two clicks from the top, never three. */
export interface PaneRow {
  key: string
  /** Non-empty on a workspace rule; `pane` is null on those rows. */
  divider: string
  pane: NetworkPane | null
}

export interface PaneGroup {
  key: PaneGroupKey
  count: number
  rows: PaneRow[]
}

/**
 * Split one device's panes into the three sections, with workspace rules.
 *
 * The backend already sorts by (workspace, title), so filing into buckets keeps
 * each section sorted by workspace and a run of equal workspaces is contiguous
 * — the rules only have to watch for the value changing.
 */
export function groupsFor(device: NetworkDevice): PaneGroup[] {
  const buckets: Record<PaneGroupKey, NetworkPane[]> = {
    running: [],
    idle: [],
    'not-opened': [],
  }
  for (const pane of device.panes) buckets[paneGroupOf(pane, device)].push(pane)

  const out: PaneGroup[] = []
  for (const key of GROUP_ORDER) {
    const panes = buckets[key]
    if (!panes.length) continue
    // A section that spans one workspace does not need to say so on every
    // boundary — there are none. Drawing the rule anyway is the same repetition
    // the workspace column was, one line further up.
    const spans = new Set(panes.map((pane) => pane.workspace)).size > 1
    const rows: PaneRow[] = []
    let seen: string | null = null
    for (const pane of panes) {
      if (spans && pane.workspace !== seen) {
        seen = pane.workspace
        // A rule with nothing to say is a blank line with a hairline through
        // it. The server can send an empty workspace, and the pane still sorts
        // and renders — it just gets no caption.
        if (seen) rows.push({ key: `ws:${key}:${seen}`, divider: seen, pane: null })
      }
      rows.push({ key: pane.sessionId || pane.paneId, divider: '', pane })
    }
    out.push({ key, count: panes.length, rows })
  }
  return out
}
