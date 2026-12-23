// Every error toast a window shows is also an error diagnostic, so it reaches
// the on-disk error ledger and, from there, the user's chat (backend:
// diagnostics.record, code "toast.error").
// A toast that names the i18n key its text came from (and the language it was
// shown in) may reach the chat in its own words; any other goes there in plain
// words only (backend: notify_app_error).
import { i18n, setErrorToastListener } from '@navide/plugin-ui/foundation'
import { recordDiagnostic } from './uiDiagnostics'

export const TOAST_ERROR_CODE = 'toast.error'

let toastPane: string | undefined

/** Shows a pane's error toast (``show`` calls the toast), naming the pane to the ledger,
 *  so its chat notice goes only to chats related to that pane. The toast's listener runs
 *  inside the toast call, so the name is never carried past it. */
export function toastForPane(paneId: string, show: () => void): void {
  toastPane = paneId
  try {
    show()
  } finally {
    toastPane = undefined
  }
}

export function reportErrorToasts(): void {
  setErrorToastListener((message, title, report) => {
    recordDiagnostic({
      level: 'error',
      code: TOAST_ERROR_CODE,
      message: title ? `${title}: ${message}` : message,
      ...(report ? { reportKey: report.key, locale: String(i18n.global.locale.value) } : {}),
      ...(toastPane ? { paneId: toastPane } : {})
    })
  })
}
