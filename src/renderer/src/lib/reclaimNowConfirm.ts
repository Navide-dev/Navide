// "Reclaim now" pressed by the user ends several idle panes at once, so it asks
// first and says how many: the phone's "Close idle panes now?" with the count.
// The host passes the count its own button shows; this only words the dialog.

type Translate = (key: string, values?: Record<string, unknown>, plural?: number) => string

export interface ReclaimNowConfirmDialog {
  title: string
  message: string
  confirmText: string
  cancelText: string
}

export function reclaimNowConfirmDialog(t: Translate, count: number): ReclaimNowConfirmDialog {
  return {
    title: t('settings.general.idle-reclaim-now'),
    message: t('resource.reclaim-confirm', { count }, count),
    confirmText: t('resource.reclaim-confirm-ok'),
    cancelText: t('resource.reclaim-confirm-cancel'),
  }
}
