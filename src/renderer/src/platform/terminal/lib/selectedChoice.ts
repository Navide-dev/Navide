/**
 * Which choice of a one-row choice bar is highlighted ("Allow once  Allow
 * always  Reject" in opencode and kilo): the text is the same whichever is
 * selected, only the background tells. READ-ONLY on the screen rows
 * (readStyledScreen); no colour is assumed, so any theme reads the same.
 */
import type { ScreenRow } from './liveScreenRows'

const BACKGROUND = /(?:^|;)background:([^;]+)/

/** The background a run is drawn with ('' = the terminal's own). */
function backgroundOf(style: string): string {
  return BACKGROUND.exec(style)?.[1] ?? ''
}

/** Index in `labels` of the highlighted choice, on the lowest row that holds
 *  every label, left to right: the one whose background differs from all the
 *  others while those others share one. null when no row holds them all, all
 *  share one background, or more than one stands apart. */
export function readSelectedChoice(rows: readonly ScreenRow[], labels: readonly string[]): number | null {
  if (labels.length < 2) return null
  for (let r = rows.length - 1; r >= 0; r--) {
    const runs = rows[r].runs
    const text = runs.map((run) => run.text).join('')
    const at: number[] = []
    let from = 0
    for (const label of labels) {
      const i = text.indexOf(label, from)
      if (i < 0) break
      at.push(i)
      from = i + label.length
    }
    if (at.length !== labels.length) continue
    const backgrounds = at.map((i) => {
      let end = 0
      for (const run of runs) {
        end += run.text.length
        if (i < end) return backgroundOf(run.style)
      }
      return ''
    })
    const apart = backgrounds.map((bg, i) => backgrounds.every((other, j) => j === i || other !== bg))
    const rest = backgrounds.filter((_, i) => !apart[i])
    if (apart.filter(Boolean).length !== 1 || new Set(rest).size !== 1) return null
    return apart.indexOf(true)
  }
  return null
}
