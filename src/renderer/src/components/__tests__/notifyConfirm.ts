import { watch } from 'vue'
import { onTestFinished } from 'vitest'
import { useNotify } from '@navide/plugin-ui/foundation'

/** Answers every confirm the shared notification host puts up with `answer`,
 *  for the rest of the test, and records each one's message: what
 *  `vi.spyOn(window, 'confirm')` was for before T26 moved these off it. */
export function answerConfirms(answer: boolean): { calls: string[] } {
  const notify = useNotify()
  const calls: string[] = []
  const stop = watch(() => notify.dialog.value, (dialog) => {
    if (dialog?.kind !== 'confirm') return
    calls.push(dialog.message)
    notify.resolveDialog(answer)
  }, { flush: 'sync' })
  onTestFinished(stop)
  return { calls }
}
