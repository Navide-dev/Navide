import { i18n, type ToastType } from '@navide/plugin-ui/foundation'

interface ToastButton { label: string; run: () => void }

/** How long the toast stays up; the text itself is kept in the Messages
 *  panel (lib/leftoverStash.ts), so the toast need not stay until dismissed.
 *  Hovering holds the countdown (NotificationHost). */
export const LEFTOVER_TOAST_MS = 15_000

/** The toast for a prompt Navide cleared out of a pane's input box before
 *  typing a message (lib/claudeComposer.ts, owner 'restored'). One per pane:
 *  a later clear in the same pane updates it, `count` saying how many the pane
 *  now holds. Restore pastes the newest back into the box without pressing
 *  Enter; Copy puts it on the clipboard. */
export function leftoverToast(
  paneId: string,
  paneName: string,
  count: number,
  handlers: { restore: () => void; copy: () => void },
): {
  message: string
  opts: { type: ToastType; duration: number; key: string; title: string; action: ToastButton; secondaryAction: ToastButton }
} {
  const t = i18n.global.t
  return {
    message: t('msg.leftover-cleared-body'),
    opts: {
      type: 'info',
      duration: LEFTOVER_TOAST_MS,
      key: `leftover:${paneId}`,
      title: count > 1
        ? t('msg.leftover-cleared-title-count', { pane: paneName, count })
        : t('msg.leftover-cleared-title', { pane: paneName }),
      action: { label: t('msg.leftover-restore'), run: handlers.restore },
      secondaryAction: { label: t('msg.leftover-copy'), run: handlers.copy },
    },
  }
}
