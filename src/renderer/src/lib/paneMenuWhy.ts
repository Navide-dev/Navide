// Why a pane context-menu item is greyed out, as an i18n key for the small
// line under it. Many internal guards read the same to the user, so they share
// a sentence.
import type { ReclaimBlock } from './idleReclaim'

export function reclaimWhyKey(block: ReclaimBlock): string {
  switch (block) {
    case 'not-realized':
    case 'no-ref':
      return 'paneMenu.why.reclaim-not-open'
    case 'no-resume-id':
      return 'paneMenu.why.reclaim-no-resume'
    case 'never-touched':
      return 'paneMenu.why.reclaim-untouched'
    case 'has-draft':
      return 'paneMenu.why.reclaim-draft'
    case 'has-queued-messages':
      return 'paneMenu.why.reclaim-queued'
    case 'manager-routing':
    case 'global-manager-routing':
    case 'stage-watched':
      return 'paneMenu.why.reclaim-watched'
    default:
      return 'paneMenu.why.reclaim-busy'
  }
}

/** Why "send a message" cannot insert this pane's address, or null when it can. */
export function mentionWhyKey(opts: { hasAddress: boolean; focusId: string | null; paneId: string }): string | null {
  if (!opts.hasAddress) return 'paneMenu.why.no-address'
  if (!opts.focusId || opts.focusId === opts.paneId) return 'paneMenu.why.pick-other-pane'
  return null
}
