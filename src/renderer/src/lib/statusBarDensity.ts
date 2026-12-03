import { onBeforeUnmount, ref, watch, type Ref } from 'vue'

/** How much room the status bar's connection and resource groups get.
 *  wide: full labels, the backend port inline. medium: the port moves to the
 *  tooltip. narrow: a healthy item shrinks to its dot (the pane count stays).
 *  An item that is not healthy never shrinks, whatever the width. */
export type StatusBarDensity = 'wide' | 'medium' | 'narrow'

export const STATUS_BAR_WIDE_MIN = 1100
export const STATUS_BAR_MEDIUM_MIN = 800

export function statusBarDensity(width: number): StatusBarDensity {
  if (width >= STATUS_BAR_WIDE_MIN) return 'wide'
  if (width >= STATUS_BAR_MEDIUM_MIN) return 'medium'
  return 'narrow'
}

/** The status bar's own width, measured, rather than the window's: the bar is
 *  what runs out of room. Before the first measurement it reads as wide. */
export function useStatusBarDensity(el: Ref<HTMLElement | null>): Ref<StatusBarDensity> {
  const density = ref<StatusBarDensity>('wide')
  const observer =
    typeof ResizeObserver === 'undefined'
      ? undefined
      : new ResizeObserver((entries) => {
          const width = entries[entries.length - 1]?.contentRect.width
          if (typeof width === 'number' && width > 0) density.value = statusBarDensity(width)
        })
  // The bar sits behind a layout toggle, so it can mount and unmount after
  // the owner did: follow the element rather than observing it once.
  watch(
    el,
    (next, prev) => {
      if (prev) observer?.unobserve(prev)
      if (next) observer?.observe(next)
    },
    { immediate: true, flush: 'post' },
  )
  onBeforeUnmount(() => observer?.disconnect())
  return density
}
