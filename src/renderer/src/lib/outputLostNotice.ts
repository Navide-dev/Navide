/**
 * outputLostNotice.ts
 *
 * One notice for output the backend dropped, for the whole window. A stalled
 * window drops output for several panes at once, and a toast per pane said the
 * same thing many times over; this gathers the panes and names them in one.
 * Pure apart from the timer, so it can be tested; TerminalPane owns the words.
 */

/** How long the first loss waits for others from the same stall. */
export const OUTPUT_LOST_GATHER_MS = 1_000
/** At most one notice per this gap; panes in between go in the next one. */
export const OUTPUT_LOST_NOTICE_GAP_MS = 10_000

export interface OutputLostNotice {
  note(paneName: string): void
}

export function createOutputLostNotice(show: (paneNames: string[]) => void): OutputLostNotice {
  const pending = new Set<string>()
  let timer: ReturnType<typeof setTimeout> | null = null
  let shownAt = -Infinity
  function flush(): void {
    timer = null
    if (!pending.size) return
    const names = [...pending]
    pending.clear()
    shownAt = Date.now()
    show(names)
  }
  return {
    note(paneName: string): void {
      pending.add(paneName)
      if (timer) return
      const delay = Math.max(OUTPUT_LOST_GATHER_MS, shownAt + OUTPUT_LOST_NOTICE_GAP_MS - Date.now())
      timer = setTimeout(flush, delay)
    },
  }
}
