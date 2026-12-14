import { useCallback, useEffect, useRef, useState } from 'react'
import { AppState } from 'react-native'
import { transport } from './connection/index.ts'
import type { ConnectionState, DispatchState } from './connection/transport.ts'
import type { DispatchMode } from './features/dispatch/signing.ts'
import type { AnswerState, Prompt } from './features/prompts/prompt.ts'
import { diffRosters, type PaneEvent } from './features/notifications/events.ts'
import {
  clearCredential,
  loadCredential,
  loadOrCreateKeys,
  newNonce,
  saveCredential,
  type Credential,
} from './identity/store.ts'
import { paneKey, type DesktopRoster, type PaneSummary } from './types/pane.ts'

const MAX_EVENTS = 100
const MAX_SENT = 50

/** Text the phone sent to a pane, with what became of it. */
export interface SentMessage {
  msgKey: string
  paneKey: string
  text: string
  mode: DispatchMode
  state: DispatchState
  reason?: string
  at: number
}

export type Phase = 'loading' | 'unpaired' | 'paired'

/** App-wide state: the credential, the live roster and in-app notifications. */
export function useNavide() {
  const [phase, setPhase] = useState<Phase>('loading')
  const [credential, setCredential] = useState<Credential | null>(null)
  const [connection, setConnection] = useState<ConnectionState>('offline')
  const [roster, setRoster] = useState<DesktopRoster[]>([])
  const [events, setEvents] = useState<PaneEvent[]>([])
  const [latest, setLatest] = useState<PaneEvent | null>(null)
  const [revoked, setRevoked] = useState(false)
  const [sent, setSent] = useState<SentMessage[]>([])
  const [prompts, setPrompts] = useState<Prompt[]>([])
  /** What became of each answer this phone sent, by promptId. */
  const [answers, setAnswers] = useState<Record<string, { state: AnswerState; reason?: string }>>({})
  const previous = useRef<DesktopRoster[] | null>(null)

  const forget = useCallback(async () => {
    transport.disconnect()
    await clearCredential()
    previous.current = null
    setCredential(null)
    setRoster([])
    setEvents([])
    setLatest(null)
    setSent([])
    setPrompts([])
    setAnswers({})
    setPhase('unpaired')
  }, [])

  useEffect(() => {
    const off = transport.subscribe((event) => {
      if (event.type === 'state') {
        setConnection(event.state)
        // A fresh connection starts a fresh baseline, so a reconnect never
        // replays changes that happened while the phone was away.
        if (event.state !== 'online') previous.current = null
        // Open prompts are sent again once the connection is ready.
        if (event.state !== 'online') setPrompts([])
      } else if (event.type === 'roster') {
        const fresh = diffRosters(previous.current, event.desktops)
        previous.current = event.desktops
        setRoster(event.desktops)
        if (fresh.length) {
          setEvents((list) => [...fresh.reverse(), ...list].slice(0, MAX_EVENTS))
          setLatest(fresh[0])
        }
      } else if (event.type === 'dispatch') {
        setSent((list) =>
          list.map((m) => (m.msgKey === event.msgKey ? { ...m, state: event.state, reason: event.reason } : m)),
        )
      } else if (event.type === 'prompt') {
        setPrompts((list) => [...list.filter((p) => p.promptId !== event.prompt.promptId), event.prompt])
      } else if (event.type === 'promptCleared') {
        setPrompts((list) =>
          list.filter((p) => !(p.promptId === event.promptId && p.deviceId === event.deviceId)),
        )
      } else if (event.type === 'answer') {
        setAnswers((map) => ({ ...map, [event.promptId]: { state: event.state, reason: event.reason } }))
      } else if (event.type === 'revoked') {
        setRevoked(true)
        void forget()
      }
    })
    void loadCredential().then((c) => {
      if (c) {
        setCredential(c)
        setPhase('paired')
        transport.connect(c)
      } else setPhase('unpaired')
    })
    const sub = AppState.addEventListener('change', (s) => {
      if (s === 'active') transport.resume()
    })
    return () => {
      off()
      sub.remove()
    }
  }, [forget])

  const paired = useCallback(async (c: Credential) => {
    await saveCredential(c)
    setRevoked(false)
    setCredential(c)
    setPhase('paired')
    transport.connect(c)
  }, [])

  const send = useCallback(async (deviceId: string, pane: PaneSummary, text: string, mode: DispatchMode) => {
    const keys = await loadOrCreateKeys()
    const msgKey = newNonce()
    const message: SentMessage = {
      msgKey,
      paneKey: paneKey(deviceId, pane),
      text,
      mode,
      state: 'pending',
      at: Date.now(),
    }
    setSent((list) => [message, ...list].slice(0, MAX_SENT))
    transport.dispatch({ msgKey, deviceId, workspace: pane.workspace, paneName: pane.name, text, mode }, keys)
  }, [])

  const answer = useCallback(async (prompt: Prompt, choice: { optionId?: string; text?: string }) => {
    const keys = await loadOrCreateKeys()
    transport.answer({ deviceId: prompt.deviceId, promptId: prompt.promptId, ...choice }, keys)
  }, [])

  return {
    phase,
    sent,
    send,
    prompts,
    answers,
    answer,
    credential,
    connection,
    roster,
    events,
    latest,
    revoked,
    paired,
    unpair: forget,
    dismissLatest: () => setLatest(null),
  }
}
