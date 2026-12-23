import { i18n, useNotify } from '@navide/plugin-ui/foundation'

/**
 * useNotify().confirm with OK and Cancel in the UI language, the way the
 * native window.confirm these questions used to go through showed them.
 */
export function useLocalizedConfirm(): (message: string) => Promise<boolean> {
  const notify = useNotify()
  return (message) => notify.confirm(message, {
    title: i18n.global.t('label.confirm-title'),
    confirmText: i18n.global.t('action.ok'),
    cancelText: i18n.global.t('action.cancel'),
  })
}
