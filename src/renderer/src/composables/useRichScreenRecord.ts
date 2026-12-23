/**
 * Records the turns of panes whose CLI keeps no log Navide reads (see
 * lib/richScreenRecord.ts): each prompt Navide sends, and at each turn end
 * the screen text the turn added. The person's own keystrokes are never
 * recorded (a no-echo prompt may take a password); what they typed shows in
 * the turn's screen text as the CLI echoed it. One instance per window, made
 * in App.vue.
 */
import { screenTurnText } from '../lib/richScreenRecord'

type Send = (type: string, payload: Record<string, unknown>) => Promise<unknown>

export interface RichScreenRecordDeps {
  send: Send
  /** The pane's workspace when its turns are recorded, null when they are
   *  not (its CLI's log has them, or the pane is gone). */
  recordedIn: (paneId: string) => string | null
  /** The pane's rendered screen text, scrollback included. */
  readScreen: (paneId: string) => string
}

interface PaneState {
  /** The screen when the last turn ended (or when the pane was first seen
   *  idle): what the next turn's text is told apart from. */
  screen: string
  working: boolean
  /** The prompt Navide sent for the turn in progress, '' when none. */
  prompt: string
}

export function createRichScreenRecord(deps: RichScreenRecordDeps) {
  const panes = new Map<string, PaneState>()

  function stateFor(paneId: string): PaneState {
    let st = panes.get(paneId)
    if (!st) {
      st = { screen: deps.readScreen(paneId), working: false, prompt: '' }
      panes.set(paneId, st)
    }
    return st
  }

  function record(paneId: string, workspacePath: string, kind: 'prompt' | 'reply', text: string): void {
    if (!text.trim()) return
    deps.send('rich.record', { pane_id: paneId, workspace_path: workspacePath, kind, text }).catch(() => {
      /* not kept: the terminal still has it */
    })
  }

  return {
    /** Navide sent `text` into the pane as a prompt. */
    prompt(paneId: string, text: string): void {
      const ws = deps.recordedIn(paneId)
      if (ws === null) return
      const st = stateFor(paneId)
      st.prompt = text
      record(paneId, ws, 'prompt', text)
    },
    /** The pane's turn state ('working' / 'idle'; null: neither, e.g. still
     *  starting), polled with its badge. */
    turnState(paneId: string, state: 'working' | 'idle' | null): void {
      const ws = deps.recordedIn(paneId)
      if (ws === null || state === null) return
      const st = stateFor(paneId)
      if (state === 'working') {
        st.working = true
        return
      }
      if (!st.working) return
      const screen = deps.readScreen(paneId)
      record(paneId, ws, 'reply', screenTurnText(st.screen, screen, st.prompt))
      st.screen = screen
      st.working = false
      st.prompt = ''
    },
    /** The window let go of the pane. */
    forget(paneId: string): void {
      panes.delete(paneId)
    },
  }
}
