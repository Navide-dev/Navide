// One ACP pane's session with the backend (acp.* requests and events; see
// backend/agent_team_backend/acp_ws.py). Holds what the pane shows — the
// transcript, the pending permission requests, the agent's state — and the
// clocks AcpPane exposes to lib/acpHost.ts.
//
// No PTY: nothing here types into a terminal. A prompt is one acp.prompt
// request; the backend queues it behind a running turn.

import { HELD_START_CODE, type HeldStart } from '../platform/terminal/ports/terminalDock'
import { computed, reactive, ref } from 'vue'
import { i18n, useNotify } from '@navide/plugin-ui/foundation'
import { guardNoticesFromPane } from './useGuard'
import type { WsResponse } from '../../../shared/wsClient'
import {
  acpDisplayStatus,
  acpTerminalStatus,
  applyAcpUpdate,
  guardNotice,
  modesFromSession,
  permissionFromEvent,
  transcriptText,
  type AcpMode,
  type AcpState,
  type PendingPermission,
  type TranscriptEntry,
} from '../lib/acpPane'
import { acpSwitchSaved } from './useAcpPrefs'

/** The slice of the backend client an ACP pane needs (useBackend's send/on). */
export interface AcpPort {
  send<T = unknown>(type: string, payload?: Record<string, unknown>, timeoutMs?: number): Promise<WsResponse<T>>
  on(type: string, cb: (payload: unknown) => void): () => void
}

/** How a prompt went: '' when there was nothing to send (no session, no text). */
export type AcpPromptResult = 'sent' | 'queued' | 'unsent' | 'unconfirmed' | ''

// A request that never left this window (see shared/wsClient.ts): nothing was sent.
const NOT_DISPATCHED = new Set(['ws not open', 'request denied before dispatch'])

const ACP_EVENTS = [
  'acp.state', 'acp.update', 'acp.permission', 'acp.permission_guarded', 'acp.permission_closed',
  'acp.turn_end', 'acp.exit',
] as const

// Starting an agent can take a first npx download; the backend bounds nothing
// here either, so the request waits as long as a cold start may take.
const CREATE_TIMEOUT_MS = 330_000

/** A guarded call in a short sentence in the person's language (no paths). */
function guardText(action: 'deny' | 'ask', rules: unknown, toolCall: unknown): string {
  const t = i18n.global.t
  const { topic, file } = guardNotice(rules, toolCall)
  const why = t(`pane.acp.guard-why.${topic}`)
  return t(action === 'deny' ? 'pane.acp.guard-denied' : 'pane.acp.guard-ask', { why: file ? t('pane.acp.guard-file', { why, file }) : why })
}

/** Said once as a toast: the pane's own words replace Guard's notice for it (useGuard). */
function toastGuard(action: 'deny' | 'ask', text: string): void {
  useNotify().toast(text, { type: action === 'ask' ? 'info' : 'error', duration: 8000, variant: 'security' })
}

export function useAcpSession(paneId: string, port: AcpPort) {
  const state = ref<AcpState>('none')
  const sessionId = ref('') // the backend's ACP session id (acp.* requests)
  const queued = ref(0)
  const transcript = reactive<TranscriptEntry[]>([])
  const permissions = reactive<PendingPermission[]>([])
  // Navide Guard's reason beside a request it asks the person about (by request id).
  const guardReasons = reactive<Record<string, string>>({})
  const error = ref('')
  /** Waiting for the user to allow the folder, or refused (folder_start). */
  const startHeld = ref<HeldStart | null>(null)
  const exitCode = ref<number | null>(null)
  const stderrTail = ref('')
  const textSeen = ref(0) // monotonic: characters ever added to the transcript
  const lastActivityAt = ref(0)
  const startingStartedAt = ref<number | null>(null)
  const turnEndedAt = ref(0)
  // The agent's own session id (what a later start asks it to reopen), and how
  // the last start's reopen went: 'resume' | 'load' (reopened), 'new' (a new
  // session instead), '' (no reopen asked).
  const acpSessionId = ref('')
  const resumed = ref<'' | 'resume' | 'load' | 'new'>('')
  // When resumed is 'new': whether the agent could have reopened (it refused
  // that session) or cannot reopen at all.
  const resumeCapable = ref(false)
  // The modes the agent offers and the one it is in ('' when it has none).
  const modes = ref<AcpMode[]>([])
  const currentModeId = ref('')

  const displayStatus = computed(() => startHeld.value
    ? startHeld.value.state === 'waiting' ? 'awaiting' as const : 'stopped' as const
    : acpDisplayStatus(state.value, permissions.length))
  const status = computed(() => acpTerminalStatus(state.value))
  const text = computed(() => transcriptText(transcript))

  let creating: Promise<void> | null = null
  // A restart that reopens the session: its replay is the whole conversation,
  // so the first of it takes the place of what the pane still shows.
  let replayReplaces = false
  // What a replay draws in the transcript (a command list or a mode is not the conversation).
  const REPLAYED = new Set(['user_message_chunk', 'agent_message_chunk', 'agent_thought_chunk', 'tool_call', 'tool_call_update', 'plan'])
  let killRequested = false
  let firstOutputSeen = false
  const firstOutputListeners: Array<() => void> = []

  function mine(payload: unknown): Record<string, unknown> | null {
    if (!payload || typeof payload !== 'object') return null
    const p = payload as Record<string, unknown>
    if (sessionId.value ? p.session_id !== sessionId.value : p.pane_id !== paneId) return null
    return p
  }

  function touch(): void {
    lastActivityAt.value = Date.now()
    if (!firstOutputSeen) {
      firstOutputSeen = true
      for (const listener of firstOutputListeners) listener()
    }
  }

  guardNoticesFromPane.add(paneId)
  const disposers = ACP_EVENTS.map((type) => port.on(type, (raw) => {
    const p = mine(raw)
    if (!p) return
    if (type === 'acp.state') {
      const next = String(p.state ?? '') as AcpState
      if (next) state.value = next
      queued.value = Number(p.queued ?? 0) || 0
      if (next === 'idle') touch()
    } else if (type === 'acp.update') {
      const update = p.update as Record<string, unknown> | undefined
      if (update?.sessionUpdate === 'current_mode_update') {
        // Marked in the transcript only when the mode really changes.
        const next = typeof update.currentModeId === 'string' ? update.currentModeId : ''
        if (!next || next === currentModeId.value) return
        currentModeId.value = next
      }
      if (replayReplaces && !sessionId.value && REPLAYED.has(String(update?.sessionUpdate ?? ''))) {
        transcript.splice(0, transcript.length)
        replayReplaces = false
      }
      const added = applyAcpUpdate(transcript, p.update)
      if (added > 0) textSeen.value += added
      touch()
    } else if (type === 'acp.permission') {
      const request = permissionFromEvent(p)
      if (request && !permissions.some((r) => r.requestId === request.requestId)) permissions.push(request)
      const guard = p.guard as { rules?: unknown } | undefined
      if (request && guard && !(request.requestId in guardReasons)) {
        guardReasons[request.requestId] = guardText('ask', guard.rules, p.toolCall)
        toastGuard('ask', guardReasons[request.requestId])
      }
      touch()
    } else if (type === 'acp.permission_guarded') {
      // Refused by Navide Guard without asking: say what it would have done.
      const text = guardText('deny', p.rules, p.toolCall)
      transcript.push({ role: 'notice', parts: [text] })
      toastGuard('deny', text)
      touch()
    } else if (type === 'acp.permission_closed') {
      const index = permissions.findIndex((r) => r.requestId === p.request_id)
      if (index >= 0) permissions.splice(index, 1)
      delete guardReasons[String(p.request_id ?? '')]
    } else if (type === 'acp.turn_end') {
      turnEndedAt.value = Date.now()
      const failure = typeof p.error === 'string' ? p.error : ''
      if (failure) transcript.push({ role: 'notice', parts: [failure] })
    } else if (type === 'acp.exit') {
      exitCode.value = typeof p.code === 'number' ? p.code : null
      stderrTail.value = typeof p.stderr_tail === 'string' ? p.stderr_tail : ''
      state.value = 'exited'
      permissions.splice(0, permissions.length)
    }
  }))

  /** Start the agent (acp.create). Resolves once it is idle or has failed.
   *  `loadSessionId` asks the agent to reopen that session; `resumeFromPane`,
   *  the one that pane had last (a pane brought back after a restart). Called
   *  again after the agent stopped, it starts anew. */
  async function create(opts: {
    agentKey: string; cwd: string; outputLogFile?: string; loadSessionId?: string; resumeFromPane?: string
    userInitiated?: boolean; openedByHand?: boolean
  }): Promise<void> {
    if (creating && !startHeld.value && state.value !== 'exited' && state.value !== 'failed') return creating
    startHeld.value = null
    if (creating) {
      // A restart of a stopped agent: what the last one left is cleared.
      sessionId.value = ''
      killRequested = false
      error.value = ''
      exitCode.value = null
      stderrTail.value = ''
      permissions.splice(0, permissions.length)
      replayReplaces = !!opts.loadSessionId
    }
    resumed.value = ''
    state.value = 'starting'
    startingStartedAt.value = Date.now()
    creating = (async () => {
      try {
        await acpSwitchSaved()
        const reply = await port.send<{ session?: {
          session_id?: string; state?: string; acp_session_id?: string; resumed?: string
          load_session?: boolean; resume_session?: boolean; modes?: unknown
        } }>(
          'acp.create',
          {
            pane_id: paneId, agent_key: opts.agentKey, cwd: opts.cwd,
            // The pane's output log (Agent History, cli_read_log): the backend appends the transcript.
            ...(opts.outputLogFile ? { output_log_file: opts.outputLogFile } : {}),
            ...(opts.loadSessionId ? { load_session_id: opts.loadSessionId } : {}),
            ...(opts.resumeFromPane ? { resume_from_pane: opts.resumeFromPane } : {}),
            ...(opts.userInitiated ? { user_initiated: true } : {}),
            ...(opts.openedByHand ? { opened_by_hand: true } : {}),
          },
          CREATE_TIMEOUT_MS,
        )
        if (!reply.ok || !reply.payload?.session?.session_id) {
          // Closed while starting: the backend abandoned this start on purpose.
          if (killRequested) {
            state.value = 'exited'
            return
          }
          state.value = 'failed'
          if (reply.error?.code === HELD_START_CODE) {
            startHeld.value = reply.error.details as unknown as HeldStart
            return
          }
          error.value = reply.error?.message ?? 'the ACP agent could not be started'
          stderrTail.value = String(reply.error?.details?.stderr_tail ?? '')
          return
        }
        const opened = reply.payload.session
        replayReplaces = false
        sessionId.value = opened.session_id ?? ''
        acpSessionId.value = opened.acp_session_id ?? ''
        resumed.value = opened.resumed === 'resume' || opened.resumed === 'load' || opened.resumed === 'new'
          ? opened.resumed : ''
        resumeCapable.value = !!(opened.load_session || opened.resume_session)
        const offered = modesFromSession(opened.modes)
        modes.value = offered.available
        currentModeId.value = offered.current
        state.value = (opened.state as AcpState) || 'idle'
        if (killRequested) await kill()
      } catch (err) {
        state.value = 'failed'
        error.value = String(err)
      } finally {
        startingStartedAt.value = null
      }
    })()
    return creating
  }

  /** Send one prompt: "sent", "queued" behind the running turn, or "" when refused. */
  async function prompt(textToSend: string): Promise<AcpPromptResult> {
    if (!sessionId.value || !textToSend) return ''
    transcript.push({ role: 'user', parts: [textToSend] })
    // The reactive copy of what was just pushed, so marking it re-renders.
    const entry = transcript[transcript.length - 1]
    let result: AcpPromptResult
    try {
      const reply = await port.send<{ status?: 'sent' | 'queued' }>('acp.prompt', { session_id: sessionId.value, text: textToSend })
      result = reply.ok ? (reply.payload?.status ?? 'sent') : 'unsent'
    } catch (err) {
      // A timeout or a socket closed after sending: the backend may well have
      // taken it, so it is not "not sent" (and must not be sent again blindly).
      result = NOT_DISPATCHED.has(err instanceof Error ? err.message : '') ? 'unsent' : 'unconfirmed'
    }
    if (result === 'unsent' || result === 'unconfirmed') entry.delivery = result
    return result
  }

  async function cancel(): Promise<boolean> {
    if (!sessionId.value) return false
    const reply = await port.send<{ cancel_sent?: boolean }>('acp.cancel', { session_id: sessionId.value })
    return !!(reply.ok && reply.payload?.cancel_sent)
  }

  async function answer(requestId: string, optionId: string | null): Promise<boolean> {
    if (!sessionId.value) return false
    // Read before the answer: the request may close while it is on its way.
    const picked = permissions.find((r) => r.requestId === requestId)?.options.find((o) => o.optionId === optionId)?.name
    const reply = await port.send<{ answered?: boolean }>(
      'acp.permission_answer', { session_id: sessionId.value, request_id: requestId, option_id: optionId },
    )
    const answered = !!(reply.ok && reply.payload?.answered)
    if (answered && picked) transcript.push({ role: 'picked', parts: [picked] })
    return answered
  }

  /** Stop the agent. A kill while it is still starting takes effect at once:
   *  the backend abandons the start by pane id (a cold start can take minutes,
   *  and closing the pane must not wait for it), stopping whatever it had
   *  started; should the start still answer with a session, that is stopped too. */
  async function kill(): Promise<void> {
    if (!sessionId.value) {
      killRequested = true
      if (!creating) return
      state.value = 'exited'
      await port.send('acp.kill', { pane_id: paneId }).catch(() => {})
      return
    }
    killRequested = true
    const id = sessionId.value
    await port.send('acp.kill', { session_id: id })
    state.value = 'exited'
  }

  function dispose(): void {
    for (const off of disposers) off()
    guardNoticesFromPane.delete(paneId)
  }

  function onFirstOutput(listener: () => void): void {
    firstOutputListeners.push(listener)
  }

  return {
    state, sessionId, acpSessionId, resumed, resumeCapable, modes, currentModeId, queued, transcript, permissions, guardReasons, error, exitCode, stderrTail, startHeld,
    textSeen, lastActivityAt, startingStartedAt, turnEndedAt, displayStatus, status, text,
    create, prompt, cancel, answer, kill, dispose, onFirstOutput,
  }
}
