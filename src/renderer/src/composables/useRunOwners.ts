import { ref, watch, type Ref } from 'vue'
import type { ActiveRun, RunFallback } from './useOnboarding'

function failed(run: ActiveRun): boolean {
  return run.state === 'exited' && (run.exitCode !== 0 || run.cancelled || run.lost || !!run.signal)
}

/**
 * Which card or row each install terminal belongs under, for a surface that
 * shows one terminal per card instead of one shared at the bottom.
 *
 * The run itself is still one at a time (useOnboarding). When the next one
 * starts under another card, the previous card keeps its terminal only if
 * that run failed, so the output stays readable; a successful one goes away.
 */
export function useRunOwners(
  run: Ref<ActiveRun | null>,
  fallback: Ref<RunFallback | null>,
  ownerOf: (run: ActiveRun) => string,
) {
  /** The card the current (or last) run was started from. */
  const owner = ref('')
  /** Cards still showing a failed run that another card's run replaced. */
  const held = ref<string[]>([])

  // Sync, so the owner is settled before any terminal's own watcher asks
  // whether it follows the run that just started.
  watch(run, (now, before) => {
    if (!now || now === before || now.state !== 'starting') return
    const next = ownerOf(now)
    if (before && owner.value && owner.value !== next && failed(before) && !held.value.includes(owner.value)) {
      held.value = [...held.value, owner.value]
    }
    held.value = held.value.filter((id) => id !== next)
    owner.value = next
  }, { flush: 'sync' })

  /** Whether a terminal goes under the card `id`. */
  function hasTerminal(id: string): boolean {
    return (owner.value === id && !!(run.value || fallback.value)) || held.value.includes(id)
  }

  /** The `follows` prop for the terminal under the card `id`. */
  function follows(id: string): (current: ActiveRun) => boolean {
    return () => owner.value === id
  }

  /** A held terminal's Close: it leaves only that card. */
  function release(id: string): void {
    held.value = held.value.filter((held) => held !== id)
  }

  return { owner, hasTerminal, follows, release }
}
