// CLI switches whose handoff has not gone into the new CLI yet, by the pane now
// on it. Each remembers the CLI and conversation the pane came from, so that the
// pane can go back there, and the handoff itself, so that a restart of Navide or
// a rebuild of the pane goes on where it was. Kept on this computer only
// (localStorage), and only until the handoff is in.

export interface OpenCliSwitch {
  /** The CLI the pane came from, and its conversation there ('' when it had none). */
  agentKey: string
  sessionId: string
  sessionHomeId?: string
  /** An account's id, never a credential. */
  profileId?: string
  model?: string
  effort?: string
  sessionDriftNotice?: boolean
  /** The pane was an ACP pane, with this ACP session ('' before it had one):
   *  it goes back as one. Absent for a terminal pane. */
  acpSession?: string
  /** The text for the new CLI. */
  handoff: string
  /** Role injection types it, after the role prompt: not again after a restart. */
  withRole?: boolean
  /** The role prompt went into the new CLI's conversation. */
  roleIn?: true
  /** The user sent the new CLI something while the pane was to go back by itself. */
  userSent?: true
  /** When the switch started. */
  at: number
  /** The id the pane had before a restore or rebuild put it back. */
  movedFrom?: string
  /** Only in what a restart finds: the handoff was being typed, so it may be in. Its text is left out. */
  typing?: true
}

const KEY = 'agentTeam.openCliSwitch:'
/** After a restart the handoff still goes in for this long, as a queued message does. */
export const OPEN_CLI_SWITCH_KEPT_MS = 6 * 3_600_000
/** A pane never opened again leaves its entry behind; dropped after this long. */
const FORGOTTEN_MS = 30 * 24 * 3_600_000

export function createOpenCliSwitches(storage: Storage, now: () => number = Date.now) {
  const open = new Map<string, OpenCliSwitch>()
  /** Panes on screen here whose handoff is being typed. */
  const typing = new Set<string>()

  function stored(paneId: string): OpenCliSwitch | undefined {
    try {
      const kept = JSON.parse(storage.getItem(KEY + paneId) ?? 'null') as OpenCliSwitch | null
      return kept && kept.agentKey && typeof kept.at === 'number' ? kept : undefined
    } catch {
      return undefined
    }
  }

  function prune(): void {
    for (const key of Object.keys(storage)) {
      if (key.startsWith(KEY) && now() - (stored(key.slice(KEY.length))?.at ?? 0) > FORGOTTEN_MS) storage.removeItem(key)
    }
  }

  function unstore(paneId: string): void {
    try { storage.removeItem(KEY + paneId) } catch { /* nothing kept there either */ }
  }

  function store(paneId: string, entry: OpenCliSwitch): void {
    try {
      prune()
      storage.setItem(KEY + paneId, JSON.stringify(entry))
    } catch { /* full or closed: it lasts as long as this window */ }
  }

  return {
    /** Whether the switch of this pane, on screen here, may still go back. */
    has: (paneId: string): boolean => open.has(paneId),
    get: (paneId: string): OpenCliSwitch | undefined => open.get(paneId),
    set(paneId: string, entry: OpenCliSwitch): void {
      open.set(paneId, entry)
      store(paneId, entry)
    },
    /** The switch of this pane that a restart left unfinished, when it may still go on. */
    leftOpen(paneId: string): OpenCliSwitch | undefined {
      const entry = stored(paneId)
      return entry && now() - entry.at < OPEN_CLI_SWITCH_KEPT_MS ? entry : undefined
    },
    /** The handoff is about to be typed, or (false) did not go in. A restart in
     *  between must not type it again, nor a pane that comes back in this window
     *  with its conversation (take). One started afresh has lost what was typed,
     *  and gets it again.
     *  When the mark cannot be written nothing is kept, so nothing is typed again. */
    setTyping(paneId: string, on: boolean): void {
      const entry = open.get(paneId)
      if (!entry) return
      if (!on) {
        typing.delete(paneId)
        return store(paneId, entry)
      }
      typing.add(paneId)
      unstore(paneId)
      store(paneId, { ...entry, handoff: '', typing: true })
    },
    /** Settled one way or the other. */
    delete(paneId: string): void {
      open.delete(paneId)
      typing.delete(paneId)
      unstore(paneId)
    },
    /** The pane is being closed. One that is only put away (its workspace closes)
     *  keeps the entry for when it is opened again. */
    close(paneId: string, forGood: boolean): void {
      open.delete(paneId)
      typing.delete(paneId)
      if (forGood) unstore(paneId)
    },
    /** The entry of a pane that comes back under a new id; its old id has none any more.
     *  `keptConversation`: it is back on the conversation it had, so a handoff
     *  that was being typed may be in it, as after a restart. */
    take(paneId: string, keptConversation = false): OpenCliSwitch | undefined {
      const here = open.get(paneId)
      const entry = here && keptConversation && typing.has(paneId) ? { ...here, handoff: '', typing: true as const } : here ?? stored(paneId)
      if (entry) this.delete(paneId)
      return entry
    },
  }
}
