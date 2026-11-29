/**
 * How the Formatted view's live screen strip presents the pane's screen —
 * the part a CLI's log never carries (spinners, slash-command output, TUI
 * menus such as /model, error screens).
 *
 * Today every screen is shown as its raw text. A presenter that recognizes a
 * screen (one vendor's model picker, an error box) can later turn it into a
 * structured view by registering here; the strip renders the kind it is given
 * and falls back to raw for any screen no presenter claims, so the raw text is
 * always the floor and nothing on screen is ever hidden.
 */

export interface RawScreenView {
  kind: 'raw'
  text: string
}

/** A recognized screen. `text` is still the raw screen, for copy and fallback. */
export interface StructuredScreenView {
  kind: string
  text: string
  data?: unknown
}

export type LiveScreenView = RawScreenView | StructuredScreenView

/** Returns a view for a screen it recognizes, null for any other. */
export type LiveScreenPresenter = (screen: string, agentKey: string) => LiveScreenView | null

const presenters: LiveScreenPresenter[] = []

/** Add a presenter, tried before those added earlier; returns its removal. */
export function registerLiveScreenPresenter(presenter: LiveScreenPresenter): () => void {
  presenters.unshift(presenter)
  return () => {
    const at = presenters.indexOf(presenter)
    if (at >= 0) presenters.splice(at, 1)
  }
}

/** The screen without trailing spaces on each row or blank rows at either end. */
export function trimScreen(screen: string): string {
  return screen
    .split('\n')
    .map((row) => row.replace(/\s+$/, ''))
    .join('\n')
    .replace(/^\n+|\n+$/g, '')
}

/** The view for this screen: the first presenter that claims it, else raw. */
export function presentLiveScreen(screen: string, agentKey: string): LiveScreenView {
  const text = trimScreen(screen)
  for (const presenter of presenters) {
    try {
      const view = presenter(text, agentKey)
      if (view) return view
    } catch {
      /* a broken presenter never hides the screen: try the next, then raw */
    }
  }
  return { kind: 'raw', text }
}
