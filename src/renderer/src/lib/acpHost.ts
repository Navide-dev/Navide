// ACP panes in the main window, kept out of App.vue's terminal-pane code.
//
// The rule (user, 2026-10-23): the existing modes stay exactly as they are and
// ACP is added beside them. So an ACP pane never enters App.vue's paneRefs: it
// has its own registry here, and every existing function that must reach it
// gets one added line, "if this is an ACP pane, hand it to the host", in front
// of its unchanged body (pinned by App.tuiUnchanged.test.ts). Code that looks a
// pane up in paneRefs simply finds no ref for an ACP pane and skips it, which
// is the safe default until a feature is hooked up here on purpose.

import { reactive, shallowReactive } from 'vue'
import type { DisplayStatus } from '@navide/terminal'
import type { AcpPort, AcpPromptResult } from '../composables/useAcpSession'
import type { MessageReason } from '../composables/useAgentMessaging'
import { acpMessagingHoldKey } from './acpPane'
import type { HeldStart } from '../platform/terminal/ports/terminalDock'
import { createLateStarts } from './heldPaneStarts'

/** What AcpPane exposes (its defineExpose, as a template ref unwraps it). */
export interface AcpPaneApi {
  /** `resumeFromPane`: ask the agent to reopen the session that pane had last
   *  (an ACP pane brought back after a restart gets a new pane id). */
  spawn(opts: { cwd: string; agentKey: string; outputLogFile?: string; resumeFromPane?: string; loadSessionId?: string; handedOver?: boolean; userInitiated?: boolean; openedByHand?: boolean }): Promise<void>
  startHeld?: HeldStart | null
  declineHeldStart?(): void
  kill(): Promise<void>
  interrupt(): Promise<boolean>
  /** The agent's own session id; '' before it has one. */
  acpSessionId?: string
  /** Send text as a prompt (acp.prompt); how it went. */
  prompt(text: string): Promise<AcpPromptResult>
  /** 'starting' | 'running' | 'exited' | 'error' — the process, like a terminal's status. */
  status: string
  /** The badge word (lib/acpPane.ts acpDisplayStatus). */
  displayStatus: DisplayStatus
  setStopped(stopped: boolean): void
}

/** The fields of a pane record the host reads (and outputLogFile, which it sets). */
export interface AcpHostPane {
  id: string
  agentKey: string
  workspacePath?: string
  isLogin?: boolean
  origin?: string
  stageId?: unknown
  outputLogFile?: string
}

export interface AcpHostDeps {
  port: AcpPort
  /** The pane record, or undefined once it is gone. */
  pane(id: string): AcpHostPane | undefined
  /** After a start: `ok` when the agent is up (App.vue sets the pane's prep state). */
  started(id: string, ok: boolean): void
  /** An explicit interrupt stops the pane's loop, as it does for a terminal pane. */
  stopLoop(id: string): void
  persistPaneStopped(id: string, stopped: boolean): void
  /** The running pipeline's run folder, if any (App.vue's pipeline.runDir). */
  runDir(): string | undefined
  /** The pane's Agent History entry, to record its output log on. */
  history(id: string): { outputLogFile?: string } | undefined
  /** As in lib/heldPaneStarts.ts. */
  startInTurn(ids: string[]): void
  inTurn(id: string): boolean
  /** Where the open ACP panes are listed between runs (default: localStorage). */
  store?: Pick<Storage, 'getItem' | 'setItem'>
}

/** An open ACP pane as listed for the next run: which pane, which CLI, which
 *  folder. No session id (the backend keeps that), no conversation. */
export interface SavedAcpPane { paneId: string; agentKey: string; workspacePath: string }

export const SAVED_ACP_PANES_KEY = 'navide.acpPanes'

function defaultStore(): Pick<Storage, 'getItem' | 'setItem'> | undefined {
  try {
    return globalThis.localStorage
  } catch {
    return undefined
  }
}

/**
 * The output log a pane writes, by the same rule as App.vue's spawnPane uses
 * for a terminal pane (kept identical, pinned by acpHost.test.ts): pipeline
 * panes in their run folder, manual panes under manual/<date>/, none for a
 * sign-in pane. The backend appends an ACP pane's transcript there.
 */
export function acpOutputLogFile(
  id: string,
  pane: { isLogin?: boolean },
  opts: { workspacePath?: string; origin?: string; stageId?: unknown; agentKey: string },
  runDir: string | undefined,
): string | undefined {
  const ymd = new Date().toISOString().slice(0, 10).replace(/-/g, '')
  return opts.workspacePath && !pane.isLogin
    ? opts.origin === 'pipeline'
      ? runDir
        ? `${opts.workspacePath}/.agent-team/${runDir}/stage-${opts.stageId}-${id.slice(0, 8)}.log`
        : `${opts.workspacePath}/.agent-team/stage-${opts.stageId}-${id.slice(0, 8)}.log`
      : `${opts.workspacePath}/.agent-team/manual/${ymd}/${opts.agentKey}-${id.slice(0, 8)}.log`
    : undefined
}

export type AcpDeliverResult = boolean | null | { failed: MessageReason } | { unconfirmed: true }

export function createAcpHost(deps: AcpHostDeps) {
  // Reactive: the template picks AcpPane or TerminalPane by owns().
  const ids = reactive(new Set<string>())
  // Shallow-reactive: a status read before the pane mounted updates once it has.
  const refs = shallowReactive(new Map<string, AcpPaneApi>())
  const store = deps.store ?? defaultStore()
  // Panes being brought back: queued by restore(), matched to the new pane id
  // by claim() (same CLI and folder), read by start().
  const restoring: SavedAcpPane[] = []
  const resumeFrom = new Map<string, string>()
  /** The session a pane asks its agent to reopen by its own id (a CLI switch that goes back). */
  const reopen = new Map<string, string>()
  const held = new Map<string, Parameters<typeof start>[1]>()
  /** Folders allowed a moment ago: the answer can arrive before the refused start does. */
  const justAllowed = new Map<string, number>()
  const late = createLateStarts()

  function readSaved(): SavedAcpPane[] {
    try {
      const parsed: unknown = JSON.parse(store?.getItem(SAVED_ACP_PANES_KEY) ?? '[]')
      return Array.isArray(parsed)
        ? parsed.filter((p): p is SavedAcpPane => !!p && typeof p.paneId === 'string'
          && typeof p.agentKey === 'string' && typeof p.workspacePath === 'string')
        : []
    } catch {
      return []
    }
  }

  function writeSaved(list: SavedAcpPane[]): void {
    try {
      store?.setItem(SAVED_ACP_PANES_KEY, JSON.stringify(list))
    } catch (err) {
      console.warn('[acp] open panes not saved', err)
    }
  }

  /** Saved panes of `workspacePath` that are not open now (none are while it restores). */
  function savedToRestore(workspacePath: string): SavedAcpPane[] {
    return readSaved().filter((p) => p.workspacePath === workspacePath && deps.pane(p.paneId) === undefined
      && !restoring.some((r) => r.paneId === p.paneId))
  }

  /** Whether `workspacePath` has ACP panes from an earlier run to bring back. */
  function hasSaved(workspacePath: string): boolean {
    return savedToRestore(workspacePath).length > 0
  }

  /**
   * Bring back the ACP panes `workspacePath` had open, each asking its agent to
   * reopen the session it had (the backend says whether it could). `spawn`
   * opens an ACP pane as the ＋ menu does. One at a time, in saved order.
   */
  async function restore(
    workspacePath: string,
    spawn: (p: { agentKey: string; workspacePath: string; restored: true }) => Promise<string | null>,
  ): Promise<void> {
    const due = savedToRestore(workspacePath)
    if (!due.length) return
    restoring.push(...due)
    for (const saved of due) {
      try {
        await spawn({ agentKey: saved.agentKey, workspacePath: saved.workspacePath, restored: true })
      } catch (err) {
        console.warn('[acp] pane not restored', saved.paneId, err)
      } finally {
        // claim() took it unless the pane never came; either way it is done.
        const at = restoring.indexOf(saved)
        if (at >= 0) restoring.splice(at, 1)
        // Replaced by the new pane's own entry once it starts; dropped if it did not.
        writeSaved(readSaved().filter((p) => p.paneId !== saved.paneId))
      }
    }
  }

  /** Whether `id` is a live ACP pane. False for every other pane, always. */
  function owns(id: string): boolean {
    return ids.has(id) && deps.pane(id) !== undefined
  }

  /** The ACP session of a pane, to reopen it once the pane is closed; '' when it has none. */
  function sessionOf(id: string): string {
    return refs.get(id)?.acpSessionId ?? ''
  }

  /** Mark a new pane as an ACP pane, when it asked to be one and may be: never
   *  a plain terminal or a sign-in pane, which are interactive by nature. */
  function claim(
    id: string,
    opts: { display?: string; agentKey: string; isLogin?: boolean; loginProfileId?: string; workspacePath?: string; acpSessionId?: string },
  ): boolean {
    if (opts.display !== 'acp' || opts.agentKey === 'terminal' || opts.isLogin || opts.loginProfileId) return false
    ids.add(id)
    if (opts.acpSessionId !== undefined) {
      // Going back on its own session: not the pane an earlier run left to restore.
      if (opts.acpSessionId) reopen.set(id, opts.acpSessionId)
      return true
    }
    const from = restoring.find((r) => r.agentKey === opts.agentKey
      && (opts.workspacePath === undefined || r.workspacePath === opts.workspacePath))
    if (from) {
      restoring.splice(restoring.indexOf(from), 1)
      resumeFrom.set(id, from.paneId)
    }
    return true
  }

  /** AcpPane's template ref. Unmounted with its record gone: the pane is
   *  over, so it is forgotten (a pane kept in the list stays an ACP pane). */
  function setRef(id: string, el: unknown): void {
    if (el) {
      refs.set(id, el as AcpPaneApi)
      return
    }
    refs.delete(id)
    if (deps.pane(id) === undefined) ids.delete(id)
  }

  /** Start the pane's agent (acp.create). Returns the pane id, as spawnPane does. */
  async function start(
    id: string,
    opts: { workspacePath?: string; origin?: string; stageId?: unknown; agentKey: string; userInitiated?: boolean; openedByHand?: boolean; handedOver?: boolean },
  ): Promise<string> {
    const ref = refs.get(id)
    const pane = deps.pane(id)
    if (!ref || !pane) return id
    let ok = false
    try {
      const outputLogFile = acpOutputLogFile(id, pane, opts, deps.runDir())
      pane.outputLogFile = outputLogFile
      const resumeFromPane = resumeFrom.get(id)
      resumeFrom.delete(id)
      const loadSessionId = reopen.get(id)
      reopen.delete(id)
      held.delete(id)
      await ref.spawn({
        cwd: opts.workspacePath ?? '', agentKey: opts.agentKey, outputLogFile,
        ...(resumeFromPane ? { resumeFromPane } : {}),
        ...(loadSessionId ? { loadSessionId } : {}),
        ...(opts.handedOver ? { handedOver: true } : {}),
        ...(opts.userInitiated ? { userInitiated: true } : {}),
        ...(opts.openedByHand ? { openedByHand: true } : {}),
      })
      if (ref.startHeld) {
        // Its folder waits for the user: started again with the same options once allowed.
        opts = { ...opts, openedByHand: false }
        held.set(id, opts)
        if (resumeFromPane) resumeFrom.set(id, resumeFromPane)
        if (loadSessionId) reopen.set(id, loadSessionId)
        if (Date.now() - (justAllowed.get(ref.startHeld.path) ?? 0) < 10_000) return await start(id, { ...opts, userInitiated: false })
        if (ref.startHeld.state === 'waiting' && late.due(id)) deps.startInTurn([id])
      }
      // Agent History reads the transcript the backend appends there.
      const entry = deps.history(id)
      if (entry) entry.outputLogFile = outputLogFile
      ok = ref.status === 'running'
      if (ok && opts.workspacePath) {
        writeSaved([
          ...readSaved().filter((p) => p.paneId !== id),
          { paneId: id, agentKey: opts.agentKey, workspacePath: opts.workspacePath },
        ])
      }
    } finally {
      deps.started(id, ok)
    }
    return id
  }

  /** Stop the agent, also while it is still starting. */
  async function kill(id: string, _opts: { force?: boolean } = {}): Promise<void> {
    // Closed: not brought back next time.
    writeSaved(readSaved().filter((p) => p.paneId !== id))
    try {
      await refs.get(id)?.kill()
    } catch (err) {
      console.warn('[acp] kill failed', id, err)
    }
  }

  /** session/cancel for the running turn; the STOP badge and the loop as for a terminal pane. */
  async function interrupt(id: string, opts: { keepLoop?: boolean } = {}): Promise<boolean> {
    const ref = refs.get(id)
    if (!ref) return false
    if (!opts.keepLoop) deps.stopLoop(id)
    try {
      const issued = await ref.interrupt()
      deps.persistPaneStopped(id, true)
      return issued !== false
    } catch {
      return false
    }
  }

  /** The pane's badge word (what paneDisplayStatus answers for an ACP pane):
   *  'starting' until the pane has mounted, then the agent's own state. */
  function displayStatus(id: string): DisplayStatus {
    return refs.get(id)?.displayStatus ?? 'starting'
  }

  /** The messaging gate's answer for an ACP pane (its own state is exact). */
  function holdKey(id: string): string | null {
    const ref = refs.get(id)
    if (ref?.startHeld?.state === 'waiting') return 'folder-ask'
    return acpMessagingHoldKey(ref?.displayStatus)
  }

  /** The user said no to the folder this pane was to start in. */
  function startDeclined(id: string): boolean {
    return refs.get(id)?.startHeld?.state === 'declined'
  }

  /**
   * The messaging layer's last step for an ACP pane (option B, 2026-10-23):
   * the queue, rate limit, ack handling and envelope are the messaging
   * layer's; the rendered envelope goes to the agent as a prompt, never typed.
   * Delivered = the backend accepted the prompt (sent, or queued behind a
   * running turn). A lost reply is unconfirmed (it may have arrived; no blind
   * resend); no session yet puts it back at the head of the queue.
   */
  async function deliver(id: string, text: string): Promise<AcpDeliverResult> {
    const ref = refs.get(id)
    if (!ref) return null
    const result = await ref.prompt(text)
    if (result === 'sent' || result === 'queued') return true
    if (result === 'unconfirmed') return { unconfirmed: true }
    if (result === '') return null
    return false
  }

  /** The user answered for `path` (folder_start.changed), or, with no path, the
   *  backend is back and the starts are asked for again. */
  function folderAnswered(path: string | null, state: string): void {
    if (path !== null && state === 'approved') justAllowed.set(path, Date.now())
    for (const [id, opts] of [...held]) {
      const ref = refs.get(id)
      if (!ref?.startHeld) { held.delete(id); continue }
      if (path !== null && ref.startHeld.path !== path) continue
      if (state === 'declined') ref.declineHeldStart?.()
      else if (path === null && deps.inTurn(id)) continue
      else if (path !== null || ref.startHeld.state === 'waiting') void start(id, { ...opts, userInitiated: false })
    }
  }

  /** Guard went off, so no pane has to wait: those returned are to be started in turn. */
  function guardOff(): string[] {
    const due = [...held.keys()].filter((id) => refs.get(id)?.startHeld?.state === 'waiting')
    late.guardOff(due)
    return due
  }

  /** A pane's turn: it may have started, or been refused or closed, by now. */
  async function startWaiting(id: string): Promise<void> {
    const opts = held.get(id)
    if (opts && refs.get(id)?.startHeld?.state === 'waiting') await start(id, { ...opts, userInitiated: false })
  }

  return { folderAnswered, guardOff, startWaiting, port: deps.port, owns, sessionOf, claim, setRef, start, kill, interrupt, holdKey, startDeclined, deliver, hasSaved, restore, displayStatus }
}

export type AcpHost = ReturnType<typeof createAcpHost>
